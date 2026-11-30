# -*- coding: utf-8 -*-
"""T-044 — განაწილების აუზი: Desktop ატვირთვა (PUT), ადმინის გვერდი, ოპერატორის polling (docs/api/distribution-pool-v1.3.md).

🔐 PUT — მანქანური ტოკენი (T-042-ის authenticate); ადმინის POST-ები — same_origin + require(ADMIN) + audit; View As-ში
   ყველა POST ცენტრალურად იბლოკება (main.csrf_guard), GET კი მხოლოდ კითხულობს (P1-3). QCP_DIST_POOL=0 → 404."""
import datetime as dt
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from .. import domain as D
from ..db import get_db
from ..models import DistPoolMission, DistPoolRule
from ..security import require, same_origin
from ..services import distribution_api as S
from ..services import pool as P
from .common import redirect, render
from .distribution import sector_options
from .distribution_api import _body, _check_content_type, _content_length, _guard, _json
from .items import zone_names

router = APIRouter()
BASE = "/distribution/pool"
log = logging.getLogger("qcp.pool")


def _page_gate(db):
    if not P.enabled():
        raise HTTPException(404, "Not Found")
    if not P.present(db):
        raise HTTPException(503, "აუზის ცხრილები ჯერ არ არის შექმნილი (scripts/migrate_dist_pool.py).")


# ── Desktop: GET /api/v1/distribution/pool/capacity (T-053 P1) ──────────────
# პროგნოზი ადგილის დაჯავშნის გარეშე; ავტორიტეტული შემოწმება — PUT-ში, საკეტის ქვეშ. პერსონალური მონაცემი არ არის.
@router.get(S.BASE + "/pool/capacity", include_in_schema=False)
@_guard
async def pool_capacity(request: Request, db=Depends(get_db, scope="function")):
    P.gate(db)
    S.authenticate(request, db)
    return _json(200, await run_in_threadpool(P.capacity, db))


# ── T-058: ისტორიული backfill (capability — capacity GET-ის write_versions) ──────────────────────────
@router.post(S.BASE + "/protocols/backfill", include_in_schema=False)
@_guard
async def protocols_backfill(request: Request, db=Depends(get_db, scope="function")):
    """dry-run (ნაგულისხმევი) → რაოდენობები + digest + seen_version; apply — `?apply=1` + header-ები
    X-QC-Manifest-Digest / X-QC-Seen-Version (იგივე, რაც dry-run-მა დააბრუნა). PUT /pool-ისგან დამოუკიდებელია."""
    from ..services import protocol_meta as PM
    P.gate(db)
    S.authenticate(request, db)
    _check_content_type(request)
    body = await _body(request, S.RUN_BODY)
    try:
        if request.query_params.get("apply") == "1":
            res = await run_in_threadpool(PM.backfill_apply, db, body,
                                          (request.headers.get("x-qc-manifest-digest") or "").strip(),
                                          (request.headers.get("x-qc-seen-version") or "").strip())
        else:
            res = await run_in_threadpool(PM.backfill_plan, db, body)
    except PM.BackfillError as e:
        return _json(e.status, e.body)
    return _json(200, res)


# ── Desktop: PUT /api/v1/distribution/pool/{upload_key} (§2) ────────────────
@router.put(S.BASE + "/pool/{upload_key}", include_in_schema=False)
@_guard
async def put_pool(upload_key: str, request: Request, db=Depends(get_db, scope="function")):
    P.gate(db)
    if not S.RUN_KEY_RE.fullmatch(upload_key):
        raise S.ApiError(404, {"error": "not_found"})
    token, user = S.authenticate(request, db)
    cl = _content_length(request)
    if cl is not None and cl > S.RUN_BODY:
        raise S.ApiError(413, {"error": "too_large"})
    _check_content_type(request)
    if not S.run_guard.acquire(blocking=False):
        raise S.ApiError(503, {"error": "unavailable", "reason": "busy"}, {"Retry-After": str(S.RETRY_AFTER_S)})
    try:
        body = await _body(request, S.RUN_BODY)
        keys = request.headers.getlist("idempotency-key")
        if len(keys) != 1:
            raise S.ApiError(422, {"error": "idempotency_key_mismatch"})
        key = await run_in_threadpool(P.validate_upload, db, upload_key, body, keys[0].strip().lower(), user)
        grants = request.headers.getlist(P.RESTORE_HEADER)        # T-053: ერთჯერადი აღდგენის კოდი (არასავალდებულო)
        if len(grants) > 1:
            raise S.ApiError(409, {"error": "restore_grant_invalid", "capacity_version": P.CAPACITY_VERSION})
        status, res = await run_in_threadpool(P.put_pool, db, token, user, upload_key, body, key,
                                              grants[0].strip() if grants else None)
        return _json(status, res)
    finally:
        S.run_guard.release()


# ── ოპერატორი: POST /qc/pool/refill (§5) ─────────────────────────────────
@router.post("/qc/pool/refill", include_in_schema=False)
async def qc_pool_refill(request: Request, ctx=Depends(require(D.QC_OPERATOR)), db=Depends(get_db, scope="function")):
    if not P.enabled():
        return _json(404, {"error": "not_found"})
    if not P.present(db):
        return _json(503, {"error": "unavailable"}, {"Retry-After": str(P.RETRY_AFTER_S)})
    same_origin(request)
    if getattr(ctx, "viewer", None) is not None:                     # P1-3 (main.csrf_guard-იც ბლოკავს)
        return _json(403, {"error": "forbidden", "reason": "view_as"})
    if ctx.role != D.QC_OPERATOR or ctx.user.id not in P.participant_ids(db):
        return _json(403, {"error": "forbidden"})
    r = await run_in_threadpool(P.refill, db, ctx.user.id, None, 2.0, True, "poll")
    return _json(200, {"visible": r["visible"], "min_visible": r["min_visible"], "filling": r["filling"],
                       "retry_after": r["retry_after"]})


def list_context(db, ctx, request) -> dict:
    """QC სიის GET (qc.qc_list, სიის აგებამდე): {pool_filling, pool_poll} ან {} (დროშა / როლი / View As)."""
    if not (P.enabled() and P.present(db)) or ctx.role != D.QC_OPERATOR:
        return {}
    if getattr(ctx, "viewer", None) is not None:                     # P1-3 — მხოლოდ კითხვა
        return {}
    if ctx.user.id not in P.participant_ids(db):
        return {}
    try:
        r = P.refill(db, ctx.user.id, None, 2.0, trigger="page_open")
    except Exception as e:                                           # noqa: BLE001 — სია მაინც იხსნება
        db.rollback()
        log.error("pool refill (list) failed: %s", type(e).__name__)
        return {"pool_filling": False, "pool_poll": None}
    poll = {"url": "/qc/pool/refill", "retry_after": r["retry_after"]} \
        if r["filling"] or r["visible"] < r["min_visible"] else None
    return {"pool_filling": r["filling"], "pool_poll": poll}


def after_send(db, ctx):
    """პირველი გაგზავნის შემდეგ (commit-ის შემდეგ, ცალკე ტრანზაქცია) — შეცდომა გაგზავნას არ აგდებს."""
    if not (P.enabled() and P.present(db)) or ctx.role != D.QC_OPERATOR or getattr(ctx, "viewer", None) is not None:
        return
    try:
        if ctx.user.id in P.participant_ids(db):
            P.refill(db, ctx.user.id, None, 2.0, trigger="first_send")
    except Exception as e:                                           # noqa: BLE001
        db.rollback()
        log.error("pool refill (send) failed: %s", type(e).__name__)


# ── ადმინი: /distribution/pool (§7) ───────────────────────────────────────
@router.get(BASE)
def pool_page(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    _page_gate(db)
    c = P.overview_context(db)
    return render(request, ctx, "distribution/pool.html", active="distribution", **c,
                  refill_stats=P.refill_stats(), remove_enabled=P.remove_enabled(), zone_options=sorted(zone_names().items()), sector_options=sector_options())


@router.get(BASE + "/operators/{op_id}/return-plan")
def return_plan(op_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    _page_gate(db)
    if op_id not in P.participant_ids(db) and not P._op_blocks(db, op_id):
        raise HTTPException(404, "ოპერატორი ვერ მოიძებნა.")
    return render(request, ctx, "distribution/_pool_return_plan.html", rp=P.return_plan(db, op_id))


async def _form(request, db):
    same_origin(request)
    _page_gate(db)
    return await request.form()


@router.post(BASE + "/settings")
async def post_settings(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    try:
        P.save_settings(db, form, ctx.user, request)
        db.commit()
    except ValueError as e:
        db.rollback()
        return redirect(BASE, err=str(e))
    return redirect(BASE, ok="პარამეტრები შენახულია.")


def _mission_fields(form):
    name = str(form.get("name") or "").strip()
    if not name or len(name) > 120:
        raise ValueError("მიუთითეთ მივლინების სახელი (≤ 120 სიმბოლო).")
    try:
        d1 = dt.date.fromisoformat(str(form.get("date_from") or "").strip())
        d2 = dt.date.fromisoformat(str(form.get("date_to") or "").strip())
    except ValueError:
        raise ValueError("მიუთითეთ თარიღები.") from None
    if d1 > d2:
        raise ValueError("„დან“ თარიღი „მდე“-ზე გვიანია.")
    pct = str(form.get("coverage_pct") or "").strip()
    if not pct.isdigit() or not 0 <= int(pct) <= 100:
        raise ValueError("დაფარვა: 0–100%.")
    return {"name": name, "date_from": d1, "date_to": d2, "coverage_pct": int(pct)}


@router.post(BASE + "/missions")
async def mission_create(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    try:
        f = _mission_fields(form)
    except ValueError as e:
        return redirect(BASE, err=str(e))
    now = dt.datetime.now()
    m = DistPoolMission(**f, active=True, created_by_id=ctx.user.id, created_at=now, updated_at=now)
    db.add(m)
    db.flush()
    P._audit(db, ctx.user, "pool_mission_created", "dist_pool_mission", m.id,
             {**f, "date_from": f["date_from"].isoformat(), "date_to": f["date_to"].isoformat()}, request)
    db.commit()
    return redirect(BASE, ok="მივლინება დაემატა.")


@router.post(BASE + "/missions/{mid}")
async def mission_update(mid: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    m = db.get(DistPoolMission, mid)
    if m is None:
        return redirect(BASE, err="მივლინება ვერ მოიძებნა.")
    try:
        f = _mission_fields(form)
    except ValueError as e:
        return redirect(BASE, err=str(e))
    for k, v in f.items():
        setattr(m, k, v)
    m.updated_at = dt.datetime.now()
    P._audit(db, ctx.user, "pool_mission_updated", "dist_pool_mission", m.id,
             {**f, "date_from": f["date_from"].isoformat(), "date_to": f["date_to"].isoformat()}, request)
    db.commit()
    return redirect(BASE, ok="მივლინება შენახულია.")


@router.post(BASE + "/missions/{mid}/toggle")
async def mission_toggle(mid: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    await _form(request, db)
    m = db.get(DistPoolMission, mid)
    if m is None:
        return redirect(BASE, err="მივლინება ვერ მოიძებნა.")
    m.active = not m.active
    m.updated_at = dt.datetime.now()
    P._audit(db, ctx.user, "pool_mission_toggled", "dist_pool_mission", m.id, {"active": m.active}, request)
    db.commit()
    return redirect(BASE, ok="მივლინება " + ("ჩაირთო." if m.active else "გამოირთო."))


@router.post(BASE + "/rules")
async def rule_create(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    kind, value, level = (str(form.get(k) or "").strip() for k in ("kind", "value", "level"))
    if kind not in ("zone", "sector", "manager") or level not in ("priority", "paused") or not value:
        return redirect(BASE, err="აირჩიეთ ტიპი, მნიშვნელობა და დონე.")
    allowed = {"zone": {z for z in zone_names()}, "sector": {v for v, _ in sector_options()},
               "manager": {v for v, _ in P.overview_managers(db)}}[kind]
    if value not in allowed:
        return redirect(BASE, err="მნიშვნელობა სიიდან აირჩიეთ.")
    r = db.scalar(select(DistPoolRule).where(DistPoolRule.kind == kind, DistPoolRule.value == value))
    if r is None:
        r = DistPoolRule(kind=kind, value=value, level=level, created_by_id=ctx.user.id, created_at=dt.datetime.now())
        db.add(r)
    else:
        r.level = level
    db.flush()
    P._audit(db, ctx.user, "pool_rule_set", "dist_pool_rule", r.id, {"kind": kind, "value": value, "level": level},
             request)
    db.commit()
    return redirect(BASE, ok="წესი შენახულია — მოქმედებს შემდეგ დამატებებზე.")


@router.post(BASE + "/rules/{rid}/delete")
async def rule_delete(rid: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    await _form(request, db)
    r = db.get(DistPoolRule, rid)
    if r is None:
        return redirect(BASE, err="წესი ვერ მოიძებნა.")
    P._audit(db, ctx.user, "pool_rule_deleted", "dist_pool_rule", rid, {"kind": r.kind, "value": r.value,
                                                                        "level": r.level}, request)
    db.delete(r)
    db.commit()
    return redirect(BASE, ok="წესი წაიშალა.")


@router.post(BASE + "/refill-all")
async def refill_all(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    await _form(request, db)
    try:
        res = await run_in_threadpool(P.refill_all, db, ctx.user, request)
    except P.PoolBusy:
        return redirect(BASE, err="შევსება ვერ დაიწყო: სხვა ჩაწერა მიმდინარეობს (30 წმ). სცადეთ ხელახლა.")
    n = sum(res.values())
    return redirect(BASE, ok=f"შევსება: {n} ოქმი, {sum(1 for v in res.values() if v)} ოპერატორი.")


@router.post(BASE + "/operators/{op_id}/return")
async def operator_return(op_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    if (form.get("confirm") or "").strip() != f"დაბრუნება #{op_id}":
        return redirect(BASE, err=f"დასადასტურებლად ზუსტად ჩაწერეთ: დაბრუნება #{op_id}")
    res = await run_in_threadpool(P.return_operator, db, op_id, ctx.user, request)
    msg = f"აუზში დაბრუნდა {res['returned']} ოქმი"
    if res["deleted_cancelled"]:
        msg += f", გაუქმებული ატვირთვიდან წაიშალა {res['deleted_cancelled']}"
    if res["kept"]:
        msg += f"; ოპერატორთან დარჩა {res['kept']} (შეხებული ბლოკები)"
    return redirect(BASE, ok=msg + ".")


@router.post(BASE + "/uploads/{up_id}/rollback")
async def upload_rollback(up_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    if (form.get("confirm") or "").strip() != f"წაშლა #{up_id}":
        return redirect(BASE, err=f"დასადასტურებლად ზუსტად ჩაწერეთ: წაშლა #{up_id}")
    try:
        res = await run_in_threadpool(P.rollback_upload, db, up_id, ctx.user, request)
    except ValueError as e:
        return redirect(BASE, err=str(e))
    return redirect(BASE, ok=f"ატვირთვა #{up_id} გაუქმდა: წაიშალა {res['deleted']} ღია ჩანაწერი, "
                             f"მიცემული {res['kept']} რჩება.")


# ── T-053 P2: ადმინი — მთლიანად ღია ბლოკების ამოღება და აღდგენის დაშვება (სერვისი: P.removal_plan / remove_blocks /
#    restore_plan / allow_restore). 🔐 require(ADMIN) + same_origin; View As-ში POST ცენტრალურად იბლოკება (main.csrf_guard),
#    გვერდზე ქმედებები არ იხატება. თავისუფალი ტექსტი არ მიიღება — მხოლოდ მიზეზის კოდი.
REMOVE_URL = BASE + "/remove"


def _remove_err(e: "P.RemovalError") -> str:
    b = e.body
    if b.get("field") == "reason":
        return "აირჩიეთ ამოღების მიზეზი სიიდან."
    if b.get("reason") == "plan_changed":
        return ("აუზი შეიცვალა გადახედვის შემდეგ (მიცემა, დაბრუნება, ატვირთვა ან სხვა ამოღება) — არაფერი შეცვლილა. "
                "ხელახლა მონიშნეთ ბლოკები და გადახედეთ.")
    if b.get("reason") == "nothing_to_remove":
        return "მონიშნულ ბლოკებში მთლიანად ღია ბლოკი აღარ არის — არაფერი ამოღებულა."
    if b.get("reason") == "nothing_to_restore":
        return "მონიშნულ ბლოკებზე აღსადგენი ჩანაწერი აღარ არის (ან უკვე აქვს მოქმედი კოდი) — არაფერი შეცვლილა."
    if b.get("field") == "token":
        return "აირჩიეთ აქტიური Desktop ტოკენი (ვინ ატვირთავს აღდგენილ ოქმებს)."
    if b.get("reason") == "grants_table_missing":
        return "აღდგენის ცხრილი ჯერ არ არის შექმნილი (scripts/migrate_t053_restore_grants.py)."
    if b.get("error") == "too_large":
        return f"ერთ ჯერზე მაქსიმუმ {P.REMOVE_MAX_BLOCKS} ბლოკი."
    return "ქმედება ვერ შესრულდა — არაფერი შეცვლილა."


def _remove_gate(db):
    _page_gate(db)
    if not P.remove_enabled():
        raise HTTPException(404, "Not Found")


def _remove_render(request, ctx, db, **kw):
    base = dict(cand=None, history=None, plan=None, rplan=None, selected=[], grants=None, granted=None,
                reasons=list(P.REMOVE_REASON_LABELS.items()), tokens=[], grants_ready=P.grants_present(db))
    return render(request, ctx, "distribution/pool_remove.html", active="distribution", **{**base, **kw})


@router.get(REMOVE_URL)
def remove_page(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    _remove_gate(db)
    return _remove_render(request, ctx, db, cand=P.removal_candidates(db), history=P.removal_history(db),
                          grants=P.restore_grants(db))


async def _plan(request, db, fn):
    form = await _form(request, db)
    _remove_gate(db)
    keys = [k for k in form.getlist("block") if k]
    if not keys:
        return None, form, keys, "მონიშნეთ მინიმუმ ერთი ბლოკი."
    try:
        plan = await run_in_threadpool(fn, db, keys)
    except P.RemovalError as e:
        return None, form, keys, _remove_err(e)
    return {k: v for k, v in plan.items() if k != "_ids"}, form, sorted(set(keys)), None


@router.post(REMOVE_URL + "/preview")
async def remove_preview(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    plan, _, keys, err = await _plan(request, db, P.removal_plan)
    if err:
        return redirect(REMOVE_URL, err=err)
    return _remove_render(request, ctx, db, plan=plan, selected=keys)


@router.post(REMOVE_URL + "/apply")
async def remove_apply(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    form = await _form(request, db)
    _remove_gate(db)
    keys = [k for k in form.getlist("block") if k]
    try:
        res = await run_in_threadpool(P.remove_blocks, db, ctx.user, keys, (form.get("plan_hash") or "").strip(),
                                      (form.get("reason") or "").strip(), request)
    except P.RemovalError as e:
        return redirect(REMOVE_URL, err=_remove_err(e))
    msg = (f"ამოღებულია {res['removable_blocks']} ბლოკი, {res['removed_items']} ოქმი. ეს კოდები ხელახლა ვერ აიტვირთება, "
           f"სანამ აღდგენას არ დაუშვებთ.")
    if res["skipped_partial"]:
        msg += f" ნაწილობრივ მიცემული {res['skipped_partial']} ბლოკი დაცულია და არ შეხებია."
    return redirect(REMOVE_URL, ok=msg)


@router.post(REMOVE_URL + "/restore/preview")
async def restore_preview(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    rplan, _, keys, err = await _plan(request, db, P.restore_plan)
    if err:
        return redirect(REMOVE_URL, err=err)
    return _remove_render(request, ctx, db, rplan=rplan, selected=keys, tokens=P.restore_tokens(db))


@router.post(REMOVE_URL + "/restore/apply")
async def restore_apply(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    """ერთჯერადი აღდგენის კოდის გაცემა. კოდი ჩანს **მხოლოდ ერთხელ**, ამ პასუხში (redirect / ლოგი / audit — არა)."""
    form = await _form(request, db)
    _remove_gate(db)
    keys = [k for k in form.getlist("block") if k]
    try:
        res = await run_in_threadpool(P.create_restore_grant, db, ctx.user, keys, (form.get("plan_hash") or "").strip(),
                                      form.get("token_id"), request)
    except P.RemovalError as e:
        return redirect(REMOVE_URL, err=_remove_err(e))
    return _remove_render(request, ctx, db, granted=res)


@router.post(REMOVE_URL + "/restore/{grant_id}/revoke")
async def restore_revoke(grant_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    await _form(request, db)
    _remove_gate(db)
    ok = await run_in_threadpool(P.revoke_restore_grant, db, ctx.user, grant_id, request)
    return redirect(REMOVE_URL, ok="აღდგენის კოდი გაუქმდა." if ok else None,
                    err=None if ok else "კოდი უკვე გამოყენებულია ან გაუქმებულია.")
