"""Snapshot store footprint experiment on the seeded synthetic PG16 bench (57,301 items). Loopback only.
A: build as-is (logged, all indexes). B: same build, UNLOGGED and without secondary ix_* indexes.
Prints per-relation sizes, index usage by a filtered-read workload, read timings, WAL and DB size."""
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sqlalchemy import text  # noqa: E402

from stats_api_perf_bench import setup  # noqa: E402

db = setup()
os.environ["QCP_STATS_SCHEDULED"] = "1"
from fastapi.testclient import TestClient  # noqa: E402

from app import domain as D  # noqa: E402
from app.main import app  # noqa: E402
from app.services import stats_scheduler as Q  # noqa: E402
from app.services import stats_snapshot_store as STORE  # noqa: E402
from app.services import stats_snapshots as SNAP  # noqa: E402


def q(sql, args=None):
    with db.SessionLocal() as s:
        r = s.execute(text(sql), args or {})
        out = r.all() if r.returns_rows else None
        s.commit()
        return out


def out(tag, obj):
    print("MEASURE", tag, json.dumps(obj, default=str), flush=True)


def lsn():
    return q("SELECT pg_current_wal_insert_lsn()::text")[0][0]


def wal(a, b):
    return q("SELECT pg_wal_lsn_diff(CAST(:b AS pg_lsn), CAST(:a AS pg_lsn))::bigint", {"a": a, "b": b})[0][0]


def build(label):
    q("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp(), retry_at=NULL")
    db0, l0, t0 = q("SELECT pg_database_size(current_database())")[0][0], lsn(), time.monotonic()
    status = Q.run_once()
    ms = round((time.monotonic() - t0) * 1000)
    db1 = q("SELECT pg_database_size(current_database())")[0][0]
    tmp = q("SELECT temp_bytes FROM pg_stat_database WHERE datname=current_database()")[0][0]
    out("BUILD", {"label": label, "status": status, "ms": ms, "wal_bytes": wal(l0, lsn()), "db_before": db0,
                  "db_after": db1, "temp_bytes_total": tmp})
    assert status == "published", status


def sizes(schema):
    tables = q("""SELECT c.relname, pg_table_size(c.oid), pg_indexes_size(c.oid), c.relpersistence
                  FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname=:s AND c.relkind='r' ORDER BY 2 DESC""", {"s": schema})
    idx = q("""SELECT indexrelname, pg_relation_size(indexrelid), idx_scan FROM pg_stat_user_indexes
               WHERE schemaname=:s ORDER BY 2 DESC""", {"s": schema})
    out("TABLES", {"schema": schema, "total_mib": round(sum(t[1] + t[2] for t in tables) / 2**20, 2),
                   "rows": [[t[0], t[1], t[2], t[3]] for t in tables]})
    return {i[0]: [i[1], i[2]] for i in idx}


def workload(label):
    SNAP.clear()
    c = TestClient(app, follow_redirects=False)
    assert c.post("/login/demo", headers={"Origin": "http://testserver"},
                  data={"role": D.ADMIN, "user_id": 1}).status_code == 303
    today = dt.date.today()
    d30 = (today - dt.timedelta(days=30)).isoformat()
    d7 = (today - dt.timedelta(days=7)).isoformat()
    proto = q("SELECT protocol_number FROM public.qc_items WHERE protocol_number IS NOT NULL ORDER BY id LIMIT 1")[0][0]
    cad = (q("SELECT cadcode FROM public.qc_items WHERE cadcode IS NOT NULL ORDER BY id LIMIT 1")[0][0] or "")[:6]
    code = (q("SELECT code FROM public.qc_item_codes ORDER BY item_id LIMIT 1") or [[None]])[0][0]
    urls = ["/api/stats?source=all", "/api/stats?source=new", "/api/stats?source=legacy",
            f"/api/stats?source=all&date_from={d30}&date_to={today}", f"/api/stats?source=all&date_from={d7}&date_to={today}",
            "/api/stats?source=all&operator=2", "/api/stats?source=all&manager=14", "/api/stats?source=all&surveyor=26",
            f"/api/stats?source=all&protocol={proto}", f"/api/stats?source=all&cad={cad}",
            "/api/stats/operators?source=all&by=week", "/api/stats/reports/daily?source=all",
            f"/api/stats/reports/daily?source=all&date_from={d30}&date_to={today}"]
    if code:
        urls.append(f"/api/stats?source=all&code={code}")
    res = []
    for u in urls:
        t0 = time.monotonic()
        r = c.get(u)
        res.append([u.split("?", 1)[0] + "?" + u.split("?", 1)[1].replace(proto or "#", "<proto>").replace(cad or "#", "<cad>"),
                    r.status_code, round((time.monotonic() - t0) * 1000), r.headers.get("x-stats-snapshot")])
    out("READS", {"label": label, "reads": res, "total_ms": sum(x[2] for x in res)})
    db.engine.dispose()           # backends exit -> index statistics flushed
    time.sleep(1.5)


def main():
    state = q("SELECT slot, generation FROM qcp_stats.refresh_state")[0]
    out("START", {"slot": state[0], "generation": state[1],
                  "items": q("SELECT count(*) FROM public.qc_items")[0][0],
                  "events": q("SELECT count(*) FROM public.qc_events")[0][0],
                  "people": q("SELECT count(*) FROM public.item_people")[0][0]})
    build("A logged + indexes")
    a = q("SELECT slot FROM qcp_stats.refresh_state")[0][0]
    before = sizes(STORE.SLOTS[a])
    workload("A logged + indexes")
    after = sizes(STORE.SLOTS[a])
    out("INDEX_USE", {k: {"bytes": v[0], "scans": after[k][1] - v[1]} for k, v in before.items()})
    b = 1 - a
    schema = STORE.SLOTS[b]
    for (name,) in q("SELECT indexname FROM pg_indexes WHERE schemaname=:s AND indexname LIKE 'ix\\_%'", {"s": schema}):
        q(f"DROP INDEX {schema}.{name}")
    for (name,) in q("SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                     "WHERE n.nspname=:s AND relkind='r'", {"s": schema}):
        q(f"ALTER TABLE {schema}.{name} SET UNLOGGED")
    build("B unlogged, no ix_*")
    sizes(schema)
    workload("B unlogged, no ix_*")
    out("FOOTPRINT", {"rows": [[s, h, i] for s, h, i in q(
        "SELECT n.nspname, sum(pg_table_size(c.oid))::bigint, sum(pg_indexes_size(c.oid))::bigint FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'qcp_stats%' AND c.relkind='r' GROUP BY 1")]})


if __name__ == "__main__":
    main()
