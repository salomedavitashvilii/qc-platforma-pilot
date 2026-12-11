# -*- coding: utf-8 -*-
"""plan_shortfall background backfill benchmark (synthetic data only, GitHub Actions CI only).

Refuses to run unless QCP_DATABASE_URL is a local PostgreSQL database named qcp_bench* / qcp_test* and that database is
empty. Note: with QCP_AGENT=1 app.config accepts only qcp_test* names, so use e.g. qcp_test_bench, and a non-superuser
role (app.db.verify_database). Seeds fake operators ("Operator 001", example.com), QC items and events, then measures
services.plan_shortfall: backfill, connections, steady-state calls, table sizes.

    QCP_DATABASE_URL=postgresql+psycopg://bench@127.0.0.1:5432/qcp_test_bench python scripts/bench_plan_shortfall.py
"""
import argparse
import datetime as dt
import os
import random
import statistics
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BATCH = 5000
UNKNOWN_OP = 999999


def stop(msg):
    print(f"STOP: {msg}")
    sys.exit(2)


def guard():
    raw = os.environ.get("QCP_DATABASE_URL", "")
    try:
        u = make_url(raw)
    except Exception:  # noqa: BLE001 - never echo the URL
        stop("QCP_DATABASE_URL is missing or unparsable")
    name = u.database or ""
    if u.get_backend_name() != "postgresql":
        stop("QCP_DATABASE_URL must be PostgreSQL")
    if u.host not in ("localhost", "127.0.0.1"):
        stop("database host must be localhost / 127.0.0.1")
    if not name.startswith(("qcp_bench", "qcp_test")):
        stop("database name must start with qcp_bench or qcp_test")
    os.environ["QCP_DATABASE_EXPECT"] = name
    os.environ["QCP_AGENT"] = "1"
    os.environ["QCP_PLAN_SHORTFALL"] = "0"
    os.environ.setdefault("QCP_DATA_DIR", tempfile.mkdtemp(prefix="qcp_bench_"))
    return name


def ms(sec):
    return f"{sec * 1000:.1f} ms"


def median_time(fn, n=5):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t)
    return statistics.median(out)


def rss_mb():
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def seed(engine, args, D, M):
    rng = random.Random(args.seed)
    from sqlalchemy import insert
    ops = list(range(1, args.operators + 1))
    with engine.begin() as c:
        c.execute(insert(M.User.__table__), [
            {"id": i, "full_name": f"Operator {i:03d}", "name_key": f"operator {i:03d}",
             "email": f"operator{i:03d}@example.com", "active": True, "is_demo": True, "source": "bench"} for i in ops])
        c.execute(insert(M.UserRole.__table__), [{"user_id": i, "role": D.QC_OPERATOR} for i in ops])
    day, end = dt.date(2026, 5, 1), dt.date(2026, 12, 10)
    items, events, n = [], [], {"items": 0, "events": 0, "legacy": 0, "unknown": 0, "days": 0}

    def flush():
        if items:
            with engine.begin() as c:
                c.execute(insert(M.QcItem.__table__), items)
                c.execute(insert(M.QcEvent.__table__), events)
            n["items"] += len(items)
            n["events"] += len(events)
            items.clear()
            events.clear()

    while day <= end:
        if day.weekday() < 5 or rng.random() < 0.1:
            n["days"] += 1
            legacy_day = day < dt.date(2026, 7, 1) and rng.random() < args.legacy_share
            for op in ops:
                r = rng.random()
                k = 0 if r < 0.05 else 1 if r < 0.08 else rng.randint(2, 34) if r < 0.23 else \
                    max(0, round(args.per_day * rng.uniform(0.5, 1.5)))
                for _ in range(k):
                    iid = n["items"] + len(items) + 1
                    ts = dt.datetime.combine(day, dt.time(rng.randint(5, 16), rng.randint(0, 59), rng.randint(0, 59)))
                    unknown = not legacy_day and rng.random() < 0.01
                    items.append({"id": iid, "protocol_number": f"9{iid:08d}", "cadcode": f"0.00.00.000.{iid}",
                                  "kind": D.SYSTEMATIC, "operator_id": op, "verdict": D.POSITIVE,
                                  "original_verdict": D.POSITIVE, "state": D.CLOSED, "checked_at": ts,
                                  "first_sent_at": ts, "sent_at": ts, "closed_at": ts, "is_legacy": legacy_day,
                                  "created_at": ts, "updated_at": ts})
                    if legacy_day:                     # Excel row: own calendar, operator = operator_id
                        ev = {"action": "legacy_import", "actor_id": None, "actor_role": None, "data": {}}
                        n["legacy"] += 1
                    elif unknown:                      # no "sent" event; first reassignment names an unknown operator
                        ev = {"action": "reassigned", "actor_id": None, "actor_role": D.QC_MANAGER,
                              "data": {"from": UNKNOWN_OP}}
                        n["unknown"] += 1
                    else:
                        ev = {"action": "sent", "actor_id": op, "actor_role": D.QC_OPERATOR,
                              "data": {"verdict": D.POSITIVE}}
                    events.append({"item_id": iid, "at": ts, "from_state": D.PENDING, "to_state": D.CLOSED,
                                   "approx": False, **ev})
                    if len(items) >= BATCH:
                        flush()
        day += dt.timedelta(days=1)
    flush()
    print(f"seeded: operators={len(ops)} days={n['days']} qc_items={n['items']} qc_events={n['events']} "
          f"legacy={n['legacy']} unknown_operator={n['unknown']}")


class Sampler(threading.Thread):
    """pg_stat_activity for this database every 0.2 s, from its own connection (counted in the result)."""

    def __init__(self, url):
        super().__init__(daemon=True)
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool
        self.engine = create_engine(url, poolclass=NullPool)
        self.halt, self.max, self.base = threading.Event(), 0, 0

    def count(self, conn):
        from sqlalchemy import text
        return conn.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")).scalar()

    def run(self):
        with self.engine.connect() as conn:
            self.base = self.count(conn)
            while not self.halt.is_set():
                self.max = max(self.max, self.count(conn))
                conn.rollback()
                self.halt.wait(0.2)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--operators", type=int, default=60)
    p.add_argument("--per-day", type=int, default=30)
    p.add_argument("--legacy-share", type=float, default=0.25, help="share of days before 2026-07-01 seeded as Excel")
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--phase", choices=("all", "seed", "measure"), default="all",
                   help="CI: seed without limits, then measure inside the 0.1 CPU / 256 MB container")
    args = p.parse_args()
    guard()

    from sqlalchemy import func, select, text
    from app import db as DB, domain as D, models as M
    from app.services import plan_shortfall as SF
    from app.services.stats import TBILISI
    if DB.engine.dialect.name != "postgresql":
        stop("app.config did not accept this database (with QCP_AGENT=1 only qcp_test* names pass)")
    try:
        DB.verify_database()
    except RuntimeError as e:
        stop(str(e))
    if args.phase == "measure":
        return measure(DB, D, M, SF, TBILISI, select, func, text)
    with DB.engine.connect() as c:
        if any(c.execute(text("SELECT to_regclass(:t)"), {"t": t}).scalar() for t in ("qc_items", "users")):
            stop("database is not empty - use a fresh bench database")
    DB.Base.metadata.create_all(DB.engine)
    t = time.perf_counter()
    seed(DB.engine, args, D, M)
    print(f"seed_time: {time.perf_counter() - t:.1f} s")
    with DB.engine.begin() as c:
        c.execute(text("ANALYZE"))
    if args.phase == "seed":
        print("SEED OK")
        return 0
    return measure(DB, D, M, SF, TBILISI, select, func, text)


def measure(DB, D, M, SF, TBILISI, select, func, text):
    now = dt.datetime(2026, 12, 11, 22, 0, tzinfo=TBILISI)
    sampler = Sampler(DB.engine.url)
    sampler.start()
    rss0 = rss_mb()
    db = DB.SessionLocal()
    steps = []
    tracemalloc.start()
    t0 = time.perf_counter()
    while not SF.state(db)["backfilled_at"]:
        t = time.perf_counter()
        SF.run_due(db, now=now, max_chunks=1)
        steps.append(time.perf_counter() - t)
        if len(steps) > 1000:
            stop("backfill did not finish in 1000 steps")
    wall = time.perf_counter() - t0
    _, tm_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    conns_backfill, sampler.max = sampler.max, 0
    st = SF.state(db)
    rows = db.scalar(select(func.count(M.PlanShortfall.id)))
    print(f"backfill_wall: {wall:.2f} s")
    print(f"backfill_steps: {len(steps)} (through={st['through']})")
    print(f"backfill_step_max: {ms(max(steps))}")
    print(f"backfill_step_avg: {ms(statistics.mean(steps))}")
    print(f"peak_rss: before={rss0:.1f} MB after={rss_mb():.1f} MB (ru_maxrss, whole process)")
    print(f"tracemalloc_peak_backfill: {tm_peak / 1048576:.1f} MB")
    print(f"plan_shortfalls_rows: {rows}")
    print(f"orphans: {len(st['orphans'])}")
    print(f"db_connections_backfill: max={conns_backfill} idle_before={sampler.base} (incl. 1 sampler connection)")

    t = time.perf_counter()
    SF.run_due(db, now=now)                                  # first call after backfill: daily changed-days scan
    print(f"steady_run_due_scan: {ms(time.perf_counter() - t)} (recheck queued={len(SF.state(db)['recheck'])})")
    print(f"steady_run_due_late: {ms(median_time(lambda: SF.run_due(db, now=now)))} (median of 5)")
    since = dt.datetime(2026, 5, 1)
    print(f"changed_days_full_scan: {ms(median_time(lambda: SF.changed_days(db, since, dt.date(2026, 12, 10)), 3))}"
          f" (days={len(SF.changed_days(db, since, dt.date(2026, 12, 10)))}, median of 3)")
    print(f"badge: {ms(median_time(lambda: SF.badge(db)))} (pending={SF.badge(db)['pending']}, median of 5)")
    print(f"summary: {ms(median_time(lambda: SF.summary(db)))} (rows={len(SF.summary(db)['rows'])}, median of 5)")
    db.close()
    t = time.perf_counter()
    SF.Background().run_once(pause=0)                        # real clock, own NullPool engine
    print(f"background_run_once: {ms(time.perf_counter() - t)}")
    sampler.halt.set()
    sampler.join(timeout=5)
    print(f"db_connections_steady: max={sampler.max} (incl. 1 sampler connection)")
    with DB.engine.connect() as c:
        for tbl in ("qc_items", "qc_events", "plan_shortfalls"):
            size = c.execute(text("SELECT pg_size_pretty(pg_total_relation_size(:t))"), {"t": tbl}).scalar()
            print(f"size_{tbl}: {size}")
    print("BENCH OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
