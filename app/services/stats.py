# -*- coding: utf-8 -*-
"""
სტატისტიკა — **ერთი წყარო, ერთი განმარტება ყველა როლისთვის**.

ყოველი რიცხვი ერთსა და იმავე ფუნქციებით ითვლება; როლი მხოლოდ იმას ცვლის,
**რომელი ჩანაწერები** შედის (`scope.item_filter`). ამიტომ ოპერატორის,
მენეჯერისა და კოორდინატორის ციფრები ერთმანეთს ვერ დაშორდება.

მეტრიკების ლექსიკონი (docs/ARCHITECTURE.md-შიც):
  შემოწმებული   — სტატუსი გაგზავნილია (D = `checked_at` — პირველი გაგზავნა, ფილტრის თარიღი)
  დადებითი      — დადებითი (დაზუსტება **არ** ითვლება — ის კითხვაა, სტატუსი პასუხის შემდეგ ენიჭება)
  დაზუსტებაში   — კითხვა გაგზავნილია, საბოლოო სტატუსი ჯერ არ არის
  უარყოფითი გადაწყვეტილებების % (defect_rate) — უარყოფითი ÷ შემოწმებული („ხარვეზი %“ არ არის, 2026-11-17)
  კრიტიკული %   — უარყოფითი, რომელსაც ≥1 კრიტიკული კოდი აქვს ÷ შემოწმებული
  გასწორდა      — დახურული „გასწორდა"-თი (M) ÷ უარყოფითი
  ველზე ღია     — ველის, მენეჯერის ან QC მენეჯერის მხარეს მყოფი
  პასუხის დრო   — გაგზავნიდან ველის პასუხამდე (ძველ მონაცემზე — მიახლოებით)
  ამზომველი     — ოქმის ყველა ამზომველი იღებს შემთხვევას; მენეჯერები ამ სიაში არ შედიან
  მენეჯერი      — ოქმი ყველა მიკუთვნებულ მენეჯერს ეთვლება (სხვადასხვა გუნდის ამზომველები)
  გავლილი       — ოპერატორის სამუშაო: პირველი გაგზავნა (დაზუსტების კითხვაც) — `first_sent_at`
  ველის პასუხის გადამოწმება — ველიდან დაბრუნებულ პასუხზე QC ოპერატორის **ქმედება** (`qc_events`):
                  დადასტურება (`qc_confirmed`), ხელახლა დაბრუნება (`qc_returned`), დაზუსტების რეალური
                  გადაწყვეტა (`clarification_resolved`; `clarify_again` — ახალი კითხვაა, არ ითვლება). ითვლება მოვლენა (ყოველი ციკლი ცალკე),
                  შემსრულებელს და მოვლენის თარიღს ეკუთვნის. ნახვა/განაწილება არ ითვლება. „გავლილს“ არ ემატება.
  ოპერატორის შეცდომა / QC მენეჯერის შეფასება / ცრუ გასწორება — მხოლოდ შეზღუდულ ნაწილში
"""
import datetime as dt
from contextvars import ContextVar
import functools
import json
import statistics
from collections import defaultdict
from pathlib import Path

from sqlalchemy import BigInteger, MetaData, and_, case, cast, exists, func, or_, select
from sqlalchemy.orm import aliased

from .. import domain as D
from .. import scope
from ..models import DefectCode, ItemPerson, QcEvent, QcItem, QcItemCode, QcReview, Team, User, UserRole
from . import code_decisions as CD
from . import listfilter as LF

FIELD_OPEN = (D.AWAITING_FIELD, D.AWAITING_MANAGER, D.RETURNED_TO_MANAGER, D.AWAITING_QCM)
# ველის პასუხის გადამოწმება — workflow-ის მოვლენები (ერთი მოვლენა = ერთი გადამოწმება)
RECHECK_CONFIRM, RECHECK_RETURN = ("qc_confirmed",), ("qc_returned",)
RECHECK_CLARIFY = ("clarification_resolved",)      # რეალური გადაწყვეტა; „დამატებითი კითხვა“ არ ითვლება
RECHECK_NO_FIX = ("qc_closed_no_fix",)           # დაიხურა გამოსწორების გარეშე (2026-11-19) — ცალკე, „გასწორდა“ არა
RECHECK_ACTIONS = RECHECK_CONFIRM + RECHECK_RETURN + RECHECK_CLARIFY + RECHECK_NO_FIX
snapshot_cutoff = ContextVar("stats_snapshot_cutoff", default=None)

_live = MetaData()
_live_item = aliased(QcItem, QcItem.__table__.to_metadata(_live, schema="public").alias("live_stats_item"),
                     adapt_on_names=True)
_live_people = aliased(ItemPerson, ItemPerson.__table__.to_metadata(_live, schema="public").alias("live_stats_people"),
                       adapt_on_names=True)


def _recheck_q(*where):
    """QC ოპერატორის მიერ შესრულებული გადამოწმების მოვლენები (ძველი ცხრილის მოვლენები აქ არ ხვდება)."""
    return (select(QcEvent.actor_id, QcEvent.action, func.count(QcEvent.id))
            .where(QcEvent.action.in_(RECHECK_ACTIONS), QcEvent.actor_role == D.QC_OPERATOR, *where)
            .group_by(QcEvent.actor_id, QcEvent.action))


def operator_ids(f):
    """The same UI selection is applied to the actor/owner appropriate to each metric."""
    if f.get("operators"):
        return set(f["operators"])
    op = str(f.get("operator") or "")
    return {int(op)} if op.isdigit() else set()


def event_item_conditions(db, ctx, f):
    return conditions(ctx, {**f, "date_from": "", "date_to": "", "operator": "", "operators": []},
                      checked_only=False, db=db)


def rechecks_by_operator(db, item_cond=None, date_from=None, date_to=None, selected=None) -> dict:
    """{operator_id: {"rechecked", "confirmed", "returned", "clarified"}} — მოვლენის თარიღით."""
    where = []
    if date_from:
        where.append(QcEvent.at >= date_from)
    if date_to:
        where.append(QcEvent.at <= date_to)
    q = _recheck_q(*where)
    if item_cond is not None:
        q = q.join(QcItem, QcItem.id == QcEvent.item_id).where(item_cond)
    out = defaultdict(lambda: {"rechecked": 0, "confirmed": 0, "returned": 0, "clarified": 0, "closed_no_fix": 0})
    for uid, action, n in db.execute(q):
        d = out[uid]
        d["rechecked"] += n
        d["confirmed" if action in RECHECK_CONFIRM else "returned" if action in RECHECK_RETURN else
          "closed_no_fix" if action in RECHECK_NO_FIX else "clarified"] += n
    # QC გადაწყვეტილების შეცვლა (services/decision_change): დადასტურება / დაბრუნება — მიმდინარე შედეგით; გადამოწმების
    # რაოდენობა უცვლელია (არ ორმაგდება); შეცვლები — ცალკე (`changed`). ფუნქცია გამორთულია → არაფერი იცვლება.
    from . import decision_change
    for uid, adj in decision_change.changed_by_operator(db, item_cond, date_from, date_to).items():
        d = out[uid]
        d["confirmed"] += adj["confirmed"]
        d["returned"] += adj["returned"]
        d["closed_no_fix"] = d.get("closed_no_fix", 0) + adj.get("closed_no_fix", 0)
        d["changed"] = d.get("changed", 0) + adj["changed"]
    return {uid: value for uid, value in out.items() if not selected or uid in selected}


def parse_filters(q) -> dict:
    g = lambda k: (q.get(k) or "").strip()
    f = {k: g(k) for k in ("date_from", "date_to", "kind", "operator", "manager", "surveyor",
                           "zone", "verdict", "code", "cad", "protocol", "group", "severity", "source", "state",
                           "qc_error")}
    ops = q.getlist("operator") if hasattr(q, "getlist") else []
    # რამდენიმე ოპერატორი (operator=1&operator=2, 2026-11-17); ერთი — როგორც ადრე (`operator`)
    f["operators"] = [int(x) for x in dict.fromkeys(ops) if str(x).strip().isdigit()] if len(ops) > 1 else []
    if f["state"] not in D.STATES:                      # ოქმის მიმდინარე მდგომარეობა (2026-11-17); არასწორი → ფილტრის გარეშე
        f["state"] = ""
    if f["source"] not in SOURCES:
        f["source"] = SOURCE_ALL
    if f["qc_error"] not in ("yes", "no"):              # დადასტურებული QC შეცდომა (qc_error_clause); სხვა → ფილტრის გარეშე
        f["qc_error"] = ""
    return f


def _original_assignment():
    # Import/older records have an assigned operator rather than a sent event.
    # The oldest recorded reassignment preserves the prior operator, even if unknown.
    ev = aliased(QcEvent)
    before = select(func.coalesce(ev.data["from"].as_integer(), 0)).where(
        ev.item_id == QcItem.id, ev.action == "reassigned").order_by(ev.id).limit(1).correlate(QcItem)
    return func.coalesce(before.scalar_subquery(), QcItem.operator_id)


def _work_operator(checked):
    ev = aliased(QcEvent)
    actions = ev.action == "sent"
    if checked:
        actions = or_(and_(ev.action.in_(("sent", "clarification_resolved", "verdict_changed",
                                        "verdict_change_approved")), ev.data["verdict"].as_string().in_(D.FINAL_VERDICTS)),
                      ev.action.in_(("qcm_field_right", "qcm_both_right", "operator_dispute_field_right")))
    first = (select(case((ev.actor_role == D.QC_OPERATOR, func.coalesce(ev.actor_id, 0)), else_=0))
             .where(ev.item_id == QcItem.id, actions).order_by(ev.id).limit(1).correlate(QcItem).scalar_subquery())
    # Excel's D value already had its own operator before subsequent platform activity.
    stamp = QcItem.checked_at if checked else QcItem.first_sent_at
    actor = case((legacy_calendar(stamp), None), else_=first)
    return func.nullif(func.coalesce(actor, _original_assignment()), 0)


def sender_operator():
    return _work_operator(checked=False)


def checked_operator():
    return _work_operator(checked=True)


def qc_error_clause(db):
    """დადასტურებული QC ოპერატორის შეცდომა ოქმზე (2026-11-18, სალომე) — მხოლოდ პლატფორმის მონაცემით, ერთხელ ოქმზე:
      • QC მენეჯერმა ველი გაამართლა: qc_items.qc_error (qcm_field_right — ყველა კოდი უარყოფილი);
      • ნაწილობრივი: QC მენეჯერმა ზოგი კოდი უარყო (code_decisions.partial_error_items);
      • QC მენეჯერის შეფასება (qc_reviews, source = manual): „არასწორი ხარვეზი“ — ნებისმიერ ოქმზე;
        „გამორჩენილი ხარვეზი“ — ოქმზე, რომლის პირველი სტატუსი (original_verdict) დადებითი იყო.
    ძველი Excel-ის TYPE-დან შემოტანილი შეფასება (source = legacy) არ ითვლება. დავის მოლოდინი / „ხარვეზი რჩება“ /
    „ორივე მართალია“ — არა (qc_error იწერება მხოლოდ საბოლოო „ველი მართალია“-ზე)."""
    from sqlalchemy import String, cast, or_
    rv = aliased(QcReview)                     # alias — გარე მოთხოვნაში qc_reviews შეიძლება უკვე join-ით იყოს
    marks = cast(rv.marks, String)

    def review(mark):
        return exists().where(rv.item_id == QcItem.id, rv.source == "manual", marks.like(f'%"{mark}"%'))
    partial = CD.partial_error_items(db) if db is not None else set()
    return or_(QcItem.qc_error.is_(True), QcItem.id.in_(partial or [-1]), review(D.MARK_WRONG),
               and_(review(D.MARK_MISSED), QcItem.original_verdict == D.POSITIVE))


def legacy_error_clause():
    """ისტორიული (ძველი ცხრილი / Excel) ოქმის QC ოპერატორის შეცდომა (სალომე, 2026-11-19): ველმა „არ ვეთანხმები“ და
    საბოლოო სტატუსი „დადებითი“ — ერთად. ფურცლის სხვა სვეტები (TYPE და სხვ.) აქ არ ითვლება."""
    return and_(QcItem.is_legacy.is_(True), QcItem.field_response == D.R_DISAGREE, QcItem.verdict == D.POSITIVE)


def operator_error_clause(db):
    """QC ოპერატორის შეცდომა ოქმზე — **ერთხელ ოქმზე** (OR, ორმაგი დათვლის გარეშე): ისტორიული წესი
    (legacy_error_clause) ან QC მენეჯერის დადასტურებული შეცდომა (qc_error_clause). მოთხოვნილი, დაუმტკიცებელი
    ცვლილება არ ითვლება. % = ეს ÷ შემოწმებული (checked_at) იმავე ოპერატორზე."""
    from sqlalchemy import or_
    return or_(legacy_error_clause(), qc_error_clause(db))


# წყარო: ყველა (ნაგულისხმევი), მხოლოდ პლატფორმის, ან მხოლოდ ისტორიული ოქმები.
SOURCE_NEW, SOURCE_LEGACY, SOURCE_ALL = "new", "legacy", "all"
SOURCES = (SOURCE_NEW, SOURCE_LEGACY, SOURCE_ALL)


def _date(s, end=False):
    """ფილტრის დღე → საზღვარი შენახვის სემანტიკით. დღე = თბილისის 00:00–24:00 (Asia/Tbilisi); naive დრო ინახება
    სერვერის ლოკალური საათით (Render — UTC), ამიტომ საზღვარი იმავე ლოკალურ naive დროში გადაიყვანება.
    დასაწყისი: `>=` თბილისის 00:00; დასასრული: `<=` შემდეგი დღის თბილისის 00:00 − 1 μs (ჩათვლით, გადაფარვის გარეშე)."""
    try:
        d = dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    t = dt.datetime.combine(d + dt.timedelta(days=1) if end else d, dt.time.min, tzinfo=TBILISI)
    local = t.astimezone(LOCAL_TZ) if LOCAL_TZ is not None else t.astimezone()
    return local.replace(tzinfo=None) - (dt.timedelta(microseconds=1) if end else dt.timedelta(0))


def legacy_calendar(stamp):
    """Imported Excel D is a Tbilisi wall-clock value; native events use the server clock."""
    ev = aliased(QcEvent)
    return and_(QcItem.is_legacy.is_(True), exists(select(ev.id).where(
        ev.item_id == QcItem.id, ev.action == "legacy_import", ev.at == stamp,
        ev.data["date_unknown"].as_boolean().is_not(True)).correlate(QcItem)))


def work_day(ts, excel_clock=False):
    return ts.date() if excel_clock else tbilisi_date(ts)


def work_date_conditions(stamp, f):
    lo, hi = _day(f.get("date_from")), _day(f.get("date_to"))
    clauses = []
    for day, end in ((lo, False), (hi, True)):
        if day is not None:
            wall = dt.datetime.combine(day, dt.time.max if end else dt.time.min)
            local = _date(day.isoformat(), end=end)
            compare = stamp.__le__ if end else stamp.__ge__
            if wall == local:
                clauses.append(compare(local))
                continue
            narrow, broad = sorted((wall, local), reverse=not end)
            clauses.extend((compare(broad), case((compare(narrow), True),
                                                (legacy_calendar(stamp), compare(wall)), else_=compare(local))))
    return clauses


def _sent_for_operator():
    """Include genuine sends and exclude timestamps added solely to allow a historical return."""
    return and_(QcItem.first_sent_at.is_not(None),
                QcItem.legacy_extra["first_sent_at_from_legacy_return"].as_boolean().is_not(True))


def passed_condition():
    """Exclude imported placeholders from counts of completed work."""
    return and_(_sent_for_operator(), QcItem.legacy_extra["sent_at_import_time"].as_boolean().is_not(True))


def conditions(ctx, f, checked_only=True, db=None, *, operator_col=None):
    """db-ით კოდის / ჯგუფის / სიმძიმის ფილტრი QC მენეჯერის მიერ უარყოფილ კოდს არ ითვლის (code_decisions)."""
    access = scope.item_filter(ctx)
    if snapshot_cutoff.get() is not None and ctx.role in (*D.FIELD_ROLES, D.QC_OPERATOR):
        # Metrics and filters use frozen facts; the item's authorization uses its current owners.
        current = scope.item_filter(ctx, item=_live_item, people=_live_people)
        access = QcItem.id.in_(select(_live_item.id).where(_live_item.state != D.ARCHIVED, current).correlate(None))
    c = [access, QcItem.state != D.ARCHIVED]
    if checked_only:
        c.append(QcItem.checked_at.is_not(None))
    c.extend(work_date_conditions(QcItem.checked_at, f))
    if f.get("kind") in (D.SYSTEMATIC, D.SPORADIC):
        c.append(QcItem.kind == f["kind"])
    if f.get("source") == SOURCE_LEGACY:
        c.append(QcItem.is_legacy.is_(True))
    elif f.get("source") == SOURCE_NEW:
        c.append(QcItem.is_legacy.is_not(True))
    ops = operator_ids(f)
    if ops and scope.can_see_operator_stats(ctx):
        if operator_col is None:
            operator_col = (sender_operator() if f.get("operator_by") == "sender" else
                            checked_operator() if checked_only else QcItem.operator_id)
        c.append(operator_col.in_(ops))
    if f.get("manager", "").isdigit():
        mid = int(f["manager"])
        c.append(scope.items_of("field_manager_id", D.P_MANAGER, mid))
    if f.get("surveyor", "").isdigit():
        sid = int(f["surveyor"])
        c.append(scope.items_of("protocol_creator_id", D.P_SURVEYOR, sid))
    if f.get("zone"):
        c.append(QcItem.zone == f["zone"].zfill(2))
    if f.get("verdict") in D.VERDICTS:
        c.append(QcItem.verdict == f["verdict"])
    if f.get("state") in D.STATES:
        c.append(QcItem.state == f["state"])
    if f.get("cad"):
        c.append(QcItem.cadcode.like(f["cad"].strip() + "%"))
    if f.get("protocol"):
        c.append(QcItem.protocol_number == f["protocol"].strip())
    if f.get("code") or f.get("group") or f.get("severity"):
        sub = select(QcItemCode.item_id).join(DefectCode, DefectCode.code == QcItemCode.code)
        if db is not None:
            sub = sub.where(CD.confirmed_codes(db))
        if f.get("code"):
            sub = sub.where(QcItemCode.code == f["code"])
        if f.get("group"):
            sub = sub.where(DefectCode.group == f["group"])
        if f.get("severity"):
            sub = sub.where(DefectCode.severity == f["severity"])
        c.append(QcItem.id.in_(sub))
    if f.get("qc_error") in ("yes", "no"):                 # „QC შეცდომა: კი / არა“ (რეპორტის ფილტრი; /stats ამას არ აგზავნის)
        err = operator_error_clause(db)
        c.append(err if f["qc_error"] == "yes" else ~err)
    return and_(*c)


def _cat_exprs(db):
    """კატეგორიები SQL-ში. ველი მართალი/ორივე მართალი → QC მენეჯერმა „დადებითი" მონიშნა."""
    return (QcItem.verdict == D.POSITIVE, QcItem.verdict == D.NEGATIVE,
            QcItem.verdict == D.RECOMMENDATION)


def _crit_item_ids(db=None):
    """კრიტიკული კოდის მქონე ოქმები. db-ით — QC მენეჯერის მიერ უარყოფილი კოდი არ ითვლება (code_decisions)."""
    q = (select(QcItemCode.item_id).join(DefectCode, DefectCode.code == QcItemCode.code)
         .where(DefectCode.severity == "Critical"))
    return q.where(CD.confirmed_codes(db)) if db is not None else q


def _crit_exists(db=None):
    """`_crit_item_ids`-ის იგივე შედეგი, ოღონდ თითო ოქმზე (EXISTS, qc_item_codes-ის PK (item_id, code)) — მხოლოდ იმ
    ოქმებზე, რომლებიც ფილტრებს გადის (მაგ. source=new); მთელი qc_item_codes აღარ იკითხება (2026-11-17)."""
    q = exists().where(QcItemCode.item_id == QcItem.id,
                       QcItemCode.code.in_(select(DefectCode.code).where(DefectCode.severity == "Critical")))
    return q.where(CD.confirmed_codes(db)) if db is not None else q


def _agg_cols(db):
    is_pos, is_neg, is_rec = _cat_exprs(db)
    s = lambda cond: func.sum(case((cond, 1), else_=0))
    return [
        func.count(QcItem.id).label("checked"),
        s(is_pos).label("positive"),
        s(is_neg).label("negative"),
        s(is_rec).label("recommendation"),
        s(and_(is_neg, _crit_exists(db))).label("critical"),
        s(QcItem.state.in_(FIELD_OPEN)).label("in_field"),
        s(QcItem.state == D.AWAITING_QC).label("awaiting_qc"),
        s(QcItem.state == D.AWAITING_QCM).label("awaiting_qcm"),
        s(QcItem.close_reason == D.CR_CORRECTED).label("corrected"),
        s(QcItem.close_reason == D.CR_ACKNOWLEDGED).label("acknowledged"),
        s(QcItem.close_reason == D.CR_CLOSED_NO_FIX).label("closed_no_fix"),
        s(QcItem.dispute_count > 0).label("disputed"),
        s(QcItem.kind == D.SPORADIC).label("sporadic"),
        s(QcItem.kind == D.SYSTEMATIC).label("systematic"),
    ]


def _row_dict(row):
    d = dict(row._mapping)
    chk = d.get("checked") or 0
    neg = d.get("negative") or 0
    d["defect_rate"] = round(100.0 * neg / chk, 1) if chk else 0.0
    d["critical_rate"] = round(100.0 * (d.get("critical") or 0) / chk, 1) if chk else 0.0
    d["corrected_rate"] = round(100.0 * (d.get("corrected") or 0) / neg, 1) if neg else 0.0
    return d


def _pending(db, ctx, f):
    """შეუმოწმებელი (გასავლელი) — ვერდიქტი ჯერ არ გაგზავნილა."""
    cond = conditions(ctx, {**f, "date_from": "", "date_to": "", "verdict": ""}, checked_only=False, db=db)
    return db.scalar(select(func.count(QcItem.id)).where(cond, QcItem.state == D.PENDING)) or 0


def _in_clarification(db, ctx, f):
    cond = conditions(ctx, {**f, "date_from": "", "date_to": "", "verdict": ""}, checked_only=False, db=db)
    return db.scalar(select(func.count(QcItem.id)).where(cond, QcItem.verdict == D.CLARIFICATION,
                                                         QcItem.state.notin_((D.CLOSED, D.ARCHIVED)))) or 0


def kpi(db, ctx, f):
    row = db.execute(select(*_agg_cols(db)).where(conditions(ctx, f, db=db))).one()
    d = _row_dict(row)
    if scope.can_see_pending(ctx):             # ველს და სამსახურის უფროსს — არა (B-14, T-015)
        d["pending"] = _pending(db, ctx, f)
    d["in_clarification"] = _in_clarification(db, ctx, f)
    d.update(response_times(db, ctx, f))
    return d


def operator_daily(db, operator_id, today=None):
    """ოპერატორის დღის რაოდენობა — რამდენი გაგზავნა (პირველი გაგზავნა, დაზუსტების კითხვაც)."""
    today = today or dt.date.today()
    start = dt.datetime.combine(today, dt.time.min)
    week0 = dt.datetime.combine(today - dt.timedelta(days=today.weekday()), dt.time.min)
    base = select(func.count(QcItem.id)).where(QcItem.operator_id == operator_id, _sent_for_operator())
    count = lambda a, b: db.scalar(base.where(QcItem.first_sent_at >= a, QcItem.first_sent_at < b)) or 0
    day = dt.timedelta(days=1)
    rc = lambda a, b: db.scalar(select(func.count(QcEvent.id)).where(
        QcEvent.actor_id == operator_id, QcEvent.actor_role == D.QC_OPERATOR,
        QcEvent.action.in_(RECHECK_ACTIONS), QcEvent.at >= a, QcEvent.at < b)) or 0
    return {"today": count(start, start + day), "yesterday": count(start - day, start),
            "week": count(week0, start + day),
            "recheck_today": rc(start, start + day), "recheck_yesterday": rc(start - day, start),
            "recheck_week": rc(week0, start + day),
            "pending": db.scalar(select(func.count(QcItem.id)).where(
                QcItem.operator_id == operator_id, QcItem.state == D.PENDING)) or 0}


# ── დინამიკა: დღე / კვირა თბილისის დროით ──────────────────────────────────────────────
# `checked_at` naive-ია — სერვერის ლოკალური დრო (`dt.datetime.now()`, workflow). თბილისის თარიღი მიიღება ისევე,
# როგორც `qc_notes.tbilisi_day`-ში: naive → ლოკალური ზონა → Asia/Tbilisi (UTC+4, საათი არ გადადის). ასე სწორია
# სერვერის ნებისმიერი ზონით (Render — UTC, ლოკალური Windows — თბილისი). LOCAL_TZ — მხოლოდ ტესტებისთვის.
TBILISI = dt.timezone(dt.timedelta(hours=4))
LOCAL_TZ = None                                        # None = სერვერის სისტემური ზონა
MAX_DAYS = 400                                         # დღიური ხედის შევსების ზედა ზღვარი (ცარიელი დღეები)


def stats_today():
    cutoff = snapshot_cutoff.get()
    return (cutoff.astimezone(TBILISI) if cutoff is not None else dt.datetime.now(TBILISI)).date()


def _day(s):
    try:
        return dt.date.fromisoformat(s or "")
    except (TypeError, ValueError):
        return None


def tbilisi_date(ts) -> dt.date:
    aware = ts.replace(tzinfo=LOCAL_TZ) if LOCAL_TZ is not None else ts.astimezone()
    return aware.astimezone(TBILISI).date()


DECISION_COUNTS = ("checked", *D.VERDICTS)


def decision_days(db, ctx, f):
    """Current verdict by the date of first verdict, the same dated cohort as KPI."""
    q = select(QcItem.checked_at, QcItem.verdict, legacy_calendar(QcItem.checked_at)).where(
        conditions(ctx, f, db=db)).execution_options(yield_per=1000)
    days = {}
    for ts, verdict, excel in db.execute(q):
        counts = days.setdefault(work_day(ts, excel), dict.fromkeys(DECISION_COUNTS, 0))
        counts["checked"] += 1
        if verdict in D.VERDICTS:
            counts[verdict] += 1
    return days


def undated_decisions(db, ctx, f):
    """Historical decisions without a usable date are kept outside time buckets."""
    q = (select(QcItem.verdict, func.count(QcItem.id))
         .where(conditions(ctx, {**f, "date_from": "", "date_to": ""}, checked_only=False,
                           db=db, operator_col=checked_operator()),
                QcItem.is_legacy.is_(True), QcItem.checked_at.is_(None),
                QcItem.verdict.in_(D.FINAL_VERDICTS), QcItem.original_verdict.in_(D.FINAL_VERDICTS))
         .group_by(QcItem.verdict))
    counts = dict.fromkeys(D.FINAL_VERDICTS, 0)
    counts.update(dict(db.execute(q).all()))
    return {"checked": sum(counts.values()), **counts}


def trend(db, ctx, f, by="week", *, days=None):
    """The same checked cohort as KPI, bucketed by Tbilisi day, week or month."""
    from .operator_stats import _bucket, _next
    keys = DECISION_COUNTS
    buckets = {}
    for day, counts in (decision_days(db, ctx, f) if days is None else days).items():
        b = buckets.setdefault(_bucket(day, by), dict.fromkeys(keys, 0))
        for k in keys:
            b[k] += counts[k]
    if not buckets:
        return []
    first, last = min(buckets), max(buckets)
    if by == "day":                                    # დღიური — არჩეული პერიოდის ფარგლებში ცარიელი დღეებიც (≤ დღეს)
        today = stats_today()
        lo, hi = _day(f.get("date_from")), _day(f.get("date_to"))     # თბილისის კალენდარული დღე
        if lo:
            first = min(first, max(lo, last - dt.timedelta(days=MAX_DAYS)))
        if hi:
            last = max(last, min(hi, today))
    this_year = stats_today().year
    out, cur = [], first
    while cur <= last:
        b = buckets.get(cur, dict.fromkeys(keys, 0))
        if by == "week":
            end = cur + dt.timedelta(days=6)
            f_ = "%d.%m" if end.year == this_year else "%d.%m.%y"
            d = {"week": cur.isoformat(), "week_start": cur.isoformat(), "week_end": end.isoformat(),
                 "label": f"{cur.strftime('%d.%m')}–{end.strftime(f_)}", **b}
        elif by == "month":
            d = {"month": cur.isoformat(), "label": cur.strftime("%m.%Y"), **b}
        else:
            d = {"day": cur.isoformat(), "label": cur.strftime("%d.%m" if cur.year == this_year else "%d.%m.%y"), **b}
        chk = d["checked"]
        d["defect_rate"] = round(100.0 * d["negative"] / chk, 1) if chk else 0.0
        # სანდოობის დამცავი (qc-dashboard-ის MIN_N): 30-ზე ნაკლებ შემოწმებაზე % არ ისახება
        d["reliable"] = chk >= MIN_N
        out.append(d)
        cur = _next(cur, by)
    return out


MIN_N = 30


def by_operator(db, ctx, f):
    """„კონტროლის სტატისტიკა" — მხოლოდ QC მხარეს (scope.can_see_operator_stats)."""
    if not scope.can_see_operator_stats(ctx):
        return []
    checked_by = checked_operator()
    dated = conditions(ctx, f, db=db, operator_col=checked_by)
    rows = db.execute(select(checked_by.label("id"), *_agg_cols(db),
                             func.sum(case((QcItem.return_count > 0, 1), else_=0)).label("returned"))
                      .where(dated).group_by(checked_by)).all()
    active = defaultdict(set)
    daycnt = defaultdict(lambda: defaultdict(int))             # გეგმის შესრულებისთვის (services/plan_fulfilment)
    active_days = (select(checked_by, QcItem.checked_at, legacy_calendar(QcItem.checked_at))
                   .where(dated).execution_options(yield_per=1000))
    for op, ts, excel in db.execute(active_days):
        day = work_day(ts, excel)
        active[op].add(day)
        daycnt[op][day] += 1
    readiness = defaultdict(dict)
    for op, state, count in db.execute(select(QcItem.operator_id, QcItem.state, func.count(QcItem.id))
            .where(conditions(ctx, {**f, "date_from": "", "date_to": ""}, checked_only=False, db=db),
                   QcItem.state.in_((D.PENDING, D.AWAITING_QC))).group_by(QcItem.operator_id, QcItem.state)):
        readiness[op][state] = count
    sender = sender_operator()
    pc = conditions(ctx, {**f, "date_from": "", "date_to": ""}, checked_only=False, db=db, operator_col=sender)
    passed = dict(db.execute(select(sender, func.count(QcItem.id)).where(
        pc, passed_condition(), *work_date_conditions(QcItem.first_sent_at, f)).group_by(sender)).all())
    rc = rechecks_by_operator(
        db, event_item_conditions(db, ctx, f), _date(f.get("date_from")), _date(f.get("date_to"), True),
        selected=operator_ids(f))
    zero = {"rechecked": 0, "confirmed": 0, "returned": 0, "clarified": 0, "closed_no_fix": 0, "changed": 0}
    counted = {r.id: _row_dict(r) for r in rows}
    ids = set(counted) | set(rc) | set(readiness) | set(passed)
    from . import plan_fulfilment as PF
    plan_lo, plan_hi = _day(f.get("date_from")), min(_day(f.get("date_to")) or stats_today(), stats_today())
    ids |= PF.operators_for(db, f, plan_lo, plan_hi)   # გეგმა > 0, შემოწმებული 0 — ჩანს ოქმის ფილტრის გარეშე (P2-02)
    if ctx.role == D.QC_OPERATOR:
        ids &= {ctx.user.id}
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids - {None}))).all())
    empty = {k: 0 for k in ("checked", "positive", "negative", "recommendation", "critical", "in_field", "awaiting_qc",
                             "awaiting_qcm", "corrected", "acknowledged", "closed_no_fix", "disputed", "sporadic",
                             "systematic", "returned", "defect_rate", "critical_rate", "corrected_rate")}
    obl = PF.obligations(db, ids, plan_lo, plan_hi)
    out = []
    for uid in ids:
        d = {**empty, **counted.get(uid, {}), "id": uid, "name": names.get(uid, "ოპერატორი ვერ დადგინდა"),
             "passed": passed.get(uid, 0), "pending": readiness[uid].get(D.PENDING, 0),
             "returned_to_check": readiness[uid].get(D.AWAITING_QC, 0), "active_days": len(active[uid])}
        d["daily_avg"] = round(d["checked"] / d["active_days"], 1) if d["active_days"] else 0
        pf = PF.summarize(daycnt.get(uid, {}), obl.get(uid, {}), adj_days=not PF.item_filtered(f))
        d.update(plan=pf["plan"], plan_exact=pf["plan_exact"], plan_pct=pf["plan_pct"], adj_daily_avg=pf["adj_day_avg"],
                 equiv_days=pf["equiv_days"])
        for v in D.FINAL_VERDICTS:
            d[v + "_rate"] = round(100.0 * d[v] / d["checked"], 1) if d["checked"] else None
        d.update({"recheck_" + k: v for k, v in {**zero, **rc.get(uid, {})}.items()})
        out.append(d)
    return sorted(out, key=lambda x: (-x["checked"], x["name"], x["id"] or 0))


def teams(db, ctx, f, managers=None):
    """მენეჯერი → ამზომველი, **ოქმის მიხედვით** (2026-11-17): ამზომველის სტრიქონი მენეჯერთან = ოქმები, სადაც ეს მენეჯერიც
    (item_people, kind=manager) და ეს ამზომველიც (kind=surveyor) მონაწილეობს — ორი მენეჯერის ოქმებზე ნამუშევარი
    ამზომველი ორივეს ქვეშ ჩანს თავისი შედეგით. მენეჯერის ჯამი = by_manager-ის სტრიქონი (ოქმებით, იგივე ფორმულა) —
    ამზომველების ჯამად **არ** ითვლება (ერთ ოქმზე ორი ამზომველი შეიძლება იყოს). ამზომველებიდან მენეჯერის როლის
    მომხმარებელი გამოირიცხება — როგორც by_surveyor-ში. ჭრილი = conditions (იგივე უფლებები და ფილტრები)."""
    managers = managers if managers is not None else by_manager(db, ctx, f)
    cond = conditions(ctx, f, db=db)
    is_pos, is_neg, is_rec = _cat_exprs(db)
    ipm, ips, ipx = aliased(ItemPerson), aliased(ItemPerson), aliased(ItemPerson)
    # მენეჯერის გარეშე (2026-11-17): ოქმი, რომელზეც item_people-ში მენეჯერი არ არის — ის არცერთი მენეჯერის სტრიქონში
    # არ ითვლება (by_manager-იც item_people-ით ითვლის), ამიტომ ორმაგი დათვლა გამორიცხულია
    # მენეჯერად ითვლება მხოლოდ რეალური მომხმარებელი (user_id NOT NULL) — როგორც by_manager-ში (JOIN users)
    no_manager = ~exists().where(ipx.item_id == QcItem.id, ipx.kind == D.P_MANAGER, ipx.user_id.is_not(None))
    s = lambda c: func.sum(case((c, 1), else_=0))
    sv_cols = lambda checked: (
        User.id, User.full_name.label("name"), func.count(checked).label("checked"),
        s(is_pos).label("positive"), s(is_neg).label("negative"), s(is_rec).label("recommendation"),
        s(QcItem.close_reason == D.CR_CORRECTED).label("corrected"), s(QcItem.state.in_(FIELD_OPEN)).label("in_field"),
        s(QcItem.dispute_count > 0).label("disputed"), s(and_(is_neg, QcItem.id.in_(_crit_item_ids(db)))).label("critical"))
    mgr = _manager_ids(db)
    per = defaultdict(list)
    if managers:
        pair = (select(ipm.user_id.label("mid"), ips.user_id.label("sid"), QcItem.id.label("iid"))
                .select_from(QcItem)
                .join(ipm, and_(ipm.item_id == QcItem.id, ipm.kind == D.P_MANAGER))
                .join(ips, and_(ips.item_id == QcItem.id, ips.kind == D.P_SURVEYOR, ips.user_id.is_not(None)))
                .where(cond).distinct().subquery())
        for r in db.execute(select(pair.c.mid, *sv_cols(pair.c.iid)).select_from(pair)
                            .join(QcItem, QcItem.id == pair.c.iid).join(User, User.id == pair.c.sid)
                            .group_by(pair.c.mid, User.id, User.full_name)):
            if r.id not in mgr:
                d = _row_dict(r)
                d.pop("mid", None)
                per[r.mid].append(d)
    out = [{"id": m["id"], "name": m["name"], "totals": m,
            "surveyors": sorted(per.get(m["id"], []), key=lambda x: (-x["checked"], x["name"]))} for m in managers]
    none = db.execute(select(*_agg_cols(db)).where(cond, no_manager)).one()
    if none.checked:
        totals = {"id": None, "name": None, **_row_dict(none), "median_response_days": None}
        pair0 = (select(ips.user_id.label("sid"), QcItem.id.label("iid")).select_from(QcItem)
                 .join(ips, and_(ips.item_id == QcItem.id, ips.kind == D.P_SURVEYOR, ips.user_id.is_not(None)))
                 .where(cond, no_manager).distinct().subquery())
        rows = db.execute(select(*sv_cols(pair0.c.iid)).select_from(pair0).join(QcItem, QcItem.id == pair0.c.iid)
                          .join(User, User.id == pair0.c.sid).group_by(User.id, User.full_name)).all()
        out.append({"id": None, "name": None, "totals": totals,
                    "surveyors": sorted((_row_dict(r) for r in rows if r.id not in mgr),
                                        key=lambda x: (-x["checked"], x["name"]))})
    return out


def by_manager(db, ctx, f):
    """ოქმი ყველა მიკუთვნებულ მენეჯერს ეთვლება (სხვადასხვა გუნდის ამზომველები)."""
    rows = db.execute(select(User.id, User.full_name.label("name"), *_agg_cols(db))
                      .select_from(QcItem)
                      .join(ItemPerson, and_(ItemPerson.item_id == QcItem.id,
                                             ItemPerson.kind == D.P_MANAGER))
                      .join(User, User.id == ItemPerson.user_id)
                      .where(conditions(ctx, f, db=db)).group_by(User.id, User.full_name)).all()
    rt = response_times(db, ctx, f, group="manager")
    out = []
    for r in rows:
        d = _row_dict(r)
        d["median_response_days"] = rt.get(r.id)
        out.append(d)
    return sorted(out, key=lambda x: -x["checked"])


def _manager_ids(db):
    return {uid for (uid,) in db.execute(select(UserRole.user_id)
                                          .where(UserRole.role == D.FIELD_MANAGER))}


def by_surveyor(db, ctx, f, limit=400):
    """ოქმის ყველა ამზომველი იღებს შემთხვევას. მენეჯერები ამ სიიდან გამოირიცხება."""
    is_pos, is_neg, is_rec = _cat_exprs(db)
    cond = conditions(ctx, f, db=db)
    u = (select(ItemPerson.user_id.label("uid"), QcItem.id.label("iid"))
         .join(QcItem, QcItem.id == ItemPerson.item_id)
         .where(cond, ItemPerson.kind == D.P_SURVEYOR, ItemPerson.user_id.is_not(None))
         .distinct().subquery())
    s = lambda c: func.sum(case((c, 1), else_=0))
    rows = db.execute(
        select(User.id, User.full_name.label("name"), func.count(u.c.iid).label("checked"),
               s(is_pos).label("positive"), s(is_neg).label("negative"),
               s(is_rec).label("recommendation"),
               s(QcItem.close_reason == D.CR_CORRECTED).label("corrected"),
               s(QcItem.state.in_(FIELD_OPEN)).label("in_field"),
               s(QcItem.dispute_count > 0).label("disputed"),
               s(and_(is_neg, _crit_exists(db))).label("critical"))
        .select_from(u).join(QcItem, QcItem.id == u.c.iid).join(User, User.id == u.c.uid)
        .group_by(User.id, User.full_name)).all()
    mgr = _manager_ids(db)
    out = [_row_dict(r) for r in rows if r.id not in mgr]
    return sorted(out, key=lambda x: -x["checked"])[:limit]


@functools.lru_cache(maxsize=1)
def _catalog() -> dict:
    """კოდების კანონიკური ლექსიკონი (app/seed/code_catalog.json) — დასახელება / ჯგუფი / სიმძიმე / განმარტება,
    თუ defect_codes ცხრილში კოდი არ არის ან ცარიელია (ბაზაში არაფერი იწერება)."""
    try:
        return json.loads((Path(__file__).resolve().parents[1] / "seed" / "code_catalog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"codes": {}, "pending": {}}


def codes(db, ctx, f):
    """ხარვეზების განაწილება კოდების მიხედვით (qc-dashboard-main, დიაგრამა 4):
    count — რამდენ **უარყოფით** ოქმშია კოდი (ერთი კოდი ერთ ოქმზე ერთხელ; კრიტიკული და მნიშვნელოვანი ერთად);
    share — count ÷ ყველა კოდის დაფიქსირების ჯამი × 100. დალაგება: count ↓, შემდეგ ცნობარის რიგი.
    recommendation — იგივე რეკომენდაციის ოქმებში (Excel-ისთვის)."""
    is_pos, is_neg, is_rec = _cat_exprs(db)
    rows = db.execute(select(QcItemCode.code,
                             func.count(func.distinct(case((is_neg, QcItemCode.item_id)))).label("negative"),
                             func.count(func.distinct(case((is_rec, QcItemCode.item_id)))).label("recommendation"))
                      .join(QcItem, QcItem.id == QcItemCode.item_id)
                      .where(conditions(ctx, f, db=db), CD.confirmed_codes(db))      # QC მენეჯერის უარყოფილი კოდი — არა
                      .group_by(QcItemCode.code)).all()
    if not rows:
        return []
    known = {c.code: c for c in db.scalars(select(DefectCode).where(DefectCode.code.in_([r.code for r in rows])))}
    cat = _catalog()
    cat_codes, pend = cat.get("codes") or {}, cat.get("pending") or {}
    order = {c: i for i, c in enumerate(cat_codes)}
    total = sum(r.negative or 0 for r in rows)
    out = []
    for r in rows:
        m = known.get(r.code)
        c = cat_codes.get(r.code) or (pend if r.code == pend.get("code") else {})
        pending = r.code == pend.get("code") or (m is not None and m.severity == "pending")
        cnt = r.negative or 0
        out.append({"code": r.code,
                    "name": (m.name if m and m.name else None) or c.get("name") or "",
                    "group": (m.group if m and m.group else None) or c.get("group") or ("დროებითი" if pending else ""),
                    "severity": "pending" if pending else ((m.severity if m and m.severity else None) or c.get("sev")),
                    "description": (m.description if m and m.description else None) or c.get("desc") or "",
                    "count": cnt, "negative": cnt, "recommendation": r.recommendation or 0,
                    "share": round(100.0 * cnt / total, 1) if total else 0.0,
                    "_order": (m.sort if m and m.sort is not None else order.get(r.code, 999))})
    out.sort(key=lambda x: (-x["count"], x["_order"], x["code"]))
    for x in out:
        del x["_order"]
    return out


def code_catalog(db) -> list:
    """კოდების სრული ცნობარი ცხრილისთვის (ნულოვანი რაოდენობის კოდებიც): defect_codes, ცარიელზე — seed/code_catalog.json.
    მხოლოდ ცნობარის ტექსტი (კოდი / დასახელება / ჯგუფი / სიმძიმე / განმარტება) — ოქმის ან პირის მონაცემი არა."""
    rows = db.scalars(select(DefectCode).order_by(DefectCode.sort, DefectCode.code)).all()
    if rows:
        return [{"code": c.code, "name": c.name or "", "group": c.group or "", "severity": c.severity,
                 "description": c.description or ""} for c in rows]
    cat = _catalog()
    out = [{"code": k, "name": v.get("name") or "", "group": v.get("group") or "", "severity": v.get("sev"),
            "description": v.get("desc") or ""} for k, v in (cat.get("codes") or {}).items()]
    p = cat.get("pending") or {}
    if p.get("code"):
        out.append({"code": p["code"], "name": p.get("name") or "", "group": p.get("group") or "დროებითი",
                    "severity": "pending", "description": p.get("desc") or ""})
    return out


def zones(db, ctx, f, names=None):
    rows = db.execute(select(QcItem.zone, *_agg_cols(db)).where(conditions(ctx, f, db=db),
                                                               QcItem.zone.is_not(None))
                      .group_by(QcItem.zone)).all()
    out = []
    for r in rows:
        d = _row_dict(r)
        d["name"] = (names or {}).get(r.zone, r.zone)
        out.append(d)
    return sorted(out, key=lambda x: -x["checked"])


def response_times(db, ctx, f, group=None):
    """პასუხის დრო (დღე) — გაგზავნიდან ველის პასუხამდე. მედიანა + 75-ე პროცენტილი."""
    rows = db.execute(select(QcItem.sent_at, QcItem.field_responded_at, QcItem.is_legacy,
                             QcItem.field_manager_id)
                      .where(conditions(ctx, f, db=db), QcItem.sent_at.is_not(None),
                             QcItem.field_responded_at.is_not(None)).execution_options(yield_per=1000))
    if group == "manager":
        per = defaultdict(list)
        for s_, r_, _l, m in rows:
            d = (r_ - s_).total_seconds() / 86400
            if d >= 0:
                per[m].append(d)
        return {m: round(statistics.median(v), 1) for m, v in per.items() if v}
    vals, legacy, total = [], 0, 0
    for sent, responded, imported, _manager_id in rows:
        d = (responded - sent).total_seconds() / 86400
        if d >= 0:
            vals.append(d)
        legacy += bool(imported)
        total += 1
    if not vals:
        return {"response_median": None, "response_p75": None, "response_n": 0,
                "response_legacy_share": 0}
    vals.sort()
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    return {"response_median": round(median, 1),
            "response_p75": round(vals[int(0.75 * (n - 1))], 1),
            "response_n": n,
            "response_legacy_share": round(100.0 * legacy / total)}


def restricted(db, ctx, f):
    """
    შეზღუდული (QC მენეჯერი, ადმინი, კოორდინატორი): ოპერატორის შეცდომები — „ველი მართალია",
    QC მენეჯერის შეფასებები (სწორია / არასწორი / გამორჩენილი / არასრულყოფილი, ძველი TYPE-ის
    ჩათვლით) და „ორივე მართალია". „ცრუ გასწორება" — ასევე საველე მენეჯერს (საკუთარი scope).
    """
    out = {}
    cond = conditions(ctx, f, db=db)
    if scope.can_see_qc_error_stats(ctx):
        s_ = lambda c: func.sum(case((c, 1), else_=0))
        op = checked_operator()
        by_actor = (select(op.label("actor_id"), func.count(QcItem.id).label("checked"),
                           s_(QcItem.qc_error.is_(True)).label("qc_errors"),
                           s_(QcItem.both_right.is_(True)).label("both_right"),
                           s_(QcItem.dispute_count > 0).label("disputed"),
                           s_(QcItem.verdict == D.NEGATIVE).label("negative"),
                           s_(operator_error_clause(db)).label("error_items"))
                    .where(cond).group_by(op).subquery())
        # An unknown former assignee has no User row. Keep their checked count
        # under the unresolved group, as before, without attributing their errors.
        errors = case((and_(User.id.is_(None), by_actor.c.actor_id.is_not(None)), 0), else_=by_actor.c.error_items)
        count_cols = ("checked", "qc_errors", "both_right", "disputed", "negative")
        rows = db.execute(select(User.id, User.full_name.label("name"),
                                 *(cast(func.sum(by_actor.c[col]), BigInteger).label(col) for col in count_cols),
                                 cast(func.sum(errors), BigInteger).label("error_items"))
                          .select_from(by_actor).outerjoin(User, User.id == by_actor.c.actor_id)
                          .group_by(User.id, User.full_name)).all()
        per = {r.id: {**dict(r._mapping), **{m: 0 for m in D.REVIEW_MARKS}, "reviewed": 0, "qc_partial_errors": 0}
               for r in rows}
        if None in per:
            per[None]["name"] = "ოპერატორი ვერ დადგინდა"
        # ნაწილობრივი შეცდომა: QC მენეჯერმა ზოგი კოდი უარყო, ზოგი დაადასტურა — ცალკე, „შეცდომა სულ“-ში არ შედის
        part = CD.partial_error_items(db)
        if part:
            for op_id, in db.execute(select(op).where(cond, QcItem.id.in_(part))):
                if op_id in per:
                    per[op_id]["qc_partial_errors"] += 1
        rev_src = {"manual": 0, "legacy": 0}
        review_rows = (select(op, QcReview.marks, QcReview.source)
                       .join(QcReview, QcReview.item_id == QcItem.id)
                       .where(cond).execution_options(yield_per=1000))
        for op_id, marks, src in db.execute(review_rows):
            d = per.get(op_id)
            if d is None:
                continue
            d["reviewed"] += 1
            rev_src[src if src in rev_src else "manual"] += 1
            for m in marks or []:
                if m in d:
                    d[m] += 1
        for d in per.values():
            d["errors_total"] = d["qc_errors"] + sum(d[m] for m in D.ERROR_MARKS)
            d["error_rate"] = round(100.0 * d["error_items"] / d["checked"], 1) if d["checked"] else None
        out["qc_errors"] = sorted(per.values(), key=lambda x: -x["errors_total"])
        out["review_sources"] = rev_src
    if scope.can_see_false_fix_stats(ctx):
        rows = db.execute(select(User.id.label("manager_id"), User.full_name.label("name"),
                                 func.sum(QcItem.false_fix_count).label("false_fix"),
                                 func.sum(case((QcItem.return_count > 0, 1), else_=0)).label("returned_items"),
                                 func.sum(QcItem.return_count).label("returns"))
                          .join(User, User.id == QcItem.field_manager_id).where(cond)
                          .group_by(User.id, User.full_name)).all()
        out["false_fix_by_manager"] = sorted((dict(r._mapping) for r in rows),
                                             key=lambda x: -(x["returns"] or 0))
    return out


def filter_options(db, ctx):
    cond = scope.item_filter(ctx)
    # IN (…) — იგივე სია, რაც JOIN + GROUP BY; ყველა ოქმზე (true) item_people-ის JOIN qc_items-თან აღარ სრულდება
    ops = []
    if scope.can_see_operator_stats(ctx):
        eligible = LF.item_users(QcItem.operator_id, cond)
        if ctx.role != D.QC_OPERATOR:
            eligible = or_(eligible, User.id.in_(select(UserRole.user_id).where(UserRole.role == D.QC_OPERATOR)))
        ops = db.execute(select(User.id, User.full_name).where(eligible).order_by(User.full_name)).all()
    mgrs = db.execute(select(User.id, User.full_name).where(LF.person_users(D.P_MANAGER, cond))
                      .order_by(User.full_name)).all()
    zs = [z for (z,) in db.execute(select(QcItem.zone).where(cond, QcItem.zone.is_not(None))
                                   .group_by(QcItem.zone).order_by(QcItem.zone))]
    return {"operators": [{"id": i, "name": n} for i, n in ops],
            "managers": [{"id": i, "name": n} for i, n in mgrs], "zones": zs}


def team_surveyors(db, manager_id):
    t = db.scalar(select(Team).where(Team.manager_id == manager_id))
    if not t:
        return []
    return sorted((m.user for m in t.members if m.valid_to is None), key=lambda u: u.full_name)


def trend_by_operator(db, ctx, f, max_days=366):
    """ოპერატორი × დღე — იგივე თარიღი და ჭრილი, რაც `trend(by="day")`-ში (checked_at, თბილისის დროით, `conditions`).
    მხოლოდ მონაცემიანი დღეები. დიაპაზონი ≤ max_days (date_from-ის გარეშე — date_to-მდე ბოლო max_days დღე).
    active_day_avg = შემოწმებული ÷ აქტიური დღე (≥1 შემოწმება) — „აქტიური დღის საშუალო“ (სალომე, 2026-11-17)."""
    today = stats_today()
    hi = min(_day(f.get("date_to")) or today, today)
    lo = _day(f.get("date_from")) or hi - dt.timedelta(days=max_days - 1)
    lo = max(min(lo, hi), hi - dt.timedelta(days=max_days - 1))
    ff = {**f, "date_from": lo.isoformat(), "date_to": hi.isoformat()}
    per = defaultdict(lambda: defaultdict(lambda: {"checked": 0, "positive": 0, "negative": 0, "recommendation": 0}))
    op_expr = checked_operator()
    trend_rows = (select(op_expr, QcItem.checked_at, QcItem.verdict, legacy_calendar(QcItem.checked_at))
                  .where(conditions(ctx, ff, db=db, operator_col=op_expr)).execution_options(yield_per=1000))
    for op, ts, verdict, excel in db.execute(trend_rows):
        if op is None:
            continue
        d = per[op][work_day(ts, excel).isoformat()]
        d["checked"] += 1
        if verdict in ("positive", "negative", "recommendation"):
            d[verdict] += 1
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(list(per) or [-1]))).all())
    out = []
    for op, days in per.items():
        n = sum(d["checked"] for d in days.values())
        out.append({"id": op, "name": names.get(op, ""), "checked": n, "active_days": len(days),
                    "active_day_avg": round(n / len(days), 1) if days else 0,
                    "days": [{"day": k, **v} for k, v in sorted(days.items())]})
    return {"date_from": lo.isoformat(), "date_to": hi.isoformat(),
            "operators": sorted(out, key=lambda x: (-x["checked"], x["name"]))}
