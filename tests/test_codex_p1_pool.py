# -*- coding: utf-8 -*-
"""Codex QA (PR #14) — P1-1 (refill_all საკეტის გარეშე) და P1-2 (D-3 fallback: არააქტიური / რამდენიმე მფლობელი).
vault-ის P1-3 / P1-4 — vault გაუქმებულია (T-045 საბოლოო). მონაცემი — გამოგონილი."""
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, DistOperatorState, QcItem
from app.services import distributor_import as imp
from app.services import pool as P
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
