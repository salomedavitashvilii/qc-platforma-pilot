# -*- coding: utf-8 -*-
"""დღიური გეგმის ვერშესრულება — ავტომატური გამოვლენა და განსახილველი სია (სალომე, 2026-12-11).

  • შემთხვევა: ოპერატორმა დღეს შეამოწმა 2..ნორმა−1 ოქმი. ნორმა — სტანდარტული, თარიღით (plan_fulfilment.norm: 2026-07-01-მდე
    25, მერე 35), კორექტირების მიუხედავად. 0 და 1 ოქმის დღე — არა. ისტორია — START-იდან (2026-05-01).
  • „შემოწმებული“ — ზუსტად სტატისტიკის რეპორტის წესით (stat_reports.build / ops/export_plan_shortfall.py): ოქმი ერთხელ,
    checked_at-ით, ოპერატორი — stats.checked_operator(); დაბრუნებული პასუხის გადამოწმება არ ითვლება; ისტორიული და ახალი
    ოქმები ერთად; დღე — თბილისის დროით (Excel-ის ოქმი — საკუთარი კალენდრით); არქივირებული — არა.
  • განახლება — მხოლოდ ფონური ნაკადი (Background). HTTP მოთხოვნა არასოდეს ითვლის და საკეტს არ ელოდება — მხოლოდ აღვიძებს:
      – თბილისის 21:00-ის შემდეგ დღე „დახურულია“ (cutoff); მანამდე დღევანდელი დღე არ შედის;
      – watermark settings[STATE_KEY].through — ბოლო დამუშავებული დღე. ნაბიჯი = ერთი მოკლე ტრანზაქცია (statement ≤ 60 წმ,
        lock ≤ 2 წმ), მაქსიმუმ CHUNK_DAYS დღე → commit → პაუზა. პირველი გაშვება = ისტორიული შევსება START-იდან (წყვეტის
        შემდეგ გრძელდება იქიდან, სადაც შეჩერდა); მერე — მხოლოდ ახალი დღეები, გამოტოვებულებიც (სერვერს ეძინა);
      – ერთი შემავსებელი: settings-ის სტრიქონი FOR UPDATE SKIP LOCKED — მეორე პროცესი არ ელოდება, უბრალოდ გამოტოვებს;
      – PostgreSQL-ზე ცალკე NullPool კავშირი — აპლიკაციის pool-ს (QC ოპერატორების მოთხოვნებს) არ იკავებს;
      – ბოლო დახურული დღე ყოველ ციკლზე (≤ 10 წთ) ხელახლა ითვლება — 21:00-ის შემდეგ შემოწმებული ოქმი აისახება;
      – ძველი დღეები: დღეში ერთხელ — რომელ დახურულ დღეზე შეიცვალა ოქმი (qc_items.updated_at) → მხოლოდ ის დღეები ხელახლა
        (recheck რიგი); QC მენეჯერს / ადმინს შეუძლია არჩეული პერიოდის ხელახლა დათვლა (queue_recheck);
      – ოპერატორი, რომელიც users-ში არ არის: შემთხვევა ინახება (FK არ არის, ლიმიტი არ არის — არაფერი იკარგება),
        სიასა და მრიცხველში არ ჩანს; როცა თანამშრომელი გაჩნდება, ავტომატურად გამოჩნდება. თანამშრომელი არ იქმნება;
      – კონკურენცია: შემთხვევის სტრიქონი იბლოკება (lock_cases) როგორც ფონურ დამუშავებაში, ისე კორექტირების შენახვისას.
    Snapshot-ს და სრულ სტატისტიკას არ ეხება.
  • განხილვა: შემთხვევა „განხილულია“, თუ ოპერატორს ამ დღეს report_adjustments-ში აქტიური კორექტირება აქვს (ნებისმიერი
    მიზეზით, მათ შორის NO_ADJUST — „კორექტირება არ ეკუთვნის“, ვალდებულება 100% = სტანდარტული გეგმა). აუდიტი, ხელახლა
    გახსნა და შესწორება — გეგმის კორექტირების არსებული მექანიზმით (plan_adjustments). განხილულ შემთხვევას და
    კორექტირებას ავტომატური დამუშავება არასოდეს ცვლის და არ აუქმებს.
  • ცხრილი plan_shortfalls — მხოლოდ migration-ით (scripts/migrate_plan_shortfall.py); მის გარეშე ფუნქცია უბრალოდ არ ჩანს.
"""
import datetime as dt
import logging
import os
import threading
import time

from sqlalchemy import and_, exists, func, inspect as sa_inspect, select, text
from sqlalchemy.exc import IntegrityError

from .. import domain as D
from ..models import PlanShortfall, QcItem, ReportAdjustment, Setting, User
from . import plan_fulfilment as PF
from . import stats as S

log = logging.getLogger("qcp.plan_shortfall")

TABLES = ("plan_shortfalls",)                  # main.create_all არ ქმნის — მხოლოდ migration
START = dt.date(2026, 5, 1)
CLOSE_AT = dt.time(21, 0)                      # თბილისის დრო
STATE_KEY = "plan_shortfall_state"
CHUNK_DAYS = 7                                 # ერთი ტრანზაქცია — მაქსიმუმ 7 დღე
NO_ADJUST = "no_adjust"                        # „კორექტირება არ ეკუთვნის“ — report_adjustments.kind, ვალდებულება 100%
TICK_SECONDS = 600
PAUSE_SECONDS = 1.0                            # ნაბიჯებს შორის (0.1 CPU — სხვა მოთხოვნებს დრო რჩება)
SCAN_OVERLAP = dt.timedelta(minutes=15)        # updated_at-ის სკანი — გადაფარვით (ხელახლა დათვლა იდემპოტენტურია)
MAX_RECHECK_DAYS = 62                          # ხელით ხელახლა დათვლა — ერთ ჯერზე
TX_LIMITS = ("SET LOCAL statement_timeout = '60s'", "SET LOCAL lock_timeout = '2s'")


# ── ცხრილი (migration-only) ─────────────────────────────────────────────────────────────────────────
_has: set = set()
_missing: dict = {}


def present(db) -> bool:
    """plan_shortfalls არსებობს? დადებითი — სამუდამოდ, უარყოფითი — 60 წამით (migration-თან თავსებადი)."""
    conn = db.connection()
    key = str(conn.engine.url)
    if key in _has:
        return True
    if time.monotonic() - _missing.get(key, -1e9) < 60:
        return False
    ok = sa_inspect(conn).has_table(TABLES[0])
    if ok:
        _has.add(key)
    else:
        _missing[key] = time.monotonic()
    return ok


def reset_cache():
    _has.clear()
    _missing.clear()


def enabled() -> bool:
    return os.environ.get("QCP_PLAN_SHORTFALL", "1") != "0"


# ── წესი ───────────────────────────────────────────────────────────────────────────────────────────
def cutoff(now=None) -> dt.date:
    """ბოლო „დახურული“ დღე: თბილისის 21:00-ის შემდეგ — დღევანდელი, მანამდე — გუშინდელი."""
    now = (now or dt.datetime.now(S.TBILISI)).astimezone(S.TBILISI)
    return now.date() if now.time() >= CLOSE_AT else now.date() - dt.timedelta(days=1)


def is_shortfall(n: int, day: dt.date) -> bool:
    return 2 <= n <= PF.norm(day) - 1


def day_counts(db, lo: dt.date, hi: dt.date) -> dict:
    """{(operator_id, day): შემოწმებული} — stat_reports.build-ის „შემოწმებული“ (როლის ფილტრის გარეშე: QC მენეჯერი / ადმინი)."""
    op_col = S.checked_operator()
    cond = and_(QcItem.state != D.ARCHIVED, QcItem.checked_at.is_not(None),
                *S.work_date_conditions(QcItem.checked_at, {"date_from": lo.isoformat(), "date_to": hi.isoformat()}))
    out = {}
    for op, ts, excel in db.execute(select(op_col, QcItem.checked_at, S.legacy_calendar(QcItem.checked_at))
                                    .where(cond).execution_options(yield_per=2000)):
        d = S.work_day(ts, excel)
        if op is None or not lo <= d <= hi:
            continue
        out[(op, d)] = out.get((op, d), 0) + 1
    return out


def changed_days(db, since: dt.datetime, upto: dt.date) -> set:
    """დახურული დღეები (START..upto), რომელთა შემოწმებული ოქმიც since-ის შემდეგ შეიცვალა — მხოლოდ თარიღები:
      • ახალი დღე — qc_items.updated_at (ახლანდელი checked_at);
      • ძველი დღე — checked_at-ის წინა მნიშვნელობა: undo-log (T-072, qc_event_undo.data.c.ch — თარიღის შეცვლა ან
        მოხსნა) და ადმინის „დაბრუნება ეტაპზე“ (item_reverts.tip — მდგომარეობა დაბრუნებამდე).
    Excel-ის კალენდარი წინა მნიშვნელობისთვის უცნობია → ორივე შესაძლო დღე (ზედმეტი დღის გადათვლა უვნებელია)."""
    from ..models import ItemRevert, QcEvent, QcEventUndo
    from . import item_undo as U
    out = set()

    def add(ts, excel=None):
        if isinstance(ts, str):
            try:
                ts = dt.datetime.fromisoformat(ts)
            except ValueError:
                return
        if not isinstance(ts, dt.datetime):
            return
        for d in ((S.work_day(ts, excel),) if excel is not None else (ts.date(), S.work_day(ts))):
            if START <= d <= upto:
                out.add(d)

    q = (select(QcItem.checked_at, S.legacy_calendar(QcItem.checked_at))
         .where(QcItem.updated_at >= since, QcItem.checked_at.is_not(None),
                QcItem.checked_at >= dt.datetime.combine(START - dt.timedelta(days=1), dt.time.min))
         .execution_options(yield_per=2000))
    for ts, excel in db.execute(q):
        add(ts, excel)
    if U.active(db):
        prev = (select(QcEventUndo.data).join(QcEvent, QcEvent.id == QcEventUndo.event_id)
                .where(QcEvent.at >= since).execution_options(yield_per=2000))
        for data in db.scalars(prev):
            c = (data or {}).get("c") or {}
            if "ch" in c:
                add(c["ch"])
    if sa_inspect(db.connection()).has_table(ItemRevert.__tablename__):
        for tip in db.scalars(select(ItemRevert.tip).where(ItemRevert.at >= since)):
            cols = (tip or {}).get("cols") or {}
            add(cols.get("checked_at", cols.get("ch")))
    return out


def _reviewed_clause():
    return exists().where(ReportAdjustment.operator_id == PlanShortfall.operator_id,
                          ReportAdjustment.day == PlanShortfall.day, ReportAdjustment.revoked_at.is_(None),
                          ReportAdjustment.kind != D.ADJ_COUNT)


def _reviewed_slots(db, lo, hi) -> set:
    return set(db.execute(select(ReportAdjustment.operator_id, ReportAdjustment.day).where(
        ReportAdjustment.revoked_at.is_(None), ReportAdjustment.kind != D.ADJ_COUNT,
        ReportAdjustment.day >= lo, ReportAdjustment.day <= hi)).all())


# ── watermark ──────────────────────────────────────────────────────────────────────────────────────
def _tx_limits(db):
    if db.get_bind().dialect.name == "postgresql":
        for sql in TX_LIMITS:
            db.execute(text(sql))


def _lock_state(db):
    """settings-ის სტრიქონი — FOR UPDATE SKIP LOCKED: სხვა შემავსებელი უკვე მუშაობს → None (ლოდინის გარეშე).
    populate_existing — მნიშვნელობა ყოველთვის ბაზიდან, საკეტის ქვეშ (Codex P1-04: სესიაში ადრე წაკითხული ძველი
    მდგომარეობით პარალელურად ჩადგმული recheck რიგი არ გადაიწერება)."""
    q = (select(Setting).where(Setting.key == STATE_KEY).with_for_update(skip_locked=True)
         .execution_options(populate_existing=True))
    row = db.scalars(q).first()
    if row is None and db.get(Setting, STATE_KEY) is None:
        try:
            with db.begin_nested():
                db.add(Setting(key=STATE_KEY, value={"through": None}))
        except IntegrityError:
            pass
        row = db.scalars(q).first()
    return row


def state(db) -> dict:
    row = db.get(Setting, STATE_KEY, populate_existing=True)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    return {"through": v.get("through"), "backfilled_at": v.get("backfilled_at"), "updated_at": v.get("updated_at"),
            "backfill_started_at": v.get("backfill_started_at"), "recheck": list(v.get("recheck") or [])}


def lock_cases(db, ops, lo, hi):
    """შემთხვევის სტრიქონები (ops × lo..hi) — FOR UPDATE. ერთსა და იმავე საკეტს იღებს ფონური დამუშავება (_apply) და
    კორექტირების შენახვა (plan_adjustments.apply): ფონური პროცესი reviewed-ს საკეტის შემდეგ კითხულობს, ამიტომ პარალელურად
    განხილულ შემთხვევას ვერ წაშლის; შენახვა კი შემთხვევის ახალ მდგომარეობას საკეტის ქვეშ ადარებს (შეიცვალა → 409)."""
    if not present(db):
        return []
    return db.scalars(select(PlanShortfall).where(PlanShortfall.operator_id.in_(ops), PlanShortfall.day >= lo,
                                                  PlanShortfall.day <= hi)
                      .order_by(PlanShortfall.id).with_for_update().execution_options(populate_existing=True)).all()


def _lock_days(db, days):
    """საკეტების ერთიანი იერარქია (deadlock-ის პრევენცია, Codex round 4):
      1) settings-ის სტრიქონი (მხოლოდ ფონური) / users (მხოლოდ სტატუსის შენახვა, id ↑) — ერთმანეთს არ კვეთს;
      2) plan_shortfalls — ერთ ტრანზაქციაში ერთი SELECT … FOR UPDATE, ORDER BY id ↑ (არა თარიღით და არა ნაწილ-ნაწილ);
      3) report_adjustments — ჩაწერა მხოლოდ სტატუსის გზაზე (ფონური არ კეტავს).
    ფონური ნაბიჯის რამდენიმე დიაპაზონი წინასწარ ერთად იკეტება; შემდეგი _apply-ის FOR UPDATE უკვე აღებულს ხელახლა იღებს."""
    if days:
        db.scalars(select(PlanShortfall.id).where(PlanShortfall.day.in_(sorted(set(days))))
                   .order_by(PlanShortfall.id).with_for_update()).all()


def _apply(db, lo, hi, recheck_from, now, v):
    """lo..hi: ახალი შემთხვევები; recheck_from..hi — განსახილველის რიცხვის განახლება / გაქრობა. idempotent.
    არსებული სტრიქონები ჯერ იბლოკება (FOR UPDATE, lock ≤ 2 წმ), reviewed იკითხება მხოლოდ ამის შემდეგ — პარალელურად
    განხილული შემთხვევა არ იშლება და არ იცვლება. უცნობი ოპერატორიც ინახება (FK არ არის): სიაში არ ჩანს, სანამ
    users-ში არ გაჩნდება; არაფერი იკარგება და თანამშრომელი არ იქმნება."""
    counts = day_counts(db, lo, hi)
    existing = {(r.operator_id, r.day): r for r in db.scalars(
        select(PlanShortfall).where(PlanShortfall.day >= lo, PlanShortfall.day <= hi)
        .order_by(PlanShortfall.id).with_for_update().execution_options(populate_existing=True))}
    reviewed = _reviewed_slots(db, lo, hi)
    added = 0
    for (op, day), n in counts.items():
        if not is_shortfall(n, day):
            continue
        r = existing.get((op, day))
        if r is None:
            db.add(PlanShortfall(operator_id=op, day=day, checked=n, norm=PF.norm(day), detected_at=now, updated_at=now))
            added += 1
        elif (op, day) not in reviewed and r.checked != n:
            r.checked, r.updated_at = n, now
    for (op, day), r in existing.items():
        if day >= recheck_from and (op, day) not in reviewed and not is_shortfall(counts.get((op, day), 0), day):
            db.delete(r)                              # 21:00-ის შემდეგ შეასრულა / ოქმი გადავიდა — განსახილველი აღარ არის
    return added


def _ranges(days):
    """თარიღები → თანმიმდევრული დიაპაზონები."""
    out = []
    for d in sorted(days):
        if out and d == out[-1][1] + dt.timedelta(days=1):
            out[-1][1] = d
        else:
            out.append([d, d])
    return out


def _iso(x):
    return x.isoformat(timespec="seconds")


def _step(db, v, target, stamp, first):
    """ერთი ნაბიჯი (ერთი ტრანზაქციის სამუშაო) → (ახალი შემთხვევები, რა გაკეთდა | None — საქმე აღარ არის)."""
    through = dt.date.fromisoformat(v["through"]) if v.get("through") else None
    if through is None or through < target:                       # ისტორია / ახალი დღეები (გამოტოვებულიც)
        lo = START if through is None else through + dt.timedelta(days=1)
        hi = min(target, lo + dt.timedelta(days=CHUNK_DAYS - 1))
        recheck = lo if through is None else max(START, through)
        if not v.get("backfill_started_at"):
            v["backfill_started_at"] = _iso(stamp)
        n = _apply(db, recheck, hi, recheck, stamp, v)
        v["through"] = hi.isoformat()
        if hi >= target and not v.get("backfilled_at"):
            v["backfilled_at"] = _iso(stamp)
            v.setdefault("scan_at", v["backfill_started_at"])     # შევსების დროს შეცვლილი ოქმებიც შემოწმდება
        return n, "days"
    if v.get("recheck"):                                          # მიზნობრივი ხელახლა დათვლა (ძველი დღეები)
        queue = sorted(set(v["recheck"]))
        part, v["recheck"] = queue[:CHUNK_DAYS], queue[CHUNK_DAYS:]
        _lock_days(db, [dt.date.fromisoformat(d) for d in part])   # ყველა დიაპაზონი — ერთი საკეტი, id-ის ზრდადობით
        return sum(_apply(db, lo, hi, lo, stamp, v) for lo, hi in _ranges(dt.date.fromisoformat(d) for d in part)), "recheck"
    if v.get("scan_for") != target.isoformat():                   # დღეში ერთხელ: რომელ ძველ დღეზე შეიცვალა ოქმი
        since = dt.datetime.fromisoformat(v.get("scan_at") or v["backfilled_at"]) - SCAN_OVERLAP
        v["recheck"] = sorted(d.isoformat() for d in changed_days(db, since, through) if d < through)
        v["scan_at"], v["scan_for"] = _iso(stamp), target.isoformat()
        return 0, "scan"
    if not first:
        return 0, None
    return _apply(db, through, through, through, stamp, v), "late"   # ბოლო დღე: 21:00-ის შემდეგ შემოწმებული ოქმი


def run_due(db, now=None, max_chunks=None, pause=0.0) -> int:
    """ისტორია / ახალი დღეები → recheck რიგი → შეცვლილი დღეების სკანი → ბოლო დღე. თითო ნაბიჯი — ერთი ტრანზაქცია
    (commit), ნაბიჯებს შორის pause წამი. სხვა შემავსებელი მუშაობს → მაშინვე გამოდის. → ახალი შემთხვევების რაოდენობა."""
    target = cutoff(now)
    stamp = dt.datetime.now()
    added = steps = 0
    while max_chunks is None or steps < max_chunks:
        _tx_limits(db)
        row = _lock_state(db)
        if row is None:
            db.rollback()
            break
        v = dict(row.value or {})
        n, what = _step(db, v, target, stamp, first=steps == 0)
        if what is None:
            db.rollback()
            break
        v["updated_at"] = _iso(stamp)
        row.value = v
        db.commit()
        added += n
        steps += 1
        if what == "late":
            break
        if pause:
            time.sleep(pause)
    return added


def queue_recheck(db, lo: dt.date, hi: dt.date):
    """QC მენეჯერი / ადმინი: არჩეული დახურული დღეების ხელახლა დათვლა — რიგში (ფონური ნაკადი ითვლის).
    → რიგში ჩადგმული დღეები; None — შემავსებელი ახლა მუშაობს (ლოდინის გარეშე)."""
    _tx_limits(db)
    row = _lock_state(db)
    if row is None:
        db.rollback()
        return None
    v = dict(row.value or {})
    through = dt.date.fromisoformat(v["through"]) if v.get("through") else None
    lo = max(lo, START)
    hi = min(hi, through) if through is not None else None
    if hi is None or lo > hi:
        db.rollback()
        return 0
    days = {(lo + dt.timedelta(days=i)).isoformat() for i in range((hi - lo).days + 1)}
    v["recheck"] = sorted(set(v.get("recheck") or []) | days)
    row.value = v
    db.commit()
    return len(days)


# ── სია / რაოდენობა ────────────────────────────────────────────────────────────────────────────────
def pending_count(db) -> int:
    """განსახილველი — მხოლოდ ცნობილი თანამშრომლისა (JOIN users), როგორც სიაში."""
    return db.scalar(select(func.count(PlanShortfall.id)).join(User, User.id == PlanShortfall.operator_id)
                     .where(~_reviewed_clause())) or 0


def unknown_count(db) -> int:
    """შემთხვევები, რომელთა ოპერატორი users-ში ჯერ არ არის (ინახება; თანამშრომლის გაჩენისას ავტომატურად გამოჩნდება)."""
    return db.scalar(select(func.count(PlanShortfall.id)).where(
        ~exists().where(User.id == PlanShortfall.operator_id))) or 0


def listing(db) -> list:
    from . import plan_adjustments as PA
    rows = db.execute(select(PlanShortfall, User.full_name).join(User, User.id == PlanShortfall.operator_id)
                      .order_by(User.full_name, PlanShortfall.day)).all()
    if not rows:
        return []
    days = [r.day for r, _ in rows]
    adj = {}
    for a in db.scalars(select(ReportAdjustment).where(
            ReportAdjustment.revoked_at.is_(None), ReportAdjustment.kind != D.ADJ_COUNT,
            ReportAdjustment.day >= min(days), ReportAdjustment.day <= max(days)).order_by(ReportAdjustment.id)):
        adj[(a.operator_id, a.day)] = a
    by = {a.created_by_id for a in adj.values() if a.created_by_id}
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(by or {-1}))).all())
    out = []
    for r, name in rows:
        a = adj.get((r.operator_id, r.day))
        item = {"id": r.id, "operator_id": r.operator_id, "name": name, "day": r.day.isoformat(), "checked": r.checked,
                "norm": r.norm, "remaining": max(0, r.norm - r.checked), "pct": round(100.0 * r.checked / r.norm, 1),
                "status": "reviewed" if a is not None else "pending", "review": None}
        if a is not None:
            share = 0.0 if a.kind in D.PLAN_ZERO_KINDS else (100 if a.obligation_pct is None else a.obligation_pct) / 100.0
            plan = r.norm * share
            item["review"] = {"reason": a.kind, "label": PA.LABELS.get(a.kind, D.REPORT_ADJ_KINDS.get(a.kind, a.kind)),
                              "pct": round(share * 100), "group": a.delta or a.id, "adjustment_id": a.id,
                              "comment": a.note, "by": names.get(a.created_by_id),
                              "at": a.created_at.isoformat() if a.created_at else None,
                              "adjusted_plan": round(plan, 2),
                              "adjusted_pct": round(100.0 * r.checked / plan, 1) if plan else None}
        out.append(item)
    return out


def phase(st) -> str:
    """waiting — ჯერ არ დაწყებულა; backfilling — ისტორია ივსება; ready."""
    if st["backfilled_at"]:
        return "ready"
    return "backfilling" if st["backfill_started_at"] else "waiting"


def behind(st, now=None) -> bool:
    """ფონურ შემავსებელს საქმე აქვს? (GET მხოლოდ აღვიძებს — თავად არ ითვლის)"""
    return st["through"] is None or dt.date.fromisoformat(st["through"]) < cutoff(now) or bool(st["recheck"])


def summary(db) -> dict:
    if not present(db):
        return {"available": False, "pending": 0, "rows": [], "through": None, "backfilled": False}
    st = state(db)
    return {"available": True, "pending": pending_count(db), "rows": listing(db), "through": st["through"],
            "backfilled": bool(st["backfilled_at"]), "phase": phase(st), "cutoff": cutoff().isoformat(),
            "recheck": len(st["recheck"]), "orphans": unknown_count(db), "error": background.last_error,
            "close_at": CLOSE_AT.strftime("%H:%M"), "start": START.isoformat()}


def badge(db) -> dict:
    """მსუბუქი: მრიცხველი + ფაზა (ერთი COUNT და settings-ის ერთი სტრიქონი; სია არა)."""
    if not present(db):
        return {"available": False, "pending": 0, "phase": None}
    return {"available": True, "pending": pending_count(db), "phase": phase(state(db))}


def badge_count(db) -> int:
    """სტატისტიკის ღილაკის მრიცხველი — ერთი COUNT (ცხრილის გარეშე 0)."""
    try:
        return pending_count(db) if present(db) else 0
    except Exception:  # noqa: BLE001 — მრიცხველი გვერდს არ აგდებს
        return 0


# ── ფონური გაშვება (lifespan) ─────────────────────────────────────────────────────────────────────────
_bg_engine = None


def _session():
    """PostgreSQL: ცალკე NullPool კავშირი (მხოლოდ ნაბიჯის დროს) — აპლიკაციის pool-ს არ იკავებს. SQLite — ჩვეულებრივი სესია."""
    global _bg_engine
    from sqlalchemy.orm import Session
    from ..db import SessionLocal, engine
    if engine.dialect.name != "postgresql":
        return SessionLocal()
    if _bg_engine is None:
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool
        _bg_engine = create_engine(engine.url, poolclass=NullPool, future=True,
                                   connect_args={"application_name": "qcp-plan-shortfall"})
    return Session(_bg_engine, autoflush=False, expire_on_commit=False)


class Background:
    def __init__(self):
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.last_error = None                    # {"at", "type"} — მხოლოდ შეცდომის ტიპი (მონაცემი / ტექსტი არა)

    def start(self):
        if enabled() and (self.thread is None or not self.thread.is_alive()):
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, name="qcp-plan-shortfall", daemon=True)
            self.thread.start()

    def run_once(self, pause=PAUSE_SECONDS):
        with _session() as db:
            n = run_due(db, pause=pause) if present(db) else 0
        self.last_error = None
        if n:
            log.info("plan shortfalls: %d new", n)
        return n

    def _run(self):
        self.wake.wait(30)                            # ჩართვისას — სხვა startup სამუშაოს შემდეგ
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.run_once()
            except Exception as e:  # noqa: BLE001 — შემდეგ ციკლზე გრძელდება watermark-იდან (commit-ამდე არაფერი იწერება)
                self.last_error = {"at": _iso(dt.datetime.now()), "type": type(e).__name__}
                log.warning("plan shortfall run failed: %s", type(e).__name__)
            self.wake.wait(TICK_SECONDS)

    def poke(self):
        self.wake.set()

    def shutdown(self):
        self.stop.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=5)


background = Background()
