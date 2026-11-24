# -*- coding: utf-8 -*-
"""ისტორიული ხარვეზების წინასწარი შემოწმება (ადმინი): ატვირთვა → გუნდები → Dry Run → გადაწყვეტილებები → Excel.

🔐 რეალური იმპორტი ამ ეტაპზე ტექნიკურად დაბლოკილია: `POST …/import` ყოველთვის 403-ს აბრუნებს და
   ჩაწერის მოდული (`legacy_write`) `IMPORT_ENABLED=False`-ით ბლოკირებულია ადმინისთვისაც."""
import hashlib
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .. import domain as D
from ..db import get_db
from ..security import audit, require, same_origin
from ..services import legacy_book as LB
from ..services import legacy_people as LP
from ..services import legacy_review as LR
from .common import redirect, render

router = APIRouter()
BASE = "/admin/legacy-import"
ADMIN = require(D.ADMIN)
PER = 100


def _url(token, **q):
    q = {k: v for k, v in q.items() if v not in (None, "")}
    return f"{BASE}?" + urlencode({"t": token, **q})


def _filtered(issues, cat, status, q):
    q = (q or "").strip().casefold()
    return [i for i in issues if (not cat or i["cat"] == cat)
            and (not status or (status == "pending") == (i.get("decision") is None))
            and (not q or q in f"{i['detail']} {i['surveyor']} {i['proto']} {i['cad']}".casefold())]


def _result(db, pv):
    if pv["result"] is None and pv["teams"]:
        pv["result"] = LR.analyze(db, pv["content"], pv["teams"])
        pv["answers"] = None                     # Dry Run თავიდან → წიგნი ხელახლა უნდა აიტვირთოს
    return pv["result"]


def _data(db, pv):
    """შენახული გადაწყვეტილებები + ატვირთული გადასამოწმებელი წიგნის პასუხები (მხოლოდ მეხსიერებაში)."""
    data = LR.load_decisions(db)
    return LB.with_answers(data, pv["answers"]) if pv.get("answers") else data


@router.get(BASE)
def page(request: Request, t: str = "", cat: str = "", status: str = "", q: str = "", p: int = 1,
         ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    pv = LR.get(t, ctx.user) if t else None
    kw = {"pv": pv, "token": t if pv else "", "CATS": LR.CATS, "OPT": LR.OPT, "cat": cat, "status": status, "q": q,
          "import_enabled": LR.IMPORT_ENABLED}
    if pv is not None and pv["teams"] is None:
        kw["sheets"] = LR.team_sheets(pv["content"])
    if pv is not None and pv["teams"]:
        res = _result(db, pv)
        data = _data(db, pv)
        rv = LR.review(res, data)
        items = _filtered(res["issues"], cat, status, q)
        p = max(1, p)
        kw.update(res=res, rv=rv, rules=data["rules"], items=items[(p - 1) * PER:p * PER], total=len(items),
                  page=p, pages=max(1, -(-len(items) // PER)))
    return render(request, ctx, "admin/legacy_import.html", active="admin", **kw)


@router.post(BASE + "/upload")
async def upload(request: Request, ctx=Depends(ADMIN)):
    same_origin(request)
    async with request.form() as form:
        up = form.get("file")
        if up is None or not getattr(up, "filename", "").lower().endswith(".xlsx"):
            return redirect(BASE, err="აირჩიეთ .xlsx ფაილი.")
        content = await up.read(LR.MAX_MB * 1024 * 1024 + 1)
        name = up.filename
    if len(content) > LR.MAX_MB * 1024 * 1024:
        return redirect(BASE, err=f"ფაილი {LR.MAX_MB} MB-ზე დიდია.")
    try:
        LR.team_sheets(content)
    except ValueError as e:
        return redirect(BASE, err=str(e))
    return redirect(_url(LR.store(content, name, ctx.user)))


@router.post(BASE + "/teams")
async def teams(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    pv = LR.get(form.get("t"), ctx.user)
    if pv is None:
        return redirect(BASE, err="ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    chosen = [s for s in form.getlist("team") if s in LR.team_sheets(pv["content"])]
    if not chosen:
        return redirect(_url(form.get("t")), err="აირჩიეთ მინიმუმ ერთი გუნდი.")
    pv["teams"], pv["result"] = chosen, None
    try:
        _result(db, pv)
    except ValueError as e:
        pv["teams"] = None
        return redirect(_url(form.get("t")), err=str(e))
    audit(db, ctx.user, "legacy_review_dry_run", "settings", None,
          {"sha256": pv["sha"], "records": pv["result"]["records"], "issues": len(pv["result"]["issues"])}, request)
    db.commit()
    return redirect(_url(form.get("t")))


@router.post(BASE + "/decide")
async def decide(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    t = form.get("t")
    pv = LR.get(t, ctx.user)
    if pv is None or not pv["teams"]:
        return redirect(BASE, err="ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    res = _result(db, pv)
    by_key = {i["key"]: i for i in res["issues"]}
    back = dict(cat=form.get("cat"), status=form.get("status"), q=form.get("q"), p=form.get("p"))
    action = form.get("action")
    if action == "rule":
        try:
            LR.set_rule(db, ctx.user, form.get("rule_cat"), form.get("rule_opt"))
        except ValueError as e:
            return redirect(_url(t, **back), err=str(e))
        return redirect(_url(t, **back), ok="საერთო წესი დაფიქსირდა.")
    if action == "clear_rule":
        LR.clear(db, cat=form.get("rule_cat"))
        return redirect(_url(t, **back), ok="საერთო წესი მოიხსნა.")
    keys = form.getlist("key")
    if action == "decide_filtered":
        if not form.get("cat"):
            return redirect(_url(t, **back), err="ჯერ აირჩიეთ კატეგორია.")
        LR.review(res, LR.load_decisions(db))                       # decision-ის ველი სტატუსის ფილტრისთვის
        keys = [i["key"] for i in _filtered(res["issues"], form.get("cat"), form.get("status"), form.get("q"))]
    if action == "clear":
        LR.clear(db, keys=keys)
        return redirect(_url(t, **back), ok=f"მოიხსნა: {len(keys)}.")
    n = LR.decide(db, ctx.user, keys, form.get("opt"), by_key)
    return redirect(_url(t, **back), ok=f"დადასტურდა: {n}.")


@router.get(BASE + "/export.xlsx")
def export(request: Request, t: str, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    pv = LR.get(t, ctx.user)
    if pv is None or not pv["teams"]:
        raise HTTPException(404, "ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    body = LR.export_xlsx(_result(db, pv), LR.load_decisions(db))
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="legacy-review.xlsx"'})


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get(BASE + "/review-book.xlsx")
def review_book(request: Request, t: str, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """გაურკვეველი ჩანაწერები ხელით შესავსებად — ორიგინალი სვეტებით, Sheet Name-ით და Row Number-ით."""
    pv = LR.get(t, ctx.user)
    if pv is None or not pv["teams"]:
        raise HTTPException(404, "ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    body = LB.build(_result(db, pv), _data(db, pv))
    audit(db, ctx.user, "legacy_review_book_export", "settings", None, {"sha256": pv["sha"]}, request)
    db.commit()
    return Response(body, media_type=XLSX,
                    headers={"Content-Disposition": 'attachment; filename="legacy-review-book.xlsx"'})


@router.get(BASE + "/people.xlsx")
def people_book(request: Request, t: str, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """Excel-ის ადამიანები ↔ პლატფორმის მომხმარებლები (მხოლოდ შედარება; მომხმარებელი არ იქმნება)."""
    pv = LR.get(t, ctx.user)
    if pv is None or not pv["teams"]:
        raise HTTPException(404, "ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    rows = LP.plan(db, _result(db, pv))
    db.rollback()
    audit(db, ctx.user, "legacy_people_export", "settings", None, {"sha256": pv["sha"], "people": len(rows)}, request)
    db.commit()
    return Response(LP.book(rows), media_type=XLSX,
                    headers={"Content-Disposition": 'attachment; filename="legacy-people.xlsx"'})


@router.post(BASE + "/review-book")
async def review_book_upload(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """შევსებული წიგნი → შემოწმება; შეცდომის გარეშე პასუხები გადაწყვეტილებად ითვლება (მხოლოდ მეხსიერებაში)."""
    same_origin(request)
    async with request.form() as form:
        t, up = form.get("t"), form.get("file")
        content = await up.read(LR.MAX_MB * 1024 * 1024 + 1) if up is not None and hasattr(up, "read") else b""
    pv = LR.get(t, ctx.user)
    if pv is None or not pv["teams"]:
        return redirect(BASE, err="ფაილის ვადა გავიდა — ატვირთეთ თავიდან.")
    try:
        answers, errors = LB.read(content, _result(db, pv))
    except ValueError as e:
        return redirect(_url(t), err=str(e))
    if errors:
        pv["answers"] = None
        return redirect(_url(t), err=f"წიგნში {len(errors)} შეცდომაა (არაფერი მიღებულა): " + "; ".join(errors[:3]))
    pv["answers"], pv["review_sha"] = answers, hashlib.sha256(content).hexdigest()
    return redirect(_url(t), ok=f"წიგნიდან მიღებულია {len(answers)} გადაწყვეტილება.")


@router.post(BASE + "/import")
def do_import(request: Request, ctx=Depends(ADMIN)):
    """🔐 ამ ეტაპზე ყოველთვის 403 — რეალური იმპორტი ცალკე ნებართვით, ცალკე ეტაპზე."""
    same_origin(request)
    raise HTTPException(403, "ისტორიული ხარვეზების რეალური იმპორტი ამ ეტაპზე გამორთულია.")
