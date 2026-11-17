# -*- coding: utf-8 -*-
"""
QC სამუშაო სივრცე: გასავლელი / უკან მობრუნებული / გაგზავნილი / დასრულებული.

⚠️ ოპერატორს „გასავლელში" მენეჯერის, ამზომველის, ზონისა და თარიღის ფილტრი **არ აქვს**
   (მომხმარებლის წესი, 2026-10-20): რიგს სისტემა განსაზღვრავს და „შემდეგი ოქმი" ღილაკით
   მიდის — რომ მხოლოდ ერთი მენეჯერის ოქმები არ გაიაროს. გაგზავნილ/დასრულებულ ოქმებში
   ფილტრი რჩება (ძებნისთვის). QC მენეჯერს/ადმინს ყველგან ყველა ფილტრი აქვს.
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import case, exists, func, select, true
from sqlalchemy.orm import selectinload

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import ItemPerson, QcEvent, QcItem, VerdictRequest
from ..security import require
from ..services import stats as S
from ..services.listfilter import ListFilter
from .common import paginate_items, qs, redirect, render

router = APIRouter()

QC_ROLES = (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN)
SENT_STATES = (D.AWAITING_FIELD, D.AWAITING_MANAGER, D.AWAITING_QCM, D.RETURNED_TO_MANAGER)
TABS = {
    "todo": ("გასავლელი", lambda: QcItem.state == D.PENDING),
    "returned": ("უკან მობრუნებული", lambda: QcItem.state == D.AWAITING_QC),
    "sent": ("გაგზავნილი", lambda: QcItem.state.in_(SENT_STATES)),
    "closed": ("დასრულებული", lambda: QcItem.state == D.CLOSED),
}
# რიგი: განაწილების თანმიმდევრობით, ბლოკი ერთად
QUEUE_ORDER = (QcItem.assigned_at.asc().nulls_last(), QcItem.block_key, QcItem.cadcode, QcItem.id)


def restricted_filters(ctx, tab) -> bool:
    """ოპერატორს გასავლელში მხოლოდ ოქმის ნომრით/კოდით ძებნა აქვს."""
    return ctx.role == D.QC_OPERATOR and tab == "todo"


def default_kind(ctx):
    """QC მენეჯერის ნაგულისხმევი მიმართულება (ბექა სალუქვაძე — სპორადული)."""
    prefs = ctx.user.prefs or {}
    return prefs.get("kind") if ctx.role == D.QC_MANAGER else None


def next_pending(db, ctx, after_id=None):
    """ოპერატორის რიგის შემდეგი **გაუვლელი** ოქმი: გასავლელი (PENDING) და ჯერ არც შენახული (`review_saved` მოვლენა
    არ აქვს). შენახული ოქმი სიაში „გასავლელში“ რჩება, მაგრამ „შემდეგზე“ აღარ ბრუნდება — შენახულ ოქმებს შორის ციკლი
    არ იქმნება (2026-11-16). რიგი და წვდომა — უცვლელი (QUEUE_ORDER, scope.item_filter); ბაზაში არაფერი იწერება."""
    # NOT EXISTS (ოქმის მოვლენებში, ix_qc_events_item_id) — იგივე შედეგი, რაც NOT IN; ყველა მოვლენა აღარ იკითხება
    saved = exists().where(QcEvent.item_id == QcItem.id, QcEvent.action == "review_saved")
    stmt = select(QcItem.id).where(scope.item_filter(ctx), QcItem.state == D.PENDING, ~saved)
    if default_kind(ctx) in (D.SYSTEMATIC, D.SPORADIC):          # = /qc სიის ნაგულისხმევი მიმართულება
        stmt = stmt.where(QcItem.kind == default_kind(ctx))
    if after_id:
        stmt = stmt.where(QcItem.id != after_id)
    return db.scalar(stmt.order_by(*QUEUE_ORDER).limit(1))


@router.get("/qc/export.xlsx")
def qc_export(request: Request, date_from: str = "", date_to: str = "",
              ctx=Depends(require(*QC_ROLES)), db=Depends(get_db)):
    """გავლილი (პირველად გაგზავნილი — first_sent_at) ოქმები Excel-ად; ნაგულისხმევად — დღეს.
    🔐 მხოლოდ არსებული წვდომა (scope.item_filter): ოპერატორი — საკუთარი, QC მენეჯერი / ადმინი — ყველა."""
    import datetime as dt
    import io
    from fastapi.responses import Response
    from openpyxl import Workbook

    def day(s, default):
        try:
            return dt.date.fromisoformat(s)
        except (TypeError, ValueError):
            return default
    d1 = day(date_from, dt.date.today())
    d2 = max(day(date_to, d1), d1)
    if (d2 - d1).days > 366:
        d2 = d1 + dt.timedelta(days=366)
    rows = db.scalars(select(QcItem).where(
        scope.item_filter(ctx), QcItem.first_sent_at >= dt.datetime.combine(d1, dt.time.min),
        QcItem.first_sent_at <= dt.datetime.combine(d2, dt.time.max))
        .options(selectinload(QcItem.codes), selectinload(QcItem.operator), selectinload(QcItem.field_manager),
                 selectinload(QcItem.people).selectinload(ItemPerson.user))
        .order_by(QcItem.first_sent_at, QcItem.id)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = "გავლილი"
    ws.append(["ოქმი", "საკადასტრო კოდი", "სახეობა", "ოპერატორი", "სტატუსი", "ხარვეზის კოდები", "QC კომენტარი",
               "გაგზავნის დრო", "მდგომარეობა", "საველე მენეჯერი", "ამზომველი"])
    for it in rows:
        ws.append([it.protocol_number, it.cadcode, D.KIND_LABELS.get(it.kind, it.kind),
                   it.operator.full_name if it.operator else "", D.VERDICT_LABELS.get(it.verdict, it.verdict or ""),
                   ", ".join(c.code for c in it.codes), it.qc_comment or "",
                   it.first_sent_at.strftime("%d.%m.%Y %H:%M") if it.first_sent_at else "",
                   D.STATE_LABELS.get(it.state, it.state), it.field_manager.full_name if it.field_manager else "",
                   ", ".join(it.surveyor_names)])
    for col, w in zip("ABCDEFGHIJK", (11, 22, 11, 24, 16, 18, 50, 17, 30, 24, 30)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    name = f"gavlili_{d1}" + (f"_{d2}" if d2 != d1 else "") + ".xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/qc")
def qc_list(request: Request, tab: str = "todo", page: int = 1,
            ctx=Depends(require(*QC_ROLES)), db=Depends(get_db)):
    p = dict(request.query_params)
    if "kind" not in p and default_kind(ctx):
        p["kind"] = default_kind(ctx)
    tab = tab if tab in TABS else "todo"
    limited = restricted_filters(ctx, tab)
    own = scope.item_filter(ctx)
    f = ListFilter(ctx, p, limited=limited, show_status=tab != "todo")
    stmt = f.apply(select(QcItem).where(own, TABS[tab][1]()))
    stmt = stmt.options(selectinload(QcItem.codes), selectinload(QcItem.field_manager),
                        selectinload(QcItem.operator),
                        selectinload(QcItem.people).selectinload(ItemPerson.user))
    if tab == "todo":
        stmt = stmt.order_by(*QUEUE_ORDER)
    elif tab == "returned":
        stmt = stmt.order_by(QcItem.field_responded_at.asc().nulls_last(), QcItem.id)
    else:
        stmt = stmt.order_by(QcItem.updated_at.desc(), QcItem.id.desc())
    rows, total, page, pages = paginate_items(db, stmt, page, f.per)

    kind_cond = QcItem.kind == p["kind"] if p.get("kind") in (D.SYSTEMATIC, D.SPORADIC) else true()
    vals = db.execute(select(*[func.sum(case((TABS[t][1](), 1), else_=0)) for t in TABS])
                      .where(own, kind_cond)).one()
    counts = {t: (v or 0) for t, v in zip(TABS, vals)}
    flt = f.context(db, select(QcItem).where(own))
    # ძველი context — მიმდინარე შაბლონებისთვის, T-012 ბ-მდე
    operators = flt["operators"] if ctx.role in (D.QC_MANAGER, D.ADMIN) else []
    daily = S.operator_daily(db, ctx.user.id) if ctx.role == D.QC_OPERATOR else None
    tpl = "qc/_table.html" if request.headers.get("hx-request") else "qc/list.html"
    return render(request, ctx, tpl, active="qc", rows=rows, total=total, page=page, pages=pages,
                  tab=tab, tabs=TABS, p=p, counts=counts, operators=operators, managers=flt["managers"],
                  limited=limited, daily=daily, flt=flt, qs=lambda **o: qs(p, **o),
                  today_iso=__import__("datetime").date.today().isoformat())


@router.get("/qc/next")
def qc_next(request: Request, after: int = 0, ctx=Depends(require(*QC_ROLES)), db=Depends(get_db)):
    nid = next_pending(db, ctx, after or None)
    if nid is None:
        return redirect("/qc?tab=todo", ok="გაუვლელი ოქმი აღარ დარჩა. შენახული ოქმები ჩანს „გასავლელში“.")
    return redirect(f"/items/{nid}?back=/qc%3Ftab%3Dtodo&queue=1")


@router.get("/qc/disputes")
def disputes_old():
    return redirect("/qc/disagreements")


@router.get("/qc/disagreements")
def disagreements(request: Request, page: int = 1, ctx=Depends(require(D.QC_MANAGER, D.ADMIN)),
                  db=Depends(get_db)):
    """არ დათანხმებულები: ველმა „არ ვეთანხმები" გასცა და საველე მენეჯერმა დაადასტურა."""
    p = dict(request.query_params)
    if "kind" not in p and default_kind(ctx):
        p["kind"] = default_kind(ctx)
    base = select(QcItem).where(scope.item_filter(ctx), QcItem.state == D.AWAITING_QCM)
    f = ListFilter(ctx, p)
    stmt = f.apply(base).options(selectinload(QcItem.codes), selectinload(QcItem.operator),
                                 selectinload(QcItem.field_manager),
                                 selectinload(QcItem.people).selectinload(ItemPerson.user))
    stmt = stmt.order_by(QcItem.field_responded_at.asc().nulls_last(), QcItem.id)
    rows, total, page, pages = paginate_items(db, stmt, page, f.per)
    by_kind = dict(db.execute(select(QcItem.kind, func.count()).where(QcItem.state == D.AWAITING_QCM)
                              .group_by(QcItem.kind)).all())
    flt = f.context(db, base)
    return render(request, ctx, "qc/disputes.html", active="disputes", rows=rows, total=total,
                  page=page, pages=pages, p=p, operators=flt["operators"], by_kind=by_kind,
                  flt=flt, qs=lambda **o: qs(p, **o))


@router.get("/qc/requests")
def verdict_requests(request: Request, ctx=Depends(require(D.QC_MANAGER, D.ADMIN)),
                     db=Depends(get_db)):
    """ოპერატორების მოთხოვნები გაგზავნილი სტატუსის შეცვლაზე."""
    pending = db.scalars(select(VerdictRequest).where(VerdictRequest.status == "pending")
                         .options(selectinload(VerdictRequest.item), selectinload(VerdictRequest.requested_by))
                         .order_by(VerdictRequest.requested_at)).all()
    recent = db.scalars(select(VerdictRequest).where(VerdictRequest.status != "pending")
                        .options(selectinload(VerdictRequest.item), selectinload(VerdictRequest.requested_by),
                                 selectinload(VerdictRequest.decided_by))
                        .order_by(VerdictRequest.decided_at.desc()).limit(30)).all()
    return render(request, ctx, "qc/requests.html", active="requests", pending=pending, recent=recent)


@router.get("/checked")
def checked(request: Request, page: int = 1,
            ctx=Depends(require(D.COORDINATOR, D.QC_MANAGER, D.ADMIN)), db=Depends(get_db)):
    """კოორდინატორი: კონტროლის გავლილი ოქმები — მხოლოდ ნახვით (რედაქტირების უფლება არ აქვს)."""
    p = dict(request.query_params)
    base = scope.items_query(ctx).where(QcItem.first_sent_at.is_not(None))
    f = ListFilter(ctx, p)
    stmt = f.apply(base).options(selectinload(QcItem.codes), selectinload(QcItem.field_manager),
                                 selectinload(QcItem.operator),
                                 selectinload(QcItem.people).selectinload(ItemPerson.user))
    stmt = stmt.order_by(QcItem.first_sent_at.desc(), QcItem.id.desc())
    rows, total, page, pages = paginate_items(db, stmt, page, f.per)
    flt = f.context(db, base)
    return render(request, ctx, "qc/checked.html", active="checked", rows=rows, total=total,
                  page=page, pages=pages, tab="checked", p=p, operators=flt["operators"],
                  managers=flt["managers"], list_url="/checked", flt=flt, qs=lambda **o: qs(p, **o))
