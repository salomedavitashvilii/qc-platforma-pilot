# -*- coding: utf-8 -*-
"""T-053 P1/P2 — აუზის მოცულობა (Hosted ავტორიტეტი), admission 409 pool_full, replay, ერთდროული ატვირთვა;
მთლიანად ღია ბლოკის ამოღების საფუძველი. SQLite; PostgreSQL — QCP_TEST_FULL_PG=1. მხოლოდ გამოგონილი მონაცემი."""
import json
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
    assert r.status_code == 200 and "no-store" in r.headers.get("cache-control", "")
    assert r.json() == {"capacity_version": 1, "open_limit": 5, "open_count": 3, "available": 2,
                        "max_items": 5000, "max_body_bytes": 24 * 1024 * 1024, "write_versions": ["1.3", "1.4"]}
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
    assert r.json() == {"error": "pool_full", "capacity_version": 1, "open_limit": 5, "open_count": 5,
                        "available": 0, "requested_items": 1}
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
                          uk=str(uuid.uuid4()))).json()["error"] == "pool_full"


# ── ერთდროული ატვირთვა: ორივე ერთად მიდის საკეტამდე, მხოლოდ ერთი ეტევა ────────
def test_concurrent_uploads_only_one_fits(pw, db, cap5, layer):
    b1 = pbody(block(pw, "202.99.01.01.001", 3), uk=str(uuid.uuid4()))
    b2 = pbody(block(pw, "202.99.01.01.002", 3, proto0=9100000), uk=str(uuid.uuid4()))
    tid, uid = pw["token_id"], pw["admin"].id
    rs = _race([lambda: _svc_put(tid, uid, b1), lambda: _svc_put(tid, uid, b2)])
    codes = sorted(s for s, _ in rs)
    assert codes == [201, 409], rs
    assert next(b for s, b in rs if s == 409)["error"] == "pool_full"
    assert _open(db) == 3 and _count(db, DistPoolUpload) == 1


# ── P2: ამოღება, PID, აკრძალვა, აღდგენა (სერვისი) ──────────────────────────────────────
def _pid_upload(pw, base, n, proto0, uk=None):
    from test_distribution_api import perf
    from test_pool import it as pit
    items = [pit(pw, f"{base}.{i:03d}", str(proto0 + i), performers=[perf("ამზომველი ა", "00000000001")])
             for i in range(1, n + 1)]
    return pput(pw, pbody(items, uk or str(uuid.uuid4())))


def _remove(pw, db, keys, reason="wrong_upload"):
    plan = P.removal_plan(db, keys)
    return P.remove_blocks(db, pw["admin"], keys, plan["plan_hash"], reason)


def test_removal_protects_partial_deletes_pid_atomically(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert _pid_upload(pw, "202.99.01.01.001", 3, 9000000).status_code == 201
    assert _pid_upload(pw, "202.99.01.01.002", 2, 9100000).status_code == 201
    part = pool_rows(db, block_key="202.99.01.01.002")
    P.G.begin_locked(db, "test")
    P.give(db, [part[0].id], pw["op"].id)                                                    # ბლოკი 002 — ნაწილობრივ
    db.commit()
    keep_pid = {x.id for x in pool_rows(db, block_key="202.99.01.01.002", status="open")}
    keys = ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.404"]
    plan = P.removal_plan(db, keys)
    by = {b["block_key"]: b for b in plan["blocks"]}
    assert by["202.99.01.01.001"]["removable"] and by["202.99.01.01.002"]["reason"] == "partially_assigned"
    assert by["202.99.01.01.404"]["reason"] == "no_open" and plan["removable_items"] == 3
    res = P.remove_blocks(db, pw["admin"], keys, plan["plan_hash"], "wrong_upload")
    assert res["removed_items"] == 3
    rows = pool_rows(db, block_key="202.99.01.01.001")
    assert {r.status for r in rows} == {"removed"} and {r.removed_reason for r in rows} == {"adm:wrong_upload"}
    db.expire_all()
    left = {r.pool_item_id for r in db.scalars(select(DistPoolPid))}
    assert not left & {r.id for r in rows}                                                   # ამოღებულის PID — წაიშალა
    assert keep_pid and keep_pid <= left                                                     # დაცული ბლოკის PID — რჩება
    a = db.scalars(select(AuditLog).where(AuditLog.action == "pool_blocks_removed")).one()
    assert a.detail["reason"] == "wrong_upload" and a.detail["items"] == 3 and a.detail["pids_deleted"] == 3
    assert "comment" not in a.detail and "00000000001" not in str(a.detail)                  # თავისუფალი ტექსტი / PID არა


def test_removal_reason_must_be_structured(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    plan = P.removal_plan(db, ["202.99.01.01.001"])
    for bad in ("", "manual", "00000000001", "free text"):
        with pytest.raises(P.RemovalError) as e:
            P.remove_blocks(db, pw["admin"], ["202.99.01.01.001"], plan["plan_hash"], bad)
        assert e.value.status == 422
    assert not pool_rows(db, status="removed")


def test_removal_hash_mismatch_changes_nothing(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert _pid_upload(pw, "202.99.01.01.001", 3, 9000000).status_code == 201
    plan = P.removal_plan(db, ["202.99.01.01.001"])
    give_block(db, "202.99.01.01.001", pw["op"].id)                                          # ორ ნახვას შორის — მიცემა
    pids = _count(db, DistPoolPid)
    with pytest.raises(P.RemovalError) as e:
        P.remove_blocks(db, pw["admin"], ["202.99.01.01.001"], plan["plan_hash"], "stale")
    assert e.value.status == 409 and e.value.body["reason"] == "plan_changed"
    assert not pool_rows(db, status="removed") and _count(db, DistPoolPid) == pids
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_blocks_removed")) == 0


def test_removed_code_banned_for_new_upload_key_and_replay_recreates_nothing(pw, db):
    b = pbody(block(pw, "202.99.01.01.001", 3), uk=str(uuid.uuid4()))
    first = pput(pw, b)
    assert first.status_code == 201
    _remove(pw, db, ["202.99.01.01.001"])
    again = pput(pw, b)                                                                      # ძველი key — replay
    assert again.status_code == 200 and again.json() == first.json()
    assert _open(db) == 0 and len(pool_rows(db, block_key="202.99.01.01.001")) == 3          # ახალი ჩანაწერი არ შექმნილა
    r = pput(pw, pbody(block(pw, "202.99.01.01.001", 1), uk=str(uuid.uuid4())))              # ახალი key — აკრძალვა
    assert r.status_code == 409
    assert r.json() == {"error": "removed_requires_manual_restore", "capacity_version": 1,
                        "items": [{"cadcode": "202.99.01.01.001.001", "protocol_number": "9000001",
                                   "reason": "removed"}], "count": 1}
    assert _open(db) == 0 and _count(db, DistPoolUpload) == 1
    mix = block(pw, "202.99.01.01.001", 1) + block(pw, "202.99.01.01.005", 1, proto0=9100000)
    assert pput(pw, pbody(mix, uk=str(uuid.uuid4()))).json()["error"] == "removed_requires_manual_restore"
    assert _open(db) == 0                                                                    # მთელი პარტია — უარი


def _it1(pw, cad, proto, created="2026-11-17T10:02:00+04:00"):
    from test_pool import it as pit
    return pit(pw, cad, proto, protocol_created_at=created)


def _put1(pw, items, system="REGFIELDALL"):
    b = pbody(items, uk=str(uuid.uuid4()))
    b["source"]["system"] = system
    return pput(pw, b)


def test_ban_is_per_protocol_new_protocol_on_same_code_is_accepted(pw, db):
    assert _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000001")]).status_code == 201
    _remove(pw, db, ["202.99.01.01.001"])
    assert _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000001")]).json()["error"] == \
        "removed_requires_manual_restore"                                                   # იგივე ოქმი — 409
    r = _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000777", created="2026-11-20T09:00:00+04:00")])
    assert r.status_code == 201, r.text                                                     # ახალი ოქმი იმავე კოდზე
    assert _open(db) == 1


def test_ambiguous_identity_goes_to_review(pw, db):
    assert _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000001")]).status_code == 201
    _remove(pw, db, ["202.99.01.01.001"])
    for created in ("2026-11-17T10:02:00+04:00", "2026-11-10T10:02:00+04:00"):            # იგივე / ადრეული თარიღი
        r = _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000888", created=created)])
        assert r.status_code == 409 and r.json()["error"] == "removed_identity_review"
    bad = _it1(pw, "202.99.01.01.001.001", "9000888")
    bad["protocol_created_at"] = "2026-11-17T10:02:00+04:00"                                 # თარიღი არ ადასტურებს სიახლეს
    assert _put1(pw, [bad]).status_code == 409                                              # (სისტემა — სქემით მხოლოდ REGFIELDALL)
    assert _open(db) == 0


def test_code_change_or_normalization_cannot_bypass_ban(pw, db):
    assert _put1(pw, [_it1(pw, "202.99.01.01.001.001", "9000001")]).status_code == 201
    _remove(pw, db, ["202.99.01.01.001"])
    r = _put1(pw, [_it1(pw, "202.99.01.01.002.005", "9000001")])                           # იგივე ოქმი, სხვა კოდი
    assert r.status_code == 409 and r.json()["error"] == "removed_requires_manual_restore"
    r = _put1(pw, [_it1(pw, " 202.99.01.01.001.001 ", "9000001")])                         # ნორმალიზაციის განსხვავება
    assert r.status_code in (409, 422)
    assert _open(db) == 0


# ── ავტორიზებული აღდგენა: ერთჯერადი, სერვერზე შემოწმებადი კოდი (Codex QA b7d834a) ─────────────────────
def _gput(pw, items, code=None, uk=None, secret=None):
    """PUT ახალი key-ით; code → X-QC-Restore-Grant header."""
    b = pbody(items, uk=uk or str(uuid.uuid4()))
    hdr = {"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b)}
    if code:
        hdr["X-QC-Restore-Grant"] = code
    return pw["c"].put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b), headers=H(pw, secret=secret, **hdr)), b


def _grant(pw, db, keys, token_id=None):
    rp = P.restore_plan(db, keys)
    return P.create_restore_grant(db, pw["admin"], keys, rp["plan_hash"], token_id or pw["token_id"])


def test_authorized_restore_one_time_code_new_key_fresh_pid(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert _pid_upload(pw, "202.99.01.01.001", 2, 9000000).status_code == 201
    _remove(pw, db, ["202.99.01.01.001"], "source_error")
    assert _count(db, DistPoolPid) == 0
    g = _grant(pw, db, ["202.99.01.01.001"])
    assert g["restorable_codes"] == 2 and len(g["code"]) > 20
    from test_distribution_api import perf
    from test_pool import it as pit
    items = [pit(pw, f"202.99.01.01.001.{i:03d}", str(9000000 + i), performers=[perf("ამზომველი ა", "00000000001")])
             for i in (1, 2)]
    plain, _ = _gput(pw, items)                                                              # ჩვეულებრივი PUT — არა
    assert plain.status_code == 409 and plain.json()["error"] == "removed_requires_manual_restore"
    r, b = _gput(pw, items, code=g["code"])                                                  # კოდით, ახალი key, ახალი PID
    assert r.status_code == 201, r.text
    assert _open(db) == 2 and _count(db, DistPoolPid) == 2
    assert {x.removed_reason for x in pool_rows(db, status="removed")} == {"adm_done:source_error"}
    from app.models import DistPoolRestoreGrant
    db.expire_all()
    gr = db.get(DistPoolRestoreGrant, g["grant_id"])
    assert gr.used_at is not None and gr.used_upload_key == b["upload_key"] and g["code"] not in str(gr.__dict__)
    again = pw["c"].put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b),                # replay — შენახული პასუხი
                        headers=H(pw, **{"Content-Type": "application/json", "Idempotency-Key": S.canonical_key(b)}))
    assert again.status_code == 200 and again.json() == r.json() and _open(db) == 2
    r2, _ = _gput(pw, items, code=g["code"])                                                 # ერთჯერადი
    assert r2.status_code == 409 and r2.json()["error"] == "restore_grant_invalid"
    a = db.scalars(select(AuditLog).where(AuditLog.action == "pool_restore_granted")).one()
    assert g["code"] not in str(a.detail)


def test_grant_bound_to_token_items_and_consumed_only_on_success(pw, db, cap5):
    from app.models import DistPoolRestoreGrant
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    g = _grant(pw, db, ["202.99.01.01.001"])
    _, other_secret = S.issue_token(db, "other-pc", pw["admin"])
    db.commit()
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"], secret=other_secret)  # სხვა გამგზავნი
    assert r.json()["error"] == "restore_grant_invalid"
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 1), code=g["code"])                       # ნაწილი — არა
    assert r.json()["error"] == "restore_grant_mismatch"
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code="x" * 32)                        # ყალბი კოდი
    assert r.json()["error"] == "restore_grant_invalid"
    upload(pw, block(pw, "202.99.01.01.009", 4, proto0=9300000))                            # open 4 → 4 + 2 > 5
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"])
    assert r.json()["error"] == "pool_full"
    db.expire_all()
    assert db.get(DistPoolRestoreGrant, g["grant_id"]).used_at is None                      # წარუმატებელზე — არ დაიხარჯა
    assert {x.removed_reason for x in pool_rows(db, status="removed")} == {"adm:wrong_upload"}


def test_unused_grant_revoked_when_same_protocols_removed_again(pw, db):
    from app.models import DistPoolRestoreGrant
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    g = _grant(pw, db, ["202.99.01.01.001"])
    assert P._revoke_grants(db, [x.id for x in pool_rows(db, block_key="202.99.01.01.001")]) == 1
    db.commit()
    db.expire_all()
    assert db.get(DistPoolRestoreGrant, g["grant_id"]).revoked_at is not None
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"])
    assert r.json()["error"] == "restore_grant_invalid"


def test_admin_revoke_grant(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    g = _grant(pw, db, ["202.99.01.01.001"])
    assert P.revoke_restore_grant(db, pw["admin"], g["grant_id"]) is True
    assert P.revoke_restore_grant(db, pw["admin"], g["grant_id"]) is False
    r, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"])
    assert r.json()["error"] == "restore_grant_invalid"


def test_restore_with_changed_cadcode_rejected_grant_kept(pw, db):
    """Codex QA c8c3ff3: იგივე სისტემა + ოქმის ID, სხვა canonical კოდი → 409, ჩანაწერი არ იქმნება, grant არ იხარჯება."""
    from app.models import DistPoolRestoreGrant
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    g = _grant(pw, db, ["202.99.01.01.001"])
    moved = block(pw, "202.99.01.01.002", 2)                                                # იგივე ნომრები, სხვა კოდები
    r, _ = _gput(pw, moved, code=g["code"])
    assert r.status_code == 409 and r.json()["error"] == "removed_requires_manual_restore"
    body = r.json()
    assert body["count"] == len(body["items"]) == 2 and {p["reason"] for p in body["items"]} == {"removed"}
    assert body["items"][0] == {"cadcode": "202.99.01.01.002.001", "protocol_number": "9000001", "reason": "removed"}
    assert set(body) == {"error", "capacity_version", "items", "count"}
    assert _open(db) == 0
    db.expire_all()
    assert db.get(DistPoolRestoreGrant, g["grant_id"]).used_at is None
    ok, _ = _gput(pw, block(pw, "202.99.01.01.001", 2), code=g["code"])                     # სწორი იდენტობით — 201
    assert ok.status_code == 201


def test_ban_409_lists_exact_protocols(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    r, _ = _gput(pw, block(pw, "202.99.01.01.005", 1, proto0=9500000) + block(pw, "202.99.01.01.001", 1))
    b = r.json()
    assert b["error"] == "removed_requires_manual_restore" and b["count"] == 1
    assert b["items"] == [{"cadcode": "202.99.01.01.001.001", "protocol_number": "9000001", "reason": "removed"}]


def test_both_reasons_single_form_identity_review(pw, db):
    """wire კონტრაქტი: ორივე მიზეზი ერთად → error=removed_identity_review, items-ში თითო ოქმზე თავისი მიზეზი."""
    from test_pool import it as pit
    upload(pw, block(pw, "202.99.01.01.001", 2))
    _remove(pw, db, ["202.99.01.01.001"])
    other = pit(pw, "202.99.01.01.001.002", "9000777")                                      # იგივე კოდი, სხვა ნომერი, თარიღი არ ადასტურებს
    r, _ = _gput(pw, [pit(pw, "202.99.01.01.001.001", "9000001"), other])
    b = r.json()
    assert r.status_code == 409 and b["error"] == "removed_identity_review" and b["count"] == 2
    assert b["items"] == [{"cadcode": "202.99.01.01.001.001", "protocol_number": "9000001", "reason": "removed"},
                          {"cadcode": "202.99.01.01.001.002", "protocol_number": "9000777", "reason": "identity_review"}]
