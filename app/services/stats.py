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
import functools
import json
import statistics
from collections import defaultdict
from pathlib import Path

from sqlalchemy import and_, case, exists, func, select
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


def _recheck_q(*where):
    """QC ოპერატორის მიერ შესრულებული გადამოწმების მოვლენები (ძველი ცხრილის მოვლენები აქ არ ხვდება)."""
    return (select(QcEvent.actor_id, QcEvent.action, func.count(QcEvent.id))
            .where(QcEvent.action.in_(RECHECK_ACTIONS), QcEvent.actor_role == D.QC_OPERATOR, *where)
            .group_by(QcEvent.actor_id, QcEvent.action))


def rechecks_by_operator(db, item_cond=None, date_from=None, date_to=None) -> dict:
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
    return dict(out)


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
        f["source"] = SOURCE_NEW
    if f["qc_error"] not in ("yes", "no"):              # დადასტურებული QC შეცდომა (qc_error_clause); სხვა → ფილტრის გარეშე
        f["qc_error"] = ""
    return f


def sender_operator():
    """ოქმის თავდაპირველი QC ოპერატორი: პირველი `sent` მოვლენის ავტორი QC ოპერატორის როლით; მის გარეშე (ისტორიული) —
    operator_id. გადანაწილება მას არ ცვლის (რეპორტის ოპერატორის ფილტრი / სტრიქონები, 2026-11-18)."""
    first = (select(QcEvent.actor_id).where(QcEvent.item_id == QcItem.id, QcEvent.action == "sent",
                                             QcEvent.actor_role == D.QC_OPERATOR)
             .order_by(QcEvent.id).limit(1).correlate(QcItem).scalar_subquery())
    return func.coalesce(first, QcItem.operator_id)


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


# წყარო (სალომე, 2026-11-16): ნაგულისხმევი — „ახალი“ (პლატფორმაში); „ისტორიული“ (`is_legacy` — ძველი ცხრილი /
# Excel); „ყველა“. ისტორიული მიმდინარე სამუშაოს სტატისტიკაში არ ერევა, სანამ მომხმარებელი თავად არ აირჩევს.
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


def conditions(ctx, f, checked_only=True, db=None):
    """db-ით კოდის / ჯგუფის / სიმძიმის ფილტრი QC მენეჯერის მიერ უარყოფილ კოდს არ ითვლის (code_decisions)."""
    c = [scope.item_filter(ctx), QcItem.state != D.ARCHIVED]   # არქივი (წაშლილი) — სტატისტიკაში არა, ნებისმიერი წინა მდგომარეობიდან
    if checked_only:
        c.append(QcItem.checked_at.is_not(None))
    if f.get("date_from") and _date(f["date_from"]):
        c.append(QcItem.checked_at >= _date(f["date_from"]))
    if f.get("date_to") and _date(f["date_to"], True):
        c.append(QcItem.checked_at <= _date(f["date_to"], True))
    if f.get("kind") in (D.SYSTEMATIC, D.SPORADIC):
        c.append(QcItem.kind == f["kind"])
    if f.get("source") == SOURCE_LEGACY:
        c.append(QcItem.is_legacy.is_(True))
    elif f.get("source") == SOURCE_NEW:
        c.append(QcItem.is_legacy.is_not(True))
    op_col = sender_operator() if f.get("operator_by") == "sender" else QcItem.operator_id
    if f.get("operators") and scope.can_see_operator_stats(ctx):
        c.append(op_col.in_(f["operators"]))
    elif f.get("operator", "").isdigit() and scope.can_see_operator_stats(ctx):
        c.append(op_col == int(f["operator"]))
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
    base = select(func.count(QcItem.id)).where(QcItem.operator_id == operator_id)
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


def _day(s):
    try:
        return dt.date.fromisoformat(s or "")
    except (TypeError, ValueError):
        return None


def tbilisi_date(ts) -> dt.date:
    aware = ts.replace(tzinfo=LOCAL_TZ) if LOCAL_TZ is not None else ts.astimezone()
    return aware.astimezone(TBILISI).date()


def trend(db, ctx, f, by="week"):
    """შემოწმების შედეგები დროის მიხედვით — by="week" (ორშაბათი–კვირა) ან "day"; თარიღი თბილისის დროით.
    თითო ერთეულზე: checked / positive / negative / recommendation, defect_rate = უარყოფითი ÷ შემოწმებული,
    reliable = checked ≥ MIN_N (პროცენტი მცირე შერჩევაზე არ ისახება). შუალედური ცარიელი ერთეული — ნულით.
    ჭრილი — იგივე `conditions` (როლი, პერიოდი, ფილტრები), რაც KPI-ში; ჯამი KPI-ის „შემოწმებულს“ უდრის."""
    is_pos, is_neg, is_rec = _cat_exprs(db)
    rows = db.execute(select(QcItem.checked_at, is_pos.label("positive"), is_neg.label("negative"),
                             is_rec.label("recommendation"))
                      .where(conditions(ctx, f, db=db), QcItem.checked_at.is_not(None))).all()
    keys = ("checked", "positive", "negative", "recommendation")
    step = dt.timedelta(days=7 if by == "week" else 1)
    key = (lambda d: d - dt.timedelta(days=d.weekday())) if by == "week" else (lambda d: d)
    buckets = {}
    for r in rows:
        b = buckets.setdefault(key(tbilisi_date(r.checked_at)), dict.fromkeys(keys, 0))
        b["checked"] += 1
        for k in keys[1:]:
            b[k] += 1 if getattr(r, k) else 0
    if not buckets:
        return []
    first, last = min(buckets), max(buckets)
    if by == "day":                                    # დღიური — არჩეული პერიოდის ფარგლებში ცარიელი დღეებიც (≤ დღეს)
        today = dt.datetime.now(TBILISI).date()
        lo, hi = _day(f.get("date_from")), _day(f.get("date_to"))     # თბილისის კალენდარული დღე
        if lo:
            first = min(first, max(lo, last - dt.timedelta(days=MAX_DAYS)))
        if hi:
            last = max(last, min(hi, today))
    this_year = dt.datetime.now(TBILISI).year
    out, cur = [], first
    while cur <= last:
        b = buckets.get(cur, dict.fromkeys(keys, 0))
        if by == "week":
            end = cur + dt.timedelta(days=6)
            f_ = "%d.%m" if end.year == this_year else "%d.%m.%y"
            d = {"week": cur.isoformat(), "week_start": cur.isoformat(), "week_end": end.isoformat(),
                 "label": f"{cur.strftime('%d.%m')}–{end.strftime(f_)}", **b}
        else:
            d = {"day": cur.isoformat(), "label": cur.strftime("%d.%m" if cur.year == this_year else "%d.%m.%y"), **b}
        chk = d["checked"]
        d["defect_rate"] = round(100.0 * d["negative"] / chk, 1) if chk else 0.0
        # სანდოობის დამცავი (qc-dashboard-ის MIN_N): 30-ზე ნაკლებ შემოწმებაზე % არ ისახება
        d["reliable"] = chk >= MIN_N
        out.append(d)
        cur += step
    return out


MIN_N = 30


def by_operator(db, ctx, f):
    """„კონტროლის სტატისტიკა" — მხოლოდ QC მხარეს (scope.can_see_operator_stats)."""
    if not scope.can_see_operator_stats(ctx):
        return []
    days = func.count(func.distinct(func.date(QcItem.checked_at)))
    rows = db.execute(select(User.id, User.full_name.label("name"), *_agg_cols(db),
                             days.label("active_days"),
                             func.sum(case((QcItem.return_count > 0, 1), else_=0)).label("returned"))
                      .join(User, User.id == QcItem.operator_id)
                      .where(conditions(ctx, f, db=db)).group_by(User.id, User.full_name)).all()
    pend = dict(db.execute(select(QcItem.operator_id, func.count(QcItem.id))
                           .where(conditions(ctx, {**f, "date_from": "", "date_to": ""},
                                             checked_only=False, db=db), QcItem.state == D.PENDING)
                           .group_by(QcItem.operator_id)).all())
    pc = [conditions(ctx, {**f, "date_from": "", "date_to": "", "verdict": ""}, checked_only=False, db=db),
          QcItem.first_sent_at.is_not(None)]
    if f.get("date_from") and _date(f["date_from"]):
        pc.append(QcItem.first_sent_at >= _date(f["date_from"]))
    if f.get("date_to") and _date(f["date_to"], True):
        pc.append(QcItem.first_sent_at <= _date(f["date_to"], True))
    passed = dict(db.execute(select(QcItem.operator_id, func.count(QcItem.id)).where(*pc)
                             .group_by(QcItem.operator_id)).all())
    rc = rechecks_by_operator(
        db, conditions(ctx, {**f, "date_from": "", "date_to": ""}, checked_only=False, db=db),
        _date(f["date_from"]) if f.get("date_from") else None,
        _date(f["date_to"], True) if f.get("date_to") else None)
    zero = {"rechecked": 0, "confirmed": 0, "returned": 0, "clarified": 0, "closed_no_fix": 0}
    out = []
    for r in rows:
        d = _row_dict(r)
        d["pending"] = pend.get(r.id, 0)
        d["passed"] = passed.get(r.id, 0)
        d["daily_avg"] = round(d["checked"] / d["active_days"], 1) if d["active_days"] else 0
        d.update({"recheck_" + k: v for k, v in rc.get(r.id, zero).items()})
        out.append(d)
    seen = {r.id for r in rows}
    for uid, name in db.execute(select(User.id, User.full_name).where(User.id.in_(set(rc) - seen))):
        d = dict.fromkeys(out[0].keys(), 0) if out else {"checked": 0}   # T-063: შემოწმებული ოქმი არცერთს — KeyError აღარ
        d.update({"id": uid, "name": name, "passed": passed.get(uid, 0), "pending": pend.get(uid, 0)})
        d.update({"recheck_" + k: v for k, v in rc[uid].items()})
        out.append(d)
    return sorted(out, key=lambda x: -x["checked"])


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
                             QcItem.field_responded_at.is_not(None))).all()
    if group == "manager":
        per = defaultdict(list)
        for s_, r_, _l, m in rows:
            d = (r_ - s_).total_seconds() / 86400
            if d >= 0:
                per[m].append(d)
        return {m: round(statistics.median(v), 1) for m, v in per.items() if v}
    vals = [(r_ - s_).total_seconds() / 86400 for s_, r_, _l, _m in rows]
    vals = [v for v in vals if v >= 0]
    legacy = sum(1 for _s, _r, l, _m in rows if l)
    if not vals:
        return {"response_median": None, "response_p75": None, "response_n": 0,
                "response_legacy_share": 0}
    vals.sort()
    return {"response_median": round(statistics.median(vals), 1),
            "response_p75": round(vals[int(0.75 * (len(vals) - 1))], 1),
            "response_n": len(vals),
            "response_legacy_share": round(100.0 * legacy / len(rows)) if rows else 0}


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
        rows = db.execute(select(User.id, User.full_name.label("name"),
                                 func.count(QcItem.id).label("checked"),
                                 s_(QcItem.qc_error.is_(True)).label("qc_errors"),
                                 s_(QcItem.both_right.is_(True)).label("both_right"),
                                 s_(QcItem.dispute_count > 0).label("disputed"),
                                 s_(QcItem.verdict == D.NEGATIVE).label("negative"))
                          .join(User, User.id == QcItem.operator_id).where(cond)
                          .group_by(User.id, User.full_name)).all()
        per = {r.id: {**dict(r._mapping), **{m: 0 for m in D.REVIEW_MARKS}, "reviewed": 0, "qc_partial_errors": 0}
               for r in rows}
        # ნაწილობრივი შეცდომა: QC მენეჯერმა ზოგი კოდი უარყო, ზოგი დაადასტურა — ცალკე, „შეცდომა სულ“-ში არ შედის
        part = CD.partial_error_items(db)
        if part:
            for op_id, in db.execute(select(QcItem.operator_id).where(cond, QcItem.id.in_(part))):
                if op_id in per:
                    per[op_id]["qc_partial_errors"] += 1
        rev_src = {"manual": 0, "legacy": 0}
        for op_id, marks, src in db.execute(select(QcItem.operator_id, QcReview.marks, QcReview.source)
                                            .join(QcReview, QcReview.item_id == QcItem.id)
                                            .where(cond)):
            d = per.get(op_id)
            if d is None:
                continue
            d["reviewed"] += 1
            rev_src[src if src in rev_src else "manual"] += 1
            for m in marks or []:
                if m in d:
                    d[m] += 1
        # შეცდომის % (2026-11-19): ოქმები operator_error_clause-ით (ერთხელ ოქმზე; ისტორიული + ახალი) ÷ შემოწმებული
        for op_id, n in db.execute(select(QcItem.operator_id, func.count(QcItem.id))
                                   .where(cond, operator_error_clause(db)).group_by(QcItem.operator_id)):
            if op_id in per:
                per[op_id]["error_items"] = n
        for d in per.values():
            d["errors_total"] = d["qc_errors"] + sum(d[m] for m in D.ERROR_MARKS)
            d.setdefault("error_items", 0)
            d["error_rate"] = round(100.0 * d["error_items"] / d["checked"], 1) if d["checked"] else None
        out["qc_errors"] = sorted(per.values(), key=lambda x: -x["errors_total"])
        out["review_sources"] = rev_src
    if scope.can_see_false_fix_stats(ctx):
        rows = db.execute(select(User.full_name.label("name"),
                                 func.sum(QcItem.false_fix_count).label("false_fix"),
                                 func.sum(case((QcItem.return_count > 0, 1), else_=0)).label("returned_items"),
                                 func.sum(QcItem.return_count).label("returns"))
                          .join(User, User.id == QcItem.field_manager_id).where(cond)
                          .group_by(User.full_name)).all()
        out["false_fix_by_manager"] = sorted((dict(r._mapping) for r in rows),
                                             key=lambda x: -(x["returns"] or 0))
    return out


def filter_options(db, ctx):
    cond = scope.item_filter(ctx)
    # IN (…) — იგივე სია, რაც JOIN + GROUP BY; ყველა ოქმზე (true) item_people-ის JOIN qc_items-თან აღარ სრულდება
    ops = db.execute(select(User.id, User.full_name).where(LF.item_users(QcItem.operator_id, cond))
                     .order_by(User.full_name)).all() if scope.can_see_operator_stats(ctx) else []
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
    today = dt.datetime.now(TBILISI).date()
    hi = min(_day(f.get("date_to")) or today, today)
    lo = _day(f.get("date_from")) or hi - dt.timedelta(days=max_days - 1)
    lo = max(min(lo, hi), hi - dt.timedelta(days=max_days - 1))
    ff = {**f, "date_from": lo.isoformat(), "date_to": hi.isoformat()}
    per = defaultdict(lambda: defaultdict(lambda: {"checked": 0, "positive": 0, "negative": 0, "recommendation": 0}))
    for op, ts, verdict in db.execute(select(QcItem.operator_id, QcItem.checked_at, QcItem.verdict)
                                      .where(conditions(ctx, ff, db=db), QcItem.operator_id.is_not(None))):
        d = per[op][tbilisi_date(ts).isoformat()]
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
