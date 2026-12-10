"""Targeted store measurement for the reduced-index candidate on the seeded synthetic PG16 bench, topped up to
Production volume (item_people 170,107). Loopback only, synthetic data only.
Three consecutive builds (all must publish), footprint vs the internal limit, WAL per build, filtered reads with the
current index set and with (action, item_id) re-created on the active slot, operator send during a build."""
import datetime as dt
import json
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sqlalchemy import select, text  # noqa: E402

from stats_api_perf_bench import setup, write_checks  # noqa: E402

db = setup()
os.environ["QCP_STATS_SCHEDULED"] = "1"
from fastapi.testclient import TestClient  # noqa: E402

from app import domain as D  # noqa: E402
from app.main import app  # noqa: E402
from app.models import QcItem  # noqa: E402
from app.services import stats_scheduler as Q  # noqa: E402
from app.services import stats_snapshot_store as STORE  # noqa: E402
from app.services import stats_snapshots as SNAP  # noqa: E402

ORIGIN = {"Origin": "http://testserver"}
PROD_PEOPLE = 170_107


def q(sql, args=None):
    with db.SessionLocal() as s:
        r = s.execute(text(sql), args or {})
        rows = r.all() if r.returns_rows else None
        s.commit()
        return rows


def out(tag, obj):
    print("MEASURE", tag, json.dumps(obj, default=str), flush=True)


def lsn():
    return q("SELECT pg_current_wal_insert_lsn()::text")[0][0]


def footprint():
    rows = q("SELECT n.nspname, sum(pg_table_size(c.oid))::bigint, sum(pg_indexes_size(c.oid))::bigint FROM pg_class c "
             "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'qcp_stats%' AND c.relkind='r' GROUP BY 1")
    return {s: round((h + i) / 2**20, 2) for s, h, i in rows}, round(sum(h + i for _, h, i in rows) / 2**20, 2)


def login(role, uid):
    c = TestClient(app, follow_redirects=False)
    assert c.post("/login/demo", headers=ORIGIN, data={"role": role, "user_id": uid}).status_code == 303
    return c


def build(label, during=None):
    q("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp(), retry_at=NULL")
    l0, db0, t0 = lsn(), q("SELECT pg_database_size(current_database())")[0][0], time.monotonic()
    result, side = {}, {}
    th = threading.Thread(target=lambda: result.update(status=Q.run_once()))
    th.start()
    if during:
        time.sleep(4)
        side = during()
        side["overlapped"] = th.is_alive()
    th.join()
    ms = round((time.monotonic() - t0) * 1000)
    wal = q("SELECT pg_wal_lsn_diff(CAST(:b AS pg_lsn), CAST(:a AS pg_lsn))::bigint", {"a": l0, "b": lsn()})[0][0]
    per, total = footprint()
    gen = q("SELECT generation FROM qcp_stats.refresh_state")[0][0]
    out("BUILD", {"label": label, "status": result.get("status"), "generation": gen, "ms": ms, "wal_mib": round(wal / 2**20, 1),
                  "db_mib_before": round(db0 / 2**20, 1),
                  "db_mib_after": round(q("SELECT pg_database_size(current_database())")[0][0] / 2**20, 1),
                  "store_mib": per, "store_total_mib": total, "limit_mib": 112, "operator_during": side})
    assert result.get("status") == "published", result


def reads(label):
    SNAP.clear()
    c = login(D.ADMIN, 1)
    today = dt.date.today()
    d30 = (today - dt.timedelta(days=30)).isoformat()
    proto = q("SELECT protocol_number FROM public.qc_items WHERE protocol_number IS NOT NULL ORDER BY id LIMIT 1")[0][0]
    cad = (q("SELECT cadcode FROM public.qc_items WHERE cadcode IS NOT NULL ORDER BY id LIMIT 1")[0][0] or "")[:6]
    code = (q("SELECT code FROM public.qc_item_codes ORDER BY item_id LIMIT 1") or [[None]])[0][0]
    urls = [("default", "/api/stats?source=all"), ("new", "/api/stats?source=new"), ("legacy", "/api/stats?source=legacy"),
            ("30d", f"/api/stats?source=all&date_from={d30}&date_to={today}"), ("operator", "/api/stats?source=all&operator=2"),
            ("manager", "/api/stats?source=all&manager=14"), ("surveyor", "/api/stats?source=all&surveyor=26"),
            ("protocol", f"/api/stats?source=all&protocol={proto}"), ("cad", f"/api/stats?source=all&cad={cad}"),
            ("code", f"/api/stats?source=all&code={code}"), ("ops_week", "/api/stats/operators?source=all&by=week"),
            ("report_30d", f"/api/stats/reports/daily?source=all&date_from={d30}&date_to={today}")]
    res = {}
    for name, u in urls:
        t0 = time.monotonic()
        r = c.get(u)
        res[name] = [r.status_code, round((time.monotonic() - t0) * 1000)]
    out("READS", {"label": label, "ms": res, "total_ms": sum(v[1] for v in res.values())})


def operator_send():
    with db.SessionLocal() as s:
        it = s.execute(select(QcItem.id, QcItem.version).where(QcItem.state == D.PENDING, QcItem.operator_id == 2)
                       .order_by(QcItem.id.desc()).limit(1)).first()
    return write_checks(db, login(D.QC_OPERATOR, 2), ORIGIN, SimpleNamespace(id=it.id, version=it.version))


def main():
    have = q("SELECT count(*) FROM public.item_people")[0][0]
    if have < PROD_PEOPLE:
        cols = [c for (c,) in q("SELECT column_name FROM information_schema.columns WHERE table_schema='public' "
                                "AND table_name='item_people' AND column_name <> 'id' ORDER BY ordinal_position")]
        sel = {"user_id": "26 + ((coalesce(user_id, 0) + 7) % 120)", "position": "1", "is_primary": "false"}
        q(f"INSERT INTO public.item_people ({', '.join(cols)}) SELECT {', '.join(sel.get(c, c) for c in cols)} "
          "FROM public.item_people ORDER BY id LIMIT :n", {"n": PROD_PEOPLE - have})
        q("ANALYZE public.item_people")
    out("START", {"items": q("SELECT count(*) FROM public.qc_items")[0][0], "events": q("SELECT count(*) FROM public.qc_events")[0][0],
                  "people": q("SELECT count(*) FROM public.item_people")[0][0], "idle_send": operator_send()})
    build("1 first (fresh)")
    build("2 second (fresh)")
    build("3 third (reuse) + operator send", during=operator_send)
    reads("current indexes")
    slot = STORE.SLOTS[q("SELECT slot FROM qcp_stats.refresh_state")[0][0]]
    q(f"CREATE INDEX ix_qc_events_1 ON {slot}.qc_events (action, item_id)")
    q(f"ANALYZE {slot}.qc_events")
    reads("with (action, item_id) re-created")
    q(f"DROP INDEX {slot}.ix_qc_events_1")


if __name__ == "__main__":
    main()
