# -*- coding: utf-8 -*-
"""
T-072: ადმინი — ოქმის დაბრუნება ისტორიის ეტაპზე (services/item_revert). `QCP_ITEM_REVERT=0` → 404.

  POST /items/{id}/revert     ADMIN; form: event_id (სამიზნე ეტაპი), version (არასავალდებულო — გვერდის ვერსია)
ჩაწერა — same_origin; „მომხმარებლის ხედში“ ცენტრალურად იბლოკება (main.csrf_guard). მიზეზი არ სჭირდება (ლუკა).
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import QcItem
from ..security import require, same_origin
from ..services import item_revert as R
from .common import redirect

router = APIRouter()


@router.post("/items/{item_id}/revert")
async def revert_item(item_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    if not R.enabled():
        raise HTTPException(404, "Not Found")
    same_origin(request)
    form = await request.form()
    item = db.get(QcItem, item_id)
    if item is None or not scope.can_view(ctx, item):
        raise HTTPException(404, "ჩანაწერი ვერ მოიძებნა ან თქვენთვის ხელმისაწვდომი არ არის.")
    back = f"/items/{item_id}"
    try:
        R.revert(db, item, ctx.user, ctx.role, form.get("event_id"), form.get("version"))
        db.commit()
    except R.RevertError as e:
        db.rollback()
        if e.status:                                       # FIX1 P2-4: არასწორი (400) / ძველი (409) ვერსია — კონტროლირებადი 4xx
            raise HTTPException(e.status, str(e)) from None
        return redirect(back, err=str(e))
    except Exception:
        db.rollback()
        raise
    return redirect(back, ok="ოქმი დაბრუნდა არჩეულ ეტაპზე.")
