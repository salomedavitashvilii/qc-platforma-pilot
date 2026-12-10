"""Measure authenticated /api/stats on a synthetic in-memory or loopback database."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.pool import StaticPool


def setup():
    root = Path.cwd()
    scratch = Path(os.environ.get("QCP_STATS_BENCH_DATA", tempfile.gettempdir())).resolve()
    tempfile.tempdir = str(scratch)
    url = make_url(os.environ.get("QCP_STATS_BENCH_DB_URL", "sqlite://"))
    pg = url.get_backend_name() == "postgresql"
    if pg:
        assert url.host in {"localhost", "127.0.0.1", "::1"} and url.database.startswith("qcp_test_stats")
    else:
        assert url.render_as_string(hide_password=False) == "sqlite://"
    os.environ.update(QCP_AGENT="1", QCP_DEMO_LOGIN="1", QCP_DEMO_PIN="", QCP_COOKIE_SECURE="0",
                      QCP_DATA_DIR=str(scratch), QCP_DATABASE_EXPECT=url.database or "",
                      QCP_DATABASE_URL=url.render_as_string(hide_password=False))
    sys.path.insert(0, str(root))
    from app import db, models
    if pg:
        db.verify_database()
        models.Base.metadata.create_all(db.engine)
    else:
        db.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        db.SessionLocal.configure(bind=db.engine)
        models.Base.metadata.create_all(db.engine)
    return db


def seed(db, n):
    from app import domain as D
    from app.models import DefectCode, ItemPerson, QcEvent, QcItem, QcItemCode, QcReview, User, UserRole

    base = dt.datetime(2026, 7, 1, 18)
    roles = {1: D.ADMIN, **dict.fromkeys(range(2, 14), D.QC_OPERATOR),
             **dict.fromkeys(range(14, 26), D.FIELD_MANAGER), **dict.fromkeys(range(26, 146), D.SURVEYOR)}
    with db.engine.begin() as conn:
        conn.execute(User.__table__.insert(), [
            {"id": i, "full_name": f"Synthetic {i:03}", "name_key": f"synth{i}", "active": True} for i in roles])
        conn.execute(UserRole.__table__.insert(), [{"user_id": i, "role": role} for i, role in roles.items()])
        conn.execute(DefectCode.__table__.insert(), {"code": "GEO-01", "name": "Synthetic code", "group": "GEO",
                                                 "severity": "Critical", "active": True})
        assert not conn.scalar(select(QcItem.id).limit(1)), "Benchmark database is not empty"
        for first in range(1, n + 1, 2500):
            items, events, persons, codes, reviews = [], [], [], [], []
            for i in range(first, min(first + 2500, n + 1)):
                legacy = i % 10 != 0
                stamp = base + dt.timedelta(days=(i * 17) % 156, hours=i % 6)
                old_op = 2 + (i // 13) % 12
                op = 2 + (old_op - 1) % 12 if i % 47 == 0 else old_op
                manager, surveyor = 14 + (i // 19) % 12, 26 + (i // 7) % 120
                verdict = (D.POSITIVE, D.NEGATIVE, D.NEGATIVE, D.RECOMMENDATION)[i % 4]
                pending = i % 53 == 0
                checked = None if pending or (legacy and i % 197 == 0) else stamp
                items.append({"id": i, "protocol_number": f"981{i:06}", "cadcode": f"202.77.01.00.{i:06}",
                              "operator_id": op, "field_manager_id": manager, "protocol_creator_id": surveyor,
                              "zone": f"{i % 29:02}", "kind": D.SPORADIC if i % 11 == 0 else D.SYSTEMATIC,
                              "state": D.PENDING if pending else D.CLOSED, "verdict": None if pending else verdict,
                              "original_verdict": None if pending else verdict, "is_legacy": legacy,
                              "checked_at": checked, "first_sent_at": checked, "assigned_at": stamp,
                              "sent_at": checked,
                              "field_responded_at": stamp + dt.timedelta(days=3) if i % 4 == 0 else None,
                              "qc_error": i % 113 == 0, "return_count": int(i % 19 == 0),
                              "false_fix_count": int(i % 61 == 0)})
                persons += [{"item_id": i, "kind": kind, "user_id": uid, "position": 0, "is_primary": True}
                            for kind, uid in ((D.P_MANAGER, manager), (D.P_SURVEYOR, surveyor))]
                if pending:
                    continue
                events.append({"item_id": i, "at": stamp, "actor_id": None if legacy else old_op,
                               "actor_role": None if legacy else D.QC_OPERATOR,
                               "action": "legacy_import" if legacy else "sent",
                               "data": {"date_unknown": checked is None} if legacy else {"verdict": verdict}})
                if i % 47 == 0:
                    events.append({"item_id": i, "at": stamp + dt.timedelta(days=1), "actor_id": 1,
                                   "actor_role": D.ADMIN, "action": "reassigned", "data": {"from": old_op, "to": op}})
                if i % 7 < 3:
                    events.append({"item_id": i, "at": stamp + dt.timedelta(days=4), "actor_id": None if legacy else op,
                                   "actor_role": None if legacy else D.QC_OPERATOR,
                                   "action": "legacy_history" if legacy else "qc_confirmed", "data": {"status": verdict}})
                if verdict != D.POSITIVE and i % 3 == 0:
                    codes.append({"item_id": i, "code": "GEO-01", "source": "manual"})
                if i % 97 == 0:
                    reviews.append({"item_id": i, "marks": [D.MARK_WRONG], "source": "manual", "at": stamp})
            for table, rows in ((QcItem, items), (ItemPerson, persons), (QcEvent, events), (QcItemCode, codes),
                                (QcReview, reviews)):
                if rows:
                    conn.execute(table.__table__.insert(), rows)
        if db.engine.dialect.name == "postgresql":
            for table in ("qc_items", "qc_events", "item_people", "qc_item_codes", "qc_reviews"):
                conn.exec_driver_sql("ANALYZE " + table)


def measure(db, explain):
    from fastapi.testclient import TestClient
    from app import domain as D
    from app.main import app
    from app.services import stats_snapshots as SNAP

    records = []

    @event.listens_for(db.engine, "before_cursor_execute")
    def start(conn, cursor, stmt, params, context, many):
        context.bench_start = time.perf_counter()

    @event.listens_for(db.engine, "after_cursor_execute")
    def finish(conn, cursor, stmt, params, context, many):
        records.append((time.perf_counter() - context.bench_start, stmt, params))

    origin = {"Origin": "http://testserver"}
    client = TestClient(app, follow_redirects=False)
    assert client.post("/login/demo", headers=origin, data={"role": D.ADMIN, "user_id": 1}).status_code == 303
    SNAP.clear()
    findings, slow = {}, []
    rss_samples = []
    stop_sampling = threading.Event()

    def sample_rss():
        proc = Path("/proc/self/status")
        if not proc.is_file():
            return
        while not stop_sampling.is_set():
            value = next(line for line in proc.read_text().splitlines() if line.startswith("VmRSS:"))
            rss_samples.append(int(value.split()[1]))
            stop_sampling.wait(0.05)

    sampler = threading.Thread(target=sample_rss, daemon=True)
    sampler.start()
    for phase in ("cold", "warm"):
        records.clear()
        t = time.perf_counter()
        response = client.get("/api/stats?source=all")
        wall = time.perf_counter() - t
        findings[phase] = {"status": response.status_code, "cache": response.headers.get("x-stats-snapshot"),
                           "ms": round(wall * 1000), "sql": len(records),
                           "sql_ms": round(sum(x[0] for x in records) * 1000), "bytes": len(response.content)}
        if phase == "cold":
            slow = sorted((r for r in records if r[1].lstrip().startswith(("SELECT", "WITH"))),
                          key=lambda r: r[0], reverse=True)[:4]
        if response.status_code == 200:
            data = response.json()
            data.pop("computed_at", None)
            findings[phase]["sha256"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    event.remove(db.engine, "before_cursor_execute", start)
    event.remove(db.engine, "after_cursor_execute", finish)
    operator = TestClient(app, follow_redirects=False)
    assert operator.post("/login/demo", headers=origin, data={"role": D.QC_OPERATOR, "user_id": 2}).status_code == 303
    pending = SimpleNamespace(id=53, version=1)
    with db.SessionLocal() as s:
        from app.models import QcItem
        item = s.scalar(select(QcItem).where(QcItem.state == D.PENDING, QcItem.operator_id == 2))
        if item:
            pending = SimpleNamespace(id=item.id, version=item.version)
    findings["cache_bytes"] = SNAP.memory()["bytes"]
    if db.engine.dialect.name == "postgresql":
        SNAP.clear()
        heavy_started = threading.Event()

        def observed(conn, cursor, stmt, params, context, many):
            if threading.current_thread().name.startswith("qcp-stats") and "qc_items" in stmt:
                heavy_started.set()

        def stats_request(source):
            caller = TestClient(app, cookies=client.cookies)
            started = time.perf_counter()
            response = caller.get(f"/api/stats?source={source}")
            return {"status": response.status_code, "cache": response.headers.get("x-stats-snapshot"),
                    "ms": round((time.perf_counter() - started) * 1000)}

        event.listen(db.engine, "before_cursor_execute", observed)
        executor = ThreadPoolExecutor(max_workers=3)
        pending_reads = [executor.submit(stats_request, source) for source in ("all", "all", "legacy")]
        try:
            assert heavy_started.wait(45), "No active statistics computation"
            findings["writes"] = write_checks(db, operator, origin, pending)
            findings["concurrent"] = [f.result() for f in pending_reads]
        finally:
            executor.shutdown()
            event.remove(db.engine, "before_cursor_execute", observed)
    else:
        findings["writes"] = write_checks(db, operator, origin, pending)
    stop_sampling.set()
    sampler.join()
    if rss_samples:
        findings["rss_start_mib"] = round(rss_samples[0] / 1024, 1)
        findings["rss_peak_mib"] = round(max(rss_samples) / 1024, 1)
        findings["rss_end_mib"] = round(rss_samples[-1] / 1024, 1)
    for seconds, stmt, params in slow:
        sketch = {"ms": round(seconds * 1000), "events_refs": stmt.count("qc_events AS"),
                  "has_ordered_limit": "LIMIT" in stmt, "sql_prefix": " ".join(stmt.split())[:180]}
        if explain and db.engine.dialect.name == "postgresql":
            try:
                with db.engine.begin() as conn:
                    conn.exec_driver_sql("SET LOCAL statement_timeout = '30s'")
                    if os.environ.get("QCP_STATS_BENCH_JIT_OFF") == "1":
                        conn.exec_driver_sql("SET LOCAL jit = off")
                    plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt, params).scalar()[0]
                scans = []
                stack = [plan["Plan"]]
                while stack:
                    p = stack.pop()
                    if p.get("Subplan Name") or p.get("Index Name"):
                        scans.append((p.get("Subplan Name"), p["Node Type"], p.get("Index Name"),
                                      p["Actual Loops"], p.get("Rows Removed by Filter", 0)))
                    stack.extend(p.get("Plans", []))
                sketch.update(explain_ms=round(plan["Execution Time"]), scans=scans[:14],
                              jit_ms=round(plan.get("JIT", {}).get("Timing", {}).get("Total", 0)))
            except Exception as exc:
                sketch["explain_error"] = getattr(getattr(exc, "orig", None), "sqlstate", None) or type(exc).__name__
        print("HOT_SQL", json.dumps(sketch), flush=True)
    return findings


def write_checks(db, operator, origin, pending):
    from app import domain as D
    from app.models import QcEvent, QcItem
    from app.services import stats_snapshots as SNAP

    initial = SNAP.generation()
    t = time.perf_counter()
    presence = operator.post(f"/api/presence/{pending.id}", headers=origin)
    presence_ms = round((time.perf_counter() - t) * 1000)
    after_ping = SNAP.generation()
    t = time.perf_counter()
    sent = operator.post(f"/items/{pending.id}/action", headers=origin,
                         data={"action": "send", "version": pending.version, "verdict": D.POSITIVE})
    send_ms = round((time.perf_counter() - t) * 1000)
    after_send = SNAP.generation()
    with db.SessionLocal() as session:
        saved = session.get(QcItem, pending.id)
        send_event = session.scalar(select(QcEvent.id).where(QcEvent.item_id == pending.id, QcEvent.action == "sent"))
        committed = saved.verdict == D.POSITIVE and saved.checked_at is not None and send_event is not None
    return {"presence_status": presence.status_code, "presence_ms": presence_ms,
            "presence_cache_resets": after_ping - initial, "send_status": sent.status_code,
            "send_ms": send_ms, "send_committed": committed, "send_cache_resets": after_send - after_ping}


def export_synthetic_payload(filename):
    from fastapi.testclient import TestClient
    from app import domain as D
    from app.main import app

    with TestClient(app, follow_redirects=False) as client:
        assert client.post("/login/demo", headers={"Origin": "http://testserver"},
                           data={"role": D.ADMIN, "user_id": 1}).status_code == 303
        response = client.get("/api/stats?source=all")
        assert response.status_code == 200
        data = response.json()
        data.pop("computed_at", None)
        filename.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=57_301)
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--phase", choices=("seed", "measure", "all"), default="all")
    parser.add_argument("--synthetic-payload", type=Path)
    args = parser.parse_args()
    database = setup()
    if args.phase != "measure":
        seed(database, args.rows)
    if args.synthetic_payload is not None:
        export_synthetic_payload(args.synthetic_payload)
    elif args.phase != "seed":
        result = measure(database, args.explain)
        print("BENCH", json.dumps({"rows": args.rows, **result}, ensure_ascii=True), flush=True)
        assert result["cold"]["status"] == result["warm"]["status"] == 200
        assert result["cold"]["sha256"] == result["warm"]["sha256"]
        assert result["warm"]["cache"] == "hit" and result["writes"]["send_committed"]
        if "concurrent" in result:
            assert all(row["status"] == 200 for row in result["concurrent"])
            assert sorted(row["cache"] for row in result["concurrent"]) == ["joined", "miss", "miss"]
