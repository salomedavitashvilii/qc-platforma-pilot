# -*- coding: utf-8 -*-
"""
QC ოპერატორების შედარებითი სვეტოვანი სტატისტიკა (2026-11-17) — ყველა ოპერატორი, დღე / კვირა / თვე.

ფილტრები = `stats.conditions` (როლის ხილვადობა, ახალი / ისტორიული / ყველა, ზონა, ოპერატორი, სახეობა, ვერდიქტი,
მდგომარეობა, ხარვეზის კოდი / ჯგუფი / სიმძიმე) — იგივე, რაც /stats-ის დანარჩენ ნაწილში. თარიღი თბილისის დროით.

მეტრიკები — ოქმი, კოდი და მოვლენა ერთმანეთში **არ ირევა** (METRICS-ის `unit`):
  passed        ოქმი    პირველად გაგზავნილი (first_sent_at) პერიოდში, ნებისმიერი ვერდიქტით = „გავლილი“
  checked       ოქმი    სტატუსი მიენიჭა (checked_at) პერიოდში — უარყოფითის % მნიშვნელი (= KPI „შემოწმებული“)
  negative      ოქმი    checked-იდან ვერდიქტით „უარყოფითი“
  negative_rate %       negative ÷ checked × 100 (checked < MIN_N → reliable=false)
  defects       კოდი    დადასტურებული ხარვეზის კოდები უარყოფით ოქმებზე (ერთ ოქმზე რამდენიმე; QC მენეჯერის მიერ
                        უარყოფილი კოდი არ ითვლება — code_decisions) — **არა** ოქმების რაოდენობა
  rechecked     მოვლენა დაბრუნებული (ველის) პასუხის დამუშავება: ოპერატორის qc_confirmed / qc_returned /
                        clarification_resolved მოვლენა პერიოდში (ვინც შეასრულა); ისტორიულ ოქმებს ასეთი მოვლენა არ აქვს
  daily_avg     ოქმი/დღე „აქტიური დღის საშუალო“ = checked ÷ აქტიური დღე (დღე, როცა ≥1 ოქმი შემოწმდა; სალომე,
                        2026-11-17); bucket-ში — იგივე, ამ bucket-ის აქტიური დღეებით. active_days — ამ დღეების რაოდენობა
ისტორიულ ოქმებზე ოპერატორი Excel-ის ფურცლიდანაა; ვინც ვერ დადგინდა (operator_id = NULL) — `unassigned`-ში, სვეტად არა.
"""
import datetime as dt
from collections import Counter, defaultdict

from sqlalchemy import select

from .. import domain as D
from ..models import DefectCode, QcEvent, QcItem, QcItemCode, User, UserRole
from . import code_decisions as CD
from . import stats as S

ROLES = (D.QC_MANAGER, D.ADMIN, D.COORDINATOR, D.HEAD_OF_SERVICE)
BY = ("day", "week", "month")
DEFAULT_SPAN = {"day": 30, "week": 12 * 7, "month": 365}
MAX_BUCKETS = 400
METRICS = {
    "passed": {"label": "გავლილი ოქმები", "unit": "ოქმი"},
    "checked": {"label": "სტატუსმინიჭებული ოქმები", "unit": "ოქმი"},
    "negative": {"label": "უარყოფითი გადაწყვეტილებები", "unit": "ოქმი"},
    "negative_rate": {"label": "უარყოფითის წილი", "unit": "%"},
    "defects": {"label": "აღმოჩენილი ხარვეზები (კოდები)", "unit": "კოდი"},
    "rechecked": {"label": "დაბრუნებული პასუხების დამუშავება", "unit": "მოვლენა"},
    "daily_avg": {"label": "აქტიური დღის საშუალო", "unit": "ოქმი/დღე"},
    "adj_daily_avg": {"label": "კორექტირებული დღიური საშუალო", "unit": "ოქმი/დღე"},
    "plan_pct": {"label": "გეგმის შესრულება", "unit": "%"},
    "positive": {"label": "დადებითი გადაწყვეტილებები", "unit": "ოქმი"},
    "recommendation": {"label": "რეკომენდაციები", "unit": "ოქმი"},
    "positive_rate": {"label": "დადებითის წილი", "unit": "%"},
    "recommendation_rate": {"label": "რეკომენდაციის წილი", "unit": "%"},
    "rechecked_items": {"label": "უნიკალური გადამოწმებული ოქმები", "unit": "ოქმი"},
}
COUNTS = ("passed", "checked", "positive", "negative", "recommendation", "defects", "rechecked")


def allowed(ctx) -> bool:
    return ctx.role in ROLES


def _bucket(d: dt.date, by: str) -> dt.date:
    if by == "week":
        return d - dt.timedelta(days=d.weekday())
    if by == "month":
        return d.replace(day=1)
    return d


def _next(d: dt.date, by: str) -> dt.date:
    if by == "week":
        return d + dt.timedelta(days=7)
    if by == "month":
        return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return d + dt.timedelta(days=1)


def _label(d: dt.date, by: str) -> str:
    if by == "month":
        return d.strftime("%m.%Y")
    if by == "week":
        return f"{d:%d.%m}–{d + dt.timedelta(days=6):%d.%m}"
    return d.strftime("%d.%m")


def _range(f, by):
    today = S.stats_today()
    lo, hi = S._day(f.get("date_from")), S._day(f.get("date_to"))
    hi = min(hi or today, today)
    if lo is None:
        lo = _bucket(hi, by) - dt.timedelta(weeks=11) if by == "week" else hi - dt.timedelta(days=DEFAULT_SPAN[by] - 1)
    bound = _bucket(hi, by)
    if by == "month":
        month = bound.year * 12 + bound.month - MAX_BUCKETS
        bound = dt.date(month // 12, month % 12 + 1, 1)
    else:
        bound -= dt.timedelta(days=(MAX_BUCKETS - 1) * (7 if by == "week" else 1))
    return max(min(lo, hi), bound), hi


def series(db, ctx, f, by="week") -> dict:
    with CD.request_cache(db):
        return _series(db, ctx, f, by)


def _series(db, ctx, f, by="week") -> dict:
    """{"by", "date_from", "date_to", "calendar_days", "buckets": [{key, label, days}], "metrics": METRICS,
    "operators": [{id, name, active, totals{...}, series{metric: [...]}}], "unassigned": {...}, "reliable_min": MIN_N}."""
    if not allowed(ctx):
        return {"operators": [], "buckets": [], "metrics": METRICS, "denied": True}
    by = by if by in BY else "week"
    lo, hi = _range(f, by)
    ff = {**f, "date_from": lo.isoformat(), "date_to": hi.isoformat()}
    t1, t2 = S._date(ff["date_from"]), S._date(ff["date_to"], True)
    sender, checker = S.sender_operator(), S.checked_operator()
    nodate = S.event_item_conditions(db, ctx, ff)
    dated = S.conditions(ctx, ff, db=db, operator_col=checker)
    passed = S.conditions(ctx, {**ff, "date_from": "", "date_to": ""},
                          checked_only=False, db=db, operator_col=sender)
    selected = S.operator_ids(f)

    keys, cur = [], _bucket(lo, by)
    while cur <= hi and len(keys) < MAX_BUCKETS:
        keys.append(cur)
        cur = _next(cur, by)
    days_in = {k: (min(_next(k, by), hi + dt.timedelta(days=1)) - max(k, lo)).days for k in keys}
    pos = {k: n for n, k in enumerate(keys)}
    data = defaultdict(lambda: {m: [0] * len(keys) for m in COUNTS})
    active_days = defaultdict(set)                           # დღეები ≥1 შემოწმებით (checked_at)
    daycnt = defaultdict(lambda: defaultdict(int))           # გეგმის შესრულება (services/plan_fulfilment)
    rechecked_items = defaultdict(lambda: defaultdict(set))

    def add(op, day, metric):
        b = _bucket(day, by)
        if b in pos:
            data[op][metric][pos[b]] += 1

    for op, ts, excel in db.execute(select(sender, QcItem.first_sent_at, S.legacy_calendar(QcItem.first_sent_at)).where(
            passed, S.passed_condition(), *S.work_date_conditions(QcItem.first_sent_at, ff))):
        add(op, S.work_day(ts, excel), "passed")
    calendar = S.legacy_calendar(QcItem.checked_at)
    for op, ts, verdict, excel in db.execute(select(checker, QcItem.checked_at, QcItem.verdict, calendar).where(dated)):
        day = S.work_day(ts, excel)
        add(op, day, "checked")
        active_days[op].add(day)
        daycnt[op][day] += 1
        if verdict in D.FINAL_VERDICTS:
            add(op, day, verdict)
    for op, ts, excel in db.execute(select(checker, QcItem.checked_at, calendar)
                             .join(QcItemCode, QcItemCode.item_id == QcItem.id)
                             .join(DefectCode, DefectCode.code == QcItemCode.code)
                             .where(dated, QcItem.verdict == D.NEGATIVE, CD.confirmed_codes(db))):
        add(op, S.work_day(ts, excel), "defects")
    rechecks = select(QcEvent.actor_id, QcEvent.at, QcEvent.item_id).join(QcItem).where(
        nodate, QcEvent.action.in_(S.RECHECK_ACTIONS), QcEvent.actor_role == D.QC_OPERATOR,
        QcEvent.at >= t1, QcEvent.at <= t2)
    if selected:
        rechecks = rechecks.where(QcEvent.actor_id.in_(selected))
    for actor, ts, item_id in db.execute(rechecks):
        day = S.tbilisi_date(ts)
        add(actor, day, "rechecked")
        rechecked_items[actor][_bucket(day, by)].add(item_id)

    ops = {u.id: u for u in db.scalars(select(User).join(UserRole).where(UserRole.role == D.QC_OPERATOR))}
    from . import plan_fulfilment as PF
    ids = {i for i, u in ops.items() if u.active} | {i for i in data if i is not None} | PF.operators_for(db, f, lo, hi)
    if selected:
        ids &= selected
    missing = ids - set(ops)
    if missing:
        ops.update({u.id: u for u in db.scalars(select(User).where(User.id.in_(missing)))})
    total_days = (hi - lo).days + 1
    obl = PF.obligations(db, ids | set(data), lo, hi)
    adj = not PF.item_filtered(f)                            # ოქმის ფილტრი — დღე მხოლოდ კორექტირებით არა (P2-02)

    def pack(op):
        d, active = data.get(op, zero), active_days.get(op, set())
        totals = {m: sum(d[m]) for m in COUNTS}
        ser = {m: list(d[m]) for m in COUNTS}
        for verdict in D.FINAL_VERDICTS:
            rate = verdict + "_rate"
            ser[rate] = [round(100.0 * n / c, 1) if c else None for n, c in zip(d[verdict], d["checked"])]
            totals[rate] = round(100.0 * totals[verdict] / totals["checked"], 1) if totals["checked"] else None
        items = rechecked_items.get(op, {})
        ser["rechecked_items"] = [len(items.get(k, ())) for k in keys]
        totals["rechecked_items"] = len(set().union(*items.values()))
        act = Counter(_bucket(x, by) for x in (active or ()))
        ser["daily_avg"] = [round(c / act[k], 1) if act.get(k) else 0 for c, k in zip(d["checked"], keys)]
        totals["reliable"] = totals["checked"] >= S.MIN_N
        totals["daily_avg"] = round(totals["checked"] / len(active), 1) if active else 0
        totals["active_days"] = len(active or ())
        cnt, ob = daycnt.get(op, {}), obl.get(op, {})
        per = PF.grouped(cnt, ob, key=lambda d: _bucket(d, by), keep=lambda d: lo <= d <= hi, adj_days=adj)
        ser["plan_pct"] = [per.get(k, {}).get("plan_pct") for k in keys]
        ser["adj_daily_avg"] = [per.get(k, {}).get("adj_day_avg") for k in keys]
        whole = PF.summarize(cnt, ob, keep=lambda d: lo <= d <= hi, adj_days=adj)
        totals["plan_pct"], totals["adj_daily_avg"], totals["plan"] = whole["plan_pct"], whole["adj_day_avg"], whole["plan"]
        return totals, ser

    zero = {m: [0] * len(keys) for m in COUNTS}
    out = []
    for i in ids:
        totals, ser = pack(i)
        out.append({"id": i, "name": ops[i].full_name if i in ops else "—", "active": bool(ops[i].active) if i in ops
                    else False, "totals": totals, "series": ser})
    out.sort(key=lambda x: (-x["totals"]["passed"], x["name"]))
    un_totals, _ = pack(None)
    return {"by": by, "date_from": lo.isoformat(), "date_to": hi.isoformat(), "calendar_days": total_days,
            "buckets": [{"key": k.isoformat(), "label": _label(k, by), "days": days_in[k]} for k in keys],
            "metrics": METRICS, "operators": out, "unassigned": un_totals, "reliable_min": S.MIN_N,
            "source": f.get("source"), "denied": False}
