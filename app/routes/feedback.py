# -*- coding: utf-8 -*-
"""„შენიშვნები და იდეები“ — /notes. 🔐 ყველა უფლება მოწმდება სერვერზე (`services.feedback`)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from ..db import get_db
from ..models import FeedbackNote
from ..security import current, same_origin
from ..services import feedback as F
from .common import redirect, render

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}


def _ctx(ctx=Depends(current)):
    if not F.can_use(ctx):
        raise HTTPException(403, "ამ გვერდზე წვდომა თქვენს როლს არ აქვს.")
    return ctx


@router.get("/notes")
def notes_page(request: Request, item: str = "", status: str = "", section: str = "", kind: str = "",
               mine: str = "", validation: str = "", rule: str = "", author: str = "", team: str = "",
               ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    pre = F.item_for(db, ctx, item) if item else None
    # 🔐 წინასწარი Pre-QC კონტექსტი — მხოლოდ ხელმისაწვდომი ვალიდაცია და მისი წესი (სხვა შემთხვევაში იგნორირდება)
    pre_v = F.preqc_detail(db, ctx, validation) if validation else None
    pre_rule = rule if pre_v and rule in {r["code"] for r in pre_v["rules"]} else ""
    f = {"status": status, "section": section, "kind": kind, "mine": mine == "1", "author": author, "team": team}
    return render(request, ctx, "feedback/index.html", active="notes", pre=pre, f=f,
                  pre_vid=pre_v["id"] if pre_v else "", pre_rule=pre_rule, opts=F.filter_options(db, ctx),
                  rows=F.listing(db, ctx, f), S=F.SECTIONS, K=F.KINDS, INTENTS=F.INTENTS, ST=F.STATUSES,
                  preqc_allowed=F.preqc_allowed(ctx), managerial=ctx.role in (*F.ALL_VIEW, "field_manager"))


@router.get("/notes/items")
def notes_items(q: str = "", offset: int = 0, ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    return JSONResponse(F.search_items(db, ctx, q, offset), headers=NO_STORE)


@router.get("/notes/preqc")
def notes_preqc(q: str = "", status: str = "", offset: int = 0, ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    """🔐 ველის როლებს — მხოლოდ სანდო იდენტიფიკაციით (preqc_allowed); სხვაგვარად ცარიელი სია."""
    return JSONResponse({"allowed": F.preqc_allowed(ctx), **F.preqc_list(db, ctx, q, status, offset)}, headers=NO_STORE)


@router.get("/notes/preqc/{validation_id}")
def notes_preqc_detail(validation_id: str, ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    d = F.preqc_detail(db, ctx, validation_id)
    if d is None:
        raise HTTPException(404, "Not Found")                       # არსებობაც არ ჩანს
    return JSONResponse(d, headers=NO_STORE)


@router.post("/notes")
async def notes_create(request: Request, ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    try:
        F.create(db, ctx, form.get("section"), form.get("kind"), form.get("text"), form.get("item_id") or None,
                 intent=form.get("intent") or None, validation_id=form.get("validation_id") or None,
                 rules=form.getlist("rule"))
        db.commit()
    except (ValueError, PermissionError) as e:
        db.rollback()
        return redirect("/notes", err=str(e))
    return redirect("/notes", ok="შენიშვნა შენახულია — მადლობა!")


@router.post("/notes/{note_id}/status")
async def notes_status(note_id: int, request: Request, ctx=Depends(_ctx), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    note = db.get(FeedbackNote, note_id)
    if note is None or not F.can_see(db, ctx, note):
        raise HTTPException(404, "Not Found")
    try:
        F.set_status(db, ctx, note, form.get("status"))
        db.commit()
    except PermissionError as e:
        db.rollback()
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        db.rollback()
        return redirect("/notes", err=str(e))
    return redirect("/notes", ok="სტატუსი განახლდა.")
