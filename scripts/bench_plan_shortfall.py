# -*- coding: utf-8 -*-
"""plan_shortfall background backfill benchmark (synthetic data only, GitHub Actions CI only).

Refuses to run unless QCP_DATABASE_URL is a local PostgreSQL database named qcp_bench* / qcp_test* and that database is
empty. Note: with QCP_AGENT=1 app.config accepts only qcp_test* names, so use e.g. qcp_test_bench, and a non-superuser
role (app.db.verify_database). Seeds fake operators ("Operator 001", example.com), QC items and events, then measures
services.plan_shortfall: backfill, connections, steady-state calls, table sizes, disk / WAL / temp-file deltas, a loaded
synthetic day (every operator x 40 checks) and the latency of concurrent QC writes. CPU / memory of the PostgreSQL and
Python containers are sampled by the CI workflow (docker stats), not here.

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

from sqlalchemy import create_engine, func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BATCH = 5000
UNKNOWN_OP = 999999
HEAVY_DAY, HEAVY_PER_OP = dt.date(2026, 12, 11), 40
SNAP_SQL = {"db_size": "SELECT pg_database_size(current_database())",
            "wal": "SELECT pg_current_wal_lsn()::text",
            "temp": "SELECT temp_files, temp_bytes FROM pg_stat_database WHERE datname = current_database()",
            "ps": "SELECT pg_table_size('plan_shortfalls'), pg_indexes_size('plan_shortfalls')"}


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


def mb(n):
    return f"{n / 1048576:.1f} MB"


def err_name(e):
    return type(getattr(e, "orig", None) or e).__name__


def timed(fn):
    t = time.perf_counter()
    out = fn()
    return time.perf_counter() - t, out


def median_time(fn, n=5):
    return statistics.median(timed(fn)[0] for _ in range(n))


def rss_mb():
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def synthetic(D, iid, op, ts, legacy, ev):
    """One closed QC item + its event (fake protocol / cadastral codes)."""
    return ({"id": iid, "protocol_number": f"9{iid:08d}", "cadcode": f"0.00.00.000.{iid}", "kind": D.SYSTEMATIC,
             "operator_id": op, "verdict": D.POSITIVE, "original_verdict": D.POSITIVE, "state": D.CLOSED,
             "checked_at": ts, "first_sent_at": ts, "sent_at": ts, "closed_at": ts, "is_legacy": legacy,
             "created_at": ts, "updated_at": ts},
            {"item_id": iid, "at": ts, "from_state": D.PENDING, "to_state": D.CLOSED, "approx": False, **ev})


def daytime(rng, day):
    return dt.datetime.combine(day, dt.time(rng.randint(5, 16), rng.randint(0, 59), rng.randint(0, 59)))


def write_rows(engine, M, pairs):
    with engine.begin() as c:
        c.execute(insert(M.QcItem.__table__), [i for i, _ in pairs])
        c.execute(insert(M.QcEvent.__table__), [e for _, e in pairs])


def seed(engine, args, D, M):
    rng = random.Random(args.seed)
    ops = list(range(1, args.operators + 1))
    with engine.begin() as c:
        c.execute(insert(M.User.__table__), [
            {"id": i, "full_name": f"Operator {i:03d}", "name_key": f"operator {i:03d}",
             "email": f"operator{i:03d}@example.com", "active": True, "is_demo": True, "source": "bench"} for i in ops])
        c.execute(insert(M.UserRole.__table__), [{"user_id": i, "role": D.QC_OPERATOR} for i in ops])
    day, end = dt.date(2026, 5, 1), dt.date(2026, 12, 10)
    pairs, n = [], {"items": 0, "legacy": 0, "unknown": 0, "days": 0}
    while day <= end:
        if day.weekday() < 5 or rng.random() < 0.1:
            n["days"] += 1
            legacy_day = day < dt.date(2026, 7, 1) and rng.random() < args.legacy_share
            for op in ops:
                r = rng.random()
                k = 0 if r < 0.05 else 1 if r < 0.08 else rng.randint(2, 34) if r < 0.23 else \
                    max(0, round(args.per_day * rng.uniform(0.5, 1.5)))
                for _ in range(k):
                    ts = daytime(rng, day)
                    unknown = not legacy_day and rng.random() < 0.01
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
                    pairs.append(synthetic(D, n["items"] + len(pairs) + 1, op, ts, legacy_day, ev))
                    if len(pairs) >= BATCH:
                        write_rows(engine, M, pairs)
                        n["items"] += len(pairs)
                        pairs.clear()
        day += dt.timedelta(days=1)
    write_rows(engine, M, pairs)
    n["items"] += len(pairs)
    print(f"seeded: operators={len(ops)} days={n['days']} qc_items={n['items']} qc_events={n['items']} "
          f"legacy={n['legacy']} unknown_operator={n['unknown']}")


class Probe(threading.Thread):
    """Background thread with its own NullPool engine (its connection is counted in pg_stat_activity)."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.engine, self.halt = create_engine(url, poolclass=NullPool), threading.Event()


class Sampler(Probe):
    """pg_stat_activity every 0.2 s and pg_database_size every 1 s."""

    def __init__(self, url):
        super().__init__(url)
        self.max = self.base = self.peak_db = 0

    def run(self):
        with self.engine.connect() as conn:
            q = text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
            self.base, tick = conn.execute(q).scalar(), 0
            while not self.halt.is_set():
                self.max = max(self.max, conn.execute(q).scalar())
                if tick % 5 == 0:
                    self.peak_db = max(self.peak_db, conn.execute(text(SNAP_SQL["db_size"])).scalar())
                tick += 1
                conn.rollback()
                self.halt.wait(0.2)


class Writer(Probe):
    """Concurrent QC write, NOT through plan_shortfall: one tx = UPDATE one random qc_items row + INSERT one qc_events
    row. Paced (one tx every 0.2 s) to probe latency, not to generate load. Runs in the same process as the backfill,
    as on Render (web worker and background thread share the CPU)."""

    def __init__(self, url, max_id, M):
        super().__init__(url)
        self.items, self.events, self.max_id = M.QcItem.__table__, M.QcEvent.__table__, max_id
        self.lat, self.errors = [], {}

    def run(self):
        rng = random.Random(7)
        with self.engine.connect() as c:
            while not self.halt.is_set():
                iid, now, t = rng.randint(1, self.max_id), dt.datetime.now(), time.perf_counter()
                try:
                    with c.begin():
                        c.execute(update(self.items).where(self.items.c.id == iid)
                                  .values(qc_comment="bench", updated_at=now))
                        c.execute(insert(self.events).values(item_id=iid, at=now, action="comment", comment="bench",
                                                             approx=False))
                    self.lat.append(time.perf_counter() - t)
                except Exception as e:  # noqa: BLE001 - counted and reported
                    self.errors[err_name(e)] = self.errors.get(err_name(e), 0) + 1
                self.halt.wait(0.2)


def with_writer(label, url, max_id, M, V, fn):
    w = Writer(url, max_id, M)
    w.start()
    try:
        return fn()
    finally:
        w.halt.set()
        w.join(timeout=60)
        s, name = sorted(w.lat), f"qc_write_latency_{label}"
        q = lambda f: ms(s[min(len(s) - 1, int(f * len(s)))])  # noqa: E731
        print(f"{name}: " + (f"count={len(s)} p50={q(.5)} p95={q(.95)} max={ms(s[-1])}" if s else
                             "unavailable (no committed write)") + f" errors={w.errors or 0}")
        V[name] = None if s else f"no committed write, errors={w.errors}"


def snapshot(engine, db):
    """Disk / WAL / temp files / plan_shortfalls size. db's backend first publishes its pending cumulative stats
    (temp files); without pg_stat_force_next_flush wait out the 10 s idle flush instead."""
    out = {"note": ""}
    try:
        db.execute(text("SELECT pg_stat_force_next_flush()"))
        db.commit()
        time.sleep(1)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        out["note"] = f" (pg_stat_force_next_flush unavailable: {err_name(e)}; read after 11 s idle-flush wait)"
        time.sleep(11)
    with engine.connect() as c:
        for key, sql in SNAP_SQL.items():
            try:
                out[key] = tuple(c.execute(text(sql)).one())
                c.commit()                       # new transaction per read: no cached stats snapshot
            except Exception as e:  # noqa: BLE001 - reported as UNAVAILABLE
                c.rollback()
                out[key] = err_name(e)
    return out


def deltas(tag, a, b, V, peak_db):
    lsn = lambda s: (int(s.split("/")[0], 16) << 32) + int(s.split("/")[1], 16)  # noqa: E731

    def line(key, metric, fmt):
        name = f"{tag}_{metric}"
        if isinstance(a[key], tuple) and isinstance(b[key], tuple):
            print(f"{name}: {fmt(a[key], b[key])}")
            V[name] = None
        else:
            V[name] = a[key] if isinstance(a[key], str) else b[key]
            print(f"{name}: unavailable ({V[name]})")
    line("db_size", "disk", lambda x, y: f"{mb(x[0])} -> {mb(y[0])} (delta {mb(y[0] - x[0])}, "
                                         f"peak sampled {mb(max(peak_db, x[0], y[0]))}; excl. WAL and temp files)")
    line("wal", "wal", lambda x, y: f"{mb(lsn(y[0]) - lsn(x[0]))} generated (whole cluster, incl. concurrent writer)")
    line("temp", "temp_files", lambda x, y: f"files +{y[0] - x[0]}, bytes +{mb(y[1] - x[1])}{b['note']}")
    line("ps", "plan_shortfalls_size", lambda x, y: f"table {mb(y[0])} + indexes {mb(y[1])} "
                                                    f"(delta {mb(y[0] + y[1] - x[0] - x[1])})")


def backfill(db, SF, now):
    steps, errors, t0 = [], {}, time.perf_counter()
    while not SF.state(db)["backfilled_at"]:
        t = time.perf_counter()
        try:
            SF.run_due(db, now=now, max_chunks=1)
        except Exception as e:  # noqa: BLE001 - e.g. statement_timeout under the CPU limit: count, retry, report
            db.rollback()
            errors[err_name(e)] = errors.get(err_name(e), 0) + 1
            if sum(errors.values()) >= 5:
                stop(f"backfill step failed 5 times ({errors}): backfill UNAVAILABLE under these limits")
        steps.append(time.perf_counter() - t)
        if len(steps) > 1000:
            stop("backfill did not finish in 1000 steps")
    return steps, errors, time.perf_counter() - t0


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--operators", type=int, default=60)
    p.add_argument("--per-day", type=int, default=30)
    p.add_argument("--legacy-share", type=float, default=0.25, help="share of days before 2026-07-01 seeded as Excel")
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--phase", choices=("all", "seed", "measure"), default="all",
                   help="CI: seed without limits, then measure with PostgreSQL and Python at 0.1 CPU / 256 MB")
    args = p.parse_args()
    guard()

    from app import db as DB, domain as D, models as M
    from app.services import plan_shortfall as SF
    from app.services.stats import TBILISI
    if DB.engine.dialect.name != "postgresql":
        stop("app.config did not accept this database (with QCP_AGENT=1 only qcp_test* names pass)")
    try:
        DB.verify_database()
    except RuntimeError as e:
        stop(str(e))
    if args.phase != "measure":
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
    return measure(DB, D, M, SF, TBILISI, args.operators)


def measure(DB, D, M, SF, TBILISI, operators):
    now_bf = dt.datetime(2026, 12, 10, 22, 0, tzinfo=TBILISI)       # backfill up to the last seeded day
    now_hd = dt.datetime.combine(HEAVY_DAY, dt.time(22, 0), tzinfo=TBILISI)
    url, V, sampler, db = DB.engine.url, {}, Sampler(DB.engine.url), DB.SessionLocal()
    sampler.start()
    if (db.scalar(select(func.max(M.QcItem.checked_at))) or dt.datetime.min).date() >= HEAVY_DAY:
        stop("heavy day already present - measure needs a freshly seeded database")
    max_id = db.scalar(select(func.max(M.QcItem.id)))
    db.commit()
    with_writer("alone_20s", url, max_id, M, V, lambda: time.sleep(20))

    # 1. full history backfill, concurrent QC writes
    rss0, s0 = rss_mb(), snapshot(sampler.engine, db)
    sampler.max = sampler.peak_db = 0
    tracemalloc.start()
    steps, errors, wall = with_writer("during_backfill", url, max_id, M, V, lambda: backfill(db, SF, now_bf))
    _, tm_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    s1, conns, peak, st = snapshot(sampler.engine, db), sampler.max, sampler.peak_db, SF.state(db)
    print(f"backfill_wall: {wall:.2f} s (errors retried: {errors or 0})")
    print(f"backfill_steps: {len(steps)} (through={st['through']}) step_max={ms(max(steps))} "
          f"step_avg={ms(statistics.mean(steps))}")
    print(f"peak_rss: before={rss0:.1f} MB after={rss_mb():.1f} MB (ru_maxrss, whole process); "
          f"tracemalloc_peak_backfill: {tm_peak / 1048576:.1f} MB")
    print(f"plan_shortfalls_rows: {db.scalar(select(func.count(M.PlanShortfall.id)))}; "
          f"orphans: {SF.summary(db).get('orphans')}")
    print(f"db_connections_backfill: max={conns} idle_before={sampler.base} (incl. sampler + writer)")
    deltas("backfill", s0, s1, V, peak)
    V.update(backfill_time=None, python_rss=None, db_connections=None)

    # 2. steady state after the backfill (first daily scan re-queues the days the writer touched)
    took, _ = timed(lambda: SF.run_due(db, now=now_bf, max_chunks=1))
    print(f"steady_run_due_scan: {ms(took)} (recheck queued={len(SF.state(db)['recheck'])} days)")
    print(f"steady_recheck_drain: {ms(timed(lambda: SF.run_due(db, now=now_bf))[0])}")
    print(f"steady_run_due_late: {ms(median_time(lambda: SF.run_due(db, now=now_bf)))} (median of 5)")

    # 3. loaded day: new day + scan + recheck, then the 'late' recheck of that day, concurrent QC writes
    rng, n_hd = random.Random(1211), operators * HEAVY_PER_OP
    sent = {"action": "sent", "actor_role": D.QC_OPERATOR, "data": {"verdict": D.POSITIVE}}
    took, _ = timed(lambda: write_rows(DB.engine, M, [synthetic(
        D, max_id + 1 + i, 1 + i // HEAVY_PER_OP, daytime(rng, HEAVY_DAY), False,
        {**sent, "actor_id": 1 + i // HEAVY_PER_OP}) for i in range(n_hd)]))
    print(f"heavy_day_insert: {ms(took)} ({HEAVY_DAY}: {n_hd} items + {n_hd} events)")
    s2 = snapshot(sampler.engine, db)
    sampler.max = sampler.peak_db = 0
    cycle, late = with_writer("during_heavy_day", url, max_id + n_hd, M, V, lambda: (
        timed(lambda: SF.run_due(db, now=now_hd)),                        # 'days' (heavy day) + scan + recheck
        median_time(lambda: SF.run_due(db, now=now_hd), 3)))             # then the 'late' recheck of that day
    counted = sum(SF.day_counts(db, HEAVY_DAY, HEAVY_DAY).values())
    db.commit()
    s3, conns, peak, st = snapshot(sampler.engine, db), sampler.max, sampler.peak_db, SF.state(db)
    sampler.max = 0
    print(f"heavy_day_items: {counted} counted by plan_shortfall (inserted {n_hd} = {operators} operators x "
          f"{HEAVY_PER_OP}), through={st['through']}")
    print(f"heavy_day_run_due_days_scan_recheck: {ms(cycle[0])} (new cases={cycle[1]})")
    print(f"heavy_day_late_recheck: {ms(late)} (median of 3)")
    print(f"db_connections_heavy_day: max={conns} (incl. sampler + writer)")
    deltas("heavy_day", s2, s3, V, peak)
    ok = st["through"] == HEAVY_DAY.isoformat() and counted == n_hd
    V["heavy_day_cycle"] = V["heavy_day_late"] = None if ok else \
        f"day not fully processed (through={st['through']}, counted={counted})"

    # 4. UI reads, background thread, sizes
    since = dt.datetime(2026, 5, 1)
    print(f"changed_days_full_scan: {ms(median_time(lambda: SF.changed_days(db, since, HEAVY_DAY), 3))}"
          f" (days={len(SF.changed_days(db, since, HEAVY_DAY))}, median of 3)")
    print(f"badge: {ms(median_time(lambda: SF.badge(db)))} (pending={SF.badge(db)['pending']}, median of 5)")
    print(f"summary: {ms(median_time(lambda: SF.summary(db)))} (rows={len(SF.summary(db)['rows'])}, median of 5)")
    db.close()
    print(f"background_run_once: {ms(timed(lambda: SF.Background().run_once(pause=0))[0])} (real clock, own engine)")
    sampler.halt.set()
    sampler.join(timeout=5)
    print(f"db_connections_steady: max={sampler.max} (incl. sampler)")
    with DB.engine.connect() as c:
        for tbl in ("qc_items", "qc_events", "plan_shortfalls"):
            size = c.execute(text("SELECT pg_size_pretty(pg_total_relation_size(:t))"), {"t": tbl}).scalar()
            print(f"size_{tbl}: {size}")

    print("VERDICT (MEASURED = a number was taken under the CI limits; it is not a PASS judgement)")
    for k, why in V.items():
        print(f"  {k}: {'MEASURED' if why is None else f'UNAVAILABLE ({why})'}")
    print("  postgres_and_python_cpu_memory: see the workflow docker stats / memory.peak section")
    print("BENCH OK" if all(v is None for v in V.values()) else "BENCH DONE WITH UNAVAILABLE MEASUREMENTS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
