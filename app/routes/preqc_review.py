# -*- coding: utf-8 -*-
"""Admin · Pre-QC „საეჭვო ხარვეზები“ — handoff/preqc-suspicious/CONTRACT.md.

🔐 ყველა მარშრუტი მხოლოდ Admin-ისაა (სერვერზე: `require(D.ADMIN)` — „მომხმარებლის ხედში“ როლი ნახვადი
   მომხმარებლისაა, ამიტომ იქაც 403). POST: same-origin (ცენტრალურად main.csrf_guard-ში და აქაც), audit,
   ორმაგი მოქმედებისგან დაცვა `version`-ით (preqc_review.decide). ტექსტი შაბლონში autoescape-ით იბეჭდება."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import config
from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import preqc_review as R
from .common import qs, redirect, render

router = APIRouter()
ADMIN = require(D.ADMIN)
BASE = "/admin/preqc-suspicious"


def _back(status):
    return f"{BASE}?status={status if status in R.STATES else 'pending'}"


@router.get(BASE)
def suspicious(request: Request, status: str = "pending", page: int = 1, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    data = R.suspicious(db, status, page)
    p = {"status": data["status"]}
    info = R.cutoff_info(db)
    return render(request, ctx, "admin/preqc_suspicious.html", active="admin", status=data["status"],
                  counts=dict(data["counts"], archived=data["archived"]), rows=data["rows"], page=data["page"],
                  pages=data["pages"], total=data["total"], qs=lambda **o: qs(p, **o), cutoff=info, tbilisi=R.TBILISI,
                  since=config.PREQC_RESULTS_SINCE,
                  to_archive=None if info else R.cutoff_preview(db))


@router.post(BASE + "/cutoff")
def cutoff(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    """ერთჯერადი: ძველი რიგის არქივი (preqc_review.set_cutoff). მეორე მცდელობა → შეცდომის შეტყობინება, არაფერი იწერება."""
    same_origin(request)
    try:
        n = R.set_cutoff(db, ctx.user, request)
    except ValueError as e:
        return redirect(_back("pending"), err=str(e))
    return redirect(_back("pending"), ok=f"ძველი რიგი დაარქივდა: {n} ხარვეზი. ახალი შემოწმებები რიგში ჩვეულებრივ მოხვდება.")


def _decide(request, db, ctx, fid, op, version, status, text=None, reason=None):
    same_origin(request)
    try:
        msg = R.decide(db, ctx.user, fid, op, version, text=text, reason=reason, request=request)
    except LookupError:
        raise HTTPException(404, "ხარვეზი ვერ მოიძებნა.")
    except ValueError as e:
        return redirect(_back(status), err=str(e))
    return redirect(_back(status), ok=msg)


@router.post(BASE + "/{fid}/approve")
def approve(fid: str, request: Request, version: str = Form(""), text: str = Form(""), status: str = Form("pending"),
            ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    return _decide(request, db, ctx, fid, "approve", version, status, text=text)


@router.post(BASE + "/{fid}/reject")
def reject(fid: str, request: Request, version: str = Form(""), reason: str = Form(""), status: str = Form("pending"),
           ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    return _decide(request, db, ctx, fid, "reject", version, status, reason=reason)


# ── წესების დონე (TRUSTED / REVIEW / DISABLED) — ჯერ UI-ს გარეშე, JSON ──────────────────────────
@router.get("/admin/preqc-rules.json")
def rules_json(ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    return JSONResponse({"rules": R.rules_json(db)}, headers={"Cache-Control": "no-store"})


@router.post("/admin/preqc-rules/{code}")
def rule_set(code: str, request: Request, tier: str = Form(""), expected: str = Form(""),
             ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    return JSONResponse(R.set_rule(db, ctx.user, code, tier, expected, request), headers={"Cache-Control": "no-store"})
