# -*- coding: utf-8 -*-
"""ადმინისტრირება: მომხმარებლები და როლები, გუნდები, კოდები, პარამეტრები, იმპორტი, აუდიტი, Pre-QC ტოკენები."""
import re
import secrets
from collections import defaultdict

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from .. import config
from .. import domain as D
from ..db import get_db
from fastapi.responses import HTMLResponse

from ..config import SMTP_HOST
from ..models import (AuditLog, DefectCode, EmailMessage, ImportRun, PreqcApiToken, PreqcTokenOwner, Setting, Team,
                      TeamMember, User, UserRole)
from ..security import (VIEW_AS_COOKIE, VIEW_AS_VIEWERS, audit, real_current, require, same_origin,
                        view_as_token)
from ..config import COOKIE_SECURE, SESSION_HOURS
from ..services import audit_view, preqc_identity
from ..services.people import name_key
from ..services.preqc_ingest import issue_token
from ..workflow import DuplicateError, WorkflowError, _use_token, verdict_choices
from .common import paginate, qs, redirect, render

router = APIRouter()
ADMIN = require(D.ADMIN)


@router.get("/admin")
def users(request: Request, page: int = 1, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    p = dict(request.query_params)
    stmt = select(User).options(selectinload(User.roles))
    if p.get("q"):
        stmt = stmt.where(or_(User.full_name.like(f"%{p['q'].strip()}%"),
                              User.email.like(f"%{p['q'].strip()}%")))
    if p.get("role") in D.ROLES:
        stmt = stmt.where(User.id.in_(select(UserRole.user_id).where(UserRole.role == p["role"])))
    if p.get("status") == "active":
        stmt = stmt.where(User.active.is_(True))
    elif p.get("status") == "inactive":
        stmt = stmt.where(User.active.is_(False))
    if p.get("email") == "missing":
        stmt = stmt.where(User.email.is_(None), User.active.is_(True))
    stmt = stmt.order_by(User.active.desc(), User.full_name)
    rows, total, page, pages = paginate(db, stmt, page, 40)
    team_of = {}
    for tm in db.scalars(select(TeamMember).where(TeamMember.valid_to.is_(None))
                         .options(selectinload(TeamMember.team))):
        team_of.setdefault(tm.user_id, tm.team.name)
    stats = {
        "active": db.scalar(select(func.count(User.id)).where(User.active.is_(True))),
        "no_email": db.scalar(select(func.count(User.id)).where(User.active.is_(True), User.email.is_(None))),
        "by_role": dict(db.execute(select(UserRole.role, func.count()).join(User)
                                   .where(User.active.is_(True)).group_by(UserRole.role)).all()),
    }
    return render(request, ctx, "admin/users.html", active="admin", rows=rows, total=total,
                  page=page, pages=pages, p=p, qs=lambda **o: qs(p, **o), team_of=team_of, stats=stats)


@router.get("/admin/users/{user_id}")
def user_edit(user_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "მომხმარებელი ვერ მოიძებნა.")
    teams = db.scalars(select(Team).where(Team.kind == "field", Team.active.is_(True))
                       .order_by(Team.name)).all()
    current_team = db.scalar(select(TeamMember).where(TeamMember.user_id == u.id,
                                                      TeamMember.valid_to.is_(None)))
    return render(request, ctx, "admin/user_edit.html", active="admin", u=u, teams=teams,
                  current_team=current_team, pid_edit=_pid_edit(db, u, ctx))


def _pid_dupes(db, u, pid) -> int:
    """რამდენ სხვა აქტიურ surveyor / field_manager-ს აქვს იგივე ნომერი — D-7-ის კრიტერიუმი (pid_store.same_pid_owners).
    არააქტიური ან სხვა როლის ანგარიში მიბმას არ ბლოკავს (Codex P2). 🔐 მნიშვნელობა არსად ბრუნდება."""
    from ..services import pid_store
    if not pid:
        return 0
    return sum(1 for x in pid_store.same_pid_owners(db, pid) if x.id != u.id)


def _pid_edit(db, u, ctx=None) -> dict:
    """T-045 §8.1 — UI (admin/_pid_edit.html): {url, has_pid, masked, full, duplicate, err}.
    T-058 (ლუკა): სრული ნომერი (`full`) — მხოლოდ **რეალურ** ადმინს (აქტიური როლი admin, არა View As); სხვაგან — არა."""
    from ..services import pid_store
    from ..templating import mask_pid
    pid = pid_store.normalize(u.personal_id)
    real_admin = ctx is not None and ctx.role == D.ADMIN and getattr(ctx, "viewer", None) is None
    return {"url": f"/admin/users/{u.id}/personal-id", "has_pid": bool(pid), "masked": mask_pid(pid) if pid else "",
            "full": pid if (pid and real_admin) else None, "duplicate": _pid_dupes(db, u, pid), "err": None}


@router.post("/admin/users/{user_id}/personal-id")
async def user_personal_id(user_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """🔐 T-045 §8.1: მხოლოდ admin (View As-ში — ცენტრალურად დაბლოკილი); audit PID-ის გარეშე; D-7 მიბმა მხოლოდ ცარიელ
    user_id-ზე და მხოლოდ თუ ნომერი ერთ ანგარიშზეა. მნიშვნელობა შეცდომაშიც / redirect-შიც არ ბრუნდება."""
    from ..services import pid_store
    same_origin(request)
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "მომხმარებელი ვერ მოიძებნა.")
    form = await request.form()
    pid = pid_store.normalize(form.get("personal_id"))
    back = f"/admin/users/{user_id}"
    if pid is None:
        return redirect(back, err="პირადი ნომერი უნდა იყოს 9–11 ციფრი.")
    had = bool(pid_store.normalize(u.personal_id))
    u.personal_id = pid
    audit(db, ctx.user, "user_personal_id_set", "user", u.id, {"user_id": u.id, "had_pid": had}, request)
    dupes = _pid_dupes(db, u, pid)
    if dupes:
        db.commit()
        return redirect(back, err=f"პირადი ნომერი შენახულია, მაგრამ იგივე ნომერი აქვს კიდევ {dupes} ანგარიშს — "
                                  "ოქმები ავტომატურად არ მიება. გადაამოწმეთ ანგარიშები.")
    res = pid_store.link_by_pid(db, u, actor=ctx.user, request=request)
    db.commit()
    note = f" ძველ ოქმებს მიება: {res['linked']}." if res.get("linked") else ""
    return redirect(back, ok="პირადი ნომერი შენახულია." + note)


@router.post("/admin/users/{user_id}")
async def user_save(user_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "მომხმარებელი ვერ მოიძებნა.")
    form = await request.form()
    email = (form.get("email") or "").strip().lower() or None
    if email and db.scalar(select(User).where(User.email == email, User.id != u.id)):
        return redirect(f"/admin/users/{u.id}", err="ეს ელფოსტა სხვა მომხმარებელს უკვე აქვს.")
    roles = {r for r in form.getlist("roles") if r in D.ROLES}
    if u.id == ctx.user.id and D.ADMIN not in roles:
        return redirect(f"/admin/users/{u.id}", err="საკუთარ თავს ადმინის როლს ვერ მოხსნით.")
    before = {"email": u.email, "roles": sorted(u.role_set), "active": u.active}
    u.email = email
    u.full_name = (form.get("full_name") or u.full_name).strip()
    u.active = form.get("active") == "on"
    for r in list(u.roles):
        if r.role not in roles:
            db.delete(r)
    for r in roles - u.role_set:
        u.roles.append(UserRole(role=r))
    team_id = form.get("team_id")
    cur = db.scalar(select(TeamMember).where(TeamMember.user_id == u.id, TeamMember.valid_to.is_(None)))
    if team_id and (cur is None or str(cur.team_id) != team_id):
        import datetime as dt
        if cur:
            cur.valid_to = dt.date.today()
        db.add(TeamMember(team_id=int(team_id), user_id=u.id, valid_from=dt.date.today(),
                          source="admin"))
    audit(db, ctx.user, "user_updated", "user", u.id,
          {"before": before, "after": {"email": email, "roles": sorted(roles), "active": u.active}},
          request)
    db.commit()
    return redirect(f"/admin/users/{u.id}", ok="შენახულია.")


@router.post("/admin/users")
async def user_create(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    name = (form.get("full_name") or "").strip()
    if not name:
        return redirect("/admin", err="მიუთითეთ სახელი და გვარი.")
    if db.scalar(select(User).where(User.name_key == name_key(name))):
        return redirect("/admin", err="ასეთი სახელით მომხმარებელი უკვე არსებობს.")
    u = User(full_name=name, name_key=name_key(name), email=(form.get("email") or "").strip().lower() or None,
             source="admin")
    role = form.get("role")
    if role in D.ROLES:
        u.roles.append(UserRole(role=role))
    db.add(u)
    db.flush()
    audit(db, ctx.user, "user_created", "user", u.id, {"role": role}, request)
    db.commit()
    return redirect(f"/admin/users/{u.id}", ok="მომხმარებელი შეიქმნა.")


@router.get("/admin/teams")
def teams(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    ts = db.scalars(select(Team).options(selectinload(Team.members).selectinload(TeamMember.user),
                                         selectinload(Team.manager))
                    .order_by(Team.kind.desc(), Team.active.desc(), Team.name)).all()
    have = {t.manager_id for t in ts if t.kind == "field" and t.manager_id}
    managers = [u for u in db.scalars(select(User).join(UserRole).where(UserRole.role == D.FIELD_MANAGER, User.active.is_(True))
                                      .order_by(User.full_name)).unique() if u.id not in have]
    return render(request, ctx, "admin/teams.html", active="admin", teams=ts, managers=managers)


@router.post("/admin/teams")
async def team_create(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """Field team for an existing active field manager (name = the manager's name, as in the Field Group import).
    One field team per manager; members are added from the user edit page."""
    same_origin(request)
    uid = str((await request.form()).get("manager_id") or "").strip()
    mgr = db.get(User, int(uid)) if uid.isdigit() else None
    if mgr is None or not mgr.active or not mgr.has_role(D.FIELD_MANAGER):
        return redirect("/admin/teams", err="აირჩიეთ აქტიური საველე მენეჯერი.")
    if db.scalar(select(Team.id).where(Team.kind == "field", Team.manager_id == mgr.id)):
        return redirect("/admin/teams", err="ამ მენეჯერს გუნდი უკვე აქვს.")
    t = Team(name=mgr.full_name, kind="field", manager_id=mgr.id, active=True)
    db.add(t)
    db.flush()
    audit(db, ctx.user, "team_created", "team", t.id, {"manager_id": mgr.id}, request)
    db.commit()
    return redirect("/admin/teams", ok="გუნდი შეიქმნა. ამზომველი გუნდს მომხმარებლის რედაქტირებიდან დაამატეთ.")


@router.get("/admin/codes")
def codes(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    cs = db.scalars(select(DefectCode).order_by(DefectCode.sort)).all()
    return render(request, ctx, "admin/codes.html", active="admin", codes=cs)


@router.post("/admin/codes/{code}")
async def code_save(code: str, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    c = db.get(DefectCode, code)
    if c is None:
        raise HTTPException(404, "კოდი ვერ მოიძებნა.")
    form = await request.form()
    before = {"name": c.name, "severity": c.severity, "active": c.active}
    c.name = (form.get("name") or c.name).strip()
    if form.get("severity") in ("Critical", "Major", "pending"):
        c.severity = form.get("severity")
    c.active = form.get("active") == "on"
    audit(db, ctx.user, "code_updated", "defect_code", None,
          {"code": code, "before": before, "after": {"name": c.name, "severity": c.severity,
                                                     "active": c.active}}, request)
    db.commit()
    return redirect("/admin/codes", ok=f"{code} შენახულია.")


@router.get("/admin/settings")
def settings(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    s = {x.key: x.value for x in db.scalars(select(Setting))}
    return render(request, ctx, "admin/settings.html", active="admin", s=s)


@router.post("/admin/settings")
async def settings_save(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    allowed = {}
    for v in (D.NEGATIVE, D.RECOMMENDATION, D.CLARIFICATION):
        if v not in verdict_choices():          # ⏸ დამალული სტრიქონი — შენახული მნიშვნელობა რჩება (ძველ დაზუსტებას სჭირდება)
            cur = db.get(Setting, "allowed_responses")
            allowed[v] = ((cur.value or {}).get(v) if cur else None) or list(D.DEFAULT_ALLOWED_RESPONSES.get(v, []))
            continue
        allowed[v] = [r for r in form.getlist(f"resp_{v}") if r in D.RESPONSE_LABELS]
        if not allowed[v]:
            return redirect("/admin/settings", err="თითო ვერდიქტზე მინიმუმ ერთი პასუხი უნდა იყოს დაშვებული.")
    dist = dict((db.get(Setting, "distribution_defaults").value or {}) if db.get(Setting, "distribution_defaults") else {})
    try:
        dist["default_pct"] = max(0, min(100, int(form.get("default_pct") or 70)))
        dist["per_operator"] = max(1, int(form.get("per_operator") or 450))
    except ValueError:
        return redirect("/admin/settings", err="პროცენტი და რაოდენობა რიცხვი უნდა იყოს.")
    vals = {
        "allowed_responses": allowed,
        "distribution_defaults": dist,
        "preqc_lag_days": int(form.get("preqc_lag_days") or 2),
    }
    for k, v in vals.items():
        row = db.get(Setting, k)
        if row is None:
            db.add(Setting(key=k, value=v))
        else:
            row.value = v
    audit(db, ctx.user, "settings_updated", "settings", None, vals, request)
    db.commit()
    return redirect("/admin/settings", ok="პარამეტრები შენახულია.")


@router.get("/admin/import")
def import_page(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    runs = db.scalars(select(ImportRun).where(ImportRun.kind == "legacy_control").order_by(ImportRun.id.desc()).limit(5)).all()
    return render(request, ctx, "admin/import.html", active="admin", runs=runs)


@router.get("/admin/audit")
def audit_page(request: Request, page: int = 1, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    f = audit_view.parse(request.query_params)                # ფილტრი — SQL-ში, მთელ ისტორიაზე
    rows, total, page, pages = paginate(db, audit_view.statement(f).options(selectinload(AuditLog.actor)), page, 50)
    opts = audit_view.options(db, f)
    return render(request, ctx, "admin/audit.html", active="admin", rows=rows, total=total, page=page, pages=pages,
                  f=f, opts=opts, chips=audit_view.chips(f, opts), A=audit_view,
                  all_total=db.scalar(select(func.count(AuditLog.id))) if f.active else total,
                  qs=lambda **o: qs(f.params, **o))


@router.get("/admin/emails")
def emails(request: Request, page: int = 1, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """მეილების ჟურნალი — SMTP-ის გარეშე აქ ჩანს, რა წავიდოდა და ვის."""
    stmt = (select(EmailMessage).options(selectinload(EmailMessage.to_user),
                                         selectinload(EmailMessage.created_by))
            .order_by(EmailMessage.id.desc()))
    rows, total, page, pages = paginate(db, stmt, page, 40)
    return render(request, ctx, "admin/emails.html", active="admin", rows=rows, total=total,
                  page=page, pages=pages, smtp=bool(SMTP_HOST), qs=lambda **o: qs({}, **o))


@router.get("/admin/emails/{eid}")
def email_view(eid: int, ctx=Depends(require(D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR)),
               db=Depends(get_db, scope="function")):
    m = db.get(EmailMessage, eid)
    if m is None or (ctx.role == D.QC_OPERATOR and m.created_by_id != ctx.user.id):
        raise HTTPException(404, "მეილი ვერ მოიძებნა.")
    return HTMLResponse(m.html, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


# ── Pre-QC მანქანის ტოკენები (Pilot Sync) ──────────────────────────────
# 🔐 ბაზაში მხოლოდ SHA-256; საიდუმლო ჩანს ერთხელ — შექმნის POST-ის პასუხში (არა URL-ში, ლოგში,
#    ქუქიში ან სესიაში); გვერდი no-store; განმეორებითი POST (განახლება) ახალ ტოკენს არ ქმნის.
PREQC_TOKENS = "/admin/preqc-tokens"
_TOKEN_LABEL_RE = re.compile(r"^[\w .:-]{1,64}$")


def _preqc_tokens_page(request, ctx, db, issued=None, err=None, status_code=200):
    tokens = db.scalars(select(PreqcApiToken).order_by(PreqcApiToken.revoked, PreqcApiToken.id.desc())).all()
    issued_log = {a.entity_id: a for a in db.scalars(
        select(AuditLog).options(selectinload(AuditLog.actor))
        .where(AuditLog.entity == "preqc_token", AuditLog.action == "preqc_token_issued"))}
    owners = {o.token_id: o.user_id for o in db.scalars(select(PreqcTokenOwner))}
    resp = render(request, ctx, "admin/preqc_tokens.html", status_code=status_code, active="admin",
                  tokens=tokens, issued_log=issued_log, issued=issued, err=err, once=secrets.token_urlsafe(18),
                  owners=owners, surveyors=_token_owner_candidates(db))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get(PREQC_TOKENS)
def preqc_tokens(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    return _preqc_tokens_page(request, ctx, db)


@router.post(PREQC_TOKENS)
async def preqc_token_issue(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    label = " ".join(str(form.get("label") or "").split())
    if not _TOKEN_LABEL_RE.match(label):
        return _preqc_tokens_page(request, ctx, db, status_code=422,
                                  err="სახელი: 1–64 სიმბოლო (ასოები, ციფრები, ჰარი, . : - _).")
    try:
        _use_token(db, ctx.user, form.get("once"))           # ერთი ფორმა — ერთი ტოკენი
        ident, raw = issue_token(db, label, commit=False)
        audit(db, ctx.user, "preqc_token_issued", "preqc_token", ident, {"label": label}, request)
        db.commit()
    except DuplicateError:
        db.rollback()
        return _preqc_tokens_page(request, ctx, db, status_code=409,
                                  err="ეს ფორმა უკვე გაიგზავნა — ტოკენი ხელმეორედ არ ჩანს. საჭიროების შემთხვევაში "
                                      "გააუქმეთ და შექმენით ახალი.")
    except WorkflowError:
        db.rollback()
        return _preqc_tokens_page(request, ctx, db, status_code=422, err="გვერდი განაახლეთ და სცადეთ ხელახლა.")
    return _preqc_tokens_page(request, ctx, db, issued={"id": ident, "label": label, "secret": raw})


def _token_owner_candidates(db):
    """ტოკენის მფლობელი — მხოლოდ აქტიური ამზომველი (ერთი კომპიუტერი — ერთი ამზომველი)."""
    return db.scalars(select(User).join(UserRole).where(UserRole.role == D.SURVEYOR, User.active.is_(True))
                      .order_by(User.full_name)).all()


@router.post(PREQC_TOKENS + "/{token_id}/owner")
async def preqc_token_owner(token_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """🔐 მფლობელის მინიჭება გამორთულია: ერთი Desktop რამდენიმე ამზომველის ოქმს აგზავნის და მფლობელი ხილვადობას აღარ
    განსაზღვრავს (`preqc_ingest.visible_validations`). დაშვებულია მხოლოდ ძველი მინიჭების მოხსნა."""
    same_origin(request)
    token = db.get(PreqcApiToken, token_id)
    if token is None:
        raise HTTPException(404, "ტოკენი ვერ მოიძებნა.")
    if str((await request.form()).get("user_id") or "").strip():
        return _preqc_tokens_page(request, ctx, db, status_code=409,
                                  err="ტოკენს მფლობელი აღარ ენიჭება: ერთი კომპიუტერი რამდენიმე ამზომველის ოქმს "
                                      "აგზავნის. QC-მდე შედეგს მხოლოდ Admin ხედავს.")
    row = db.get(PreqcTokenOwner, token.id)
    if row is not None:
        audit(db, ctx.user, "preqc_token_owner", "preqc_token", token.id,
              {"label": token.label, "from": row.user_id, "to": None}, request)
        db.delete(row)
        db.commit()
    return redirect(PREQC_TOKENS, ok=f"ტოკენი #{token.id}: მფლობელი მოხსნილია.")


@router.post(PREQC_TOKENS + "/{token_id}/revoke")
def preqc_token_revoke(token_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    token = db.get(PreqcApiToken, token_id)
    if token is None:
        raise HTTPException(404, "ტოკენი ვერ მოიძებნა.")
    if not token.revoked:
        token.revoked = True
        audit(db, ctx.user, "preqc_token_revoked", "preqc_token", token.id, {"label": token.label}, request)
        db.commit()
    return redirect(PREQC_TOKENS, ok=f"ტოკენი #{token.id} გაუქმებულია — ამ ტოკენით გაგზავნა აღარ მიიღება.")


# ── Pre-QC: D2-ის სახელი → ამზომველი (Admin-ის დადასტურება) ─────────────────────────────────────
# 🔐 სახელი მხოლოდ ამ გვერდზე ჩანს (no-store); URL-ში, შეტყობინებაში და აუდიტში — არა (მხოლოდ id-ები).
#    ზუსტი დამთხვევა მხოლოდ შეთავაზებაა; წვდომა — დადასტურების შემდეგ და QCP_PREQC_NAME_ACCESS=1-ით (preqc_identity).
PREQC_NAMES = "/admin/preqc-names"


def _preqc_names_rows(db):
    from ..models import PreqcNameMapping, PreqcSurveyorName, PreqcValidation
    from ..scope import _team_members
    from ..services import preqc_identity as ID
    ID.sync_names(db)
    stats = db.execute(select(PreqcSurveyorName.name_key, func.min(PreqcSurveyorName.name), func.count(),
                              func.max(PreqcValidation.checked_at))
                       .join(PreqcValidation, PreqcValidation.validation_id == PreqcSurveyorName.validation_id)
                       .group_by(PreqcSurveyorName.name_key)).all()
    active = {m.name_key: m for m in db.scalars(select(PreqcNameMapping).where(PreqcNameMapping.revoked_at.is_(None)))}
    trusted = ID.trusted_name_keys(db)
    same = ID.same_name_users(db, [s[0] for s in stats])
    surveyors = _token_owner_candidates(db)
    sv_ids = {u.id for u in surveyors}
    pilot = set()
    for mid in config.PREQC_PILOT_MANAGER_IDS:
        pilot |= set(db.scalars(_team_members(mid)))
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(
        {m.user_id for m in active.values()} | {m.approved_by for m in active.values() if m.approved_by} |
        {u for s in same.values() for u in s})))}
    rows = []
    for key, name, n, last in stats:
        m, others = active.get(key), same.get(key, set())
        candidate = next(iter(others)) if len(others) == 1 and others <= sv_ids else None   # sv_ids = აქტიური ამზომველები
        if m:
            status = "approved" if trusted.get(key) == m.user_id else "blocked"
        elif len(others) > 1:
            status = "ambiguous"
        elif others and candidate is None:
            status = "not_surveyor"
        else:
            status = "exact" if candidate else "none"
        rows.append({"key": key, "name": name, "n": n, "last": last, "status": status, "mapping": m,
                     "candidate": candidate, "approvable": status in ("exact", "none")})
    order = {"exact": 0, "none": 1, "ambiguous": 2, "not_surveyor": 3, "blocked": 4, "approved": 5}
    rows.sort(key=lambda r: (order[r["status"]], -r["n"]))
    return rows, surveyors, users, pilot


@router.get(PREQC_NAMES)
def preqc_names(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    rows, surveyors, users, pilot = _preqc_names_rows(db)
    resp = render(request, ctx, "admin/preqc_names.html", active="admin", rows=rows, surveyors=surveyors, users=users,
                  pilot=pilot, flags={"name_access": config.PREQC_NAME_ACCESS, "field": config.PREQC_FIELD_VISIBLE,
                                      "require": config.PREQC_REQUIRE_SURVEYOR,
                                      "managers": preqc_identity.pilot_ids_ok()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.post(PREQC_NAMES + "/approve")
async def preqc_name_approve(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    from ..models import PreqcNameMapping, PreqcSurveyorName
    from ..services import preqc_identity as ID
    same_origin(request)
    form = await request.form()
    key, uid = str(form.get("name_key") or ""), str(form.get("user_id") or "").strip()
    if not db.scalar(select(PreqcSurveyorName.name_key).where(PreqcSurveyorName.name_key == key).limit(1)):
        return redirect(PREQC_NAMES, err="სახელი ვერ მოიძებნა — გვერდი განაახლეთ.")
    user = db.get(User, int(uid)) if uid.isdigit() else None
    if user is None or not user.active or not user.has_role(D.SURVEYOR):
        return redirect(PREQC_NAMES, err="აირჩიეთ აქტიური ამზომველი.")
    if db.scalar(select(PreqcNameMapping.id).where(PreqcNameMapping.name_key == key, PreqcNameMapping.revoked_at.is_(None))):
        return redirect(PREQC_NAMES, err="ეს სახელი უკვე დადასტურებულია — ჯერ გააუქმეთ არსებული.")
    if not ID.same_name_users(db, [key]).get(key, set()) <= {user.id}:
        return redirect(PREQC_NAMES, err="ეს სახელი სხვა მომხმარებელსაც ემთხვევა — დადასტურება შეუძლებელია.")
    m = PreqcNameMapping(name_key=key, user_id=user.id, approved_by=ctx.user.id)
    db.add(m)
    db.flush()
    audit(db, ctx.user, "preqc_name_approved", "preqc_name_mapping", m.id, {"user_id": user.id}, request)
    db.commit()
    return redirect(PREQC_NAMES, ok=f"დადასტურებულია (#{m.id}).")


@router.post(PREQC_NAMES + "/{mapping_id}/revoke")
def preqc_name_revoke(mapping_id: int, request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    import datetime as dt
    from ..models import PreqcNameMapping
    same_origin(request)
    m = db.get(PreqcNameMapping, mapping_id)
    if m is None:
        raise HTTPException(404, "ჩანაწერი ვერ მოიძებნა.")
    if m.revoked_at is None:
        m.revoked_at, m.revoked_by = dt.datetime.now(), ctx.user.id
        audit(db, ctx.user, "preqc_name_revoked", "preqc_name_mapping", m.id, {"user_id": m.user_id}, request)
        db.commit()
    return redirect(PREQC_NAMES, ok=f"გაუქმებულია (#{m.id}) — ამ სახელით წვდომა აღარ არის.")


# ── „მომხმარებლის ხედი“ (View As) — მხოლოდ ნახვა; ჩაწერა იბლოკება main.csrf_guard-ში ──
VIEW_AS_ROLES = (D.SURVEYOR, D.FIELD_MANAGER, D.QC_OPERATOR, D.QC_MANAGER, D.COORDINATOR, D.HEAD_OF_SERVICE)


@router.get("/admin/view-as")
def view_as_page(request: Request, q: str = "", role: str = "", manager: str = "",
                 ctx=Depends(require(*VIEW_AS_VIEWERS)),
                 db=Depends(get_db, scope="function")):
    stmt = select(User).where(User.active.is_(True)).options(selectinload(User.roles)).order_by(User.full_name)
    q = q.strip()
    if q:
        stmt = stmt.where(or_(User.full_name.like(f"%{q}%"), User.email.like(f"%{q}%")))
    users = db.scalars(stmt).all()
    roles = (role,) if role in VIEW_AS_ROLES else VIEW_AS_ROLES
    # მენეჯერის ფილტრი (2026-11-17): ამზომველის მენეჯერი — მხოლოდ გუნდის აქტიური წევრობით (team_members.valid_to IS NULL,
    # teams.manager_id), არა ოქმებით. manager=<id> — ამ მენეჯერის ამზომველები; manager=none — გუნდის გარეშე. ფილტრი
    # მხოლოდ ამზომველების ჯგუფს ეხება; სხვა როლები — უცვლელად.
    manager_ids = defaultdict(list)
    for uid, mid in db.execute(select(TeamMember.user_id, Team.manager_id).join(Team, Team.id == TeamMember.team_id)
                               .where(TeamMember.valid_to.is_(None), Team.active.is_(True), Team.kind == "field",
                                      Team.manager_id.is_not(None))     # მოქმედი საველე გუნდი (listfilter.team_members)
                               .order_by(TeamMember.user_id, Team.manager_id)):
        if mid not in manager_ids[uid]:
            manager_ids[uid].append(mid)
    manager = manager.strip()
    manager = manager if manager == "none" or manager.isdigit() else ""
    def keep(u, r):
        if r != D.SURVEYOR or not manager:
            return True
        return not manager_ids.get(u.id) if manager == "none" else int(manager) in manager_ids.get(u.id, [])
    groups = [(r, [u for u in users if r in u.role_set and keep(u, r)]) for r in roles]
    managers = db.execute(select(User.id, User.full_name).join(UserRole, UserRole.user_id == User.id)
                          .where(UserRole.role == D.FIELD_MANAGER, User.active.is_(True))
                          .group_by(User.id, User.full_name).order_by(User.full_name)).all()
    return render(request, ctx, "admin/view_as.html", active="admin", groups=groups, q=q, role=role,
                  roles=VIEW_AS_ROLES, managers=[(i, n) for i, n in managers], manager=manager,
                  manager_ids={uid: mids for uid, mids in manager_ids.items()})


@router.post("/view-as/start")
def view_as_start(request: Request, user_id: int = Form(...), role: str = Form(...), db=Depends(get_db, scope="function")):
    same_origin(request)
    real = real_current(request)
    if real.role not in VIEW_AS_VIEWERS:
        raise HTTPException(403, "მომხმარებლის ხედი მხოლოდ ადმინისტრატორს და QC მენეჯერს შეუძლია.")
    target = db.get(User, user_id)
    if target is None or not target.active or role not in VIEW_AS_ROLES or role not in target.role_set:
        return redirect("/admin/view-as", err="მომხმარებელი ან როლი ვერ მოიძებნა.")
    audit(db, real.user, "view_as_start", "user", target.id, {"role": role}, request)
    db.commit()
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(VIEW_AS_COOKIE, view_as_token(request, target.id, role, real.role), httponly=True, samesite="lax",
                    secure=COOKIE_SECURE or request.url.scheme == "https", max_age=SESSION_HOURS * 3600)
    return resp


@router.post("/view-as/stop")
def view_as_stop(request: Request, db=Depends(get_db, scope="function")):
    same_origin(request)
    real = real_current(request)
    if VIEW_AS_COOKIE in request.cookies:
        audit(db, real.user, "view_as_stop", "user", real.user.id, None, request)
        db.commit()
    resp = RedirectResponse("/admin/view-as", status_code=303)
    resp.delete_cookie(VIEW_AS_COOKIE)
    return resp
