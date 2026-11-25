# -*- coding: utf-8 -*-
"""T-044 — განაწილების აუზი (docs/api/distribution-pool-v1.3.md): P1-1…5, P2-1…4, ლუკას საბოლოო დაზუსტებები. გამოგონილი."""
import datetime as dt
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import (AuditLog, DistOperatorState, DistPoolItem, DistPoolPid, DistPoolUpload, ItemPerson,
                        ItemPersonPid, QcEvent, QcItem, Setting)
from app.services import distribution_api as S
from app.services import distributor_import as imp
from app.services import pool as P
from conftest import make_user
from pid_test_keys import use_test_keys
from test_distribution_api import H, URL, perf, w  # noqa: F401  (fixture)
from test_workflow_2026_11 import ORIGIN, login

ROOT = Path(__file__).resolve().parents[1]
UK = "6f1c2b9e-0d4a-4c3b-9a51-7e2f00000101"
PID_A = "00000000001"


@pytest.fixture
def pw(w, db, monkeypatch):
    monkeypatch.setattr(config, "DIST_POOL", True)
    monkeypatch.setattr(P, "_present", False)
    w["op2"] = make_user(db, "ოპერატორი ბ", D.QC_OPERATOR, email="op2@example.com")
    imp.save_participants(db, [w["op"].id, w["op2"].id], [w["mgr"].id])
    db.add(Setting(key=P.SETTING_KEY, value={"min_visible": 3, "singles_ratio_pct": 35, "default_coverage_pct": 100}))
    db.commit()
    return w


def it(w, cad, proto, author="ამზომველი ა", performers=None, block_key=None, **kw):
    x = {"cadcode": cad, "protocol_number": proto, "block_key": block_key,
         "drawing_created_at": "2026-11-17T10:15:00+04:00", "protocol_created_at": "2026-11-17T10:02:00+04:00",
         "field_status": "დასრულებულია საველე წარმოება", "protocol_count": 1, "drawing_author": author,
         "protocol_author": author, "manager_id": w["mgr"].id, "performers": performers or []}
    x.update(kw)
    return x


def pbody(items, uk=UK, decided_by="admin@example.com"):
    return {"schema": "qc.distribution.pool.v1", "upload_key": uk, "decided_by": decided_by,
            "decided_at": "2026-11-25T12:30:00+04:00",
            "source": {"system": "REGFIELDALL", "snapshot": "REGFIELDALL_test.gdb",
                       "snapshot_at": "2026-11-25T01:00:00+04:00", "rule": "first_protocol.v3"},
            "params": {"ranges": [["2026-11-17", "2026-11-18"]]}, "items": items}


def pput(w, b, key=None):
    return w["c"].put(f"{URL}/pool/{b['upload_key']}", content=json.dumps(b),
                      headers=H(w, **{"Content-Type": "application/json",
                                      "Idempotency-Key": key or S.canonical_key(b)}))


def block(w, base, n, start=1, proto0=9000000, **kw):
    return [it(w, f"{base}.{i:03d}", str(proto0 + i), **kw) for i in range(start, start + n)]


def upload(w, items, uk=None):
    r = pput(w, pbody(items, uk or str(uuid.uuid4())))
    assert r.status_code == 201, r.text
    return r.json()


def pool_rows(db, **flt):
    db.expire_all()
    q = select(DistPoolItem)
    for k, v in flt.items():
        q = q.where(getattr(DistPoolItem, k) == v)
    return list(db.scalars(q))


def visible(db, op):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(QcItem).where(QcItem.operator_id == op,
                                                                     QcItem.first_sent_at.is_(None)))


# ── 1. ატვირთვა ──────────────────────────────────────────────────────────
def test_flag_off_404(pw, monkeypatch):
    monkeypatch.setattr(config, "DIST_POOL", False)
    assert pput(pw, pbody(block(pw, "202.99.01.01.001", 1))).status_code == 404


def test_upload_201_replay_200_lookup_pool(pw, db):
    b = pbody(block(pw, "202.99.01.01.001", 3) + block(pw, "202.99.01.01.002", 1, proto0=9100000))
    r = pput(pw, b)
    assert r.status_code == 201, r.text
    res = r.json()
    assert res["created"] == 4 and res["blocks"] == 1 and res["singles"] == 1
    assert pput(pw, b).status_code == 200 and pput(pw, b).json() == res
    assert db.scalar(select(func.count()).select_from(QcItem)) == 0                     # ჯერ არავის უჩანს
    lk = pw["c"].post(f"{URL}/lookup", json={"cadcodes": ["202.99.01.01.001.001"], "protocol_numbers": []},
                      headers=H(pw)).json()["existing"]
    assert lk == [{"cadcode": "202.99.01.01.001.001", "protocol_number": "9000001", "kind": "systematic",
                   "state": "pool", "match": "cadcode"}]
    b2 = pbody(block(pw, "202.99.01.01.001", 1), uk=str(uuid.uuid4()))
    r2 = pput(pw, b2)                                                                    # აუზში უკვე არის → 409
    assert r2.status_code == 409 and r2.json()["conflicts"][0]["reason"] == "exists"


def test_block_key_mismatch_422(pw):                                                    # P1-5
    r = pput(pw, pbody([it(pw, "202.99.01.01.001.001", "9000001", block_key="202.99.01.01.999")]))
    assert r.status_code == 422
    assert r.json()["errors"][0]["reason"] == "block_key_mismatch"


def test_pid_sealed_never_in_response(pw, db, monkeypatch):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    use_test_keys(monkeypatch)
    r = pput(pw, pbody([it(pw, "202.99.01.01.001.001", "9000001", performers=[perf("ამზომველი ა", PID_A)])]))
    assert r.status_code == 201 and PID_A not in r.text
    pk = db.scalars(select(DistPoolPid)).all()
    assert len(pk) == 1 and pk[0].pid_idx.startswith("pv1-") and PID_A not in pk[0].pid_enc
    rec = json.dumps([p.record for p in pool_rows(db)], ensure_ascii=False)
    au = json.dumps([a.detail for a in db.scalars(select(AuditLog))], ensure_ascii=False)
    assert PID_A not in rec and PID_A not in au


# ── 2. შევსება: GET /qc, View As, polling ─────────────────────────────────
def test_refill_on_list_gives_whole_block(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 4))
    c = login(pw["op"], D.QC_OPERATOR)
    assert c.get("/qc").status_code == 200
    assert visible(db, pw["op"].id) == 4                                                  # ბლოკი მთლიანად (min 3)
    rows = pool_rows(db)
    assert {r.status for r in rows} == {"assigned"} and {r.assigned_to_id for r in rows} == {pw["op"].id}
    ev = db.scalars(select(QcEvent)).all()
    assert {e.data["source"] for e in ev} == {"pool"}


def test_view_as_get_reads_only_and_post_blocked(pw, db):                                # P1-3
    upload(pw, block(pw, "202.99.01.01.001", 4))
    a = login(pw["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(pw["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert a.get("/qc").status_code == 200
    assert visible(db, pw["op"].id) == 0 and {r.status for r in pool_rows(db)} == {"open"}
    assert a.post("/qc/pool/refill", headers=ORIGIN).status_code == 403
    assert visible(db, pw["op"].id) == 0


def test_poll_refill_json_and_throttle(pw, db):
    c = login(pw["op"], D.QC_OPERATOR)
    r = c.post("/qc/pool/refill", headers=ORIGIN)                                        # აუზი ცარიელია
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json() == {"visible": 0, "min_visible": 3, "filling": False, "retry_after": P.RETRY_AFTER_S}
    upload(pw, block(pw, "202.99.01.01.001", 4))
    r2 = c.post("/qc/pool/refill", headers=ORIGIN).json()                                # < 30 წმ → throttle
    assert r2["visible"] == 0 and r2["retry_after"] <= P.THROTTLE_S
    st = db.get(DistOperatorState, pw["op"].id)
    st.last_refill_try_at = dt.datetime.now() - dt.timedelta(seconds=60)
    db.commit()
    assert c.post("/qc/pool/refill", headers=ORIGIN).json()["visible"] == 4
    assert login(pw["qcm"], D.QC_MANAGER).post("/qc/pool/refill", headers=ORIGIN).status_code == 403


def test_busy_lock_returns_filling(pw, db, monkeypatch):                                 # D-8
    upload(pw, block(pw, "202.99.01.01.001", 4))
    monkeypatch.setattr(P.G, "begin_locked", lambda *a, **k: False)
    r = P.refill(db, pw["op"].id, wait_s=0)
    assert r["filling"] is True and r["given"] == 0 and visible(db, pw["op"].id) == 0


# ── 3. give: removed (P1-4), D-3 / P2-3 ──────────────────────────────────
def test_conflict_removed_audited_credit_unchanged(pw, db):                             # D-1 / P1-4
    upload(pw, block(pw, "202.99.01.01.001", 1))                                         # ერთეული
    p = pool_rows(db)[0]
    db.add(QcItem(protocol_number="7777777", cadcode=" 202.99.01.01.001.001 ", kind=D.SPORADIC, state=D.PENDING))
    db.commit()                                                                          # სხვა გზით (whitespace-ით)
    r = P.refill(db, pw["op"].id)
    assert r["given"] == 0
    db.expire_all()
    assert db.get(DistPoolItem, p.id).status == "removed" and db.get(DistPoolItem, p.id).removed_reason == "exists"
    assert db.get(DistOperatorState, pw["op"].id).singles_credit == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_item_removed")) == 1


def test_partial_unique_removed_does_not_block(pw, db):                                 # P2-2 / საბოლოო 2
    upload(pw, block(pw, "202.99.01.01.001", 1))
    p = pool_rows(db)[0]
    p.status, p.removed_reason = "removed", "exists"
    db.commit()
    upload(pw, block(pw, "202.99.01.01.001", 1))                                         # ახალი რიგი
    assert sorted(r.status for r in pool_rows(db)) == ["open", "removed"]
    q = pool_rows(db, status="open")[0]
    db.add(DistPoolItem(upload_id=q.upload_id, cadcode=q.cadcode, cad_key=q.cad_key, protocol_number="1",
                        block_key=q.block_key, record={}, status="open"))
    with pytest.raises(Exception):                                                       # აქტიური დუბლიკატი
        db.commit()
    db.rollback()


def test_sticky_one_owner_vs_many(pw, db):                                               # D-3 / P2-3
    upload(pw, block(pw, "202.99.01.01.001", 2))
    assert P.refill(db, pw["op"].id)["given"] == 2
    upload(pw, block(pw, "202.99.01.01.001", 2, start=3))                                # იმავე ბლოკის ახალი კოდები
    assert P.refill(db, pw["op"].id)["given"] == 2                                       # D-3: ორივე op-ს
    assert {r.assigned_to_id for r in pool_rows(db, status="assigned")} == {pw["op"].id}
    # რამდენიმე მიმდინარე მფლობელი → ჩვეულებრივი აუზი (op2 იღებს)
    a = login(pw["qcm"], D.QC_MANAGER)
    one = db.scalars(select(QcItem).where(QcItem.operator_id == pw["op"].id)).first()
    r = a.post(f"/items/{one.id}/action", data={"action": "reassign", "operator_id": str(pw["op2"].id),
                                                 "version": str(one.version)}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    pr = db.scalar(select(DistPoolItem).where(DistPoolItem.qc_item_id == one.id))
    assert pr.assigned_to_id == pw["op2"].id                                             # P2-3 სინქრონი
    upload(pw, block(pw, "202.99.01.01.001", 1, start=9))
    facts = P.block_facts(db)["202.99.01.01.001"]
    assert facts["owners"] == set()                                                      # Codex P1-2: ჩვეულებრივი აუზი


# ── 4. დაბრუნება (P1-2), გაუქმება (P2-2 საბოლოო), STORE_PID=0 (P2-4) ─────────
def give_block(db, bk, op):
    P.G.begin_locked(db, "test")
    r = P.give(db, [x.id for x in pool_rows(db, block_key=bk, status="open")], op)
    db.commit()
    return r


def test_return_untouched_block_copies_pid_then_regives(pw, db, monkeypatch):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    use_test_keys(monkeypatch)
    A, B = "202.99.01.01.001", "202.99.01.01.002"
    upload(pw, block(pw, A, 3, performers=[perf("ამზომველი ა", PID_A)]))
    upload(pw, block(pw, B, 3, proto0=9100000))
    op = pw["op"].id
    assert len(give_block(db, A, op).given) == 3 and len(give_block(db, B, op).given) == 3
    touched = db.scalars(select(QcItem).where(QcItem.block_key == B)).first()
    touched.draft_saved_at = dt.datetime.now()
    db.commit()
    plan = {b["block_key"]: b for b in P.return_plan(db, op)["blocks"]}
    assert plan[A]["returnable"] is True and plan[B]["returnable"] is False
    assert plan[B]["touched"][0]["why"] == ["draft"]
    n_pid = db.scalar(select(func.count()).select_from(ItemPersonPid))
    assert n_pid == 3
    monkeypatch.setattr(config, "DIST_STORE_PID", False)                                  # P2-4: გადატანა მაინც
    res = P.return_operator(db, op, pw["admin"])
    db.expire_all()
    assert res == {"returned": 3, "deleted_cancelled": 0, "kept": 3}
    back = pool_rows(db, block_key=A)
    assert {r.status for r in back} == {"open"} and all(r.qc_item_id is None and r.returned_count == 1 for r in back)
    assert db.scalar(select(func.count()).select_from(DistPoolPid)) == 3                  # (1) PID → აუზში
    assert db.scalar(select(func.count()).select_from(ItemPersonPid)) == 0
    assert db.scalar(select(func.count()).select_from(QcItem).where(QcItem.block_key == A)) == 0
    assert db.scalar(select(func.count()).select_from(QcItem).where(QcItem.block_key == B)) == 3
    assert len(give_block(db, A, pw["op2"].id).given) == 3                                 # ხელახლა იცემა, PID-ით
    assert db.scalar(select(func.count()).select_from(ItemPersonPid)) == 3


def test_return_from_cancelled_upload_deletes_both(pw, db):                             # საბოლოო 1
    A, B = "202.99.01.01.001", "202.99.01.01.002"
    u = upload(pw, block(pw, A, 3) + block(pw, B, 2, proto0=9100000), uk=UK)
    give_block(db, A, pw["op"].id)
    res = P.rollback_upload(db, u["pool_upload_id"], pw["admin"])
    assert res == {"deleted": 2, "kept": 3}                                              # ღია B იშლება, მიცემული A რჩება
    out = P.return_operator(db, pw["op"].id, pw["admin"])
    db.expire_all()
    assert out == {"returned": 0, "deleted_cancelled": 3, "kept": 0}
    assert pool_rows(db) == [] and db.scalar(select(func.count()).select_from(QcItem)) == 0
    lk = pw["c"].post(f"{URL}/lookup", json={"cadcodes": [f"{A}.001"], "protocol_numbers": []},
                      headers=H(pw)).json()["existing"]
    assert lk == []                                                                      # კოდი თავისუფალია
    assert pput(pw, pbody(block(pw, A, 1), uk=UK)).status_code == 409                    # ძველი გასაღები — გაუქმებული
    upload(pw, block(pw, A, 1))                                                          # ახალი upload_key → 201
    au = db.scalar(select(AuditLog).where(AuditLog.action == "pool_returned"))
    assert au.detail["deleted_cancelled"] == 3


def test_store_pid_off_give_moves_packages(pw, db, monkeypatch):                         # P2-4
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    use_test_keys(monkeypatch)
    upload(pw, block(pw, "202.99.01.01.001", 3, performers=[perf("ამზომველი ა", PID_A)]))
    monkeypatch.setattr(config, "DIST_STORE_PID", False)
    P.refill(db, pw["op"].id)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(DistPoolPid)) == 0
    assert db.scalar(select(func.count()).select_from(ItemPersonPid)) == 3


# ── 5. ადმინი / Hosted ───────────────────────────────────────────────────
def test_admin_posts_and_overview(pw, db):
    a = login(pw["admin"], D.ADMIN)
    r = a.post("/distribution/pool/settings", data={"min_visible": "5", "singles_ratio_pct": "40",
                                                    "default_coverage_pct": "50"}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert P.settings(db)["min_visible"] == 5
    assert "err=" in a.post("/distribution/pool/settings", data={"min_visible": "0", "singles_ratio_pct": "40",
                                                                 "default_coverage_pct": "50"}, headers=ORIGIN,
                            follow_redirects=False).headers["location"]
    assert a.post("/distribution/pool/missions", data={"name": "მივლინება", "date_from": "2026-11-17",
                                                       "date_to": "2026-11-18", "coverage_pct": "100"},
                  headers=ORIGIN, follow_redirects=False).status_code == 303
    assert a.post("/distribution/pool/rules", data={"kind": "manager", "value": str(pw["mgr"].id),
                                                    "level": "priority"}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303
    upload(pw, block(pw, "202.99.01.01.001", 4))
    c = P.overview_context(db)
    assert c["overview"]["open"] == 4 and c["strata"][0]["pct"] == 100 and c["strata"][0]["mission_name"] == "მივლინება"
    assert login(pw["qcm"], D.QC_MANAGER).get("/distribution/pool").status_code in (403, 404)
    assert "err=" in a.post("/distribution/pool/operators/%d/return" % pw["op"].id, data={"confirm": "x"},
                            headers=ORIGIN, follow_redirects=False).headers["location"]
    if (ROOT / "app" / "templates" / "distribution" / "pool.html").exists():               # UI-ის შაბლონი
        assert a.get("/distribution/pool").status_code == 200


def test_hosted_confirm_disabled_when_pool_on(pw):
    a = login(pw["qcm"], D.QC_MANAGER)
    r = a.post("/distribution/confirm", data={"token": "x"}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]
