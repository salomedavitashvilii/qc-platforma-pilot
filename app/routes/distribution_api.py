# -*- coding: utf-8 -*-
"""T-042 — Desktop-იდან განაწილების API (docs/api/distribution-v1.md v1.1) + ადმინის გაუქმების გვერდი.

🔐 API: მანქანური ტოკენი (Bearer), cookie / CSRF — არა; ყველა პასუხი `Cache-Control: no-store`; შეცდომა — JSON,
   გაგზავნილი მნიშვნელობის გარეშე. დროშა QCP_DIST_API=0 → 404; ცხრილები არ არის → 503."""
import functools
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import distribution_api as S
from .common import redirect, render

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}
ADMIN_BASE = "/admin/desktop-runs"


def _json(status, body, headers=None):
    return JSONResponse(body, status_code=status, headers={**NO_STORE, **(headers or {})})


def _unique_object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def _no_float(_):
    raise ValueError("float")


def _content_length(request):
    """ზუსტად ერთი, სწორი Content-Length → int; სხვა შემთხვევაში None (ნაკადის ლიმიტი მაინც მოქმედებს)."""
    vals = request.headers.getlist("content-length")
    if len(vals) != 1 or not vals[0].strip().isdigit():
        return None
    return int(vals[0].strip())


def _check_content_type(request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise S.ApiError(415, {"error": "unsupported_media_type"})


async def _body(request, limit):
    """Content-Type (POST / PUT) → 415; ზომა → 413; JSON (დუბლირებული გასაღები, NaN, float) → 422."""
    _check_content_type(request)
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > limit:
            raise S.ApiError(413, {"error": "too_large"})
    try:
        return json.loads(buf, object_pairs_hook=_unique_object, parse_float=_no_float,
                          parse_constant=lambda _: _no_float(None))
    except (ValueError, UnicodeError, RecursionError):
        raise S.ApiError(422, {"error": "validation", "errors": [
            {"index": None, "cadcode": None, "field": "", "reason": "type"}]}) from None


def _guard(fn):
    @functools.wraps(fn)
    async def wrapped(*a, **kw):
        try:
            return await fn(*a, **kw)
        except S.ApiError as e:
            return _json(e.status, e.body, e.headers)
    return wrapped


@router.get(S.BASE + "/context", include_in_schema=False)
@_guard
async def context(request: Request, db=Depends(get_db, scope="function")):
    S.gate()
    S.authenticate(request, db)
    return _json(200, await run_in_threadpool(S.context, db))


@router.post(S.BASE + "/lookup", include_in_schema=False)
@_guard
async def lookup(request: Request, db=Depends(get_db, scope="function")):
    S.gate()
    S.authenticate(request, db)
    body = await _body(request, S.LOOKUP_BODY)
    return _json(200, await run_in_threadpool(S.lookup, db, body))


@router.put(S.BASE + "/runs/{run_key}", include_in_schema=False)
@_guard
async def put_run(run_key: str, request: Request, db=Depends(get_db, scope="function")):
    S.gate()
    if not S.RUN_KEY_RE.fullmatch(run_key):
        raise S.ApiError(404, {"error": "not_found"})
    token, user = S.authenticate(request, db)
    S.gate_pid()                                # T-045: PID-ის საცავი მზად არ არის → 503 (fail-closed)
    # v1.2 §7.7 — სხეულის წაკითხვამდე: ზომა (Content-Length) → Content-Type → ერთი აქტიური run (503)
    cl = _content_length(request)
    if cl is not None and cl > S.RUN_BODY:
        raise S.ApiError(413, {"error": "too_large"})
    _check_content_type(request)
    if not S.run_guard.acquire(blocking=False):
        raise S.ApiError(503, {"error": "unavailable", "reason": "busy"}, {"Retry-After": str(S.RETRY_AFTER_S)})
    try:                                        # 🔐 თავისუფლდება ნებისმიერ შედეგზე (შეცდომა, კავშირის გაწყვეტა, გაუქმება)
        body = await _body(request, S.RUN_BODY)
        keys = request.headers.getlist("idempotency-key")
        if len(keys) != 1:
            raise S.ApiError(422, {"error": "idempotency_key_mismatch"})
        key = await run_in_threadpool(S.validate_run, db, run_key, body, keys[0].strip().lower(), user)
        # run_in_threadpool (anyio) გაუქმებისას ნაკადის დასრულებას ელოდება — guard ჩაწერის ბოლომდე დაკავებულია
        status, res = await run_in_threadpool(S.put_run, db, token, user, run_key, body, key)
        return _json(status, res)
    finally:
        S.run_guard.release()


# ── ადმინი: Desktop run-ის გაუქმება (§9) ──────────────────────────────────
@router.get(ADMIN_BASE)
def admin_runs(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    ready = S.present()
    runs = S.desktop_runs(db) if ready else []
    return render(request, ctx, "admin/desktop_runs.html", active="admin", ready=ready, runs=runs, pl=None)


@router.get(ADMIN_BASE + "/{run_id}")
def admin_run(run_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    if not S.present():
        raise HTTPException(404, "Desktop run ვერ მოიძებნა.")
    pl = S.rollback_plan(db, run_id)
    if pl is None:
        raise HTTPException(404, "Desktop run ვერ მოიძებნა.")
    return render(request, ctx, "admin/desktop_runs.html", active="admin", ready=True, runs=None, pl=pl)


@router.post(ADMIN_BASE + "/{run_id}/rollback")
async def admin_rollback(run_id: int, request: Request, ctx=Depends(require(D.ADMIN)),
                         db=Depends(get_db, scope="function")):
    """🔐 ადმინი · CSRF · აკრეფილი დასტური „წაშლა #id“ · მხოლოდ შეუხებელი run · ერთი ტრანზაქცია."""
    same_origin(request)
    form = await request.form()
    back = f"{ADMIN_BASE}/{run_id}"
    if not S.present():
        raise HTTPException(404, "Desktop run ვერ მოიძებნა.")
    if (form.get("confirm") or "").strip() != f"წაშლა #{run_id}":
        return redirect(back, err=f"დასადასტურებლად ზუსტად ჩაწერეთ: წაშლა #{run_id}")
    try:
        res = await run_in_threadpool(S.rollback, db, run_id, ctx.user, request)
    except ValueError as e:
        db.rollback()
        return redirect(back, err=str(e))
    return redirect(back, ok=f"Desktop run #{run_id}: წაიშალა {res['deleted']} ოქმი.")
