# -*- coding: utf-8 -*-
"""T-046a — PUT /pool-ის ერთდროულობა (QA RR8-ის შესწორება: barrier busy-gate-ის **წინ** დგას, არა უკან). გამოგონილი.

სამი ფენა:
  * http  — რეალური კარიბჭე: ორივე ძაფი ერთად მიდის `S.run_guard.acquire`-მდე (busy-gate) → 201 + 503 (ან 200 replay);
  * lock  — run_guard-ის გვერდით (სერვისი, ცალკე სესიები): ორივე ერთად მიდის `S._lock`-მდე (პროცესის საკეტი);
  * db    — `S._lock`-ის გარეშე (ორი ცალკე worker-ის იმიტაცია): ორივე ერთად მიდის ბაზის საკეტამდე
            (PostgreSQL pg_advisory_xact_lock / SQLite BEGIN IMMEDIATE).
SQLite და PostgreSQL (QCP_TEST_FULL_PG=1) — ერთი და იგივე ტესტები. timeout-ები ≤ 15 წმ."""
import copy
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.db import SessionLocal
from app.models import DistApiToken, DistPoolItem, DistPoolUpload, DistributionRun, QcItem, User
from app.services import distribution_api as S
from app.services import pool as P
from test_pool import block, pbody, pput, pw, w  # noqa: F401  (fixtures)
from test_workflow_2026_11 import ORIGIN, login

T = 15


class _Once:
    """პირველი ორი გამოძახება barrier-ზე ჩერდება (ორივე ძაფი ერთად), შემდეგი — აღარ (retry)."""

    def __init__(self, n=2):
        self.barrier, self.n, self._m = threading.Barrier(n, timeout=T), n, threading.Lock()

    def wait(self):
        with self._m:
            self.n -= 1
            go = self.n >= 0
        if go:
            self.barrier.wait()


class _GateFirst:
    """run_guard-ის პროქსი: barrier → რეალური non-blocking acquire (busy-gate რეალისტურად)."""

    def __init__(self, real, once):
        self.real, self.once = real, once

    def acquire(self, blocking=True, timeout=None):
        self.once.wait()
        return self.real.acquire(blocking=blocking) if timeout is None else self.real.acquire(blocking, timeout)

    def release(self):
        self.real.release()


class _LockFirst:
    """S._lock-ის პროქსი: barrier → რეალური საკეტი (real=None → საკეტი არ არის; ცალკე worker-ების იმიტაცია)."""

    def __init__(self, real, once):
        self.real, self.once = real, once

    def __enter__(self):
        self.once.wait()
        if self.real is not None:
            self.real.acquire()

    def __exit__(self, *exc):
        if self.real is not None:
            self.real.release()


def _count(db, model, **flt):
    db.expire_all()
    q = select(func.count()).select_from(model)
    for k, v in flt.items():
        q = q.where(getattr(model, k) == v)
    return db.scalar(q)


def _svc_put(token_id, user_id, body):
    """სერვისის დონე, საკუთარი სესიით (როგორც ცალკე HTTP მოთხოვნა run_guard-ის გარეშე) → (status, body)."""
    s = SessionLocal()
    try:
        tok, user = s.get(DistApiToken, token_id), s.get(User, user_id)
        try:
            key = P.validate_upload(s, body["upload_key"], body, S.canonical_key(body), user)
            return P.put_pool(s, tok, user, body["upload_key"], body, key)
        except S.ApiError as e:
            return e.status, e.body
    finally:
        s.close()


def _race(fns):
    with ThreadPoolExecutor(max_workers=len(fns)) as ex:
        futs = [ex.submit(f) for f in fns]
        return [f.result(timeout=T) for f in futs]


@pytest.fixture(params=["lock", "db"])
def layer(request, monkeypatch):
    once = _Once()
    monkeypatch.setattr(S, "_lock", _LockFirst(S._lock if request.param == "lock" else None, once))
    return request.param


# ── 1. ერთი upload_key + ერთი body ──────────────────────────────────────────
def test_http_same_key_same_body_busy_gate(pw, db, monkeypatch):
    body = pbody(block(pw, "202.99.01.01.001", 3))
    monkeypatch.setattr(S, "run_guard", _GateFirst(S.run_guard, _Once()))
    rs = _race([lambda: pput(pw, body), lambda: pput(pw, body)])
    codes = sorted(r.status_code for r in rs)
    print("\nT046A http_same_key", codes)
    assert codes in ([201, 503], [200, 201]), [r.text for r in rs]
    first = next(r for r in rs if r.status_code == 201).json()
    for r in rs:
        if r.status_code == 503:
            assert r.json() == {"error": "unavailable", "reason": "busy"} and r.headers["retry-after"]
            retry = pput(pw, body)
            assert retry.status_code == 200 and retry.json() == first
        elif r.status_code == 200:
            assert r.json() == first
    for model, n in ((DistPoolUpload, 1), (DistributionRun, 1), (DistPoolItem, 3)):
        assert _count(db, model) == n


def test_same_key_same_body(pw, db, layer):
    body = pbody(block(pw, "202.99.01.01.001", 3))
    tid, uid = pw["token_id"], pw["admin"].id
    rs = _race([lambda: _svc_put(tid, uid, body), lambda: _svc_put(tid, uid, body)])
    print("\nT046A same_key_same_body", layer, sorted(st for st, _ in rs))
    assert sorted(st for st, _ in rs) == [200, 201], rs
    assert rs[0][1] == rs[1][1]                                                  # replay = იდენტური პასუხი
    for model, n in ((DistPoolUpload, 1), (DistributionRun, 1), (DistPoolItem, 3)):
        assert _count(db, model) == n


# ── 2. ერთი upload_key, განსხვავებული body → 409 ────────────────────────────
def test_same_key_different_body(pw, db, layer):
    a = pbody(block(pw, "202.99.01.01.001", 3))
    b = copy.deepcopy(a)
    b["items"][0]["protocol_number"] = "9900001"
    tid, uid = pw["token_id"], pw["admin"].id
    rs = _race([lambda: _svc_put(tid, uid, a), lambda: _svc_put(tid, uid, b)])
    assert sorted(st for st, _ in rs) == [201, 409], rs
    loser = next(r for st, r in rs if st == 409)
    assert loser == {"error": "conflict", "reason": "run_key_reused"}
    winner = a if rs[0][0] == 201 else b
    db.expire_all()
    protos = sorted(db.scalars(select(DistPoolItem.protocol_number)))
    assert protos == sorted(it["protocol_number"] for it in winner["items"])       # მონაცემი — მხოლოდ გამარჯვებულის
    assert _count(db, DistPoolUpload) == 1 and _count(db, DistributionRun) == 1


# ── 3. ორი upload_key, ერთი კადასტრული კოდი (T-043) → მეორე 409 exists ────────
def test_two_keys_same_cadcode(pw, db, layer):
    a = pbody(block(pw, "202.99.01.01.001", 2), uk=str(uuid.uuid4()))
    b = pbody(block(pw, "202.99.01.01.001", 2, start=2, proto0=9500000), uk=str(uuid.uuid4()))  # .002 ორივეშია
    tid, uid = pw["token_id"], pw["admin"].id
    rs = _race([lambda: _svc_put(tid, uid, a), lambda: _svc_put(tid, uid, b)])
    assert sorted(st for st, _ in rs) == [201, 409], rs
    loser = next(r for st, r in rs if st == 409)
    assert loser["error"] == "conflict" and {c["reason"] for c in loser["conflicts"]} == {"exists"}
    assert [c["cadcode"] for c in loser["conflicts"]] == ["202.99.01.01.001.002"]
    db.expire_all()
    keys = list(db.scalars(select(DistPoolItem.cad_key)))
    assert len(keys) == len(set(keys)) == 2                                       # დუბლიკატი არ არის
    assert _count(db, DistPoolUpload) == 1 and _count(db, DistributionRun) == 1


# ── 4. refill და PUT /pool ერთდროულად → ერთ-ერთი სერიული რიგი ───────────────
def test_refill_and_put_serializable(pw, db, monkeypatch):
    r0 = pput(pw, pbody(block(pw, "202.99.01.01.001", 4), uk=str(uuid.uuid4())))
    assert r0.status_code == 201, r0.text
    op = pw["op"].id
    c = login(pw["op"], D.QC_OPERATOR)
    once, real = _Once(), P.G.begin_locked

    def gated(db_, path="?", wait_s=None):
        if path in ("pool_upload", "pool_refill"):
            once.wait()
        return real(db_, path, wait_s)

    monkeypatch.setattr(P.G, "begin_locked", gated)
    b = pbody(block(pw, "202.99.01.01.002", 4, proto0=9100000), uk=str(uuid.uuid4()))
    put, ref = _race([lambda: pput(pw, b), lambda: c.post("/qc/pool/refill", headers=ORIGIN)])
    assert put.status_code == 201, put.text
    assert ref.status_code == 200, ref.text
    rj = ref.json()
    print("\nT046A refill_put", put.status_code, rj)
    db.expire_all()
    items = list(db.scalars(select(DistPoolItem)))
    assert len(items) == 8 and len({i.cad_key for i in items}) == 8                 # არც დუბლიკატი, არც დაკარგული
    assigned = [i for i in items if i.status == "assigned"]
    assert {i.status for i in items} <= {"open", "assigned"}
    qc = list(db.scalars(select(QcItem)))
    assert len(qc) == len(assigned) and len({q.cadcode for q in qc}) == len(qc)
    assert {q.cadcode for q in qc} == {i.cadcode for i in assigned}
    if rj["filling"]:                                                            # საკეტი ≤ 2 წმ ვერ აიღო → არაფერი
        assert assigned == [] and rj["visible"] == 0
    else:                                                                        # ერთი მთლიანი ბლოკი (min 3)
        assert len(assigned) == 4 and len({i.block_key for i in assigned}) == 1
        assert {i.assigned_to_id for i in assigned} == {op} and rj["visible"] == 4
