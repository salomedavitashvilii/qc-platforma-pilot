# -*- coding: utf-8 -*-
"""T-040 — სტატისტიკის snapshot-ები: იდენტურობა პირდაპირ გამოთვლასთან, როლები / View As / მონაცვლე, ფილტრები,
წვდომის ცვლილება, single-flight, TTL, ფონური განახლება, მეხსიერება, hit-ზე მძიმე SQL = 0, computed_at-ის კონტრაქტი.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import json
import re
import threading
import time
from types import SimpleNamespace as NS

import pytest
from fastapi.encoders import jsonable_encoder
from sqlalchemy import event, select

from app import domain as D
from app.db import SessionLocal, engine
from app.models import UserRole
from app.routes import stats as R
from app.security import Ctx
from app.services import heavy as H
from app.services import stats as S
from app.services import stats_snapshots as SNAP
from tests.conftest import make_item
from tests.test_preqc_access import login

NOW = dt.datetime.now() - dt.timedelta(hours=1)
ISO_TBILISI = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+04:00$")
HEAVY_TABLES = ("qc_items", "qc_events", "qc_item_codes", "item_people", "defect_codes")
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _fresh():
    SNAP.clear()
    yield
    SNAP.clear()


def checked(db, people, n, managers=("mgr",), surveyors=("sv",), verdict=D.NEGATIVE):
    it = make_item(db, people, protocol=f"7{n:06d}", cad=f"202.51.15.{n % 90:02d}.001.001", managers=managers,
                   surveyors=surveyors)
    it.verdict, it.state, it.checked_at, it.first_sent_at = verdict, D.CLOSED, NOW, NOW
    db.commit()
    return it


@pytest.fixture
def world(db, people):
    for n in range(4):
        checked(db, people, n, managers=("mgr",), surveyors=("sv",), verdict=(D.NEGATIVE, D.POSITIVE)[n % 2])
    for n in range(4, 7):
        checked(db, people, n, managers=("mgr2",), surveyors=("other",))
    return people


def body(r):
    j = r.json()
    assert ISO_TBILISI.match(j.pop("computed_at")), r.text[:200]
    return j


def direct(ctx, f, endpoint="stats", extra=()):
    db = SessionLocal()
    try:
        return json.loads(json.dumps(jsonable_encoder(SNAP._compute_with(db, endpoint, ctx, f, extra))))
    finally:
        db.close()


ROLES = [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN), ("coord", D.COORDINATOR),
         ("head", D.HEAD_OF_SERVICE), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)]


# ── 1. snapshot == პირდაპირი გამოთვლა (computed_at-ის გარდა), ყველა როლი ───────────────────────────────────────

@pytest.mark.parametrize("who,role", ROLES)
def test_snapshot_equals_direct_compute_per_role(db, world, who, role):
    c = login(world[who], role)
    r1 = c.get("/api/stats?source=all")
    r2 = c.get("/api/stats?source=all")
    assert r1.status_code == r2.status_code == 200
    if role in (D.QC_OPERATOR, D.FIELD_MANAGER, D.SURVEYOR):                 # Codex Q3: scope-ით შეზღუდული — ქეშის გარეშე
        assert r1.headers["x-stats-snapshot"] == r2.headers["x-stats-snapshot"] == "bypass"
        assert not SNAP._data and not SNAP._recent
    else:
        assert r1.headers["x-stats-snapshot"] == "miss" and r2.headers["x-stats-snapshot"] == "hit"
    b1, b2 = body(r1), body(r2)
    assert b1 == b2 == direct(Ctx(world[who], role), S.parse_filters({"source": "all"}))


@pytest.mark.parametrize("path,extra", [("/api/stats/operators?by=day&source=all", ("day",)),
                                        ("/api/stats/reports/daily?source=all", ("daily",)),
                                        ("/api/stats/reports/weekly?source=all", ("weekly",))])
def test_operators_and_reports_equal_direct(db, world, path, extra):
    c = login(world["qcm"], D.QC_MANAGER)
    r1, r2 = c.get(path), c.get(path)
    assert r2.headers["x-stats-snapshot"] == "hit"
    endpoint = "operators" if "operators" in path else "reports"
    f = S.parse_filters({"source": "all"})
    if endpoint == "reports":
        f["since"] = ""
    assert body(r1) == body(r2) == direct(Ctx(world["qcm"], D.QC_MANAGER), f, endpoint, extra)


def test_forbidden_roles_still_403_before_cache(db, world):
    for who, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR), ("op", D.QC_OPERATOR)):
        c = login(world[who], role)
        assert c.get("/api/stats/operators").status_code == 403
        assert c.get("/api/stats/reports/daily").status_code == 403
    assert SNAP.memory()["entries"] == 0


# ── 2. იზოლაცია: მომხმარებელი / გუნდი / ფილტრი / View As / მონაცვლე ─────────────────────────────────────────

def test_field_managers_isolated_and_filters_separate(db, world):
    a, b = login(world["mgr"], D.FIELD_MANAGER), login(world["mgr2"], D.FIELD_MANAGER)
    ja, jb = body(a.get("/api/stats?source=all")), body(b.get("/api/stats?source=all"))
    assert ja["kpi"]["checked"] == 4 and jb["kpi"]["checked"] == 3
    assert body(b.get("/api/stats?source=all"))["kpi"]["checked"] == 3            # hit — საკუთარი
    jn = body(a.get("/api/stats?source=all&verdict=negative"))
    assert jn["kpi"]["checked"] == 2
    assert SNAP.memory()["entries"] == 0                                          # საველე — არ ინახება


def test_view_as_and_deputy_keys_never_shared():
    op = NS(id=11, acting_for_id=None)
    own = Ctx(op, D.QC_OPERATOR)
    va_admin = Ctx(op, D.QC_OPERATOR, viewer=NS(id=1))
    va_qcm = Ctx(op, D.QC_OPERATOR, viewer=NS(id=2))
    mgr = NS(id=21, acting_for_id=None)
    dep_user = NS(id=31, acting_for_id=21)
    dep = Ctx(dep_user, D.FIELD_MANAGER, deputy_for=mgr)
    f = S.parse_filters({})
    keys = {SNAP.key("stats", c, f) for c in (own, va_admin, va_qcm, Ctx(mgr, D.FIELD_MANAGER), dep)}
    assert len(keys) == 5
    assert SNAP.key("stats", own, f) != SNAP.key("stats", Ctx(op, D.QC_MANAGER), f)        # როლი
    assert SNAP.key("stats", own, f) != SNAP.key("operators", own, f, ("week",))          # endpoint


def test_view_as_result_equals_direct_and_is_separate(db, world):
    q = login(world["qcm"], D.QC_MANAGER)
    q.get("/api/stats?source=all")
    assert q.post("/view-as/start", data={"user_id": str(world["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    r = q.get("/api/stats?source=all")
    assert r.headers["x-stats-snapshot"] == "bypass"                                       # View As ოპერატორზე — ქეშის გარეშე
    assert body(r) == direct(Ctx(world["op"], D.QC_OPERATOR, viewer=world["qcm"]), S.parse_filters({"source": "all"}))
    o = login(world["op"], D.QC_OPERATOR).get("/api/stats?source=all")
    assert o.headers["x-stats-snapshot"] == "bypass"


# ── 3. წვდომის ცვლილება → ძველი snapshot მიუწვდომელია ───────────────────────────────────────────────────────────

def test_reassignment_invalidates_and_no_stale_leak(db, world):
    from app.models import QcItem
    a = login(world["mgr"], D.FIELD_MANAGER)
    assert body(a.get("/api/stats?source=all"))["kpi"]["checked"] == 4
    gen = SNAP.generation()
    it = db.scalars(select(QcItem).where(QcItem.field_manager_id == world["mgr"].id)).first()
    it.field_manager_id = world["mgr2"].id
    for p in it.people:
        if p.kind == D.P_MANAGER:
            p.user_id = world["mgr2"].id
    db.commit()
    assert SNAP.generation() > gen and SNAP.memory()["entries"] == 0
    r = a.get("/api/stats?source=all")
    assert r.headers["x-stats-snapshot"] == "bypass" and body(r)["kpi"]["checked"] == 3


def test_role_removed_old_snapshot_not_served(db, world):
    c = login(world["coord"], D.COORDINATOR)
    assert c.get("/api/stats?source=all").json()["role"] == D.COORDINATOR
    db.delete(db.scalars(select(UserRole).where(UserRole.user_id == world["coord"].id)).first())
    db.commit()
    assert SNAP.memory()["entries"] == 0
    r = c.get("/api/stats?source=all")
    assert r.status_code != 200 or r.json().get("role") != D.COORDINATOR


def test_change_during_compute_not_stored():
    gen = SNAP.generation()
    SNAP.invalidate()
    SNAP.store(("t",), {"x": 1}, gen)
    assert SNAP.lookup(("t",)) is None


# ── 4. single-flight: N ერთდროული → 1 გამოთვლა; მომლოდინე კავშირს არ იკავებს ─────────────────────────────────

def test_single_flight_one_compute_waiters_hold_no_connection(db, world, monkeypatch):
    calls, during = [], []
    real = SNAP._computers["stats"]

    def slow(db_, ctx, f, extra):
        from sqlalchemy import text
        calls.append(1)
        db_.execute(text("SELECT 1"))                       # გამომთვლელს კავშირი უჭირავს (ტრანზაქცია)
        time.sleep(0.8)                                     # ამ დროს ყველა მომლოდინე უკვე ავტორიზებულია
        during.append(engine.pool.checkedout())
        return real(db_, ctx, f, extra)
    monkeypatch.setitem(SNAP._computers, "stats", slow)
    clients = [login(world["qcm"], D.QC_MANAGER) for _ in range(6)]
    res, gate = [], threading.Barrier(len(clients))

    def go(c):
        gate.wait()
        r = c.get("/api/stats?source=all")
        res.append((r.status_code, r.headers.get("x-stats-snapshot"), r.json().get("computed_at")))
    th = [threading.Thread(target=go, args=(c,)) for c in clients]
    [t.start() for t in th]
    [t.join(30) for t in th]
    assert len(calls) == 1, calls
    assert len(res) == 6 and {s for s, _, _ in res} == {200}
    assert len({ca for _, _, ca in res}) == 1                                  # ერთი და იგივე snapshot
    assert sorted(h for _, h, _ in res).count("miss") == 1
    assert during == [1], during                                                # მხოლოდ გამომთვლელის კავშირი
    assert engine.pool.checkedout() == 0


def test_busy_slot_gives_503_retry_after(db, world, monkeypatch):
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(H, "_slots", slots)
    monkeypatch.setattr(H, "WAIT_S", 0.05)
    r = login(world["qcm"], D.QC_MANAGER).get("/api/stats?source=all")
    assert r.status_code == 503 and r.headers["retry-after"] == str(H.RETRY_AFTER_S)
    assert SNAP.memory()["entries"] == 0 and SNAP.memory()["inflight"] == 0
    slots.release()


# ── 5. TTL ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_ttl_10_minutes(db, world, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(SNAP, "_now", lambda: clock[0])
    c = login(world["admin"], D.ADMIN)
    assert c.get("/api/stats").headers["x-stats-snapshot"] == "miss"
    clock[0] += 599
    assert c.get("/api/stats").headers["x-stats-snapshot"] == "hit"
    clock[0] += 2
    assert c.get("/api/stats").headers["x-stats-snapshot"] == "miss"            # ვადაგასული — ახალი გამოთვლა


# ── 6. cache hit-ზე მძიმე SQL = 0 (ავტორიზაცია — ცალკე) ─────────────────────────────────────────────────────

def test_hit_runs_no_heavy_sql(db, world):
    c = login(world["admin"], D.ADMIN)
    c.get("/api/stats")
    stmts = []

    def cap(conn, cursor, statement, *a):
        stmts.append(statement.lower())
    event.listen(engine, "before_cursor_execute", cap)
    try:
        r = c.get("/api/stats")
    finally:
        event.remove(engine, "before_cursor_execute", cap)
    assert r.headers["x-stats-snapshot"] == "hit"
    heavy_sql = [s for s in stmts if any(re.search(rf"\b(from|join)\s+{t}\b", s) for t in HEAVY_TABLES)]
    assert heavy_sql == [], heavy_sql
    print(f"\n  auth SQL on hit: {len(stmts)}")                               # ავტორიზაცია — ცალკე აღრიცხული
    assert len(stmts) <= 10                                                     # სესია / მომხმარებელი / როლი / მონაცვლე


# ── 7. ფონური განახლება ─────────────────────────────────────────────────────────────────────────────────────

def test_background_refreshes_only_recent_default_views(db, world, monkeypatch):
    clock = [5000.0]
    monkeypatch.setattr(SNAP, "_now", lambda: clock[0])
    adm = login(world["admin"], D.ADMIN)
    adm.get("/api/stats")                                                       # ნაგულისხმევი → ფონურ სიაში
    adm.get("/api/stats?verdict=negative")                                      # ფილტრით → არა
    q = login(world["qcm"], D.QC_MANAGER)
    q.post("/view-as/start", data={"user_id": str(world["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
           follow_redirects=False)
    q.get("/api/stats")                                                         # View As → არა
    assert SNAP.memory()["recent"] == 1
    assert SNAP.due() == []                                                     # ჯერ ახალია
    clock[0] += SNAP.REFRESH_AGE + 1
    peak, now = [0], [0]

    def out(*a):
        now[0] += 1
        peak[0] = max(peak[0], now[0])

    def back(*a):
        now[0] -= 1
    event.listen(engine, "checkout", out)
    event.listen(engine, "checkin", back)
    try:
        assert SNAP.refresh_due() == 1
    finally:
        event.remove(engine, "checkout", out)
        event.remove(engine, "checkin", back)
    assert peak[0] <= 1 and SNAP.counters["bg_computed"] == 1
    assert adm.get("/api/stats").headers["x-stats-snapshot"] == "hit"
    clock[0] += SNAP.RECENT_S + 1                                               # 8 სთ-ზე მეტი გამოუყენებელი
    assert SNAP.due() == [] and SNAP.memory()["recent"] == 0


def test_background_uses_current_rights(db, world, monkeypatch):
    clock = [9000.0]
    monkeypatch.setattr(SNAP, "_now", lambda: clock[0])
    login(world["head"], D.HEAD_OF_SERVICE).get("/api/stats")
    world["head"].active = False
    db.commit()                                                                 # users → თაობა იზრდება
    clock[0] += SNAP.REFRESH_AGE + 1
    assert SNAP.refresh_due() == 0
    assert SNAP.memory()["entries"] == 0 and SNAP.memory()["recent"] == 0


def test_background_yields_when_slots_busy(db, world, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(SNAP, "_now", lambda: clock[0])
    login(world["admin"], D.ADMIN).get("/api/stats")
    clock[0] += SNAP.REFRESH_AGE + 1
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(H, "_slots", slots)
    assert SNAP.refresh_due() == 0 and SNAP.counters["bg_skipped"] == 1
    slots.release()


def test_background_thread_starts_and_stops_cleanly(monkeypatch):
    monkeypatch.setattr(SNAP, "BG_TICK", 0.05)
    bg = SNAP.Background()
    bg.start()
    assert bg.thread.is_alive()
    time.sleep(0.2)
    bg.shutdown(timeout=2)
    assert bg.thread is None
    SNAP._pool()                                                               # shutdown-ის შემდეგ — ხელახლა იქმნება


def test_waiter_recomputes_when_background_aborts(db, world, monkeypatch):
    """ფონური გამოთვლა წვდომის შეცვლის გამო წყდება → მომლოდინე მოთხოვნა 500-ს არ იღებს, თავად ითვლის."""
    import asyncio
    import concurrent.futures as cf
    ctx = Ctx(world["admin"], D.ADMIN)
    f = S.parse_filters({})
    k = SNAP.key("stats", ctx, f)
    fut = cf.Future()
    fut.set_running_or_notify_cancel()
    with SNAP._lock:
        SNAP._inflight[k] = fut

    def abort():
        time.sleep(0.2)
        SNAP._finish(k, fut)
        fut.set_exception(SNAP.BackgroundAborted("access"))
    threading.Thread(target=abort).start()
    e, how = asyncio.run(SNAP.get("stats", ctx, f))
    assert how == "miss" and e["payload"]["role"] == D.ADMIN


# ── 8. მეხსიერება ───────────────────────────────────────────────────────────────────────────────────────────

def test_memory_budget_lru_and_entry_limit(monkeypatch):
    big = {"rows": [{"label": f"x{n}", "values": list(range(50))} for n in range(200)]}
    one = SNAP.deep_size(big)
    monkeypatch.setattr(SNAP, "MAX_BYTES", int(one * 2.5))
    for n in range(4):
        SNAP.store(("m", n), big, SNAP.generation())
    m = SNAP.memory()
    assert m["entries"] == 2 and m["bytes"] <= SNAP.MAX_BYTES and SNAP.lookup(("m", 0)) is None
    monkeypatch.setattr(SNAP, "MAX_ENTRY_BYTES", one - 1)
    SNAP.store(("m", "huge"), big, SNAP.generation())
    assert SNAP.lookup(("m", "huge")) is None
    monkeypatch.setattr(SNAP, "MAX_ENTRY_BYTES", 8 * 2**20)
    monkeypatch.setattr(SNAP, "MAX_ENTRIES", 3)
    for n in range(5):
        SNAP.store(("e", n), {"n": n}, SNAP.generation())
    assert SNAP.memory()["entries"] <= 3


def test_recent_and_inflight_bounded(db, world, monkeypatch):
    monkeypatch.setattr(SNAP, "MAX_RECENT", 2)
    f = S.parse_filters({})
    for uid in range(5):
        c = Ctx(NS(id=1000 + uid, acting_for_id=None), D.ADMIN)
        SNAP.note_use(SNAP.key("stats", c, f), "stats", c, f, ())
    assert SNAP.memory()["recent"] == 2
    monkeypatch.setattr(SNAP, "MAX_INFLIGHT", 0)
    r = login(world["admin"], D.ADMIN).get("/api/stats")
    assert r.status_code == 503


def test_payload_size_measured(db, world):
    c = login(world["admin"], D.ADMIN)
    for p in ("/api/stats", "/api/stats/operators", "/api/stats/reports/daily"):
        assert c.get(p).status_code == 200
    sizes = {k[0]: e["size"] for k, e in SNAP._data.items()}
    print("\n  snapshot deep sizes (bytes):", sizes, "total:", SNAP.memory()["bytes"])
    assert all(s > 0 for s in sizes.values())


# ── 9. Excel: მზა შედეგი მხოლოდ ზუსტ გასაღებზე ──────────────────────────────────────────────────────────────

def test_excel_reuses_exact_snapshot_only(db, world):
    c = login(world["qcm"], D.QC_MANAGER)
    c.get("/api/stats/reports/daily?source=all")
    computed = SNAP.counters["computed"]
    assert c.get("/stats/reports/daily.xlsx?source=all").status_code == 200
    assert SNAP.counters["computed"] == computed                               # იგივე გასაღები — გამოთვლის გარეშე
    stored = SNAP.counters["stored"]
    assert c.get("/stats/reports/daily.xlsx?source=all&since=2026-07-01").status_code == 200
    assert SNAP.counters["stored"] == stored + 1                               # სხვა since → ძველი heavy() გზა
    assert c.get("/stats/full-report.xlsx").status_code == 200                 # უცვლელი გზა


# ── 10. UI კონტრაქტი ────────────────────────────────────────────────────────────────────────────────────────

def test_computed_at_contract(db, world):
    c = login(world["admin"], D.ADMIN)
    for p in ("/api/stats", "/api/stats/operators", "/api/stats/reports/decisions"):
        r = c.get(p)
        j = r.json()
        assert r.status_code == 200 and ISO_TBILISI.match(j["computed_at"]), (p, j.get("computed_at"))
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-stats-snapshot"] in ("hit", "miss", "joined")
        t = dt.datetime.fromisoformat(j["computed_at"])
        assert abs((dt.datetime.now(t.tzinfo) - t).total_seconds()) < 60


# ── 11. წვდომის ცვლილება ORM-ის გვერდის ავლით (სხვა პროცესი / პირდაპირ DB) — ძველი snapshot არ ბრუნდება ─────────

def _raw(sql, **kw):
    """Connection.execute + text() — Session-ის event-ები არ ეშვება (როგორც სხვა პროცესის / სკრიპტის ჩაწერა)."""
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text(sql), kw)


def _first_item(db, **where):
    from app.models import QcItem
    q = select(QcItem)
    for k, v in where.items():
        q = q.where(getattr(QcItem, k) == v)
    return db.scalars(q.order_by(QcItem.id)).first().id


@pytest.mark.parametrize("who,role,col,kind,to", [
    ("mgr", D.FIELD_MANAGER, "field_manager_id", D.P_MANAGER, "mgr2"),
    ("sv", D.SURVEYOR, "protocol_creator_id", D.P_SURVEYOR, "other"),
    ("op", D.QC_OPERATOR, "operator_id", None, "op2"),
])
def test_external_reassignment_never_serves_old_snapshot(db, world, who, role, col, kind, to):
    c = login(world[who], role)
    before = body(c.get("/api/stats?source=all"))["kpi"]["checked"]
    assert c.get("/api/stats?source=all").headers["x-stats-snapshot"] == "bypass"
    iid = _first_item(db, **{col: world[who].id})
    gen = SNAP.generation()
    _raw(f"UPDATE qc_items SET {col} = :to WHERE id = :i", to=world[to].id, i=iid)
    if kind:
        _raw("UPDATE item_people SET user_id = :to WHERE item_id = :i AND kind = :k", to=world[to].id, i=iid, k=kind)
    assert SNAP.generation() == gen                                   # აპლიკაციამ ცვლილება ვერ „დაინახა“
    r = c.get("/api/stats?source=all")
    assert r.headers["x-stats-snapshot"] == "bypass"                  # ყოველთვის ბაზიდან, ახლა
    assert body(r)["kpi"]["checked"] == before - 1


def test_external_role_revoke_and_deactivation(db, world):
    c = login(world["coord"], D.COORDINATOR)
    assert c.get("/api/stats").json()["role"] == D.COORDINATOR
    _raw("DELETE FROM user_roles WHERE user_id = :u", u=world["coord"].id)
    r = c.get("/api/stats")
    assert r.status_code != 200 or r.json().get("role") != D.COORDINATOR
    h = login(world["head"], D.HEAD_OF_SERVICE)
    assert h.get("/api/stats").status_code == 200
    _raw("UPDATE users SET active = :a WHERE id = :u", a=False, u=world["head"].id)
    assert h.get("/api/stats", follow_redirects=False).status_code == 401


def test_external_deputy_revoke(db, world):
    from tests.test_deputies import NOW as DNOW, H as DH, as_role
    from app.services import deputies as DP
    from app.models import Team, TeamMember
    t = Team(name="გუნდი D", kind="field", manager_id=world["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=world["other"].id))
    db.commit()
    DP.create(db, world["admin"], D.ADMIN, D.FIELD_MANAGER, world["mgr"].id, world["other"].id, DNOW - DH, DNOW + 8 * DH)
    db.commit()
    c = login(world["other"], D.SURVEYOR)
    assert as_role(c, D.FIELD_MANAGER).status_code == 303
    j = body(c.get("/api/stats?source=all"))
    assert j["role"] == D.FIELD_MANAGER and j["kpi"]["checked"] == 4           # მენეჯრის ოქმები
    assert c.get("/api/stats?source=all").headers["x-stats-snapshot"] == "bypass"
    _raw("UPDATE manager_deputies SET revoked_at = :t", t=dt.datetime.now() - dt.timedelta(minutes=1))
    r = c.get("/api/stats?source=all")
    assert r.headers.get("x-stats-snapshot") != "hit"
    assert r.status_code != 200 or not (r.json().get("role") == D.FIELD_MANAGER and r.json()["kpi"]["checked"] == 4)


def test_scoped_roles_never_cached_global_roles_are(db, world):
    """Codex Q3 (PR #7): ანაბეჭდი აღარ არის — scope-ით შეზღუდული როლი (და View As / მონაცვლე მასზე) არასოდეს
    ინახება, ფონურ სიაშიც არ ხვდება; ყოველი პასუხი — პირდაპირი გამოთვლა, ერთი და იგივე ფორმით (computed_at)."""
    for who, role in (("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        assert not SNAP.cacheable(Ctx(world[who], role))
        assert not SNAP.cacheable(Ctx(world[who], role, viewer=world["admin"]))
        c = login(world[who], role)
        for _ in range(2):
            r = c.get("/api/stats")
            assert r.status_code == 200 and r.headers["x-stats-snapshot"] == "bypass" and "computed_at" in r.json()
    assert SNAP.memory()["entries"] == 0 and SNAP.memory()["recent"] == 0 and SNAP.memory()["inflight"] == 0
    for who, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)):
        assert SNAP.cacheable(Ctx(world[who], role))
    assert not hasattr(SNAP, "scope_fingerprint")


def test_scoped_role_store_race_impossible(db, world, monkeypatch):
    """scope იცვლება გამოთვლის დროს → შედეგი მხოლოდ ამ პასუხშია, არსად ინახება (არასწორ გასაღებზე შენახვა — 0)."""
    real = SNAP._computers["stats"]

    def changing(db_, ctx, f, extra):
        _raw("UPDATE qc_items SET field_manager_id = :m WHERE field_manager_id = :o", m=world["mgr2"].id,
             o=world["mgr"].id)
        return real(db_, ctx, f, extra)
    monkeypatch.setitem(SNAP._computers, "stats", changing)
    c = login(world["mgr"], D.FIELD_MANAGER)
    assert c.get("/api/stats?source=all").headers["x-stats-snapshot"] == "bypass"
    assert SNAP.counters["stored"] == 0 and not SNAP._data


def test_global_role_busy_and_bypass_busy_same_503(db, world, monkeypatch):
    import threading as th
    slots = th.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(H, "_slots", slots)
    monkeypatch.setattr(H, "WAIT_S", 0.05)
    for who, role in (("admin", D.ADMIN), ("mgr", D.FIELD_MANAGER)):
        r = login(world[who], role).get("/api/stats")
        assert r.status_code == 503 and r.headers["retry-after"] == str(H.RETRY_AFTER_S)
    slots.release()


def test_bulk_orm_statements_do_not_raise_and_invalidate(db, people, monkeypatch):
    """Production P0 (7ec1e89): `_bulk` used a renamed constant -> NameError on every ORM bulk statement
    (presence_ping insert, status send updates). Bulk statements must run and access tables must invalidate."""
    from sqlalchemy import update
    from app.models import Presence, User
    calls = []
    monkeypatch.setattr(SNAP, "invalidate", lambda *a, **k: calls.append(1))
    db.execute(update(User).where(User.id == people["op"].id).values(full_name=people["op"].full_name))
    assert calls, "users bulk update must invalidate"
    calls.clear()
    db.execute(update(Presence).where(Presence.item_id == -1).values(role=D.QC_OPERATOR))
    assert not calls
    db.rollback()
