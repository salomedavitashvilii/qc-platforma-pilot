# -*- coding: utf-8 -*-
"""დღიური გეგმის ვერშესრულება — ავტომატური გამოვლენა და განსახილველი სია (სალომე, 2026-12-11).

  • შემთხვევა: ოპერატორმა დღეს შეამოწმა 2..ნორმა−1 ოქმი. ნორმა — სტანდარტული, თარიღით (plan_fulfilment.norm: 2026-07-01-მდე
    25, მერე 35), კორექტირების მიუხედავად. 0 და 1 ოქმის დღე — არა. ისტორია — START-იდან (2026-05-01).
  • „შემოწმებული“ — ზუსტად სტატისტიკის რეპორტის წესით (stat_reports.build / ops/export_plan_shortfall.py): ოქმი ერთხელ,
    checked_at-ით, ოპერატორი — stats.checked_operator(); დაბრუნებული პასუხის გადამოწმება არ ითვლება; ისტორიული და ახალი
    ოქმები ერთად; დღე — თბილისის დროით (Excel-ის ოქმი — საკუთარი კალენდრით); არქივირებული — არა.
  • განახლება: თბილისის 21:00-ის შემდეგ დღე „დახურულია“ (cutoff); მანამდე დღევანდელი დღე არ შედის. watermark
    (settings[STATE_KEY].through) — ბოლო დამუშავებული დღე; ყოველი გაშვება ამუშავებს მხოლოდ through..cutoff-ს (გამოტოვებული
    დღეებიც, თუ სერვერს ეძინა), 31-დღიან ნაწილებად, თითო ნაწილი — ერთი ტრანზაქცია (settings-ის სტრიქონის FOR UPDATE —
    ორი worker ერთდროულად არ ამუშავებს). პირველი გაშვება = ისტორიული შევსება START-იდან; მერე — მხოლოდ ახალი დღეები.
    through-ის დღე ხელახლა მოწმდება (21:00-ის შემდეგ შემოწმებული ოქმი): განსახილველის რიცხვი ახლდება, გეგმა შესრულდა → ქრება.
    Snapshot-ს და სრულ სტატისტიკას არ ეხება.
  • განხილვა: შემთხვევა „განხილულია“, თუ ოპერატორს ამ დღეს report_adjustments-ში აქტიური კორექტირება აქვს (ნებისმიერი
    მიზეზით, მათ შორის NO_ADJUST — „კორექტირება არ ეკუთვნის“, ვალდებულება 100% = სტანდარტული გეგმა). აუდიტი, ხელახლა
    გახსნა და შესწორება — გეგმის კორექტირების არსებული მექანიზმით (plan_adjustments). განხილულს ავტომატური გაშვება არ ცვლის.
  • ცხრილი plan_shortfalls — მხოლოდ migration-ით (scripts/migrate_plan_shortfall.py); მის გარეშე ფუნქცია უბრალოდ არ ჩანს.
"""
import datetime as dt
import logging
import os
import threading
import time

from sqlalchemy import and_, exists, func, inspect as sa_inspect, select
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
CHUNK_DAYS = 31
NO_ADJUST = "no_adjust"                        # „კორექტირება არ ეკუთვნის“ — report_adjustments.kind, ვალდებულება 100%
TICK_SECONDS = 600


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


def _reviewed_clause():
    return exists().where(ReportAdjustment.operator_id == PlanShortfall.operator_id,
                          ReportAdjustment.day == PlanShortfall.day, ReportAdjustment.revoked_at.is_(None),
                          ReportAdjustment.kind != D.ADJ_COUNT)


def _reviewed_slots(db, lo, hi) -> set:
    return set(db.execute(select(ReportAdjustment.operator_id, ReportAdjustment.day).where(
        ReportAdjustment.revoked_at.is_(None), ReportAdjustment.kind != D.ADJ_COUNT,
        ReportAdjustment.day >= lo, ReportAdjustment.day <= hi)).all())


# ── watermark ──────────────────────────────────────────────────────────────────────────────────────
def _lock_state(db):
    q = select(Setting).where(Setting.key == STATE_KEY).with_for_update()
    row = db.scalars(q).first()
    if row is None:
        try:
            with db.begin_nested():
                db.add(Setting(key=STATE_KEY, value={"through": None}))
        except IntegrityError:
            pass
        row = db.scalars(q.execution_options(populate_existing=True)).first()
    return row


def state(db) -> dict:
    row = db.get(Setting, STATE_KEY)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    return {"through": v.get("through"), "backfilled_at": v.get("backfilled_at"), "updated_at": v.get("updated_at")}


def _apply(db, lo, hi, recheck_from, now):
    """lo..hi: ახალი შემთხვევები; recheck_from..hi — განსახილველის რიცხვის განახლება / გაქრობა. idempotent."""
    counts = day_counts(db, lo, hi)
    existing = {(r.operator_id, r.day): r for r in db.scalars(
        select(PlanShortfall).where(PlanShortfall.day >= lo, PlanShortfall.day <= hi))}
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


def run_due(db, now=None, max_chunks=None) -> int:
    """through+1..cutoff (და through-ის დღე ხელახლა). → ახალი შემთხვევების რაოდენობა. თითო ნაწილი — commit."""
    target = cutoff(now)
    stamp = dt.datetime.now()
    added = chunks = 0
    while max_chunks is None or chunks < max_chunks:
        row = _lock_state(db)
        v = dict(row.value or {})
        through = dt.date.fromisoformat(v["through"]) if v.get("through") else None
        if through is not None and through >= target:
            db.rollback()
            break
        lo = START if through is None else through + dt.timedelta(days=1)
        hi = min(target, lo + dt.timedelta(days=CHUNK_DAYS - 1))
        recheck = lo if through is None else max(START, through)
        added += _apply(db, recheck, hi, recheck, stamp)
        v.update(through=hi.isoformat(), updated_at=stamp.isoformat(timespec="seconds"))
        if through is None:
            v["backfill_started_at"] = stamp.isoformat(timespec="seconds")
        if hi >= target and not v.get("backfilled_at"):
            v["backfilled_at"] = stamp.isoformat(timespec="seconds")
        row.value = v
        db.commit()
        chunks += 1
    return added


# ── სია / რაოდენობა ────────────────────────────────────────────────────────────────────────────────
def pending_count(db) -> int:
    return db.scalar(select(func.count(PlanShortfall.id)).where(~_reviewed_clause())) or 0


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


def summary(db) -> dict:
    if not present(db):
        return {"available": False, "pending": 0, "rows": [], "through": None, "backfilled": False}
    st = state(db)
    return {"available": True, "pending": pending_count(db), "rows": listing(db), "through": st["through"],
            "backfilled": bool(st["backfilled_at"]), "close_at": CLOSE_AT.strftime("%H:%M"), "start": START.isoformat()}


def badge_count(db) -> int:
    """სტატისტიკის ღილაკის მრიცხველი — ერთი COUNT (ცხრილის გარეშე 0)."""
    try:
        return pending_count(db) if present(db) else 0
    except Exception:  # noqa: BLE001 — მრიცხველი გვერდს არ აგდებს
        return 0


# ── ფონური გაშვება (lifespan): ყოველ TICK_SECONDS-ში — მხოლოდ settings-ის ერთი სტრიქონი, თუ საქმე არ არის ───────
class Background:
    def __init__(self):
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if enabled() and (self.thread is None or not self.thread.is_alive()):
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, name="qcp-plan-shortfall", daemon=True)
            self.thread.start()

    def _run(self):
        from ..db import SessionLocal
        self.wake.wait(30)                            # ჩართვისას — სხვა startup სამუშაოს შემდეგ
        while not self.stop.is_set():
            self.wake.clear()
            try:
                with SessionLocal() as db:
                    if present(db):
                        n = run_due(db)
                        if n:
                            log.info("plan shortfalls: %d new", n)
            except Exception as e:  # noqa: BLE001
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
