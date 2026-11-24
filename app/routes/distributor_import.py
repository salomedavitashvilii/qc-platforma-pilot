# -*- coding: utf-8 -*-
"""
Distributor-ის Excel-ის იმპორტი (T-035) — QC მენეჯერი ან ადმინისტრატორი; მონაწილეებს ცვლის მხოლოდ ადმინი.

  GET  /distribution/import               ატვირთვა, მონაწილეები, ბოლო იმპორტები
  POST /distribution/import/preview       გადახედვა (ბაზაში არაფერი იწერება)
  POST /distribution/import/confirm       „საბოლოო განაწილების" დადასტურება → ახალი ოქმები
  GET  /distribution/import/runs/{id}     იმპორტის შედეგი
  POST /distribution/import/participants  Pilot-ის მონაწილეები (ადმინი)
"""
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from .. import domain as D
from ..config import DATA_DIR
from ..db import get_db
from ..models import ImportRun
from ..security import audit, require, same_origin
from ..services import distributor_import as imp
from .common import redirect, render
from .distribution import ROLES, _subnav

router = APIRouter()
BASE = "/distribution/import"


def _page_ctx(db, ctx):
    runs = db.scalars(select(ImportRun).where(ImportRun.kind == D.IMPORT_KIND_DISTRIBUTOR)
                      .order_by(ImportRun.id.desc()).limit(20)).all()
    is_admin = ctx.role == D.ADMIN
    return {"participants": imp.participants(db), "runs": runs, "can_edit_participants": is_admin,
            "candidates": imp.candidates(db) if is_admin else None}


@router.get(BASE)
def page(request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    return render(request, ctx, "distribution/import.html", active="distribution", sub="import",
                  subnav=_subnav(), **_page_ctx(db, ctx))


def _preview_err(request, ctx, msg):
    return render(request, ctx, "distribution/_import_preview.html", pv=None, err=msg)


@router.post(BASE + "/preview")
async def preview(request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    same_origin(request)
    async with request.form() as form:
        return await _read_preview(request, ctx, db, form.get("file"))


async def _read_preview(request, ctx, db, up):
    if up is None or not getattr(up, "filename", ""):
        return _preview_err(request, ctx, "აირჩიეთ Distributor-ის ფაილი (.xlsx).")
    if not up.filename.lower().endswith(".xlsx"):
        return _preview_err(request, ctx, "მხოლოდ .xlsx ფაილი მიიღება (Distributor-ის „განაწილება_…xlsx“).")
    content = await up.read(D.IMPORT_MAX_MB * 1024 * 1024 + 1)
    if len(content) > D.IMPORT_MAX_MB * 1024 * 1024:
        return _preview_err(request, ctx, f"ფაილი {D.IMPORT_MAX_MB} MB-ზე დიდია.")
    if not content:
        return _preview_err(request, ctx, "ფაილი ცარიელია.")
    # 🔐 ფაილი მხოლოდ წაკითხვის დროს არსებობს დისკზე — შემდეგ მაშინვე იშლება (შეცდომის დროსაც)
    tmp_dir = DATA_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".xlsx", dir=tmp_dir)
    try:
        with open(fd, "wb") as f:
            f.write(content)
        pv = imp.prepare(db, tmp, up.filename, ctx.user, content=content)
    except ValueError as e:
        return _preview_err(request, ctx, str(e))
    finally:
        Path(tmp).unlink(missing_ok=True)
    return render(request, ctx, "distribution/_import_preview.html", pv=pv, err=None)


@router.post(BASE + "/confirm")
async def confirm(request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    try:
        run = imp.confirm(db, form.get("token", ""), ctx.user, ctx.role,
                          final_confirmed=form.get("final_confirmed") in ("1", "on", "true"), request=request)
    except ValueError as e:
        db.rollback()
        return redirect(BASE, err=str(e))
    return redirect(f"{BASE}/runs/{run.id}", ok=f"იმპორტი დასრულდა: შემოვიდა {run.item_count} ოქმი.")


@router.get(BASE + "/runs/{run_id}")
def run_detail(run_id: int, request: Request, ctx=Depends(require(*ROLES)), db=Depends(get_db, scope="function")):
    run = db.get(ImportRun, run_id)
    if run is None or run.kind != D.IMPORT_KIND_DISTRIBUTOR:
        raise HTTPException(404, "იმპორტი ვერ მოიძებნა.")
    rb = None
    if ctx.role == D.ADMIN:                     # 🔐 გაუქმების გეგმა (მხოლოდ ნახვა) — ადმინს
        from ..services import import_rollback as R
        rb = R.plan(db, run_id, request.query_params.get("touched") == "1")
    return render(request, ctx, "distribution/import_run.html", active="distribution", sub="import",
                  subnav=_subnav(), run=run, report=run.report or {}, rb=rb)


@router.post(BASE + "/runs/{run_id}/rollback")
async def run_rollback(run_id: int, request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    """🔐 ადმინი · CSRF · აკრეფილი დასტური · იგივე გეგმა (hash) და რაოდენობა · ერთი ტრანზაქცია."""
    from ..services import import_rollback as R
    same_origin(request)
    form = await request.form()
    touched = form.get("touched") == "1"
    back = f"{BASE}/runs/{run_id}" + ("?touched=1" if touched else "")
    if (form.get("confirm") or "").strip() != f"წაშლა #{run_id}":
        return redirect(back, err=f"დასადასტურებლად ზუსტად ჩაწერეთ: წაშლა #{run_id}")
    try:
        res = R.execute(db, run_id, ctx.user, include_touched=touched, expected_hash=form.get("plan", ""),
                        expected_count=int(form.get("expected") or -1), request=request)
    except (R.RollbackError, ValueError) as e:
        db.rollback()
        return redirect(back, err=str(e))
    msg = f"იმპორტი #{run_id}: წაიშალა {res['deleted']} ოქმი" + (f", დარჩა {res['kept']}." if res["kept"] else ".")
    return redirect(BASE if res["run_removed"] else back, ok=msg)


@router.post(BASE + "/participants")
async def save_participants(request: Request, ctx=Depends(require(D.ADMIN)), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    value = imp.save_participants(db, form.getlist("operators[]") or form.getlist("operators"),
                                  form.getlist("managers[]") or form.getlist("managers"))
    audit(db, ctx.user, "pilot_import_people_set", "setting", None, value, request)
    db.commit()
    return redirect(BASE, ok=f"მონაწილეები შენახულია: {len(value['operators'])} ოპერატორი, "
                             f"{len(value['managers'])} მენეჯერი.")
