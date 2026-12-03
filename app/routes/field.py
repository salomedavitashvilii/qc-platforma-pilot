# -*- coding: utf-8 -*-
"""ველის მხარე: ამზომველი და საველე მენეჯერი.

ჩანართები: სისტემური / სპორადული / მენეჯერზე მიწერილი-დაბრუნებული.
ველზე მხოლოდ უარყოფითი, რეკომენდაცია და დაზუსტება მოდის — დადებითი არა.
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, case, exists, func, select, true
from sqlalchemy.orm import selectinload

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import ItemPerson, QcEvent, QcItem
from ..security import require
from ..services import legacy_privacy, surveyor_cols
from ..services.listfilter import ListFilter
from .common import paginate_items, per_page, qs, render

router = APIRouter()

FIELD_ROLES = (D.SURVEYOR, D.FIELD_MANAGER, D.ADMIN)
MANAGER_STATES = (D.AWAITING_MANAGER, D.RETURNED_TO_MANAGER)
# 2026-11-20 (სალომე): მენეჯრის ორი დამოუკიდებელი სექცია (ძველი შერეული „manager“ ჩანართის ნაცვლად; მხოლოდ კითხვა):
#   disagree — ჩვეულებრივი „არ ვეთანხმები“ (AWAITING_MANAGER, manager_required = false);
#   visa     — ამზომველმა უპასუხა მენეჯრის ჩართულობით დაბრუნებულს, მენეჯრის ვიზას ელოდება (AWAITING_MANAGER, true);
#   legacy   — ძველი RETURNED_TO_MANAGER (მიგრაციის გამონაკლისები); ჩანართი — მხოლოდ თუ არის.
SECTIONS = {
    "disagree": (QcItem.state == D.AWAITING_MANAGER) & QcItem.manager_required.is_not(True),
    "visa": (QcItem.state == D.AWAITING_MANAGER) & QcItem.manager_required.is_(True),
    "legacy": QcItem.state == D.RETURNED_TO_MANAGER,
}
ORDER = case((QcItem.state == D.AWAITING_FIELD, 0), (QcItem.state == D.AWAITING_MANAGER, 1),
             (QcItem.state == D.RETURNED_TO_MANAGER, 1), (QcItem.state == D.CLOSED, 3), else_=2)

# 2026-11-20 (სალომე): „დაბრუნების ტიპი“ — სისტემური / სპორადული ჩანართებზე, მხოლოდ კითხვა (უფლებები — იგივე `own`).
MIGRATION_TAG = "51fb9f75f55d4ff9"                      # scripts/migrate_returned_to_manager.py — Production-ის გადაყვანა
RTYPES = {"manager": "მენეჯერის ჩართულობით", "plain": "ჩვეულებრივი დაბრუნება", "migrated": "მიგრირებული ისტორიული"}


def _tagged(action):
    return exists().where(QcEvent.item_id == QcItem.id, QcEvent.action == action,
                          QcEvent.data["tag"].as_string() == MIGRATION_TAG)


def rtype_clause(rtype):
    """None = ყველა. migrated — ზუსტად ამ tag-ით გადაყვანილი და უკან არ დაბრუნებული (state_migration_reverted)."""
    if rtype == "manager":
        return QcItem.manager_required.is_(True)
    if rtype == "plain":
        return QcItem.manager_required.is_not(True)
    if rtype == "migrated":
        return and_(_tagged("state_migrated"), ~_tagged("state_migration_reverted"))
    return None


def section_counts(db, ctx) -> dict:
    """მთავარი გვერდის ბარათები = ველის ჩანართები: იგივე scope და SECTIONS; საველე მენეჯერს (და მონაცვლეს) — მხოლოდ
    პასუხისმგებლად (field_manager_id = manager_id), როგორც ჩანართის სიაში."""
    own = scope.item_filter(ctx) & scope.field_visible() & (QcItem.state != D.ARCHIVED)
    primary = QcItem.field_manager_id == scope.manager_id(ctx.user) if ctx.role == D.FIELD_MANAGER else true()
    row = db.execute(select(*(func.sum(case((cond & primary, 1), else_=0)) for cond in SECTIONS.values()))
                     .where(own)).one()
    return {k: v or 0 for k, v in zip(SECTIONS, row)}


@router.get("/field")
def field_list(request: Request, tab: str = "systematic", page: int = 1,
               ctx=Depends(require(*FIELD_ROLES)), db=Depends(get_db, scope="function")):
    p = dict(request.query_params)
    own = scope.item_filter(ctx) & scope.field_visible() & (QcItem.state != D.ARCHIVED)   # არქივი — სიაში არა
    base = stmt = select(QcItem).where(own)
    if tab == "manager":                                # ძველი ბმული (/field?tab=manager) → „არ ვეთანხმები“
        tab = "disagree"
    if tab not in (*SECTIONS, "cc", D.SYSTEMATIC, D.SPORADIC):
        tab = D.SYSTEMATIC
    if tab == "cc" and ctx.role != D.FIELD_MANAGER:
        tab = D.SYSTEMATIC
    if tab in SECTIONS:
        stmt = stmt.where(SECTIONS[tab])
        if ctx.role == D.FIELD_MANAGER:                 # მოქმედება — მხოლოდ პასუხისმგებელს
            stmt = stmt.where(QcItem.field_manager_id == scope.manager_id(ctx.user))
    elif tab == "cc":                                   # სხვა გუნდის ოქმი, სადაც ჩემი ამზომველიცაა
        stmt = stmt.where(QcItem.field_manager_id != ctx.user.id)
    else:
        stmt = stmt.where(QcItem.kind == tab)
        rc = rtype_clause(p.get("rtype"))
        if rc is not None:
            stmt = stmt.where(rc)
    f = ListFilter(ctx, p, per=per_page(request, ctx))       # T-068a: 5–25, დამახსოვრებით
    stmt = f.apply(stmt)
    if p.get("state") in D.STATES:
        stmt = stmt.where(QcItem.state == p["state"])
    elif p.get("state") == "open" or not f.searching:
        # საბოლოოდ დადასტურებული — მხოლოდ ფილტრით / ძებნით (ლუკა, 2026-10-27, T-007 Q-02)
        stmt = stmt.where(QcItem.state != D.CLOSED)
    # T-068a: „კოდები“ / „QC კომენტარი“ ცხრილში აღარ არის — codes აღარ იტვირთება
    stmt = stmt.options(selectinload(QcItem.operator), selectinload(QcItem.field_manager),
                        selectinload(QcItem.people).selectinload(ItemPerson.user))
    stmt = stmt.order_by(ORDER, QcItem.sent_at.desc().nulls_last(), QcItem.id.desc())
    rows, total, page, pages = paginate_items(db, stmt, page, f.per)
    surveyor_cols.mark(rows, ctx)                          # T-068a: row.surveyor1 / surveyor2 / surveyors_extra
    rows = legacy_privacy.items_for(ctx.role, db, rows)    # 🔐 ისტორიული ოპერატორის სახელი ტექსტში — დაფარული

    tpl = "field/_table.html" if request.headers.get("hx-request") else "field/list.html"
    if tpl == "field/_table.html":
        # ⚡ T-036: HTMX — მხოლოდ ცხრილი (field/_table.html): ჩანართების მრიცხველები და ჩამოსაშლელები არ სჭირდება
        return render(request, ctx, tpl, active="field", rows=rows, total=total, page=page, pages=pages,
                      tab=tab, p=p, RTYPES=RTYPES, qs=lambda **o: qs(p, **o),
                      flt=f.context(db, base, names=False))
    primary = QcItem.field_manager_id == scope.manager_id(ctx.user) if ctx.role == D.FIELD_MANAGER else true()
    c = db.execute(select(
        func.sum(case(((QcItem.kind == D.SYSTEMATIC) & (QcItem.state == D.AWAITING_FIELD), 1), else_=0)),
        func.sum(case(((QcItem.kind == D.SPORADIC) & (QcItem.state == D.AWAITING_FIELD), 1), else_=0)),
        func.sum(case((QcItem.state.in_(MANAGER_STATES) & primary, 1), else_=0)),
        func.sum(case(((QcItem.state == D.AWAITING_MANAGER) & primary, 1), else_=0)),
        func.sum(case(((QcItem.state == D.RETURNED_TO_MANAGER) & primary, 1), else_=0)),
        func.sum(case((QcItem.field_manager_id != ctx.user.id, 1), else_=0)),
        *(func.sum(case((cond & primary, 1), else_=0)) for cond in SECTIONS.values()),
    ).where(own)).one()
    counts = {"systematic": c[0] or 0, "sporadic": c[1] or 0, "manager": c[2] or 0,
              "awaiting_manager": c[3] or 0, "returned": c[4] or 0,
              "cc": (c[5] or 0) if ctx.role == D.FIELD_MANAGER else 0,
              **{k: c[6 + n] or 0 for n, k in enumerate(SECTIONS)}}
    flt = f.context(db, base)
    # ძველი context — მიმდინარე შაბლონისთვის, T-012 ბ-მდე
    surveyors = flt["surveyors"] if ctx.role in (D.FIELD_MANAGER, D.ADMIN) else []
    return render(request, ctx, tpl, active="field", rows=rows, total=total, page=page,
                  pages=pages, tab=tab, p=p, counts=counts, surveyors=surveyors, flt=flt, RTYPES=RTYPES,
                  qs=lambda **o: qs(p, **o))
