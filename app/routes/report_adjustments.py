# -*- coding: utf-8 -*-
"""
რეპორტის სტატუსები (services/report_adjustments) — QC მენეჯერი და ადმინი.

  GET  /stats/adjustments                 ფორმა + სია (ჯგუფებად)
  POST /stats/adjustments                 operator_id, kind, date_from, date_to [, note]
  POST /stats/adjustments/{id}/revoke     ჯგუფის გაუქმება (წაშლის გარეშე)
ჩაწერა — same_origin; „მომხმარებლის ხედში“ ცენტრალურად იბლოკება (main.csrf_guard).
"""
import datetime as dt

from fastapi import APIRouter, Depends, Request

from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import report_adjustments as RA
from .common import redirect, render

router = APIRouter()
URL = "/stats/adjustments"


def _date(v):
    try:
        return dt.date.fromisoformat((v or "").strip())
    except ValueError:
        return None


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
