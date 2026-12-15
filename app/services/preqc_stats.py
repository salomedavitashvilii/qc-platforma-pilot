# -*- coding: utf-8 -*-
"""რეალური Pre-QC სტატისტიკა — წყარო `preqc_validations` (არა სადემონსტრაციო `preqc_checks`).

  შემოწმება       — ერთი მიღებული შედეგი (`validation_id`); ხელახალი სინქრონი ახალ ჩანაწერს არ ქმნის (idempotency),
                    ამიტომ ორჯერ ვერ დაითვლება.
  უნიკალური ოქმი  — განსხვავებული `protocol.protocol_number`.
  სტატუსი         — საჩვენებელი მდგომარეობა (`preqc_present.display_state` = Pre-QC Desktop), იგივე, რაც სიაში და მის
                    ფილტრში; შენახული `result.status` არ იცვლება. UNKNOWN სტატუსი არ არის — ეს პუნქტების რიცხვია
                    (`result.counts.unknown`): ვითვლით შემოწმებებს ≥1 UNKNOWN-ით და UNKNOWN პუნქტების ჯამს.
🔐 წვდომა — `preqc_ingest.visible_validations(ctx)` (ამზომველი — საკუთარი, საველე მენეჯერი — გუნდის, Admin — ყველა).
🔐 ამზომველს / მენეჯერს შედეგი მიეწერება **მხოლოდ** D2-ის სახელით სანდოდ დაკავშირებისას (`preqc_surveyor_links`,
   status=matched); დანარჩენი — „დაუკავშირებელი“ და არავის ეწერება.
"""
import datetime as dt
from collections import Counter, defaultdict

from sqlalchemy import or_, select

from .. import domain as D
from .. import scope
from ..models import PreqcSurveyorLink, PreqcSurveyorRef, PreqcValidation, Team, TeamMember, User
from . import preqc_identity
from .preqc_ingest import current_only, visible_validations
from .preqc_present import STATE_LABELS as LABELS
from .preqc_present import display_state

STATUSES = ("pass", "warn", "review", "fail")


def _date(s, end=False):
    try:
        d = dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return dt.datetime.combine(d, dt.time.max if end else dt.time.min)


def _manager_of(db) -> dict:
    """surveyor_id → field manager id (აქტიური გუნდის მიხედვით, დღევანდელი თარიღით)."""
    today = dt.date.today()
    rows = db.execute(select(TeamMember.user_id, TeamMember.valid_from, TeamMember.valid_to, Team.manager_id)
                      .join(Team, Team.id == TeamMember.team_id).where(Team.active.is_(True)))
    out = {}
    for uid, vf, vt, mid in rows:
        if mid and (vf is None or vf <= today) and (vt is None or vt >= today):
            out.setdefault(uid, mid)
    return out


def _named(db) -> dict:
    """validation_id → {user_id} Admin-ის დადასტურებული D2 სახელით — მხოლოდ QCP_PREQC_NAME_ACCESS=1-ით."""
    return preqc_identity.name_owners(db) if preqc_identity.name_access_ready() else {}


def options(db, ctx) -> dict:
    """ფილტრების არჩევანი — მხოლოდ ის, რაც აქტიურ როლს ეკუთვნის."""
    if ctx.role == D.SURVEYOR:
        return {"surveyors": [], "managers": []}
    matched, _ = preqc_identity.resolve_refs(db)
    used = set(db.scalars(select(PreqcSurveyorRef.surveyor_ref).distinct())) & set(matched)
    named = set().union(*_named(db).values())
    if ctx.role == D.FIELD_MANAGER:
        ids = ({matched[r] for r in used} | named) & set(db.scalars(scope._team_members(ctx.user.id)))
        return {"surveyors": db.execute(select(User.id, User.full_name).where(User.id.in_(ids)).order_by(User.full_name)).all(),
                "managers": []}
    linked = select(PreqcSurveyorLink.surveyor_id).where(PreqcSurveyorLink.status == "matched")
    surv = select(User.id, User.full_name).where(or_(User.id.in_({matched[r] for r in used} | named),
                                                     User.id.in_(linked))).order_by(User.full_name)
    mgrs = db.execute(select(User.id, User.full_name).join(Team, Team.manager_id == User.id)
                      .where(Team.active.is_(True)).distinct().order_by(User.full_name)).all()
    return {"surveyors": db.execute(surv).all(), "managers": mgrs}


def compute(db, ctx, f: dict) -> dict:
    q = visible_validations(ctx).where(current_only()).outerjoin(    # 🕒 მხოლოდ მიმდინარე შედეგი თითო ოქმზე
        PreqcSurveyorLink, PreqcSurveyorLink.validation_id == PreqcValidation.validation_id
    ).with_only_columns(
        PreqcValidation.validation_id, PreqcValidation.checked_at,
        PreqcValidation.payload["protocol"]["protocol_number"].as_string(),
        PreqcValidation.payload["result"],
        PreqcSurveyorLink.status, PreqcSurveyorLink.surveyor_id)
    if _date(f.get("date_from")):
        q = q.where(PreqcValidation.checked_at >= _date(f["date_from"]))
    if _date(f.get("date_to"), True):
        q = q.where(PreqcValidation.checked_at <= _date(f["date_to"], True))
    opts = options(db, ctx)
    allowed_s = {s.id for s in opts["surveyors"]}
    allowed_m = {m.id for m in opts["managers"]}
    surveyor = int(f["surveyor"]) if str(f.get("surveyor", "")).isdigit() and int(f["surveyor"]) in allowed_s else None
    manager = int(f["manager"]) if str(f.get("manager", "")).isdigit() and int(f["manager"]) in allowed_m else None
    mgr_of = _manager_of(db)
    # ვინ ჩაეთვალოს: HMAC-ით დადგენილი ყველა ამზომველი. სახელით კავშირი მხოლოდ Admin-ის ძველი ჩანაწერებისთვისაა.
    matched, ambiguous = preqc_identity.resolve_refs(db)
    refs_of = defaultdict(list)
    for vid, ref in db.execute(select(PreqcSurveyorRef.validation_id, PreqcSurveyorRef.surveyor_ref)):
        refs_of[vid].append(ref)
    named = _named(db)                                   # Admin-ის დადასტურებული სახელი; გამორთულია → {}
    shown = None if ctx.role == D.ADMIN else {ctx.user.id} if ctx.role == D.SURVEYOR else set(db.scalars(scope._team_members(ctx.user.id)))

    total, unk_checks, unk_items, protos = Counter(), 0, 0, set()
    per_s = defaultdict(lambda: {"checks": 0, "protocols": set(), **{s: 0 for s in STATUSES}, "unknown": 0})
    per_m = defaultdict(lambda: {"checks": 0, "protocols": set(), **{s: 0 for s in STATUSES}, "unknown": 0})
    unlinked = Counter()
    rows = db.execute(q).all()
    if ctx.role != D.ADMIN and rows:
        # 🔐 საველე ხედი: სტატუსი და UNKNOWN-ების რაოდენობა — მხოლოდ ხილული ხარვეზებით (preqc_review)
        from . import preqc_review
        view = {v.validation_id: v.payload for v in preqc_review.for_ctx(db, ctx, db.scalars(
            select(PreqcValidation).where(PreqcValidation.validation_id.in_([r[0] for r in rows]))).all())}
    else:
        # ხარვეზები მხოლოდ იქ იკითხება, სადაც შედეგს ისინი წყვეტს: არც FAIL, არც WARN, მაგრამ UNKNOWN არის
        ask = [r[0] for r in rows if (r[3].get("counts") or {}).get("unknown") and display_state({"result": r[3]}) == "pass"]
        found = dict(db.execute(select(PreqcValidation.validation_id, PreqcValidation.payload["findings"])
                                .where(PreqcValidation.validation_id.in_(ask))).all()) if ask else {}
        view = {r[0]: {"result": r[3], "findings": found.get(r[0])} for r in rows}
    rows = [(vid, at, proto, display_state(view[vid]), view[vid]["result"]["counts"]["unknown"], ls, sid)
            for vid, at, proto, _r, ls, sid in rows]
    for vid, _at, proto, status, unknown, link_status, sid in rows:
        owners = {matched[r] for r in refs_of[vid] if r in matched} | named.get(vid, set())
        if not owners and ctx.role == D.ADMIN and link_status == "matched" and sid is not None:
            owners = {sid}
        if shown is not None:
            owners &= shown
        if surveyor is not None and surveyor not in owners:
            continue
        if manager is not None and manager not in {mgr_of.get(o) for o in owners}:
            continue
        unknown = unknown or 0
        total[status] += 1
        protos.add(proto)
        unk_checks += 1 if unknown else 0
        unk_items += unknown
        if not owners:
            has_ambiguous = any(r in ambiguous for r in refs_of[vid])
            unlinked["ambiguous" if has_ambiguous else "unresolved" if refs_of[vid] else link_status or "no_name"] += 1
            continue
        for bucket in [*(per_s[o] for o in sorted(owners)), *(per_m[m] for m in sorted({mgr_of[o] for o in owners if o in mgr_of}))]:
            bucket["checks"] += 1
            bucket["protocols"].add(proto)
            bucket[status] = bucket.get(status, 0) + 1
            bucket["unknown"] += 1 if unknown else 0

    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(set(per_s) | set(per_m)))).all())

    def rows(d):
        out = [{"id": k, "name": names.get(k, "—"), **{x: v[x] for x in ("checks", "unknown", *STATUSES)},
                "protocols": len(v["protocols"])} for k, v in d.items()]
        return sorted(out, key=lambda r: -r["checks"])

    return {"checks": sum(total.values()), "protocols": len(protos), "by_status": {s: total.get(s, 0) for s in STATUSES},
            "unknown_checks": unk_checks, "unknown_items": unk_items, "surveyors": rows(per_s),
            "managers": rows(per_m) if ctx.role == D.ADMIN else [], "unlinked": dict(unlinked),
            "unlinked_total": sum(unlinked.values()), "filters": {"surveyor": surveyor, "manager": manager},
            "options": opts,
            # 🔍 D2 სახელები, shadow mode — მხოლოდ Admin, მხოლოდ რიცხვები; ზემოთ მიკუთვნებაზე გავლენა არ აქვს
            "names": preqc_identity.name_shadow(db, _date(f.get("date_from")), _date(f.get("date_to"), True))
            if ctx.role == D.ADMIN else None}
