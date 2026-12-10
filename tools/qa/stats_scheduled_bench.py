"""Synthetic PG16 capacity and concurrent operator benchmark; no production inputs."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import sys
import threading
import time
from types import SimpleNamespace

from sqlalchemy import event, select, text

from stats_api_perf_bench import seed, setup, write_checks


def sample(db):
    from app.services import stats_snapshot_store as store
    with db.SessionLocal() as s:
        footprint = {schema: {"heap": heap, "indexes": indexes}
                     for schema, heap, indexes in store.footprint(s)}
        db_bytes, lsn, temp_bytes, temp_files = s.execute(text("""
            SELECT pg_database_size(current_database()), pg_current_wal_insert_lsn()::text, temp_bytes, temp_files
            FROM pg_stat_database WHERE datname=current_database()
        """)).one()
        return {"relations": footprint, "db_bytes": db_bytes, "wal_lsn": lsn,
                "temp_bytes": temp_bytes, "temp_files": temp_files}


def wal_delta(db, older, newer):
    with db.SessionLocal() as s:
        return int(s.scalar(text("SELECT pg_wal_lsn_diff(CAST(:newer AS pg_lsn), CAST(:older AS pg_lsn))"),
                            {"older": older, "newer": newer}))


def install(db):
    from app.services import stats_snapshot_store as store
    with db.engine.begin() as conn:
        for sql in store.migration_sql():
            conn.exec_driver_sql(sql)


def authenticate(client, role, user):
    assert client.post("/login/demo", headers={"Origin": "http://testserver"},
                       data={"role": role, "user_id": user}).status_code == 303
    return client


def restart_bench(db, phase):
    import hashlib
    import os
    from pathlib import Path

    from fastapi.testclient import TestClient
    from app import domain as D
    from app.main import app
    from app.services import stats_scheduler as q
    from app.services import stats_snapshots as snap

    if phase == "restart-build":
        assert q.run_once() == "published"
    else:
        def unexpected(*_args):
            raise AssertionError("Ordinary GET recomputed after process restart")
        snap._computers["stats"] = unexpected
        snap._computers["operators"] = unexpected
    admin = authenticate(TestClient(app, follow_redirects=False), D.ADMIN, 1)
    response = admin.get("/api/stats")
    ops = admin.get("/api/stats/operators")
    assert response.status_code == ops.status_code == 200
    assert response.headers["X-Stats-Snapshot"] == ops.headers["X-Stats-Snapshot"] == "published"
    digest = hashlib.sha256(response.content + ops.content).hexdigest()
    marker = Path(os.environ["QCP_STATS_BENCH_DATA"]) / "restart-digest.txt"
    if phase == "restart-build":
        marker.write_text(digest)
    else:
        assert digest == marker.read_text()
        print("RESTART PASS: another Python process returned identical persisted dashboard and comparison")


def measure(db):
    from fastapi.encoders import jsonable_encoder
    from fastapi.testclient import TestClient
    from app import domain as D
    from app.main import app
    from app.models import QcItem
    from app.routes.stats import compute
    from app.security import Ctx
    from app.services import heavy
    from app.services import stats_scheduler as q
    from app.services import stats_snapshot_store as store
    from app.services import stats_snapshots as snap

    admin = authenticate(TestClient(app, follow_redirects=False), D.ADMIN, 1)
    operator = authenticate(TestClient(app, follow_redirects=False), D.QC_OPERATOR, 2)
    with db.SessionLocal() as s:
        pending = [
            SimpleNamespace(id=iid, version=version)
            for iid, version in s.execute(select(QcItem.id, QcItem.version).where(
                QcItem.state == D.PENDING, QcItem.operator_id == 2).order_by(QcItem.id).limit(2))
        ]
    assert len(pending) == 2
    origin = {"Origin": "http://testserver"}
    normal = write_checks(db, operator, origin, pending[0])
    assert normal["send_committed"]
    results = []
    for cycle in range(4):
        if cycle >= 2:
            with db.engine.begin() as conn:
                conn.exec_driver_sql(f"""UPDATE public.qc_items SET qc_error = NOT qc_error
                    WHERE id >= {cycle * 2500} AND id < {cycle * 2500 + 1500}""")
                conn.exec_driver_sql(f"""INSERT INTO public.qc_events
                    (item_id, at, actor_id, actor_role, action, approx)
                    SELECT id, clock_timestamp(), operator_id, 'qc_operator', 'qc_confirmed', false
                    FROM public.qc_items WHERE id >= {cycle * 2500} AND id < {cycle * 2500 + 1500}""")
        with db.engine.begin() as conn:
            conn.exec_driver_sql("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp()")
        before = sample(db)
        active = threading.Event()
        stage = {}

        def prepare(session, slot, cutoff):
            stage["relations_before_render"] = {schema: {"heap": heap, "indexes": indexes}
                                               for schema, heap, indexes in store.footprint(session)}
            stage["database_bytes_before_render"] = session.scalar(text("SELECT pg_database_size(current_database())"))
            if cycle == 3:
                raise RuntimeError("intentional QA publication failure")
            q._stage_defaults(session, slot, cutoff)

        def on_sql(conn, cursor, sql, params, context, many):
            if sql.startswith("INSERT INTO qcp_stats_") and "SELECT" in sql:
                active.set()

        event.listen(db.engine, "before_cursor_execute", on_sql)
        started = time.perf_counter()
        elapsed, previous_read, concurrent = None, None, None
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                work = pool.submit(q.run_once, prepare=prepare)
                if cycle == 1:
                    assert active.wait(35), "Refresh stage did not reach projected copy"
                    t = time.perf_counter()
                    previous = admin.get("/api/stats")
                    previous_read = {"http": previous.status_code, "cache": previous.headers.get("X-Stats-Snapshot"),
                                     "ms": round((time.perf_counter() - t) * 1000)}
                    concurrent = write_checks(db, operator, origin, pending[1])
                    concurrent["overlapped"] = not work.done()
                status = work.result(timeout=240)
                elapsed = round((time.perf_counter() - started) * 1000)
            finally:
                event.remove(db.engine, "before_cursor_execute", on_sql)

        result = {"cycle": cycle + 1, "status": status, "refresh_ms": elapsed, "before": before, "stage": stage}
        result["after"] = sample(db)
        result["wal_generated_bytes"] = wal_delta(db, before["wal_lsn"], result["after"]["wal_lsn"])
        result["temp_bytes_delta"] = result["after"]["temp_bytes"] - before["temp_bytes"]
        t = time.perf_counter()
        response = admin.get("/api/stats")
        result["read"] = {"http": response.status_code, "cache": response.headers.get("X-Stats-Snapshot"),
                          "ms": round((time.perf_counter() - t) * 1000)}
        with db.SessionLocal() as s:
            result["generation"] = store.state(s)["generation"]
        if cycle == 1:
            result.update(previous_read=previous_read, operator_during=concurrent, operator_idle=normal)
        print("CYCLE", json.dumps(result), flush=True)
        assert status == ("failed" if cycle == 3 else "published")
        assert response.status_code == 200 and response.headers.get("X-Stats-Snapshot") == "published"
        if cycle == 1:
            assert previous_read["http"] == 200 and concurrent["send_committed"] and concurrent["overlapped"]
        if cycle == 0:
            with db.SessionLocal() as s, heavy.heavy(s):
                s.execute(text("SET LOCAL jit = off"))
                ctx = Ctx(SimpleNamespace(id=1), D.ADMIN)
                reference = jsonable_encoder(compute(s, ctx, snap.default_filters()))
            actual = response.json()
            def normalized(value):
                if isinstance(value, dict):
                    return {k: normalized(v) for k, v in value.items()}
                if isinstance(value, list) and all(isinstance(v, dict) for v in value):
                    return sorted((normalized(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
                return value
            differences = [key for key, value in reference.items() if normalized(value) != normalized(actual.get(key))]
            print("PARITY", json.dumps({"fields": len(reference), "differing_fields": differences}), flush=True)
            assert not differences
        results.append(result["generation"])
    assert results == [1, 2, 3, 3] and response.json()["refresh_failed"]
    print("FINAL", json.dumps({"generations": results, "rows": 57301}), flush=True)


if __name__ == "__main__":
    db = setup()
    assert db.engine.dialect.name == "postgresql"
    with db.engine.connect() as check:
        assert int(check.exec_driver_sql("SHOW server_version_num").scalar()) // 10000 == 16
    if sys.argv[1:] in (["seed"], ["restart-seed"]):
        seed(db, 57_301 if sys.argv[1] == "seed" else 3_000)
        install(db)
    elif sys.argv[1:] in (["restart-build"], ["restart-read"]):
        restart_bench(db, sys.argv[1])
    else:
        assert sys.argv[1:] == ["measure"]
        measure(db)
