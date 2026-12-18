# -*- coding: utf-8 -*-
"""Admin · Pre-QC შედეგების საბოლოო წაშლა: ერთი ოქმი, მონიშნული ჯგუფი ან ფილტრით ნაპოვნი ყველა (ფილტრის გარეშე — სულ ყველა).

ორი ნაბიჯი: სია → დადასტურების გვერდი (რაოდენობებით) → წაშლა. 🔐 მხოლოდ Admin, same-origin, audit (შინაარსის გარეშე)."""
import datetime as dt
import re

from fastapi import APIRouter, Depends, Form, Request

from .. import domain as D
from ..db import get_db
from ..models import PreqcValidation
from ..security import require, same_origin
from ..services import preqc_delete as X
from ..services.preqc_ingest import CURRENT_ORDER
from .common import paginate, qs, redirect, render

router = APIRouter()
ADMIN = require(D.ADMIN)
BASE = "/admin/preqc-results"
PER_PAGE = 50
NUMBER_RE = re.compile(r"[0-9]{1,10}")


def _day(raw):
    try:
        return dt.date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def _filter(q, day_from, day_to) -> dict:
    """მხოლოდ სწორი მნიშვნელობა; `bad` — არასწორი ფილტრი. ის „ყველად“ არასოდეს იქცევა (იხ. _numbers)."""
    q, day_from, day_to = q.strip(), day_from.strip(), day_to.strip()
    f = {"q": q if NUMBER_RE.fullmatch(q) else "", "day_from": _day(day_from), "day_to": _day(day_to)}
    f["bad"] = bool((q and not f["q"]) or (day_from and not f["day_from"]) or (day_to and not f["day_to"]))
    return f


def _stmt(f):
    return X.filtered(f["q"], f["day_from"], f["day_to"])


def _params(f) -> dict:
    return {k: f[k].isoformat() if isinstance(f[k], dt.date) else f[k] for k in ("q", "day_from", "day_to") if f[k]}


def _numbers(db, mode, n, f):
    if mode == "filter":
        return [] if f["bad"] else X.numbers_of(db, _stmt(f))
    return sorted({x for x in n if NUMBER_RE.fullmatch(x)})


def phrase(plan) -> str:
    return f"წაშლა {len(plan['numbers'])}"


def _confirm_page(request, ctx, db, mode, n, f, err=None, status_code=200):
    plan = X.plan(db, _numbers(db, mode, n, f))
    if not plan["ids"]:
        return redirect(BASE, err=err or "წასაშლელი შედეგი არ არის — მონიშნეთ ოქმი.")
    return render(request, ctx, "admin/preqc_results_confirm.html", status_code=status_code, active="admin", err=err,
                  plan=plan, mode=mode, params=_params(f), everything=mode == "filter" and not _params(f), phrase=phrase(plan))


@router.get(BASE)
def results(request: Request, q: str = "", day_from: str = "", day_to: str = "", page: int = 1,
            ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    f = _filter(q, day_from, day_to)
    stmt = _stmt(f) if not f["bad"] else _stmt(f).where(PreqcValidation.validation_id.is_(None))
    rows, total, page, pages = paginate(db, stmt.order_by(*CURRENT_ORDER), page, PER_PAGE)
    counts = X.counts_by_number(db, [r.payload["protocol"]["protocol_number"] for r in rows])
    p = _params(f)
    kw = {"err": "ფილტრი არასწორია: ნომერი — მხოლოდ ციფრები, თარიღი — კალენდრიდან."} if f["bad"] else {}
    return render(request, ctx, "admin/preqc_results.html", active="admin", rows=rows, counts=counts, total=total,
                  page=page, pages=pages, p=p, qs=lambda **o: qs(p, **o), **kw)


@router.post(BASE + "/confirm")
def confirm(request: Request, mode: str = Form("selected"), n: list[str] = Form([]), q: str = Form(""),
            day_from: str = Form(""), day_to: str = Form(""), ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    return _confirm_page(request, ctx, db, mode, n, _filter(q, day_from, day_to))


@router.post(BASE + "/delete")
def delete_results(request: Request, mode: str = Form("selected"), n: list[str] = Form([]), q: str = Form(""),
                   day_from: str = Form(""), day_to: str = Form(""), token: str = Form(""), typed: str = Form(""),
                   ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    f = _filter(q, day_from, day_to)
    plan = X.plan(db, _numbers(db, mode, n, f))
    if len(plan["numbers"]) > 1 and " ".join(typed.split()) != phrase(plan):
        return _confirm_page(request, ctx, db, mode, n, f, status_code=422,
                             err=f"არაფერი წაშლილა — დასადასტურებლად ჩაწერეთ ზუსტად: {phrase(plan)}")
    try:
        done = X.delete_protocols(db, ctx.user, lambda: _numbers(db, mode, n, f), token,
                                  "all" if mode == "filter" and not _params(f) else mode, request)
    except ValueError as e:
        return _confirm_page(request, ctx, db, mode, n, f, err=str(e), status_code=409)
    return redirect(BASE, ok=f"საბოლოოდ წაიშალა: {done['protocols']} ოქმი, {done['results']} Pre-QC შედეგი.")
