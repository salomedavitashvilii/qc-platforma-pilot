# -*- coding: utf-8 -*-
"""მთავარი გვერდი (როლის მიხედვით) და „სისტემის შესახებ"."""
import datetime as dt

from fastapi import APIRouter, Depends, Request
from sqlalchemy import case, func, select

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import (DistributionRun, ImportRun, PreqcCheck, QcEvent, QcItem, User, UserRole,
                      VerdictRequest)
from ..security import current
from ..services import code_decisions, home_field, operator_return
from ..services import count_cache as CC
from ..services import stats as S
from ..services.distribution import source
from .common import render

router = APIRouter()


def _color_counts(db, cond, ctx=None):
    draft = QcItem.draft_saved_at.is_not(None)
    rows = CC.rows(db, ctx, select(QcItem.state, QcItem.kind, draft, func.count())      # T-061: ქეში (ადმინი / QCM)
                   .where(cond, QcItem.state != D.ARCHIVED).group_by(QcItem.state, QcItem.kind, draft))
    out = {"gray": 0, "draft": 0, "lightgreen": 0, "green": 0, "yellow": 0}
    kinds = {D.SYSTEMATIC: dict(out), D.SPORADIC: dict(out)}
    for st, kind, is_draft, n in rows:
        c = D.operator_color(st, bool(is_draft))
        out[c] += n
        kinds[kind][c] += n
    return out, kinds


@router.get("/")
def home(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    r = ctx.role
    data = {}
    if r == D.QC_OPERATOR:
        data["colors"], data["kinds"] = _color_counts(db, QcItem.operator_id == ctx.user.id)
        data["daily"] = S.operator_daily(db, ctx.user.id)
    if r in (D.QC_MANAGER, D.ADMIN):
        rows = CC.rows(db, ctx,
            select(User.id, User.full_name,
                   func.sum(case((QcItem.state == D.PENDING, 1), else_=0)),
                   func.sum(case((QcItem.state == D.AWAITING_QC, 1), else_=0)),
                   func.sum(case((QcItem.state.in_([D.AWAITING_FIELD, D.AWAITING_MANAGER,
                                                    D.AWAITING_QCM, D.RETURNED_TO_MANAGER]), 1), else_=0)),
                   func.sum(case((QcItem.state == D.CLOSED, 1), else_=0)))
            .join(User, User.id == QcItem.operator_id).group_by(User.id, User.full_name)
            .order_by(User.full_name))
        data["operators"] = [{"id": i, "name": n, "gray": a or 0, "yellow": b or 0,
                              "lightgreen": c or 0, "green": d or 0} for i, n, a, b, c, d in rows]
        # ოპერატორთან დაბრუნებული (მოლოდინში) „გადასაწყვეტში“ არ ითვლება — services/operator_return (2026-12-01)
        data["disputes"] = CC.scalar(db, ctx, select(func.count()).where(operator_return.to_decide_clause()))
        data["requests"] = CC.scalar(db, ctx, select(func.count()).where(VerdictRequest.status == "pending"))
        data["last_run"] = db.scalar(select(DistributionRun).order_by(DistributionRun.id.desc()))
        data["colors"], data["kinds"] = _color_counts(db, scope.item_filter(ctx), ctx)
    if r in (D.FIELD_MANAGER, D.SURVEYOR):
        cond = scope.item_filter(ctx) & scope.field_visible() & (QcItem.state != D.ARCHIVED)
        rows = dict(db.execute(select(QcItem.state, func.count()).where(cond)
                               .group_by(QcItem.state)).all())
        data["field"] = rows
        from .field import section_counts
        data["sections"] = section_counts(db, ctx)          # ბარათი = ჩანართის სია (P2-1, 2026-11-20)
        pq = select(func.count(PreqcCheck.id), func.sum(case((PreqcCheck.status == "fail", 1), else_=0)))
        pq = pq.where(PreqcCheck.is_demo.is_(True),                       # 🔐 only the demo table, never a real row
                      (PreqcCheck.surveyor_id if r == D.SURVEYOR else PreqcCheck.field_manager_id) == ctx.user.id)
        data["preqc"] = db.execute(pq).one()
    with code_decisions.request_cache(db):
        data["kpi"] = S.kpi(db, ctx, S.parse_filters({}))
    if r == D.ADMIN:
        data["users"] = db.scalar(select(func.count(User.id)).where(User.active.is_(True)))
        data["no_email"] = db.scalar(select(func.count(User.id)).where(User.active.is_(True),
                                                                      User.email.is_(None)))
        data["import"] = db.scalar(select(ImportRun).where(ImportRun.kind == "legacy_control").order_by(ImportRun.id.desc()))
        data["source"] = source.source_info()
    if r == D.FIELD_MANAGER:                # ამზომველების სტატისტიკა — მხოლოდ საველე მენეჯერს (2026-11-27)
        data["surveyors"] = home_field.surveyor_stats(db, ctx)
    # „ბოლო მოქმედებები“ მთავარიდან მოხსნილია (ლუკა, 2026-11-27) — მისი მოთხოვნაც აღარ სრულდება
    return render(request, ctx, "home.html", active="home", data=data)


@router.get("/about")
def about(request: Request, ctx=Depends(current), db=Depends(get_db, scope="function")):
    imp = db.scalar(select(ImportRun).where(ImportRun.kind == "legacy_control").order_by(ImportRun.id.desc()))
    counts = {
        "items": db.scalar(select(func.count(QcItem.id))),
        "legacy": db.scalar(select(func.count(QcItem.id)).where(QcItem.is_legacy.is_(True))),
        "users": db.scalar(select(func.count(User.id))),
        "events": db.scalar(select(func.count(QcEvent.id))),
    }
    if scope.can_see_preqc(ctx):
        owner = PreqcCheck.surveyor_id if ctx.role == D.SURVEYOR else PreqcCheck.field_manager_id
        counts["preqc"] = db.scalar(select(func.count(PreqcCheck.id)).where(
            True if ctx.role == D.ADMIN else (owner == ctx.user.id) & PreqcCheck.is_demo.is_(True)))
    return render(request, ctx, "about.html", active="about", imp=imp, counts=counts,
                  source=source.source_info())
