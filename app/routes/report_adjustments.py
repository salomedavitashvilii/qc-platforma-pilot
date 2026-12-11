# -*- coding: utf-8 -*-
"""
რეპორტის სტატუსები (services/report_adjustments) — QC მენეჯერი და ადმინი.

  GET  /stats/adjustments                 ფორმა + სია (ჯგუფებად)
  POST /stats/adjustments                 operator_id, kind, date_from, date_to [, note]
  POST /stats/adjustments/{id}/revoke     ჯგუფის გაუქმება (წაშლის გარეშე)
ჩაწერა — same_origin; „მომხმარებლის ხედში“ ცენტრალურად იბლოკება (main.csrf_guard).
"""
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import report_adjustments as RA
from ..services import plan_adjustments as PA
from ..services import plan_shortfall as SF
from .common import redirect, render

router = APIRouter()
URL = "/stats/adjustments"
PLAN_PAGE = "/stats/plan"
PLAN_API = "/api/stats/plan"


def _date(v):
    try:
        return dt.date.fromisoformat((v or "").strip())
    except ValueError:
        return None


@router.get(PLAN_PAGE)
def plan_page(request: Request, ctx=Depends(require(*RA.MANAGERS))):
    from ..services.stats import TBILISI
    return render(request, ctx, "stats/plan.html", active="stats", plan_api_url=PLAN_API,
                  today=dt.datetime.now(TBILISI).date())


@router.get(URL)
def page(request: Request, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    return render(request, ctx, "stats/adjustments.html", active="stats", operators=RA.operators(db),
                  kinds=[(k, D.REPORT_ADJ_KINDS[k]) for k in RA.KINDS], groups=RA.groups(db),
                  today=dt.date.today().isoformat())


@router.post(URL)
async def create(request: Request, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    try:
        op = int(form.get("operator_id") or 0)
        made, skipped = RA.add(db, ctx.user, ctx.role, op, form.get("kind"), _date(form.get("date_from")),
                               _date(form.get("date_to")), form.get("note"))
        db.commit()
    except RA.AdjustmentError as e:
        db.rollback()
        return redirect(URL, err=str(e))
    except IntegrityError:
        db.rollback()
        return redirect(URL, err="სტატუსი უკვე შეიცვალა. განაახლეთ გვერდი.")
    except ValueError:
        db.rollback()
        return redirect(URL, err="აირჩიეთ QC ოპერატორი.")
    return redirect(URL, ok=f"შენახულია: {made} სამუშაო დღე." + (f" გამოტოვდა {skipped} (სტატუსი უკვე იყო)." if skipped else ""))


@router.post(URL + "/{anchor_id}/revoke")
def revoke(anchor_id: int, request: Request, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    same_origin(request)
    try:
        n = RA.revoke(db, ctx.user, ctx.role, anchor_id)
        db.commit()
    except RA.AdjustmentError as e:
        db.rollback()
        return redirect(URL, err=str(e))
    return redirect(URL, ok=f"გაუქმდა: {n} დღე (ისტორია ინახება).")


async def _plan_body(request: Request):
    same_origin(request)
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(422, "არასწორი მოთხოვნა.")
    return body


@router.get(PLAN_API)
def plan_state(response: Response, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    response.headers["Cache-Control"] = "no-store"
    return PA.state(db, ctx.role)


def _plan_error(message, status):
    return JSONResponse({"error": message}, status_code=status, headers={"Cache-Control": "no-store"})


@router.get(PLAN_API + "/shortfalls")
def plan_shortfalls(response: Response, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    """გეგმის ვერშესრულების შემთხვევები (plan_shortfall) — QC მენეჯერისა და ადმინის საერთო სია. GET არაფერს ითვლის
    და საკეტს არ ელოდება: დამუშავება მხოლოდ ფონურია (SF.background); საქმე თუ აქვს — მხოლოდ აღვიძებს."""
    response.headers["Cache-Control"] = "no-store"
    out = SF.summary(db)
    if out["available"] and SF.enabled() and SF.behind(SF.state(db)):
        SF.background.poke()
    return out


@router.get(PLAN_API + "/shortfalls/count")
def plan_shortfalls_count(response: Response, ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    """მრიცხველი („დღიური გეგმის“ ბეჯი, გახსნილ გვერდზე პერიოდული განახლება): ერთი COUNT + ფაზა; სია არა."""
    response.headers["Cache-Control"] = "no-store"
    return SF.badge(db)


@router.post(PLAN_API + "/shortfalls/recheck")
def plan_shortfalls_recheck(body=Depends(_plan_body), ctx=Depends(require(*RA.MANAGERS)),
                            db=Depends(get_db, scope="function")):
    """არჩეული (დახურული) დღეების მიზნობრივი ხელახლა დათვლა — რიგში; ითვლის ფონური ნაკადი. განხილულს არ ცვლის."""
    if not SF.present(db):
        return _plan_error("ფუნქცია ჯერ ჩართული არ არის.", 422)
    try:
        lo = dt.date.fromisoformat(body.get("date_from"))
        hi = dt.date.fromisoformat(body.get("date_to") or body["date_from"])
    except (TypeError, ValueError, KeyError):
        return _plan_error("მიუთითეთ სწორი თარიღები.", 422)
    if not 0 <= (hi - lo).days < SF.MAX_RECHECK_DAYS:
        return _plan_error(f"აირჩიეთ პერიოდი, მაქსიმუმ {SF.MAX_RECHECK_DAYS} დღე.", 422)
    n = SF.queue_recheck(db, lo, hi)
    if n is None:
        return _plan_error("დამუშავება ახლა მიმდინარეობს — სცადეთ ერთ წუთში.", 409)
    SF.background.poke()
    return JSONResponse({"ok": True, "queued": n}, headers={"Cache-Control": "no-store"})


@router.post(PLAN_API + "/preview")
def plan_preview(response: Response, body=Depends(_plan_body), ctx=Depends(require(*RA.MANAGERS)),
                 db=Depends(get_db, scope="function")):
    response.headers["Cache-Control"] = "no-store"
    try:
        return PA.preview(db, ctx.role, body)
    except PA.Conflict as exc:
        return _plan_error(str(exc), 409)
    except RA.AdjustmentError as exc:
        return _plan_error(str(exc), 422)


def _plan_write(db, ctx, body, action):
    try:
        result = action(db, ctx.user, ctx.role, body)
        state = PA.state(db, ctx.role)
        db.commit()
    except (PA.Conflict, IntegrityError) as exc:
        db.rollback()
        return _plan_error(str(exc) if isinstance(exc, PA.Conflict)
                           else "მონაცემები შეიცვალა. განაახლეთ გვერდი.", 409)
    except RA.AdjustmentError as exc:
        db.rollback()
        return _plan_error(str(exc), 422)
    return JSONResponse({"ok": True, **result, **state}, headers={"Cache-Control": "no-store"})


@router.post(PLAN_API)
def plan_apply(body=Depends(_plan_body), ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    return _plan_write(db, ctx, body, PA.apply)


@router.post(PLAN_API + "/revoke")
def plan_revoke(body=Depends(_plan_body), ctx=Depends(require(*RA.MANAGERS)), db=Depends(get_db, scope="function")):
    return _plan_write(db, ctx, body, PA.revoke)
