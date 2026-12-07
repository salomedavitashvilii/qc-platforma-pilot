# -*- coding: utf-8 -*-
"""
T-073 „შეტყობინებები“ (services/mail). `QCP_MAIL=0` → 404 და კონვერტი არ ჩანს. კონტრაქტი — 08_WORKSPACES/backend/T-073-contract.md.

  GET  /mail/badge                         ყველა შესული — mail/_badge.html (std_unread, imp_unread)
  GET  /mail?folder=inbox|important|unread|starred   mail/_panel.html (folder, counts, letters)
  POST /mail/{id}/read|unread|star|unstar  204; View As → 403 (აქაც და main.csrf_guard-ში); უცნობი id → 404
  POST /mail/read-all                      204
  GET  /mail/compose                       ADMIN (View As — არა) — mail/_compose.html
  POST /mail/broadcast                     ADMIN — 200 + mail/_compose.html (sent=N ან error + form), HX-Trigger: mail-changed
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import domain as D
from ..db import get_db
from ..security import current, require, same_origin
from ..services import mail as M
from .common import render

router = APIRouter()


def _on():
    if not M.enabled():
        raise HTTPException(404, "Not Found")


def _no_viewer(ctx):
    if ctx.viewer is not None:
        raise HTTPException(403, "„მომხმარებლის ხედში“ მხოლოდ ნახვაა შესაძლებელი.")


@router.get("/mail/badge")
def mail_badge(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _on()
    if ctx.viewer is None:
        M.ensure_slots(db)                         # ვადიანი წერილები — lazy fallback (ზუსტად ერთხელ თითო დროზე)
    return render(request, ctx, "mail/_badge.html", **M.badge(db, ctx))


@router.get("/mail")
def mail_panel(request: Request, folder: str = "inbox", ctx=Depends(current), db=Depends(get_db, scope="function")):
    _on()
    folder = folder if folder in M.FOLDERS else "inbox"
    items = M.letters(db, ctx)
    return render(request, ctx, "mail/_panel.html", folder=folder, counts=M.counts(items),
                  letters=M.folder(items, folder))


@router.post("/mail/read-all")
def mail_read_all(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    _no_viewer(ctx)
    M.read_all(db, ctx)
    db.commit()
    return Response(status_code=204, headers={"HX-Trigger": "mail-changed"})


@router.post("/mail/{letter_id}/{op}")
def mail_mark(letter_id: str, op: str, request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    _no_viewer(ctx)
    if op not in ("read", "unread", "star", "unstar"):
        raise HTTPException(404, "Not Found")
    if not M.mark(db, ctx, letter_id, op):
        db.rollback()
        raise HTTPException(404, "შეტყობინება ვერ მოიძებნა.")
    db.commit()
    return Response(status_code=204, headers={"HX-Trigger": "mail-changed"})


@router.get("/mail/compose")
def mail_compose(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    _on()
    _no_viewer(ctx)
    return render(request, ctx, "mail/_compose.html", form=None, sent=None, error=None, **M.compose_context(db))


@router.post("/mail/broadcast")
async def mail_broadcast(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    _on()
    same_origin(request)
    _no_viewer(ctx)
    f = await request.form()
    form = {"title": (f.get("title") or "")[:M.TITLE_MAX + 50], "text": (f.get("text") or "")[:M.TEXT_MAX + 200],
            "audience": f.get("audience") or "", "role": f.getlist("role"), "team": f.getlist("team"),
            "user": f.getlist("user")}
    try:
        n = M.broadcast(db, ctx, form["title"], form["text"], form["audience"], form["role"], form["team"], form["user"])
        db.commit()
    except M.MailError as e:
        db.rollback()
        return render(request, ctx, "mail/_compose.html", form=form, sent=None, error=str(e), **M.compose_context(db))
    resp = render(request, ctx, "mail/_compose.html", form=None, sent=n, error=None, **M.compose_context(db))
    resp.headers["HX-Trigger"] = "mail-changed"
    return resp
