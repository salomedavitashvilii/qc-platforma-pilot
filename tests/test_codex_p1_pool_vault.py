# -*- coding: utf-8 -*-
"""Codex QA (PR #13 / #14) — ოთხი P1-ის adversarial regression: refill_all საკეტის გარეშე, D-3 fallback (არააქტიური /
რამდენიმე მფლობელი), გასაღებების გამიჯვნა ყველა keyring-ზე, key_id-ის კონფლიქტი. მონაცემი — გამოგონილი."""
import base64

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import AuditLog, DistOperatorState, QcItem
from app.services import distributor_import as imp
from app.services import pid_vault
from app.services import pool as P
from pid_test_keys import b64, use_test_keys
from test_distribution_api import w  # noqa: F401  (fixture)
from test_pool import block, pool_rows, pw, upload, visible  # noqa: F401  (fixture pw)
from test_workflow_2026_11 import ORIGIN, login


# ── P1-1: refill_all — საკეტი ვერ აიღო → უარი, არაფერი იცვლება ─────────────────────────
def test_refill_all_busy_changes_nothing(pw, db, monkeypatch):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    monkeypatch.setattr(P.G, "begin_locked", lambda *a, **k: False)
    with pytest.raises(P.PoolBusy):
        P.refill_all(db, pw["admin"])
    db.expire_all()
    assert pool_rows(db, status="assigned") == [] and len(pool_rows(db, status="open")) == 3
    assert visible(db, pw["op"].id) == 0 and db.scalar(select(func.count()).select_from(DistOperatorState)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_refill_all")) == 0
    r = login(pw["admin"], D.ADMIN).post("/distribution/pool/refill-all", headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    assert pool_rows(db, status="assigned") == []


# ── P1-2: D-3 fallback ───────────────────────────────────────────────────────────────
def test_inactive_owner_block_goes_to_normal_pool(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    assert P.refill(db, pw["op"].id)["given"] == 2
    imp.save_participants(db, [pw["op2"].id], [pw["mgr"].id])                            # op აღარ მონაწილეობს
    db.commit()
    upload(pw, block(pw, "202.99.01.01.001", 2, start=3))                                # იმავე ბლოკის ახალი კოდები
    assert P.block_facts(db)["202.99.01.01.001"]["owners"] == set()
    assert P.refill(db, pw["op2"].id)["given"] == 2                                      # არ იჭედება
    assert {r.assigned_to_id for r in pool_rows(db, status="assigned") if r.cadcode.endswith((".003", ".004"))} \
        == {pw["op2"].id}


def test_many_owners_block_goes_to_normal_pool_respecting_pause(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 2))
    assert P.refill(db, pw["op"].id)["given"] == 2
    one = db.scalars(select(QcItem).where(QcItem.operator_id == pw["op"].id)).first()
    a = login(pw["qcm"], D.QC_MANAGER)
    assert a.post(f"/items/{one.id}/action", data={"action": "reassign", "operator_id": str(pw["op2"].id),
                                                    "version": str(one.version)}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303
    upload(pw, block(pw, "202.99.01.01.001", 1, start=9))
    assert P.block_facts(db)["202.99.01.01.001"]["owners"] == set()
    # შეჩერება მოქმედებს ჩვეულებრივ აუზზეც
    adm = login(pw["admin"], D.ADMIN)
    assert "ok=" in adm.post("/distribution/pool/rules", data={"kind": "manager", "value": str(pw["mgr"].id),
                                                               "level": "paused"},
                             headers=ORIGIN, follow_redirects=False).headers["location"]
    assert P.refill(db, pw["op2"].id)["given"] == 0
    rid = db.scalar(select(func.max(P.DistPoolRule.id)))
    adm.post(f"/distribution/pool/rules/{rid}/delete", headers=ORIGIN, follow_redirects=False)
    assert P.refill(db, pw["op2"].id)["given"] == 1


# ── P1-3: გამიჯვნა ყველა გასაღებზე ──────────────────────────────────────────────────────
def _raw(k):
    return base64.b64decode(k).decode("latin-1")


@pytest.mark.parametrize("where", ["idx_prev", "enc_prev"])
@pytest.mark.parametrize("form", ["b64", "raw"])
def test_preqc_key_rejected_in_previous_keyrings(monkeypatch, where, form):
    old = b64(32)
    use_test_keys(monkeypatch, **{where: f"t-old-1:{old}"})
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", old if form == "b64" else _raw(old))
    assert pid_vault.status() == "equals_preqc_key"
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", (old,))                  # Pre-QC-ის წინა გასაღებიც
    assert pid_vault.status() == "equals_preqc_key"


def test_idx_and_enc_keyrings_must_not_share_a_key(monkeypatch):
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    k = use_test_keys(monkeypatch)
    monkeypatch.setattr(config, "PID_IDX_KEYS_PREVIOUS", f"t-old-1:{k['enc']}")          # წინა IDX = მიმდინარე ENC
    assert pid_vault.status() == "idx_equals_enc"
    monkeypatch.setattr(config, "PID_IDX_KEYS_PREVIOUS", "")
    shared = b64(32)
    monkeypatch.setattr(config, "PID_IDX_KEYS_PREVIOUS", f"t-old-1:{shared}")
    monkeypatch.setattr(config, "PID_ENC_KEYS_PREVIOUS", f"t-old-2:{shared}")            # წინა IDX = წინა ENC
    assert pid_vault.status() == "idx_equals_enc"


# ── P1-4: ერთი key_id — ერთი გასაღები ──────────────────────────────────────────────────
def test_key_id_conflicts_fail_closed(monkeypatch):
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    k = use_test_keys(monkeypatch)
    monkeypatch.setattr(config, "PID_IDX_KEYS_PREVIOUS", f"{k['idx_id']}:{b64(32)}")      # მიმდინარე id, სხვა გასაღები
    assert pid_vault.status() == "key_id_conflict"
    monkeypatch.setattr(config, "PID_IDX_KEYS_PREVIOUS", "")
    monkeypatch.setattr(config, "PID_ENC_KEYS_PREVIOUS", f"t-old-1:{b64(32)},t-old-1:{b64(32)}")  # წინაში — ორჯერ
    assert pid_vault.status() == "key_id_conflict"
    same = b64(32)
    monkeypatch.setattr(config, "PID_ENC_KEYS_PREVIOUS", f"t-old-1:{same},t-old-1:{same}")  # იგივე id + იგივე გასაღები
    assert pid_vault.status() is None
    monkeypatch.setattr(config, "PID_ENC_KEYS_PREVIOUS", f"{k['enc_id']}:{k['enc']}")     # მიმდინარე, განმეორებით
    assert pid_vault.status() is None


def test_preqc_key_check_does_not_touch_vault_keys(monkeypatch):
    """Codex P1-3 follow-up: Pre-QC-ის გასაღების შემოწმება ENC გასაღებს არ ცვლის (seal / decrypt მუშაობს)."""
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "p" * 40)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ("q" * 40,))
    use_test_keys(monkeypatch)
    k = pid_vault.load_keys()
    assert isinstance(k["enc"][1], bytes) and len(k["enc"][1]) == 32
    s = pid_vault.seal("00000000001", k)
    assert pid_vault.decrypt(s["pid_idx"], s["pid_enc"], s["enc_key_id"], k) == "00000000001"
