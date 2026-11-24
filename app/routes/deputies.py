# -*- coding: utf-8 -*-
"""
მენეჯერის დროებითი მონაცვლე (services/deputies) — 2026-11-19.

  GET  /deputies                  „ჩემი მონაცვლე“ (საველე / QC მენეჯერი) ან ყველა (ადმინი)
  POST /deputies                  დანიშვნა: kind, principal_id (ადმინი), deputy_id, starts_at, ends_at [, replace]
  POST /deputies/{id}/revoke      ვადამდე გაუქმება

🔐 უფლება — სერვერზე, ყოველ მოთხოვნაზე: მენეჯერი — მხოლოდ საკუთარი (მისი აქტიური როლის ტიპით); ადმინი — ყველა.
მონაცვლის რეჟიმში (ctx.deputy_for) — მხოლოდ ნახვა (ჯაჭვი არა). View As — POST ბლოკავს main.csrf_guard.
"""
import datetime as dt

from fastapi import APIRouter, Depends, Request

from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import deputies as DP
from .common import redirect, render

router = APIRouter()
ROLES = (D.FIELD_MANAGER, D.QC_MANAGER, D.ADMIN)


def _dt(raw):
    try:
        return dt.datetime.fromisoformat(str(raw or "").strip())       # <input type="datetime-local">
    except ValueError:
        return None


@router.get("/deputies")
def deputies_page(request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    kinds = list(DP.DEPUTY_ROLE) if ctx.role == D.ADMIN else [ctx.role]
    managers = {k: [u for u in DP.candidates_principal(db, k)] for k in kinds} if ctx.role == D.ADMIN else {}
    return render(request, ctx, "deputies.html", active="deputies", rows=DP.listing(db, ctx), kinds=kinds,
                  kind_labels=DP.KIND_LABELS, managers=managers, max_days=DP.MAX_DAYS,
                  candidates={k: DP.candidates(db, k, None if ctx.role == D.ADMIN else ctx.user.id) for k in kinds},
                  enabled=DP.present(db), read_only=bool(ctx.deputy_for or ctx.viewer), now=dt.datetime.now())


@router.post("/deputies")
async def deputies_create(request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    kind = form.get("kind") if ctx.role == D.ADMIN else ctx.role
    principal = int(form.get("principal_id") or 0) if ctx.role == D.ADMIN else ctx.user.id
    try:
        DP.create(db, ctx.user, ctx.role, kind, principal, int(form.get("deputy_id") or 0),
                  _dt(form.get("starts_at")), _dt(form.get("ends_at")), deputy_for=ctx.deputy_for,
                  replace=str(form.get("replace")) == "on")
        db.commit()
        return redirect("/deputies", ok="მონაცვლე დაინიშნა.")
    except DP.DeputyError as e:
        db.rollback()
        return redirect("/deputies", err=str(e))


@router.post("/deputies/{row_id}/revoke")
async def deputies_revoke(row_id: int, request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    same_origin(request)
    try:
        DP.revoke(db, ctx.user, ctx.role, row_id, deputy_for=ctx.deputy_for)
        db.commit()
        return redirect("/deputies", ok="მონაცვლეობა გაუქმდა.")
    except DP.DeputyError as e:
        db.rollback()
        return redirect("/deputies", err=str(e))
