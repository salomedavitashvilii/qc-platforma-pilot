# -*- coding: utf-8 -*-
"""T-053 — საერთო საკეტის ქვეშ pool-ის მეორე კავშირი აღარ ითხოვება (ჩიხი / ~30 წმ pool_timeout), ცხრილის შემოწმების
შეცდომა „არ არის“-ად აღარ ითვლება, v1.4 ატვირთვა მეტამონაცემის გარეშე 201-ით აღარ სრულდება.
ერთდროულობის ტესტები — მხოლოდ PostgreSQL (QCP_TEST_FULL_PG=1; Production-ის pool 3 + 2). გამოგონილი მონაცემი."""
import json
import threading
import time
import traceback
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from app.db import SessionLocal, engine
from app.main import app
from app.models import DistPoolItem, DistPoolPid, DistPoolRestoreGrant, DistPoolUpload, QcItem, SourceProtocolSet
from app.services import cad_guard as G
from app.services import distribution_api as S
from app.services import distributor_import as imp
from app.services import pool as P
from app.services import protocol_meta as PM
from conftest import make_user
from test_distribution_api import H, URL
from test_pool import block, give_block, pbody, pput, pool_rows, pw, upload, w  # noqa: F401  (fixtures)
from test_t053_pool_capacity import _gput, _grant, _remove
from test_t058_protocol_meta import item14, v14

PG = engine.dialect.name == "postgresql"
pg_only = pytest.mark.skipif(not PG, reason="advisory lock + connection pool contention: PostgreSQL only")


class Nested:
    """pool-იდან კავშირის აღება ნაკადის მიერ, რომელსაც კავშირი უკვე უჭირავს (= ერთი ნაკადი, ორი კავშირი)."""

    def __init__(self):
        self.tl, self.hits = threading.local(), []

    def _co(self, *a):
        self.tl.n = getattr(self.tl, "n", 0) + 1

    def _ci(self, *a):
        self.tl.n = max(0, getattr(self.tl, "n", 0) - 1)

    def __enter__(self):
        event.listen(engine, "checkout", self._co)
        event.listen(engine, "checkin", self._ci)
        self._orig = engine.pool._do_get

        def _do_get():
            if getattr(self.tl, "n", 0) > 0:
                self.hits.append("".join(traceback.format_stack(limit=10)))
            return self._orig()
        engine.pool._do_get = _do_get
        return self

    def __exit__(self, *exc):
        engine.pool._do_get = self._orig
        event.remove(engine, "checkout", self._co)
        event.remove(engine, "checkin", self._ci)


def _thread(fn, out, key):
    def run():
        try:
            out[key] = fn()
        except Exception as e:  # noqa: BLE001
            out[key] = e
    return threading.Thread(target=run)


def _ops(pw, db, n):
    ops = [make_user(db, f"ოპერატორი {i:02d}", "qc_operator") for i in range(n)]
    imp.save_participants(db, [o.id for o in ops], [pw["mgr"].id])
    db.commit()
    return [o.id for o in ops]


def _fill(pw, n_blocks, size=5):
    for k in range(n_blocks):
        upload(pw, block(pw, f"202.99.{k // 90 + 1:02d}.{k % 90 + 1:02d}.001", size, proto0=9_000_000 + k * 100))


def _refill(op):
    with SessionLocal() as s:
        return P.refill(s, op, trigger="poll", wait_s=2.0)


# ── 1. 20 პარალელური refill ──────────────────────────────────────────────────
@pg_only
def test_20_parallel_refills_no_second_connection_no_error(pw, db):
    ops = _ops(pw, db, 20)
    _fill(pw, 40)                                                                            # 200 ღია, ბლოკი 5
    total = db.scalar(select(func.count()).select_from(DistPoolItem))
    db.close()
    out, bar = {}, threading.Barrier(20)

    def one(op):
        bar.wait()
        return _refill(op)
    t0 = time.perf_counter()
    with Nested() as nst:
        th = [_thread(lambda op=op: one(op), out, op) for op in ops]
        for t in th:
            t.start()
        for t in th:
            t.join()
    wall = time.perf_counter() - t0
    errors = [v for v in out.values() if isinstance(v, Exception)]
    assert not errors, errors
    assert not nst.hits, nst.hits[0]
    assert wall < 20, wall                                                                   # არა ~30 წმ pool_timeout
    assert sum(v["given"] for v in out.values()) > 0
    with SessionLocal() as s:                                                                # მთლიანობა
        st = dict(s.execute(select(DistPoolItem.status, func.count()).group_by(DistPoolItem.status)).all())
        assert st.get("open", 0) + st.get("assigned", 0) == total and not st.get("removed")
        qc = s.scalars(select(DistPoolItem.qc_item_id).where(DistPoolItem.status == "assigned")).all()
        assert len(qc) == len(set(qc)) == s.scalar(select(func.count()).select_from(QcItem))


# ── 2. refill + 4 საკეტის მომლოდინე ჩამწერი (wait_s=None) ─────────────────────────
@pg_only
def test_refill_with_four_blocking_writers_no_pool_deadlock(pw, db, monkeypatch):
    ops = _ops(pw, db, 1)
    _fill(pw, 6)
    db.close()
    real, entered = P.G.existing_by_code, threading.Event()

    def slow(dbx, *a, **k):                                                                  # საკეტის ქვეშ: ჩამწერები რიგში დგებიან
        entered.set()
        time.sleep(0.5)
        return real(dbx, *a, **k)
    monkeypatch.setattr(P.G, "existing_by_code", slow)

    def writer():
        t = time.perf_counter()
        with SessionLocal() as s:
            G.begin_locked(s, "test_writer")
            s.commit()
        return time.perf_counter() - t
    out = {}
    t0 = time.perf_counter()
    with Nested() as nst:
        r = _thread(lambda: _refill(ops[0]), out, "refill")
        r.start()
        assert entered.wait(10)                                                              # refill საკეტს ფლობს
        ws = [_thread(writer, out, f"w{i}") for i in range(4)]                                # pool-ის დარჩენილი 4 კავშირი
        for t in ws:
            t.start()
        for t in [r] + ws:
            t.join(60)
    wall = time.perf_counter() - t0
    assert not any(isinstance(v, Exception) for v in out.values()), out
    assert out["refill"]["given"] > 0 and not out["refill"]["filling"]
    assert all(out[f"w{i}"] < 5 for i in range(4)), out                                       # ადრე: 30.1 წმ
    assert wall < 10 and not nst.hits, (wall, nst.hits[:1])


# ── 3. საკეტის ქვეშ მეორე კავშირის მოთხოვნა არ ხდება ─────────────────────────────
def test_presence_checks_under_lock_use_the_session_connection(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    db.close()
    out = {}

    def locked():
        with SessionLocal() as s:
            G.begin_locked(s, "test")
            r = (G.has_tables(s, "dist_pool_items"), PM.present(s), P.grants_present(s), S._has_table(s, "qc_items"),
                 bool(G.existing_by_code(s, ["202.99.01.01.001.001"])))
            s.rollback()
            return r
    with Nested() as nst:
        t = _thread(locked, out, "r")
        t.start()
        t.join()
    assert out["r"] == (True, True, True, True, True)
    assert not nst.hits, nst.hits[0]


def test_refill_put_and_return_no_second_connection(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    db.close()
    out = {}
    with Nested() as nst:
        for key, fn in (("refill", lambda: _refill(pw["op"].id)),
                        ("put", lambda: pput(pw, v14(pw, [item14(pw, "202.99.01.01.002.001", "9100001",
                                                                 ["9100001", "09100002"])])).status_code),
                        ("return", lambda: _ret(pw))):
            t = _thread(fn, out, key)
            t.start()
            t.join()
    assert not any(isinstance(v, Exception) for v in out.values()), out
    assert out["refill"]["given"] > 0 and out["put"] == 201
    assert not nst.hits, nst.hits[0]


def _ret(pw):
    with SessionLocal() as s:
        return P.return_operator(s, pw["op"].id, s.get(type(pw["admin"]), pw["admin"].id))


# ── 4. v1.4 metadata failure — ჩუმი დანაკარგი არ არის ─────────────────────────────
def _nothing_written(db):
    db.expire_all()
    return all(db.scalar(select(func.count()).select_from(m)) == 0
               for m in (DistPoolUpload, DistPoolItem, DistPoolPid, SourceProtocolSet))


def test_v14_metadata_write_failure_rolls_back_and_retry_succeeds(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    b = v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", ["0900", "9000001"])])
    real = PM._upsert_many
    monkeypatch.setattr(PM, "_upsert_many", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("metadata write failed")))
    r = pput(pw, b)
    assert r.status_code == 500 and r.json() == {"error": "internal"}                        # არა 201
    assert _nothing_written(db)                                                              # ოქმი / PID / სია — არაფერი
    monkeypatch.setattr(PM, "_upsert_many", real)
    ok = pput(pw, b)                                                                         # იგივე key / bytes
    assert ok.status_code == 201, ok.text
    db.expire_all()
    s = db.scalars(select(SourceProtocolSet)).one()
    assert s.protocol_count == 2
    again = pput(pw, b)                                                                      # replay
    assert again.status_code == 200 and again.json() == ok.json()


def test_v14_tables_vanish_before_store_is_not_a_silent_201(pw, db, monkeypatch):
    b = v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", ["9000001"])])
    calls = []

    def present(dbx):                                                                        # ვალიდაციისას კი, ჩაწერისას — არა
        calls.append(1)
        return len(calls) == 1
    monkeypatch.setattr(PM, "present", present)
    r = pput(pw, b)
    assert r.status_code == 500 and _nothing_written(db) and len(calls) >= 2


def test_presence_check_error_is_not_absence(pw, db, monkeypatch):
    def boom(*a, **k):
        raise OperationalError("SELECT 1", {}, Exception("connection lost"))
    monkeypatch.setattr(G, "has_tables", boom)
    c = TestClient(app, raise_server_exceptions=False)
    cap = c.get(f"{URL}/pool/capacity", headers=H(pw))
    assert cap.status_code == 500                                                            # არა write_versions ["1.3"]
    b = v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", ["9000001"])])
    r = c.put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b),
              headers=H(pw, **{"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b)}))
    assert r.status_code == 500                                                              # არა 422 „unsupported“
    monkeypatch.undo()
    assert _nothing_written(db)


# ── 5. restore grant — შემოწმების შეცდომა grant-ს არ ხარჯავს და ოქმს არ აბრუნებს ─────────────
def test_restore_grant_check_error_keeps_grant_and_ban(pw, db, monkeypatch):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    g = _grant(pw, db, ["202.99.01.01.001"])
    real = P.grants_present

    def boom(dbx):
        raise OperationalError("SELECT 1", {}, Exception("connection lost"))
    monkeypatch.setattr(P, "grants_present", boom)
    c = TestClient(app, raise_server_exceptions=False)
    b = pbody(block(pw, "202.99.01.01.001", 2), uk=str(uuid.uuid4()))
    r = c.put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b),
              headers=H(pw, **{"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b),
                               "X-QC-Restore-Grant": g["code"]}))
    assert r.status_code == 500
    db.expire_all()
    assert db.get(DistPoolRestoreGrant, g["grant_id"]).used_at is None                      # არ დაიხარჯა
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"removed"}   # აკრძალვა ძალაშია
    monkeypatch.setattr(P, "grants_present", real)
    ok, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"])                      # შეცდომის შემდეგ — სწორად
    assert ok.status_code == 201, ok.text
    db.expire_all()
    assert db.get(DistPoolRestoreGrant, g["grant_id"]).used_at is not None


# ── 6. replay და ტრანზაქციის მთლიანობა (v1.3 + v1.4, ერთდროული იგივე key) ───────────────
@pg_only
def test_concurrent_same_key_v14_one_write_then_replay(pw, db):
    b = v14(pw, [item14(pw, "202.99.01.01.001.001", "9000001", ["9000001", "9000002"])])
    db.close()
    out, bar = {}, threading.Barrier(2)

    def go(k):
        bar.wait()
        c = TestClient(app)
        return c.put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b),
                     headers=H(pw, **{"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b)}))
    with Nested() as nst:
        th = [_thread(lambda k=k: go(k), out, k) for k in (0, 1)]
        for t in th:
            t.start()
        for t in th:
            t.join()
    by = {out[k].status_code: out[k] for k in (0, 1)}
    assert set(by) <= {200, 201, 503} and 201 in by, {k: v.status_code for k, v in out.items()}   # 503 — one-active-run
    again = pput(pw, b)                                                                      # replay — შენახული პასუხი
    assert again.status_code == 200 and again.json() == by[201].json()
    assert not nst.hits
    with SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(DistPoolUpload)) == 1
        assert s.scalar(select(func.count()).select_from(SourceProtocolSet)) == 1


# ── 7. ცივი cache (pool.present / S.present), lookup_rows / on_reassign, გაჯერებული pool ────────────
def _cold(monkeypatch):
    monkeypatch.setattr(P, "_present", False)
    monkeypatch.setattr(S, "_present", False)


def _cold_calls(s):
    return (P.present(s), S.present(s), P.lookup_rows(s, {"202.99.01.01.001.001"}, set()) != [],
            P.on_reassign(s, 0, 0) is None)


def test_cold_presence_cache_uses_the_session_connection(pw, db, monkeypatch):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    db.close()
    _cold(monkeypatch)
    out = {}

    def run():
        with SessionLocal() as s:
            s.execute(select(1))                                                             # სესიას კავშირი უჭირავს
            r = _cold_calls(s)
            P.gate(s)
            S.gate(s)
            s.rollback()
            return r
    with Nested() as nst:
        t = _thread(run, out, "r")
        t.start()
        t.join()
    assert out["r"] == (True, True, True, True), out
    assert not nst.hits, nst.hits[0]


def test_navigation_without_session_never_opens_a_connection(pw, db, monkeypatch):
    _cold(monkeypatch)
    co = []

    def on_co(*a):
        co.append(1)
    event.listen(engine, "checkout", on_co)
    try:
        assert P.present() is False and S.present() is False                                # cache ცივია → კავშირი არა
    finally:
        event.remove(engine, "checkout", on_co)
    assert not co
    from app.main import _warm_presence
    _warm_presence()                                                                         # startup → cache
    assert P.present() is True and S.present() is True


def test_negative_presence_is_not_cached_migration_seen_next_call(pw, db, monkeypatch):
    _cold(monkeypatch)
    answers = iter([False, True])
    monkeypatch.setattr(G, "has_tables", lambda dbx, *n: next(answers))
    assert P.present(db) is False                                                            # migration-მდე
    assert P.present(db) is True and P.present(db) is True                                   # migration-ის შემდეგ; მერე cache


@pg_only
def test_cold_cache_with_saturated_pool_no_wait_no_timeout(pw, db, monkeypatch):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    db.close()
    _cold(monkeypatch)
    size = engine.pool.size() + engine.pool._max_overflow                                     # Production: 3 + 2
    hold, ready, out = threading.Event(), threading.Barrier(size), {}

    def holder(i):
        with SessionLocal() as s:
            s.execute(select(1))
            ready.wait()
            hold.wait(60)
            s.rollback()

    def subject():
        with SessionLocal() as s:
            s.execute(select(1))
            ready.wait()                                                                     # pool სრულად დაკავებულია
            t = time.perf_counter()
            r = _cold_calls(s)
            return r, time.perf_counter() - t
    hs = [threading.Thread(target=holder, args=(i,)) for i in range(size - 1)]
    for h in hs:
        h.start()
    t = _thread(subject, out, "s")
    t.start()
    t.join(60)
    hold.set()
    for h in hs:
        h.join(60)
    assert not isinstance(out.get("s"), Exception), out
    r, secs = out["s"]
    assert r == (True, True, True, True) and secs < 2, (r, secs)                             # ადრე: 30 წმ → TimeoutError
