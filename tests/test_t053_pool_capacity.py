# -*- coding: utf-8 -*-
"""T-053 P1/P2 — აუზის მოცულობა (Hosted ავტორიტეტი), admission 409 pool_full, replay, ერთდროული ატვირთვა;
მთლიანად ღია ბლოკის ამოღების საფუძველი. SQLite; PostgreSQL — QCP_TEST_FULL_PG=1. მხოლოდ გამოგონილი მონაცემი."""
import uuid

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, DistPoolItem, DistPoolPid, DistPoolUpload
from app.services import distribution_api as S
from app.services import pool as P
from test_distribution_api import H, URL
from test_pool import block, give_block, pbody, pput, pool_rows, pw, upload, w  # noqa: F401  (fixtures)
from test_pool_concurrency import _count, _race, _svc_put, layer  # noqa: F401  (fixture)


@pytest.fixture
def cap5(monkeypatch):
    monkeypatch.setitem(P.REFILL_LIMITS, "open_max", 5)


def _open(db):
    return _count(db, DistPoolItem, status="open")


# ── capacity GET ──────────────────────────────────────────────────────────
def test_capacity_get_contract(pw, db, cap5):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    r = pw["c"].get(f"{URL}/pool/capacity", headers=H(pw))
    assert r.status_code == 200
    assert r.json() == {"schema": "qc.distribution.pool_capacity.v1", "open_limit": 5, "open_count": 3,
                        "available": 2, "max_items": 5000, "max_bytes": 24 * 1024 * 1024,
                        "capabilities": ["pool_capacity", "pool_full_409"]}
    assert pw["c"].get(f"{URL}/pool/capacity").status_code == 401                          # ტოკენის გარეშე
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw, secret="x" * 43)).status_code == 401


def test_capacity_default_limit_is_1000(pw):
    assert P.open_limit() == 1000
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).json()["open_limit"] == 1000


def test_capacity_flag_off_404(pw, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_POOL", False)
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).status_code == 404


# ── admission: ზღვარი, უარყოფა ჩაწერის გარეშე ────────────────────────────
def test_limit_boundary_exact_fit_then_reject(pw, db, cap5):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    upload(pw, block(pw, "202.99.01.01.002", 2, proto0=9100000))                           # 3 + 2 = 5 = limit → OK
    assert _open(db) == 5
    b = pbody(block(pw, "202.99.01.01.003", 1, proto0=9200000), uk=str(uuid.uuid4()))
    r = pput(pw, b)
    assert r.status_code == 409
    assert r.json() == {"error": "conflict", "reason": "pool_full", "open_limit": 5, "open_count": 5,
                        "available": 0, "requested": 1}
    assert _count(db, DistPoolUpload) == 2 and _open(db) == 5                               # ნაწილობრივი ჩანაწერი არ არის
    assert P.refill_stats() is None or P.refill_stats()["rejected_pool_full"] >= 1


def test_whole_batch_rejected_no_partial(pw, db, cap5):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    b = pbody(block(pw, "202.99.01.01.002", 3, proto0=9100000), uk=str(uuid.uuid4()))        # 3 + 3 > 5
    assert pput(pw, b).status_code == 409
    assert _count(db, DistPoolUpload) == 1 and _open(db) == 3
    assert not pool_rows(db, block_key="202.99.01.01.002")


def test_rejected_key_succeeds_after_space_frees(pw, db, cap5):
    upload(pw, block(pw, "202.99.01.01.001", 4))
    b = pbody(block(pw, "202.99.01.01.002", 2, proto0=9100000), uk=str(uuid.uuid4()))
    assert pput(pw, b).status_code == 409
    give_block(db, "202.99.01.01.001", pw["op"].id)                                          # 4 → assigned, open 0
    r = pput(pw, b)                                                                          # იგივე key / bytes
    assert r.status_code == 201, r.text
    assert pput(pw, b).status_code == 200                                                    # ახლა replay


def test_replay_of_success_returns_original_even_when_full(pw, db, cap5):
    b = pbody(block(pw, "202.99.01.01.001", 5), uk=str(uuid.uuid4()))
    first = pput(pw, b)
    assert first.status_code == 201 and _open(db) == 5                                       # აუზი სავსეა
    again = pput(pw, b)
    assert again.status_code == 200 and again.json() == first.json()                       # replay — ლიმიტამდე
    other = pbody(block(pw, "202.99.01.01.001", 5), uk=b["upload_key"])
    other["decided_at"] = "2026-11-25T12:31:00+04:00"
    assert pput(pw, other).json()["reason"] == "run_key_reused"                             # სხვა სხეული — ისევ 409


def test_return_operator_not_blocked_by_cap(pw, db, cap5):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    give_block(db, "202.99.01.01.001", pw["op"].id)
    upload(pw, block(pw, "202.99.01.01.002", 5, proto0=9100000))                            # open 5
    res = P.return_operator(db, pw["op"].id, pw["admin"])
    assert res and _open(db) == 8                                                            # admission cap — დაბრუნება არა
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).json()["available"] == 0
    assert pput(pw, pbody(block(pw, "202.99.01.01.003", 1, proto0=9200000),
                          uk=str(uuid.uuid4()))).json()["reason"] == "pool_full"


# ── ერთდროული ატვირთვა: ორივე ერთად მიდის საკეტამდე, მხოლოდ ერთი ეტევა ────────
def test_concurrent_uploads_only_one_fits(pw, db, cap5, layer):
    b1 = pbody(block(pw, "202.99.01.01.001", 3), uk=str(uuid.uuid4()))
    b2 = pbody(block(pw, "202.99.01.01.002", 3, proto0=9100000), uk=str(uuid.uuid4()))
    tid, uid = pw["token_id"], pw["admin"].id
    rs = _race([lambda: _svc_put(tid, uid, b1), lambda: _svc_put(tid, uid, b2)])
    codes = sorted(s for s, _ in rs)
    assert codes == [201, 409], rs
    assert next(b for s, b in rs if s == 409)["reason"] == "pool_full"
    assert _open(db) == 3 and _count(db, DistPoolUpload) == 1


# ── P2: მთლიანად ღია ბლოკის ამოღება (სერვისი; route ჯერ არ არის) ───────────
def test_removal_plan_protects_partial_and_apply_is_atomic(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 3) + block(pw, "202.99.01.01.002", 2, proto0=9100000))
    part = pool_rows(db, block_key="202.99.01.01.002")
    P.G.begin_locked(db, "test")
    P.give(db, [part[0].id], pw["op"].id)                                                    # ბლოკი 002 — ნაწილობრივ
    db.commit()
    keys = ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.404"]
    plan = P.removal_plan(db, keys)
    by = {b["block_key"]: b for b in plan["blocks"]}
    assert by["202.99.01.01.001"]["removable"] and by["202.99.01.01.002"]["reason"] == "partially_assigned"
    assert by["202.99.01.01.404"]["reason"] == "no_open"
    assert plan["removable_items"] == 3 and plan["skipped_partial"] == 1
    assert _open(db) == 4                                                                    # dry-run არაფერს ცვლის
    pids_before = _count(db, DistPoolPid)
    res = P.remove_blocks(db, pw["admin"], keys, plan["plan_hash"], comment="ტესტი")
    assert res["removed_items"] == 3
    assert {r.status for r in pool_rows(db, block_key="202.99.01.01.001")} == {"removed"}
    assert {r.removed_reason for r in pool_rows(db, block_key="202.99.01.01.001")} == {"manual"}
    assert len(pool_rows(db, block_key="202.99.01.01.002", status="open")) == 1              # ნაწილობრივი — ხელუხლებელი
    assert _count(db, DistPoolPid) == pids_before                                            # PID — პოლიტიკამდე ხელუხლებელი
    a = db.scalars(select(AuditLog).where(AuditLog.action == "pool_blocks_removed")).all()
    assert len(a) == 1 and a[0].detail["items"] == 3 and a[0].detail["blocks"] == ["202.99.01.01.001"]
    # cad_key თავისუფალია — იგივე კოდი ხელახლა ატვირთვადია (აქტიური UNIQUE მხოლოდ open/assigned-ზე)
    upload(pw, block(pw, "202.99.01.01.001", 1))


def test_removal_hash_mismatch_changes_nothing(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    plan = P.removal_plan(db, ["202.99.01.01.001"])
    give_block(db, "202.99.01.01.001", pw["op"].id)                                          # ორ ნახვას შორის — მიცემა
    with pytest.raises(P.RemovalError) as e:
        P.remove_blocks(db, pw["admin"], ["202.99.01.01.001"], plan["plan_hash"])
    assert e.value.status == 409 and e.value.body["reason"] == "plan_changed"
    assert not pool_rows(db, status="removed")
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_blocks_removed")) == 0
    with pytest.raises(P.RemovalError):
        P.remove_blocks(db, pw["admin"], ["202.99.01.01.001"], None)                       # hash-ის გარეშე — არა
