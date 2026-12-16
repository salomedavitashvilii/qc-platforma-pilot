# -*- coding: utf-8 -*-
"""T-043 — ერთი საკადასტრო კოდი მხოლოდ ერთხელ ნაწილდება (ოთხივე გზა: Desktop API, Hosted `/distribution`, T-035 Excel,
სპორადული).

ბიზნესწესი (სალომე, 2026-11-25): ნებისმიერი არსებული ჩანაწერი ამ კოდით — ნებისმიერი kind / state (არქივირებული,
დასრულებული, ისტორიული, სპორადული ↔ სისტემური) — ბლოკავს **ახალი** ჩანაწერის შექმნას. სხვა ოქმის ნომერი
საფუძველი არ არის. გამონაკლისი / ვადა / override — არა. არსებული ჩანაწერი (მისი განახლება, QC, გადანაწილება,
სპორადულში გადაყვანა, გაუქმება) არ იცვლება.

- `norm_code` / `norm_code_sql` — კოდი whitespace-ის გარეშე: ზუსტად `str.split()`-ის 29 სიმბოლო, Python = SQL (T-042).
- `begin_locked` — ერთი საერთო საკეტი **ტრანზაქციის ბოლომდე**: PostgreSQL `pg_advisory_xact_lock(420042)`,
  SQLite `BEGIN IMMEDIATE`. ყველა გზა მას იღებს **პირველივე ნაბიჯად** (სხვა საკეტამდე) → ერთი რიგი, deadlock-ის გარეშე.
  commit / rollback ათავისუფლებს (PG: xact lock; SQLite: ტრანზაქციის დასრულება).
- `existing_by_code` — ჯგუფური მოძიება (IN ≤ 500), N+1-ის გარეშე.
- `STATS` — ბოლო 200 საკეტის ლოდინი / დაკავება (ms); ნელი → log.warning.
"""
import collections
import logging
import threading
import time

from sqlalchemy import event, func, literal, select, text
from sqlalchemy.orm import Session

from ..models import QcItem

log = logging.getLogger("qcp.cad_guard")

LOCK_KEY = 420042                       # T-042-ის key — ოთხივე გზისთვის ერთი
CHUNK = 500
WS = ("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0          "
      "      　")
_WS_TABLE = {ord(c): None for c in WS}
SLOW_WAIT_MS, SLOW_HOLD_MS = 2000, 10000
STATS = collections.deque(maxlen=200)
_stats_lock = threading.Lock()


def norm_code(s) -> str:
    return str(s or "").translate(_WS_TABLE)


def norm_code_sql(col):
    e = col
    for c in WS:
        e = func.replace(e, literal(c), literal(""))
    return e


def begin_locked(db, path="?"):
    """🔐 საერთო საკეტი, ტრანზაქციის დასაწყისში. წინა (წაკითხვის) ORM ტრანზაქცია იხურება; ჩაუწერელი ცვლილება
    სესიაში → RuntimeError (ჩუმად არ იკარგება)."""
    if db.new or db.dirty or db.deleted:
        raise RuntimeError("cad_guard.begin_locked: the session has pending changes")
    db.rollback()
    t0 = time.perf_counter()
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    else:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    t1 = time.perf_counter()
    db.info["cad_lock"] = (path, t1, (t1 - t0) * 1000)


def _released(session, outcome):
    hit = session.info.pop("cad_lock", None)
    if hit is None:
        return
    path, t1, wait_ms = hit
    hold_ms = (time.perf_counter() - t1) * 1000
    rec = {"path": path, "wait_ms": round(wait_ms, 1), "hold_ms": round(hold_ms, 1), "outcome": outcome}
    with _stats_lock:
        STATS.append(rec)
    (log.warning if wait_ms > SLOW_WAIT_MS or hold_ms > SLOW_HOLD_MS else log.debug)(
        "cad lock %s: wait %.0f ms, held %.0f ms (%s)", path, wait_ms, hold_ms, outcome)


# QA P2 (2026-11-25): after_commit / after_rollback SAVEPOINT-ზეც (begin_nested) ირთვება — ისინი მხოლოდ შედეგს
# ინიშნავენ; მეტრიკა იხურება მხოლოდ **გარე** ტრანზაქციის დასრულებაზე (საკეტი სწორედ მაშინ თავისუფლდება).
# QA P2 (2026-11-25, მეორე): SAVEPOINT-ის commit-ზე `after_commit` ირთვება და `in_nested_transaction()` = True —
# ასეთი შედეგი არ ითვლება. `Session.close()` / გარე rollback-ი `after_rollback`-ს ყოველთვის არ რთავს — ამიტომ
# ნაგულისხმევი შედეგი „rollback“-ია და „commit“ მხოლოდ გარე ტრანზაქციის commit-ზე იწერება.
@event.listens_for(Session, "after_commit")
def _after_commit(session):
    if "cad_lock" in session.info and not session.in_nested_transaction():
        session.info["cad_lock_outcome"] = "commit"


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    if "cad_lock" in session.info and not session.in_nested_transaction():
        session.info["cad_lock_outcome"] = "rollback"


@event.listens_for(Session, "after_transaction_end")
def _after_transaction_end(session, transaction):
    if transaction.parent is None and not transaction.nested:
        _released(session, session.info.pop("cad_lock_outcome", "rollback"))


def existing_by_code(db, codes) -> dict:
    """{ნორმალიზებული კოდი: [Row(id, cadcode, protocol_number, kind, state, is_legacy)]} — ყველა kind / state."""
    keys = sorted({norm_code(c) for c in codes} - {""})
    out = {}
    expr = norm_code_sql(QcItem.cadcode)
    cols = (QcItem.id, QcItem.cadcode, QcItem.protocol_number, QcItem.kind, QcItem.state, QcItem.is_legacy)
    for i in range(0, len(keys), CHUNK):
        for r in db.execute(select(*cols).where(expr.in_(keys[i:i + CHUNK]))):
            out.setdefault(norm_code(r.cadcode), []).append(r)
    return out
