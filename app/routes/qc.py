# -*- coding: utf-8 -*-
"""
QC სამუშაო სივრცე: გასავლელი / უკან მობრუნებული / გაგზავნილი / დასრულებული.

⚠️ ოპერატორს „გასავლელში" მენეჯერის, ამზომველის, ზონისა და თარიღის ფილტრი **არ აქვს**
   (მომხმარებლის წესი, 2026-10-20): რიგს სისტემა განსაზღვრავს და „შემდეგი ოქმი" ღილაკით
   მიდის — რომ მხოლოდ ერთი მენეჯერის ოქმები არ გაიაროს. გაგზავნილ/დასრულებულ ოქმებში
   ფილტრი რჩება (ძებნისთვის). QC მენეჯერს/ადმინს ყველგან ყველა ფილტრი აქვს.
"""
import datetime as dt

from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, case, exists, func, or_, select, true
from sqlalchemy.orm import selectinload

from .. import domain as D
from .. import scope
from ..db import get_db
from ..models import ItemPerson, QcEvent, QcItem, VerdictRequest
from ..security import require
from ..services import dispute_operator as DO
from ..services import operator_return as OR
from ..services import qc_notes, surveyor_cols
from ..services import count_cache as CC
from ..services import stats as S
from ..services.listfilter import ListFilter
from .common import paginate_items, per_page, qs, redirect, render

router = APIRouter()

QC_ROLES = (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN)
SENT_STATES = (D.AWAITING_FIELD, D.AWAITING_MANAGER, D.AWAITING_QCM, D.RETURNED_TO_MANAGER)
DRAFT_FILTERS = {"saved": lambda: QcItem.draft_saved_at.is_not(None),
                 "unsaved": lambda: QcItem.draft_saved_at.is_(None)}
# „შენახული“ (2026-11-17) = გასავლელი, რომელსაც შენახული სამუშაო ვერსია აქვს: save_review ერთად წერს draft_saved_at-ს
# და review_saved მოვლენას, გაგზავნა ორივეს ასრულებს. „გასავლელი“ უცვლელია (შენახულსაც მოიცავს). „ყველა“ — როლისთვის
# ნებადართული ყველა ოქმი, სურვილისამებრ რამდენიმე სტატუსით (state=…&state=…). workflow / სტატუსები — უცვლელი.
TABS = {
    "todo": ("გასავლელი", lambda: QcItem.state == D.PENDING),
    "saved": ("შენახული", lambda: (QcItem.state == D.PENDING) & DRAFT_FILTERS["saved"]()),
    # T-063: „არ დათანხმებული“ (AWAITING_QCM) — ოპერატორის გადასაწყვეტიც და QC მენეჯერთან მყოფიც; row.at_operator —
    # ოპერატორის გადასაწყვეტი (services/dispute_operator). T-069: QC ოპერატორს — მხოლოდ მის მხარეს მყოფი (tab_clause)
    "disputed": ("არ დათანხმებული", lambda: QcItem.state == D.AWAITING_QCM),
    "returned": ("უკან მობრუნებული", lambda: QcItem.state == D.AWAITING_QC),
    "sent": ("გაგზავნილი", lambda: QcItem.state.in_(SENT_STATES)),
    "closed": ("დასრულებული", lambda: QcItem.state == D.CLOSED),
    "all": ("ყველა", lambda: QcItem.state != D.ARCHIVED),          # არქივი — მხოლოდ არქივის სიაში
}


def tab_clause(tab, ctx):
    """ჩანართის პირობა როლის მიხედვით. T-069 (ლუკა, 2026-12-04): QC ოპერატორის „არ დათანხმებული“ — მხოლოდ მის მხარეს
    მყოფი ოქმები (= /qc/disagreements „გასავლელი“: op_todo_clause), QC მენეჯერთან მყოფი „ხარვეზი რჩება“ — არა;
    სტრიქონებიც და მრიცხველიც ამ ერთი პირობით. QC მენეჯერი / ადმინი და სხვა ჩანართები — უცვლელი (TABS)."""
    if tab == "disputed" and ctx.role == D.QC_OPERATOR:
        return and_(TABS["disputed"][1](), op_todo_clause())
    return TABS[tab][1]()


# QC Excel-ის სტატუსის ფილტრი (2026-11-17) — ახალი სტატუსი არ იქმნება: რეალური state-ები + გასავლელის ორი ნაწილი
# (შენახული / შეუნახავი — draft_saved_at). სტატუსის გარეშე — ძველი ქცევა: გავლილი (first_sent_at) პერიოდში.
EXPORT_STATES = {D.PENDING: D.STATE_LABELS.get(D.PENDING, D.PENDING),
                 "pending_unsaved": "გასავლელი (არ არის შენახული)", "pending_saved": "შენახული (ჯერ არ გაგზავნილა)",
                 **{s_: D.STATE_LABELS.get(s_, s_) for s_ in D.STATES if s_ != D.PENDING}}


def state_condition(s_):
    """სტატუსის ფილტრის ერთი მნიშვნელობა (EXPORT_STATES): რეალური state ან გასავლელის ნაწილი (შენახული / შეუნახავი)."""
    if s_ == "pending_saved":
        return (QcItem.state == D.PENDING) & DRAFT_FILTERS["saved"]()
    if s_ == "pending_unsaved":
        return (QcItem.state == D.PENDING) & DRAFT_FILTERS["unsaved"]()
    return QcItem.state == s_


def states_from(request, allowed) -> list[str]:
    """`state=…&state=…` → დასაშვები მნიშვნელობები, რიგით, დუბლიკატის გარეშე."""
    out = []
    for s_ in request.query_params.getlist("state"):
        if s_ in allowed and s_ not in out:
            out.append(s_)
    return out


def export_condition(states, t1, t2):
    """თარიღი: გაგზავნილზე / დასრულებულზე — პირველი გაგზავნა (first_sent_at); გასავლელზე / შენახულზე — დანიშვნა
    (assigned_at, მის გარეშე created_at), რადგან გაგზავნის თარიღი ჯერ არ აქვს."""
    from sqlalchemy import func as F, or_
    # t1 / t2 = None — თარიღის გარეშე (2026-11-17): სრული შესაბამისი არჩევანი
    sent = QcItem.first_sent_at.between(t1, t2) if t1 is not None else QcItem.first_sent_at.is_not(None)
    if not states:
        return sent
    assigned = F.coalesce(QcItem.assigned_at, QcItem.created_at).between(t1, t2) if t1 is not None else true()
    return or_(*[state_condition(s_) & (assigned if s_.startswith(D.PENDING) else sent) for s_ in states])
# რიგი: განაწილების თანმიმდევრობით, ბლოკი ერთად (QC მენეჯერი / ადმინი; ოპერატორის სპორადული — იგივე წესით)
QUEUE_ORDER = (QcItem.assigned_at.asc().nulls_last(), QcItem.block_key, QcItem.cadcode, QcItem.id)

# ── QC ოპერატორის „გასავლელის“ რიგი (2026-11-20, სალომე) ──────────────────────────────────────────────────────
# სისტემური და სპორადული — ერთად. ბლოკი = კოდი ბოლო სეგმენტის გარეშე (202.31.23.02.006.009 → 202.31.23.02.006;
# algo.block_key). ბლოკების რიგი **გაყინულია** (services/block_order — ცხრილი operator_block_order): ბლოკი რიგში
# ერთხელ შედის — თავდაპირველად ზომით ↓ (თანაბარზე ბლოკის კოდით ↑), ახალი ბლოკები — ბოლოში; ოქმების გავლისას rank
# აღარ იცვლება. ბლოკის შიგნით — მთლიანი კოდით ↑ (სეგმენტები რიცხვით, services.sporadic.cad_key: 9 < 12); ბოლოს id.
# რიგი ერთი და იგივეა სიაში (ყველა გვერდზე და ფილტრით) და „შემდეგ ოქმზე“. ცხრილის გარეშე — ზომით ↓ ყოველ ჯერზე.
def operator_queue_key(item_id, kind, cadcode, assigned_at, block_key, sizes=None, ranks=None):
    from ..services.distribution.algo import block_key as block_of
    from ..services.sporadic import cad_key
    b = block_of(cadcode)
    r = (ranks or {}).get(b)
    # rank-იანზე მიმდინარე ზომა აღარ მონაწილეობს (Codex NO-GO): rank → ბლოკის კოდი → ოქმის კოდი → id
    return (r is None, r or 0, -(sizes or {}).get(b, 0) if r is None else 0, cad_key(b), cad_key(cadcode), item_id)


def block_sizes(db, ctx) -> dict:
    """{ბლოკი: ოპერატორის გასავლელი ოქმების რაოდენობა (ორივე მიმართულება, შენახულის ჩათვლით)}."""
    from collections import Counter
    from ..services.distribution.algo import block_key as block_of
    return Counter(block_of(c) for c in db.scalars(select(QcItem.cadcode).where(
        scope.item_filter(ctx), QcItem.state == D.PENDING)))


def operator_queue_ids(db, stmt, ctx=None):
    """stmt-ის (WHERE — სიის / „შემდეგის“ ფილტრები) ყველა ოქმის id, ოპერატორის რიგით."""
    from collections import Counter
    from ..services.distribution.algo import block_key as block_of
    rows = db.execute(stmt.with_only_columns(QcItem.id, QcItem.kind, QcItem.cadcode, QcItem.assigned_at,
                                             QcItem.block_key).order_by(None)).all()
    sizes = block_sizes(db, ctx) if ctx is not None else Counter(block_of(r[2]) for r in rows)
    ranks = None
    if ctx is not None and ctx.role == D.QC_OPERATOR and ctx.user is not None:      # გაყინული რიგი — თითო ოპერატორს
        from ..services import block_order
        ranks = block_order.ranks(db, ctx.user.id, sizes, write=getattr(ctx, "viewer", None) is None)
    return [r[0] for r in sorted(rows, key=lambda r: operator_queue_key(*r, sizes=sizes, ranks=ranks))]

def paginate_operator_queue(db, stmt, page, per_page, ctx=None):
    """paginate_items-ის ტოლფასი (იგივე შედეგის ფორმა), ოპერატორის რიგით."""
    ids = operator_queue_ids(db, stmt, ctx)
    page = max(1, page)
    chunk = ids[(page - 1) * per_page: page * per_page]
    rows = []
    if chunk:
        pos = {i: n for n, i in enumerate(chunk)}
        rows = sorted(db.scalars(stmt.where(QcItem.id.in_(chunk))).all(), key=lambda r: pos[r.id])
    return rows, len(ids), page, max(1, (len(ids) + per_page - 1) // per_page)


def mark_rows(db, rows):
    """T-063: სიის სტრიქონების ნიშნები (UI): row.disputed — „არ დათანხმებული“ (გაწითლება); row.at_operator — ოპერატორის
    გადასაწყვეტი „არ ვეთანხმები“; row.has_manager_note — QC მენეჯრის შენიშვნა ოპერატორისთვის. მხოლოდ კითხვა.
    T-070 #A1: row.with_operator — ოქმი ოპერატორის მხარესაა (პირველი ეტაპი ან QC მენეჯრის დაბრუნება, აქტიური ოპერატორით;
    = OR.waiting_operator_clause, QC მენეჯრის „ოპერატორთან“). UI: სტატუსის წარწერა „არ დათანხმებული — ოპერატორთან“."""
    from ..services import dispute_operator as DO
    from ..services import manager_note
    ids = [r.id for r in rows]
    disp = [r.id for r in rows if r.state == D.AWAITING_QCM]
    at_op = set(db.scalars(select(QcItem.id).where(QcItem.id.in_(disp), DO.waiting_clause()))) if disp else set()
    with_op = set(db.scalars(select(QcItem.id).where(QcItem.id.in_(disp), OR.waiting_operator_clause()))) if disp else set()
    notes = manager_note.ids_with_note(db, ids)
    for r in rows:
        r.disputed = r.state == D.AWAITING_QCM
        r.at_operator = r.id in at_op
        r.with_operator = r.id in with_op
        r.has_manager_note = r.id in notes
    return rows


def restricted_filters(ctx, tab) -> bool:
    """ოპერატორს გასავლელში მხოლოდ ოქმის ნომრით/კოდით ძებნა აქვს."""
    return ctx.role == D.QC_OPERATOR and tab in ("todo", "saved")


def default_kind(ctx):
    """QC მენეჯერის ნაგულისხმევი მიმართულება (ბექა სალუქვაძე — სპორადული)."""
    prefs = ctx.user.prefs or {}
    return prefs.get("kind") if ctx.role == D.QC_MANAGER else None


KINDS = (D.SYSTEMATIC, D.SPORADIC)


def section_kind(db, list_url, after_id=None):
    """„შემდეგი ოქმის“ მიმართულება (2026-11-17): სისტემურ განყოფილებაში — სისტემური, სპორადულში — სპორადული.
    1) სიის ბმულის (back) kind=systematic|sporadic; 2) სხვა შემთხვევაში (kind=all ან არ არის) — მიმდინარე ოქმის
    მიმართულება, რომ სისტემურიდან სპორადულზე (ან პირიქით) არ გადავიდეს; 3) ოქმის გარეშე — None (ძველი ქცევა)."""
    from urllib.parse import parse_qsl, urlsplit
    k = dict(parse_qsl(urlsplit(list_url or "").query)).get("kind")
    if k in KINDS:
        return k
    if after_id:
        k = db.scalar(select(QcItem.kind).where(QcItem.id == after_id))
        if k in KINDS:
            return k
    return None


def todo_url(kind):
    return f"/qc?tab=todo&kind={kind}" if kind in KINDS else "/qc?tab=todo"


def next_returned(db, ctx, after_id, list_url="/qc?tab=returned", wrap=False):
    """„უკან მობრუნებულის“ შემდეგი დასამუშავებელი ოქმი (AWAITING_QC): იგივე წვდომა (scope.item_filter), იგივე რიგი და
    იგივე ფილტრები, რაც /qc?tab=returned სიაში (list_url-ის query — kind, ოქმი, კოდი, ზონა…). დამუშავებული ოქმი
    AWAITING_QC-ს ტოვებს, ამიტომ აღარ ბრუნდება. ბაზაში არაფერი იწერება."""
    from urllib.parse import parse_qsl, urlsplit
    p = dict(parse_qsl(urlsplit(list_url).query))
    p["kind"] = section_kind(db, list_url, after_id) or p.get("kind") or default_kind(ctx) or "all"
    f = ListFilter(ctx, p, limited=restricted_filters(ctx, "returned"))
    stmt = f.apply(select(QcItem.id).where(scope.item_filter(ctx), TABS["returned"][1](), QcItem.id != after_id))
    # წინ მოძრაობა რიგში (2026-11-18): მიმდინარე ოქმის პოზიციის შემდეგ (field_responded_at ↑ nulls last, id) — გამოტოვებული
    # ან უკვე გავლილი ოქმი თავიდან აღარ იხსნება; რიგის ბოლოს — სიაში. გადაწყვეტილების შემდეგაც და გამოტოვებისასაც.
    cur = db.execute(select(QcItem.field_responded_at, QcItem.id).where(QcItem.id == after_id)).first()         if after_id else None
    order = (QcItem.field_responded_at.asc().nulls_last(), QcItem.id)
    fwd = stmt
    if cur is not None:
        fra = QcItem.field_responded_at
        fwd = stmt.where(or_(fra > cur[0], and_(fra == cur[0], QcItem.id > cur[1]), fra.is_(None))
                         if cur[0] is not None else and_(fra.is_(None), QcItem.id > cur[1]))
    nid = db.scalar(fwd.order_by(*order).limit(1))
    # wrap (2026-11-18, გადაწყვეტილების შემდეგ): რიგის ბოლოს — დასაწყისიდან, რომ ხელით შუიდან გახსნისას წინა
    # დაუმუშავებელი არ გამოტოვდეს; დამუშავებული AWAITING_QC-ს ტოვებს, ამიტომ არც მეორდება. „გამოტოვება“ — wrap-ის გარეშე.
    if nid is None and wrap and cur is not None:
        nid = db.scalar(stmt.order_by(*order).limit(1))
    return nid


def next_dispute(db, ctx, after_id):
    """QC მენეჯერის ერთიანი ფორმის შემდეგ — შემდეგი „არ დათანხმებული“ (AWAITING_QCM), /qc/disagreements-ის რიგით
    (field_responded_at ↑ nulls last, id); დამუშავებული სიიდან გადის, ამიტომ არ მეორდება. ბაზაში არაფერი იწერება."""
    return db.scalar(select(QcItem.id).where(scope.item_filter(ctx), OR.to_decide_clause(),   # ოპერატორთან მყოფი — არა
                                             QcItem.id != after_id)
                     .order_by(QcItem.field_responded_at.asc().nulls_last(), QcItem.id).limit(1))


def returned_list_url(back):
    """დაბრუნებულის სია (ფილტრებით) back-იდან; სხვა შემთხვევაში — ნაგულისხმევი."""
    return back if back and back.startswith("/qc?") and "tab=returned" in back else "/qc?tab=returned"


def next_pending(db, ctx, after_id=None, kind=None):
    """ოპერატორის რიგის შემდეგი **გაუვლელი** ოქმი: გასავლელი (PENDING) და ჯერ არც შენახული (`review_saved` მოვლენა
    არ აქვს). შენახული ოქმი სიაში „გასავლელში“ რჩება, მაგრამ „შემდეგზე“ აღარ ბრუნდება — შენახულ ოქმებს შორის ციკლი
    არ იქმნება (2026-11-16). რიგი და წვდომა — უცვლელი (QUEUE_ORDER, scope.item_filter); ბაზაში არაფერი იწერება."""
    # NOT EXISTS (ოქმის მოვლენებში, ix_qc_events_item_id) — იგივე შედეგი, რაც NOT IN; ყველა მოვლენა აღარ იკითხება
    saved = exists().where(QcEvent.item_id == QcItem.id, QcEvent.action == "review_saved")
    stmt = select(QcItem.id).where(scope.item_filter(ctx), QcItem.state == D.PENDING, ~saved)
    kind = kind if kind in KINDS else default_kind(ctx)           # განყოფილება (section_kind) ან სიის ნაგულისხმევი
    if kind in KINDS:
        stmt = stmt.where(QcItem.kind == kind)
    if after_id:
        stmt = stmt.where(QcItem.id != after_id)
    if ctx.role == D.QC_OPERATOR:                                 # იგივე რიგი, რაც „გასავლელის“ სიაში
        ids = operator_queue_ids(db, stmt, ctx)
        return ids[0] if ids else None
    return db.scalar(stmt.order_by(*QUEUE_ORDER).limit(1))


@router.get("/qc/export.xlsx")
def qc_export(request: Request, date_from: str = "", date_to: str = "",
              ctx=Depends(require(*QC_ROLES)), db=Depends(get_db, scope="function")):
    """გავლილი (პირველად გაგზავნილი — first_sent_at) ოქმები Excel-ად. თარიღით — მითითებული პერიოდი (როგორც ადრე);
    თარიღის გარეშე — სრული შესაბამისი არჩევანი. kind=systematic|sporadic|all; source=new (ნაგულისხმევი)|legacy|all.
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
    if (date_from or "").strip() or (date_to or "").strip():         # თარიღიანი ბმული — როგორც ადრე
        d1 = day(date_from, dt.date.today())
        d2 = max(day(date_to, d1), d1)
        if (d2 - d1).days > 366:
            d2 = d1 + dt.timedelta(days=366)
        t1, t2 = dt.datetime.combine(d1, dt.time.min), dt.datetime.combine(d2, dt.time.max)
    else:                                                             # თარიღის გარეშე — სრული შესაბამისი არჩევანი
        d1 = d2 = None
        t1 = t2 = None
    states = states_from(request, EXPORT_STATES)
    verdicts = [v for v in dict.fromkeys(request.query_params.getlist("verdict")) if v in D.VERDICTS]
    vcond = QcItem.verdict.in_(verdicts) if verdicts else true()
    # სახეობა: systematic | sporadic | all (ნაგულისხმევი — all); წყარო: new (ნაგულისხმევი — პლატფორმის ახალი) | legacy | all
    kind = request.query_params.get("kind") or "all"
    kcond = QcItem.kind == kind if kind in (D.SYSTEMATIC, D.SPORADIC) else true()
    source = request.query_params.get("source") or "new"
    scond = QcItem.is_legacy.is_(True) if source == "legacy" else true() if source == "all" else \
        QcItem.is_legacy.is_not(True)
    rows = db.scalars(select(QcItem).where(scope.item_filter(ctx), QcItem.state != D.ARCHIVED,
                                           export_condition(states, t1, t2), vcond,
                                           kcond, scond)
        .options(selectinload(QcItem.codes), selectinload(QcItem.operator), selectinload(QcItem.field_manager),
                 selectinload(QcItem.people).selectinload(ItemPerson.user))
        .order_by(QcItem.first_sent_at, QcItem.id)).all()
    wb = Workbook()
    ws = wb.active
    ws.title = "გავლილი"
    # D-017 (ლუკა, 2026-12-07): „შემოწმების თარიღი“ = checked_at (სტატუსის პირველი მინიჭება, ადგილობრივი დრო, სიების ფორმატით)
    ws.append(["ოქმი", "საკადასტრო კოდი", "სახეობა", "ოპერატორი", "სტატუსი", "შემოწმების თარიღი", "ხარვეზის კოდები",
               "QC კომენტარი", "გაგზავნის დრო", "მდგომარეობა", "საველე მენეჯერი", "ამზომველი"])
    for it in rows:
        ws.append([it.protocol_number, it.cadcode, D.KIND_LABELS.get(it.kind, it.kind),
                   it.operator.full_name if it.operator else "", D.VERDICT_LABELS.get(it.verdict, it.verdict or ""),
                   it.checked_at.strftime("%d.%m.%Y %H:%M") if it.checked_at else "",
                   ", ".join(c.code for c in it.codes), it.qc_comment or "",
                   it.first_sent_at.strftime("%d.%m.%Y %H:%M") if it.first_sent_at else "",
                   D.STATE_LABELS.get(it.state, it.state) + (" — შენახული" if it.state == D.PENDING and it.draft_saved_at
                                                              else ""),
                   it.field_manager.full_name if it.field_manager else "",
                   ", ".join(it.surveyor_names)])
    for col, w in zip("ABCDEFGHIJKL", (11, 22, 11, 24, 16, 17, 18, 50, 17, 30, 24, 30)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    tag = "_".join(states[:3] + verdicts[:2] + ([kind] if kind in (D.SYSTEMATIC, D.SPORADIC) else [])
                   + ([source] if source in ("legacy", "all") else []))
    period = (f"_{d1}" + (f"_{d2}" if d2 != d1 else "")) if d1 else "_sruli"
    name = ("gavlili" if not states else "oqmebi") + period + (f"_{tag}" if tag else "") + ".xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/qc")
def qc_list(request: Request, tab: str = "todo", page: int = 1,
            ctx=Depends(require(*QC_ROLES)), db=Depends(get_db, scope="function")):
    p = dict(request.query_params)
    if "kind" not in p and default_kind(ctx):
        p["kind"] = default_kind(ctx)
    tab = tab if tab in TABS else "todo"
    pool_ctx = {}
    if tab == "todo" and not request.headers.get("hx-request"):     # T-044 §5 — სიის აგებამდე, ≤ 2 წმ; View As → არა
        from .pool import list_context
        pool_ctx = list_context(db, ctx, request)
    limited = restricted_filters(ctx, tab)
    own = scope.item_filter(ctx)
    f = ListFilter(ctx, p, limited=limited, show_status=tab not in ("todo", "saved"),
                   per=per_page(request, ctx))                      # T-068a: 5–25, დამახსოვრებით
    stmt = f.apply(select(QcItem).where(own, tab_clause(tab, ctx)))
    # გასავლელში: draft=saved|unsaved (შენახული / შეუნახავი). „გაგზავნილში“ და „ყველაში“ — რამდენიმე სტატუსი
    # (state=…&state=…; გაგზავნილში — მისი 4 მდგომარეობიდან, მაგ. awaiting_qcm = „არ ვეთანხმები“; ყველაში — EXPORT_STATES).
    if "draft" not in p and p.get("saved") in ("1", "0"):          # UI-ის alias: saved=1 / saved=0
        p["draft"] = "saved" if p["saved"] == "1" else "unsaved"
    draft = p.get("draft") if tab == "todo" and p.get("draft") in DRAFT_FILTERS else ""
    if draft:
        stmt = stmt.where(DRAFT_FILTERS[draft]())
    states = states_from(request, SENT_STATES if tab == "sent" else EXPORT_STATES if tab == "all" else ())
    if states:
        from sqlalchemy import or_
        stmt = stmt.where(or_(*[state_condition(s_) for s_ in states]))
        p["state"] = states                                   # pagination / ბმულები — ყველა მნიშვნელობით (qs, doseq)
    else:
        p.pop("state", None)
    sub_state = states[0] if tab == "sent" and len(states) == 1 else ""    # ძველი context (ერთი მნიშვნელობა)
    stmt = stmt.options(selectinload(QcItem.field_manager), selectinload(QcItem.operator),   # T-068a: codes — აღარ
                        selectinload(QcItem.people).selectinload(ItemPerson.user))
    operator_queue = tab == "todo" and ctx.role == D.QC_OPERATOR
    if operator_queue:
        pass                                                      # რიგი — paginate_operator_queue (ბლოკებით)
    elif tab in ("todo", "saved"):
        stmt = stmt.order_by(*QUEUE_ORDER)
    elif tab in ("returned", "disputed"):
        stmt = stmt.order_by(QcItem.field_responded_at.asc().nulls_last(), QcItem.id)
    else:
        stmt = stmt.order_by(QcItem.updated_at.desc(), QcItem.id.desc())
    rows, total, page, pages = (paginate_operator_queue(db, stmt, page, f.per, ctx) if operator_queue
                                else paginate_items(db, stmt, page, f.per, ctx=ctx))
    mark_rows(db, rows)                                           # T-063: row.disputed / at_operator / has_manager_note
    surveyor_cols.mark(rows, ctx)                                 # T-068a: row.surveyor1 / surveyor2 / surveyors_extra

    tpl = "qc/_table.html" if request.headers.get("hx-request") else "qc/list.html"
    if tpl == "qc/_table.html":
        # ⚡ T-036: HTMX-ის პასუხი მხოლოდ ცხრილს ხატავს (qc/_table.html, OOB swap არ არის) — ჩანართების მრიცხველები,
        #    ჩამოსაშლელები და ოპერატორის დღის რაოდენობა მას არ სჭირდება (2 + 3 SQL მთელ qc_items-ზე).
        return render(request, ctx, tpl, active="qc", rows=rows, total=total, page=page, pages=pages,
                      tab=tab, tabs=TABS, p=p, qs=lambda **o: qs(p, **o), draft=draft, sub_state=sub_state,
                      states=states, flt=f.context(db, None, names=False), limited=limited)
    kind_cond = QcItem.kind == p["kind"] if p.get("kind") in (D.SYSTEMATIC, D.SPORADIC) else true()
    vals = CC.one(db, ctx, select(*[func.sum(case((tab_clause(t, ctx), 1), else_=0)) for t in TABS])   # T-061: ქეში
                  .where(own, kind_cond))
    counts = {t: (v or 0) for t, v in zip(TABS, vals)}
    sub = CC.one(db, ctx, select(*[func.sum(case((state_condition(s_), 1), else_=0)) for s_ in EXPORT_STATES])
                 .where(own, kind_cond))
    counts["states"] = {s_: (v or 0) for s_, v in zip(EXPORT_STATES, sub)}       # „ყველას“ ჩიპები (სულ = counts.all)
    counts["unsaved"] = counts["states"]["pending_unsaved"]
    counts["sent_states"] = {s_: counts["states"][s_] for s_ in SENT_STATES}
    flt = f.context(db, select(QcItem).where(own))
    # ძველი context — მიმდინარე შაბლონებისთვის, T-012 ბ-მდე
    operators = flt["operators"] if ctx.role in (D.QC_MANAGER, D.ADMIN) else []
    daily = S.operator_daily(db, ctx.user.id) if ctx.role == D.QC_OPERATOR else None
    return render(request, ctx, tpl, active="qc", rows=rows, total=total, page=page, pages=pages,
                  tab=tab, tabs=TABS, p=p, counts=counts, operators=operators, managers=flt["managers"],
                  limited=limited, daily=daily, flt=flt, qs=lambda **o: qs(p, **o), draft=draft,
                  sub_state=sub_state, sent_states=SENT_STATES, states=states, state_labels=EXPORT_STATES,
                  today_iso=__import__("datetime").date.today().isoformat(), **pool_ctx)


@router.get("/qc/next")
def qc_next(request: Request, after: int = 0, kind: str = "", ctx=Depends(require(*QC_ROLES)), db=Depends(get_db, scope="function")):
    """kind=systematic|sporadic — განყოფილება; მის გარეშე — `after` ოქმის მიმართულება, ან სიის ნაგულისხმევი."""
    from urllib.parse import quote
    k = kind if kind in KINDS else section_kind(db, "", after or None)
    nid = next_pending(db, ctx, after or None, k)
    lst = todo_url(k)
    if nid is None:
        where = {D.SYSTEMATIC: " სისტემურ განყოფილებაში", D.SPORADIC: " სპორადულ განყოფილებაში"}.get(k, "")
        return redirect(lst, ok=f"გაუვლელი ოქმი{where} აღარ დარჩა. შენახული ოქმები ჩანს „გასავლელში“.")
    return redirect(f"/items/{nid}?back={quote(lst, safe='')}&queue=1")


@router.get("/qc/returned/next")
def returned_next(request: Request, after: int = 0, back: str = "", ctx=Depends(require(*QC_ROLES)),
                  db=Depends(get_db, scope="function")):
    """დაბრუნებული პასუხის გადამოწმება: შემდეგი ოქმი **გადაწყვეტილების გარეშე** (2026-11-18). ოქმი არ იცვლება — მხოლოდ
    ნავიგაცია რიგით წინ (next_returned); წვდომა — scope.item_filter. გასავლელის „გამოტოვების აკრძალვა“ უცვლელია."""
    from urllib.parse import quote
    from ..security import safe_path
    lst = returned_list_url(safe_path(back, "/qc?tab=returned"))
    nid = next_returned(db, ctx, after or None, lst)
    if nid is None:
        return redirect(lst, ok="რიგში შემდეგი დაბრუნებული ოქმი აღარ არის. გამოტოვებული ოქმები სიაში რჩება.")
    return redirect(f"/items/{nid}?back={quote(lst, safe='')}")


@router.get("/qc/disputes")
def disputes_old():
    return redirect("/qc/disagreements")


# T-064: QC მენეჯრის „არ დათანხმებულების“ ქვე-ჩანართები (გასაღები → წარწერა; ნაგულისხმევი — review)
QCM_SUBS = {"review": "გადასამოწმებელი", "operator": "ოპერატორთან", "all": "ყველა"}
# T-067: QC ოპერატორის ქვე-ჩანართები (ნაგულისხმევი — todo)
OP_SUBS = {"todo": "გასავლელი", "all": "ყველა"}


def op_todo_clause():
    """T-067: QC ოპერატორის „გასავლელი“ არ დათანხმებული — ოპერატორის ეტაპზე ჯერ გადაუწყვეტელი „არ ვეთანხმები“
    (dispute_operator.at_operator_clause) ან QC მენეჯერის ძველი დაბრუნება (operator_return.returned_clause).
    ოპერატორის გადაწყვეტილების („ხარვეზი რჩება“ / „ველი მართალია“) შემდეგ ოქმი აქ აღარ ითვლება."""
    return or_(DO.at_operator_clause(), OR.returned_clause())


def op_all_clause():
    """T-067d (ლუკა, 2026-12-03): ოპერატორის „ყველა“ — მხოლოდ აქტიური ოქმები: AWAITING_QCM — ოპერატორს ჯერ არ უპასუხია
    (todo) ან „ხარვეზი რჩება“ QC მენეჯერის საბოლოო გადაწყვეტილებას ელოდება. დახურული (მაგ. „ველი მართალია“ → CLOSED)
    და მენეჯერის მიერ ველზე გაგზავნილი — არა. საკუთრება — scope.item_filter (უცვლელი)."""
    return QcItem.state == D.AWAITING_QCM


DISPUTES_URL = "/qc/disagreements"


def dispute_subs(ctx, p):
    """„არ დათანხმებულების“ ქვე-ჩანართი (p["sub"] ნორმალიზდება) და ყველა ქვე-ჩანართის პირობა.
    T-064 (ლუკა, 2026-12-02) — QC მენეჯერი / ადმინი: review „გადასამოწმებელი“ (ნაგულისხმევი: ოპერატორმა „ხარვეზი რჩება“
    დატოვა ან fallback — OR.to_decide_clause), operator „ოპერატორთან“ (ოპერატორს ჯერ არ უპასუხია, in-flight დაბრუნებულის
    ჩათვლით — OR.waiting_operator_clause), all „ყველა“.
    T-067 (სალომე, 2026-12-03) — QC ოპერატორი: todo „გასავლელი“ (ნაგულისხმევი: ჯერ მისი გადასაწყვეტი — op_todo_clause),
    all „ყველა“ (სანახავად, გადაწყვეტილის ჩათვლით); sub=returned — QC მენეჯერის ძველი (in-flight) დაბრუნება."""
    if ctx.role in (D.QC_MANAGER, D.ADMIN):
        sub = p.get("sub") if p.get("sub") in QCM_SUBS else "review"
        conds = {"review": OR.to_decide_clause(), "operator": OR.waiting_operator_clause(), "all": true()}
    else:
        sub = p.get("sub") if p.get("sub") in (*OP_SUBS, "returned") else "todo"
        conds = {"todo": op_todo_clause(), "all": true(), "returned": OR.returned_clause()}
    p["sub"] = sub
    return sub, conds


def dispute_where(ctx):
    """სიის საწყისი პირობა (ქვე-ჩანართამდე): QC მენეჯერი / ადმინი — AWAITING_QCM; ოპერატორი — op_all_clause (T-067d:
    მხოლოდ აქტიური = AWAITING_QCM; todo / returned — მისი ქვესიმრავლე). საკუთრება — scope.item_filter."""
    return and_(scope.item_filter(ctx),
                QcItem.state == D.AWAITING_QCM if ctx.role in (D.QC_MANAGER, D.ADMIN) else op_all_clause())


def dispute_base(ctx):
    return select(QcItem).where(dispute_where(ctx))


def dispute_group(ctx):
    """T-063b: QC მენეჯერს — ჯერ მისი გადასაწყვეტი, შემდეგ ოპერატორთან მყოფი; T-067: ოპერატორს — ჯერ მისი გადასაწყვეტი."""
    if ctx.role in (D.QC_MANAGER, D.ADMIN):
        return case((OR.waiting_operator_clause(), 1), else_=0)
    return case((op_todo_clause(), 0), else_=1)


def dispute_order(ctx):
    """სიის რიგი (იგივე სიაშიც და „შემდეგ ოქმშიც“, T-068a R13): ჯგუფი, field_responded_at ↑ (nulls last), id."""
    return (dispute_group(ctx), QcItem.field_responded_at.asc().nulls_last(), QcItem.id)


def dispute_params(ctx, p):
    if "kind" not in p and default_kind(ctx):
        p["kind"] = default_kind(ctx)
    return p


def dispute_list_url(p, page=None):
    """სიის მისამართი მთელი მდგომარეობით (ქვე-ჩანართი, ფილტრები, per, გვერდი) — ოქმის ბმულის back-ისთვის."""
    q = qs(p, page=page) if page and page > 1 else qs({k: v for k, v in p.items() if k != "page"})
    return f"{DISPUTES_URL}?{q}" if q else DISPUTES_URL


def _dispute_list(db, ctx, back, per=None):
    """`back`-ის სიის მდგომარეობა (ქვე-ჩანართი, ფილტრები, kind, per) და მისი სტრიქონები (id, ჯგუფი, field_responded_at)
    **იმავე query-ით / რიგით**, რაც /qc/disagreements-ში. back სხვა სიაა ან როლი არ შეესაბამება → None."""
    from urllib.parse import parse_qsl, urlsplit
    u = urlsplit(back or "")
    if u.path != DISPUTES_URL or ctx.role not in (D.QC_MANAGER, D.ADMIN, D.QC_OPERATOR):
        return None
    p = dispute_params(ctx, dict(parse_qsl(u.query)))
    sub, conds = dispute_subs(ctx, p)
    f = ListFilter(ctx, p, per=p.get("per") or per)
    grp, fra = dispute_group(ctx), QcItem.field_responded_at
    q = f.apply(select(QcItem.id, grp, fra).where(dispute_where(ctx), conds[sub]))
    return p, f.per, db.execute(q.order_by(*dispute_order(ctx))).all()


def dispute_back_url(db, ctx, back):
    """T-068c: სიის დადასტურებული მისამართი (ქვე-ჩანართი / ფილტრები / kind / per; გვერდის გარეშე) ან None."""
    st = _dispute_list(db, ctx, back)
    return dispute_list_url(st[0]) if st else None


def dispute_successors(db, ctx, item_id, back, per=None):
    """T-068c: გადაწყვეტილებამდე — ოქმის შემდეგი სტრიქონების id-ები სიის რიგით (ზუსტი „ანკერი“). ოქმი სიაში არ არის → None."""
    st = _dispute_list(db, ctx, back, per)
    if st is None:
        return None
    ids = [r[0] for r in st[2]]
    return ids[ids.index(item_id) + 1:] if item_id in ids else None


def next_dispute_in_list(db, ctx, item_id, back, per=None, after=None):
    """T-068a R13: „შემდეგი ოქმი“ არ დათანხმებულის გვერდზე — `back`-ის სიის მდგომარეობით (ქვე-ჩანართი, ფილტრები, kind)
    და **იმავე query-ით / რიგით**, რაც /qc/disagreements-ში (dispute_subs / ListFilter / dispute_order, scope.item_filter).
    გვერდის საზღვარი — უბრალოდ შემდეგი სტრიქონი (back-ის page — შემდეგი ოქმის გვერდით). → (id, back) ან None.
    `after` (T-068c) — გადაწყვეტილებამდე აღებული მომდევნოები (dispute_successors): პირველი, ვინც ახლაც სიაშია.
    `after`-ის გარეშე და ოქმი სიიდან გავიდა → პირველი, ვინც რიგში მის შემდეგაა; ჯგუფი — სიის ერთადერთი ჯგუფი (მაგ.
    QC მენეჯერის „ოპერატორთან“ = 1), შერეულ სიაში — 0 (სამუშაო). მხოლოდ კითხვა."""
    st = _dispute_list(db, ctx, back, per)
    if st is None:
        return None
    p, per, rows = st
    ids = [r[0] for r in rows]
    pos = {i: n for n, i in enumerate(ids)}
    if after is not None:
        n = next((pos[i] for i in after if i in pos), None)
        return (ids[n], dispute_list_url(p, n // per + 1)) if n is not None else None

    def key(g, at, i):                                   # ORDER BY g, fra ASC NULLS LAST, id
        return (g, at is None, at or dt.datetime.min, i)
    if item_id in pos:
        n = pos[item_id] + 1
    else:
        groups = {r[1] for r in rows}
        g0 = groups.pop() if len(groups) == 1 else 0
        cur = db.scalar(select(QcItem.field_responded_at).where(QcItem.id == item_id))
        k0 = key(g0, cur, item_id)
        n = next((j for j, r in enumerate(rows) if key(*r[1:], r[0]) > k0), len(rows))
    if n >= len(ids):
        return None
    return ids[n], dispute_list_url(p, n // per + 1)


@router.get("/qc/disagreements")
def disagreements(request: Request, page: int = 1, ctx=Depends(require(D.QC_MANAGER, D.ADMIN, D.QC_OPERATOR)),
                  db=Depends(get_db, scope="function")):
    """არ დათანხმებულები: ველმა „არ ვეთანხმები" გასცა და საველე მენეჯერმა დაადასტურა. QC ოპერატორი — მხოლოდ საკუთარი
    (scope.item_filter), ნახვით; გადაწყვეტა მხოლოდ QC მენეჯერისაა (available_actions)."""
    p = dispute_params(ctx, dict(request.query_params))
    base = dispute_base(ctx)
    qcm = ctx.role in (D.QC_MANAGER, D.ADMIN)
    sub, conds = dispute_subs(ctx, p)
    f0 = ListFilter(ctx, p)
    counts = {k: db.scalar(select(func.count()).select_from(f0.apply(base.where(c)).subquery())) or 0
              for k, c in conds.items()}
    base = base.where(conds[sub])
    if qcm:                         # რაოდენობა (მენიუ / მთავარი / ჩიპი) — მხოლოდ review
        count_base = select(QcItem).where(scope.item_filter(ctx), OR.to_decide_clause())
        extra = {"sub": sub, "subs": QCM_SUBS, "sub_counts": counts, "decide_total": counts["review"],
                 "at_operator_total": counts["operator"]}
    else:
        count_base = base
        extra = {"sub": sub, "op_subs": OP_SUBS, "op_sub_counts": {k: counts[k] for k in OP_SUBS},
                 "decide_total": counts["todo"], "returned_total": counts["returned"]}
    f = ListFilter(ctx, p, per=per_page(request, ctx))           # T-068a: 5–25, დამახსოვრებით
    stmt = f.apply(base).options(selectinload(QcItem.operator), selectinload(QcItem.field_manager),  # codes — აღარ
                                 selectinload(QcItem.people).selectinload(ItemPerson.user))
    stmt = stmt.order_by(*dispute_order(ctx))
    rows, total, page, pages = paginate_items(db, stmt, page, f.per)
    mark_rows(db, rows)                                           # T-063
    surveyor_cols.mark(rows, ctx)                                 # T-068a
    kinds = count_base.subquery()                             # ჩანართების რიცხვები (QC მენეჯერი — მხოლოდ გადასაწყვეტი)
    by_kind = dict(db.execute(select(kinds.c.kind, func.count()).group_by(kinds.c.kind)).all())
    flt = f.context(db, base)
    # „ოპერატორთანაა“ / „ხელახლა გასავლელი“ — მხოლოდ ის, რაც ნამდვილად ოპერატორთანაა (აქტიური QC ოპერატორი).
    # T-067: ოპერატორს „ხელახლა გასავლელი“ — მხოლოდ QC მენეჯერის დაბრუნება (საწყისი „არ ვეთანხმები“ — row.at_operator)
    # T-067b (UI review): სტრიქონის ნიშანი = იგივე clause, რაც რიცხვსა (returned_total), ?sub=returned-სა და badge-ში
    rid_clause = OR.waiting_operator_clause() if qcm else OR.returned_clause()
    returned_ids = set(db.scalars(select(QcItem.id).where(QcItem.id.in_([r.id for r in rows]),
                                                          rid_clause))) if rows else set()
    # T-068a R13: ოქმის ბმულის back — სიის სრული მდგომარეობით (UI: `/items/<id>?back={{ list_back|urlencode }}`)
    list_back = dispute_list_url(p, page)
    return render(request, ctx, "qc/disputes.html", active="disputes", rows=rows, total=total,
                  page=page, pages=pages, p=p, operators=flt["operators"], by_kind=by_kind,
                  flt=flt, qs=lambda **o: qs(p, **o), returned_ids=returned_ids, list_back=list_back, **extra)


@router.get("/api/qc/returned-to-operator/count")
def returned_to_operator_count(ctx=Depends(require(D.QC_OPERATOR)), db=Depends(get_db, scope="function")):
    """QC ოპერატორის მენიუს badge: მისთვის დაბრუნებული, ჯერ დაუსრულებელი ოქმები (მიმდინარე მდგომარეობით)."""
    return {"returned": OR.returned_count(db, ctx)}


@router.get("/qc/my-comments")
def my_comments(request: Request, cat: str = "", page: int = 1, ctx=Depends(require(D.QC_MANAGER, D.ADMIN)),
                db=Depends(get_db, scope="function")):
    """QC მენეჯერის „ჩემი კომენტარები“ — სრული ისტორია ყველა ოქმიდან, გვერდებად (services/qc_notes.qcm_page).
    მხოლოდ კითხვა; ადრესატის ფილტრი — მოვლენის სახეობით."""
    data = qc_notes.qcm_page(db, ctx, cat or None, page)
    p = {"cat": data["cat"] or ""}
    return render(request, ctx, "qc/my_comments.html", active="mycomments", **data, qs=lambda **o: qs(p, **o))


@router.get("/qc/requests")
def verdict_requests(request: Request, ctx=Depends(require(D.QC_MANAGER, D.ADMIN)),
                     db=Depends(get_db, scope="function")):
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
            ctx=Depends(require(D.COORDINATOR, D.QC_MANAGER, D.ADMIN)), db=Depends(get_db, scope="function")):
    """კოორდინატორი: კონტროლის გავლილი ოქმები — მხოლოდ ნახვით (რედაქტირების უფლება არ აქვს)."""
    p = dict(request.query_params)
    base = scope.items_query(ctx).where(QcItem.first_sent_at.is_not(None))
    f = ListFilter(ctx, p, per=per_page(request, ctx))           # T-068a: 5–25, დამახსოვრებით
    stmt = f.apply(base).options(selectinload(QcItem.field_manager), selectinload(QcItem.operator),  # codes — აღარ
                                 selectinload(QcItem.people).selectinload(ItemPerson.user))
    stmt = stmt.order_by(QcItem.first_sent_at.desc(), QcItem.id.desc())
    rows, total, page, pages = paginate_items(db, stmt, page, f.per, ctx=ctx)
    mark_rows(db, rows)                                           # T-070 #A1: row.with_operator (სტატუსის წარწერა)
    surveyor_cols.mark(rows, ctx)                                 # T-068a
    flt = f.context(db, base)
    return render(request, ctx, "qc/checked.html", active="checked", rows=rows, total=total,
                  page=page, pages=pages, tab="checked", p=p, operators=flt["operators"],
                  managers=flt["managers"], list_url="/checked", flt=flt, qs=lambda **o: qs(p, **o))
