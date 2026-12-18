# -*- coding: utf-8 -*-
"""Admin · Pre-QC შედეგების საბოლოო წაშლა: ერთი ოქმი, მონიშნული ჯგუფი ან ფილტრით ნაპოვნი ყველა (ფილტრის გარეშე — სულ ყველა).

ორი ნაბიჯი: სია → დადასტურების გვერდი (რაოდენობებით) → წაშლა. სია ორია: ცალკე გვერდი და Pre-QC-ის სექცია (/preqc,
`back=preqc`); სექციის ფილტრი — mode=section. წაშლა, token და დადასტურება ორივესთვის ერთია. 🔐 მხოლოდ Admin, same-origin, audit (შინაარსის გარეშე)."""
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
from .preqc import SECTION_FILTERS, section_filter, section_numbers

router = APIRouter()
ADMIN = require(D.ADMIN)
BASE = "/admin/preqc-results"
PER_PAGE = 50
NUMBER_RE = re.compile(r"[0-9]{1,10}")
SECTION = "/preqc"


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


def section(back: str = Form(""), v_protocol: str = Form(""), v_status: str = Form(""), v_code: str = Form(""),
            v_day: str = Form(""), v_page: str = Form("")) -> dict:
    """Pre-QC-ის სექციიდან მოსული ფილტრი და დასაბრუნებელი მისამართი; ცალკე გვერდიდან — ცარიელი."""
    if back != "preqc":
        return {"url": BASE, "p": {}, "hidden": {}}
    p = {k: v for k, v in zip(SECTION_FILTERS, (v_protocol, v_status, v_code, v_day)) if v}
    page = {"v_page": v_page} if v_page.isascii() and v_page.isdigit() and len(v_page) < 7 else {}
    query = qs(dict(p, **page))
    return {"url": SECTION + ("?" + query if query else ""), "p": p, "hidden": dict(p, back="preqc", **page)}


def _params(f) -> dict:
    return {k: f[k].isoformat() if isinstance(f[k], dt.date) else f[k] for k in ("q", "day_from", "day_to") if f[k]}


def _numbers(db, mode, n, f, s):
    if mode == "section":
        return section_numbers(db, s["p"])
    if mode == "filter":
        return [] if f["bad"] else X.numbers_of(db, _stmt(f))
    return sorted({x for x in n if NUMBER_RE.fullmatch(x)})


def phrase(plan) -> str:
    return f"წაშლა {len(plan['numbers'])}"


def _confirm_page(request, ctx, db, mode, n, f, s, err=None, status_code=200):
    plan = X.plan(db, _numbers(db, mode, n, f, s))
    if not plan["ids"]:
        return redirect(s["url"], err=err or "წასაშლელი შედეგი არ არის — მონიშნეთ ოქმი.")
    return render(request, ctx, "admin/preqc_results_confirm.html", status_code=status_code, active="admin", err=err,
                  plan=plan, mode=mode, params=_params(f), everything=mode == "filter" and not _params(f), phrase=phrase(plan),
                  back=s, section_filter=section_filter(s["p"])[0])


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
            day_from: str = Form(""), day_to: str = Form(""), ctx=Depends(ADMIN), s: dict = Depends(section),
            db=Depends(get_db, scope="function")):
    same_origin(request)
    return _confirm_page(request, ctx, db, mode, n, _filter(q, day_from, day_to), s)


@router.post(BASE + "/delete")
def delete_results(request: Request, mode: str = Form("selected"), n: list[str] = Form([]), q: str = Form(""),
                   day_from: str = Form(""), day_to: str = Form(""), token: str = Form(""), typed: str = Form(""),
                   ctx=Depends(ADMIN), s: dict = Depends(section), db=Depends(get_db, scope="function")):
    same_origin(request)
    f = _filter(q, day_from, day_to)
    plan = X.plan(db, _numbers(db, mode, n, f, s))
    if len(plan["numbers"]) > 1 and " ".join(typed.split()) != phrase(plan):
        return _confirm_page(request, ctx, db, mode, n, f, s, status_code=422,
                             err=f"არაფერი წაშლილა — დასადასტურებლად ჩაწერეთ ზუსტად: {phrase(plan)}")
    try:
        done = X.delete_protocols(db, ctx.user, lambda: _numbers(db, mode, n, f, s), token,
                                  "all" if mode == "filter" and not _params(f) else "filter" if mode == "section" else mode,
                                  request)
    except ValueError as e:
        return _confirm_page(request, ctx, db, mode, n, f, s, err=str(e), status_code=409)
    return redirect(s["url"], ok=f"საბოლოოდ წაიშალა: {done['protocols']} ოქმი, {done['results']} Pre-QC შედეგი.")
