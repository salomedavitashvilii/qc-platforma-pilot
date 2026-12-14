"""Focused schedule/atomic publication tests on an isolated PostgreSQL test database."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import domain as D
from app.db import SessionLocal
from app.main import app
from app.models import QcEvent, QcItem
from app.security import Ctx
from app.services import stats as S
from app.services import stats_scheduler as Q
from app.services import stats_snapshot_store as STORE
from app.services import stats_snapshots as SNAP

ORIGIN = {"Origin": "http://testserver"}
TOKEN = "isolated-synthetic-schedule-secret-123"


def test_tbilisi_slot_boundaries():
    utc = dt.timezone.utc
    for hour, minute, latest, upcoming in (
        (4, 59, 18, 9), (5, 0, 9, 13), (9, 0, 13, 18),
        (12, 0, 13, 18), (14, 0, 18, 9),
    ):
        now = dt.datetime(2026, 12, 10, hour, minute, tzinfo=utc)
        before, after = Q.schedule(now)
        assert (before.hour, after.hour) == (latest, upcoming)
        assert before <= now < after
        assert before.utcoffset() == dt.timedelta(hours=4)


@pytest.fixture
def scheduled(people, db, monkeypatch):
    url = db.get_bind().url
    if url.get_backend_name() != "postgresql":
        pytest.skip("PG16 snapshot store")
    assert url.host in {"localhost", "127.0.0.1", "::1"} and url.database.startswith("qcp_test")
    assert db.scalar(text("SELECT current_setting('server_version_num')::int")) // 10000 == 16
    assert not db.scalar(text("SELECT rolsuper FROM pg_roles WHERE rolname=current_user"))
    for ddl in STORE.migration_sql():
        db.execute(text(ddl))
    for slot in STORE.SLOTS:
        db.execute(text(f"TRUNCATE {', '.join(slot + '.' + table for table in STORE.REQUIRED)}"))
    db.execute(text("DELETE FROM qcp_stats.refresh_state"))
    db.execute(text("INSERT INTO qcp_stats.refresh_state (singleton) VALUES (true)"))
    stamp = dt.datetime.now().replace(microsecond=0)
    item = QcItem(protocol_number="9900150", cadcode="202.77.00.01.000.010", operator_id=people["op"].id,
                  field_manager_id=people["mgr"].id, protocol_creator_id=people["sv"].id,
                  zone="01", kind=D.SYSTEMATIC, state=D.CLOSED, verdict=D.POSITIVE,
                  original_verdict=D.POSITIVE, checked_at=stamp, first_sent_at=stamp)
    db.add(item)
    db.flush()
    db.add(QcEvent(item_id=item.id, action="sent", actor_id=people["op"].id,
                   actor_role=D.QC_OPERATOR, comment="synthetic private note", data={"verdict": D.POSITIVE,
                    "private_note": "synthetic private note"}))
    db.commit()
    monkeypatch.setenv("QCP_STATS_SCHEDULED", "1")
    monkeypatch.setenv("QCP_STATS_SCHEDULE_TOKEN", TOKEN)
    SNAP.clear()
    return item


def login(people, who, role):
    client = TestClient(app, follow_redirects=False)
    assert client.post("/login/demo", headers=ORIGIN,
                       data={"role": role, "user_id": people[who].id}).status_code == 303
    return client


def pending(db):
    db.execute(text("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp(), retry_at=NULL"))
    db.commit()


def test_default_survives_restart_and_stays_frozen(scheduled, people, db, monkeypatch):
    admin = login(people, "admin", D.ADMIN)
    assert admin.get("/api/stats").status_code == 503
    assert Q.run_once() == "published"
    assert Q.run_once() == "idle"
    before = admin.get("/api/stats")
    assert before.status_code == 200 and before.headers["x-stats-snapshot"] == "published"
    assert before.json()["kpi"]["positive"] == 1
    assert before.json()["source"] == "all" and before.json()["can_refresh"]
    scheduled.verdict = D.NEGATIVE
    db.commit()
    SNAP.clear()
    real = SNAP._computers["stats"]

    def reject_default(db, ctx, filters, extra):
        assert not SNAP._is_default(filters)
        return real(db, ctx, filters, extra)

    monkeypatch.setitem(SNAP._computers, "stats", reject_default)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(lambda: login(people, "admin", D.ADMIN).get("/api/stats")) for _ in range(3)]
        results = [future.result(timeout=15) for future in futures]
    assert all(r.status_code == 200 and r.json()["kpi"] == before.json()["kpi"] for r in results)
    filtered = admin.get("/api/stats?protocol=9900150&verdict=positive")
    assert filtered.status_code == 200 and filtered.json()["kpi"]["positive"] == 1
    assert admin.get("/stats/export.xlsx?protocol=9900150").status_code == 200
    with SessionLocal() as fresh:
        assert STORE.state(fresh)["generation"] == 1
        assert fresh.scalar(text("SELECT comment IS NULL AND NOT (data::jsonb ? 'private_note') "
                                 "FROM qcp_stats_a.qc_events LIMIT 1"))


@pytest.mark.parametrize(("old", "new", "role", "column"), [
    ("op", "op2", D.QC_OPERATOR, "operator_id"),
    ("mgr", "mgr2", D.FIELD_MANAGER, "field_manager_id"),
    ("sv", "sv2", D.SURVEYOR, "protocol_creator_id"),
])
def test_published_filter_enforces_current_item_scope(scheduled, people, db, old, new, role, column):
    assert Q.run_once() == "published"
    first, second = Ctx(people[old], role), Ctx(people[new], role)
    filters = S.parse_filters({"protocol": scheduled.protocol_number})
    assert Q.get("stats", first, filters)[0]["kpi"]["checked"] == 1
    setattr(scheduled, column, people[new].id)
    db.commit()
    assert Q.get("stats", first, filters)[0]["kpi"]["checked"] == 0
    assert Q.get("stats", second, filters)[0]["kpi"]["checked"] == 1


def test_worker_overlap_slot_pin_failure_and_auth(scheduled, people, db):
    admin = login(people, "admin", D.ADMIN)
    manager = login(people, "qcm", D.QC_MANAGER)
    operator = login(people, "op", D.QC_OPERATOR)
    assert operator.post("/api/stats/refresh", headers=ORIGIN).status_code == 403
    assert not operator.get("/api/stats/refresh-state").json()["can_refresh"]
    assert admin.post("/api/stats/refresh").status_code == 403
    assert admin.post(Q.MACHINE_PATH).status_code == 401
    assert admin.post(Q.MACHINE_PATH, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 202
    assert Q.run_once() == "published"
    db.execute(text("UPDATE qcp_stats.refresh_state SET last_successful_refresh_at=clock_timestamp()-interval '1 minute'"))
    db.commit()
    assert manager.post("/api/stats/refresh", headers=ORIGIN).status_code == 202
    started, release = Event(), Event()

    def overlapping(db, slot, cutoff):
        started.set()
        assert release.wait(15)
        Q._stage_defaults(db, slot, cutoff)

    with SessionLocal() as old, ThreadPoolExecutor(max_workers=1) as executor:
        assert STORE.pin(old)["slot"] == 0
        job = executor.submit(Q.run_once, prepare=overlapping)
        try:
            assert started.wait(15)
            assert admin.get("/api/stats").status_code == 200
            assert admin.get("/api/stats?protocol=9900150").json()["kpi"]["checked"] == 1
            assert admin.get("/api/stats/refresh-state").json()["refresh_in_progress"]
            assert manager.post("/api/stats/refresh", headers=ORIGIN).status_code == 202
            assert Q.run_once() == "busy"
        finally:
            release.set()
        assert job.result(timeout=20) == "published"
        pending(db)
        assert Q.run_once() == "busy"
        assert old.scalar(text("SELECT count(*) FROM qc_items")) == 1

    def fail(*_args):
        raise RuntimeError("simulated failure before publish")

    assert Q.run_once(prepare=fail) == "failed"
    after = admin.get("/api/stats")
    assert after.status_code == 200 and after.json()["kpi"]["positive"] == 1
    assert after.json()["refresh_failed"]
    assert STORE.state(db)["generation"] == 2
    pending(db)
    assert Q.run_once() == "published"
    assert not admin.get("/api/stats/refresh-state").json()["refresh_failed"]
    assert Q.run_once() == "idle"


def test_reused_slot_updates_inserts_and_removes_exact_facts(scheduled, people, db):
    op = people["op"].id
    replacement = QcItem(protocol_number="9900151", cadcode="202.77.00.01.000.011",
                         operator_id=op, kind=D.SYSTEMATIC, state=D.CLOSED, verdict=D.POSITIVE,
                         original_verdict=D.POSITIVE, checked_at=scheduled.checked_at)
    db.add(replacement)
    db.commit()
    assert Q.run_once() == "published"
    pending(db)
    assert Q.run_once() == "published"
    scheduled.state = D.ARCHIVED
    replacement.verdict = D.NEGATIVE
    added = QcItem(protocol_number="9900152", cadcode="202.77.00.01.000.012",
                   operator_id=op, kind=D.SYSTEMATIC, state=D.CLOSED, verdict=D.POSITIVE,
                   original_verdict=D.POSITIVE, checked_at=scheduled.checked_at)
    db.add(added)
    db.commit()
    pending(db)
    assert Q.run_once() == "published"
    ctx = Ctx(people["admin"], D.ADMIN)
    kpi = Q.get("stats", ctx, S.parse_filters({}))[0]["kpi"]
    assert (kpi["checked"], kpi["negative"], kpi["positive"]) == (2, 1, 1)
    with SessionLocal() as fresh:
        assert STORE.pin(fresh)["generation"] == 3
        assert fresh.execute(text("SELECT protocol_number FROM qc_items ORDER BY 1")).scalars().all() == [
            "9900151", "9900152",
        ]


def test_legacy_return_timestamp_not_an_operator_send_in_snapshot(scheduled, people, db):
    """PR #57: უთარიღო ისტორიული ოქმის დაბრუნებისას შევსებული first_sent_at (first_sent_at_from_legacy_return) —
    Snapshot-შიც (PG16) არ ითვლება ოპერატორის გაგზავნად: დღიური და ცხრილის „გაგზავნილი“ — ცოცხალი ბაზის ტოლი."""
    op = people["op"].id
    returned = QcItem(protocol_number="9900160", cadcode="202.77.00.01.000.020", operator_id=op,
                      field_manager_id=people["mgr"].id, protocol_creator_id=people["sv"].id, zone="01",
                      kind=D.SYSTEMATIC, state=D.AWAITING_FIELD, verdict=D.NEGATIVE, original_verdict=D.NEGATIVE,
                      checked_at=scheduled.checked_at, first_sent_at=scheduled.first_sent_at, is_legacy=True,
                      legacy_extra={"first_sent_at_from_legacy_return": True, "raw": ["synthetic"]})
    db.add(returned)
    db.commit()
    ctx, f = Ctx(people["admin"], D.ADMIN), S.parse_filters({})
    live_daily = S.operator_daily(db, op)
    live_passed = {r["id"]: r["passed"] for r in S.by_operator(db, ctx, f)}
    assert live_daily["today"] == 1 and live_passed.get(op) == 1          # მხოლოდ ნამდვილი გაგზავნა
    assert Q.run_once() == "published"
    with SessionLocal() as fresh:
        STORE.pin(fresh)
        extra = dict(fresh.execute(text("SELECT protocol_number, legacy_extra::jsonb FROM qc_items")).all())
        assert extra["9900160"] == {"sent_at_import_time": None, "first_sent_at_from_legacy_return": True}
        assert extra["9900150"] == {"sent_at_import_time": None}        # სხვა ოქმზე — ძველი პროექცია, ზომა უცვლელი
        assert S.operator_daily(fresh, op) == live_daily
        assert {r["id"]: r["passed"] for r in S.by_operator(fresh, ctx, f)} == live_passed
