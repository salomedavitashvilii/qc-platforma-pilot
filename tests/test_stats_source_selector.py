# -*- coding: utf-8 -*-
"""Statistics source selection and the historical import write gate."""
import importlib
import datetime as dt

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcItem
from app.services import legacy_review as LR
from app.services import stats as S


def test_statistics_source_default_and_explicit_selection(db, people):
    stamp = dt.datetime(2026, 10, 15, 12)
    for n, (legacy, verdict) in enumerate(((False, D.POSITIVE), (True, D.NEGATIVE)), 1):
        db.add(QcItem(protocol_number=f"94700{n}", cadcode=f"202.77.00.00.000.00{n}",
                      kind=D.SYSTEMATIC, state=D.CLOSED, operator_id=people["op"].id,
                      verdict=verdict, original_verdict=verdict, checked_at=stamp,
                      first_sent_at=stamp, is_legacy=legacy))
    db.commit()
    c = TestClient(app)
    login = c.post("/login/demo", data={"user_id": people["qcm"].id, "role": D.QC_MANAGER},
                   headers={"origin": "http://testserver"}, follow_redirects=False)
    assert login.status_code == 303
    assert '<option value="all" selected>' in c.get("/stats").text
    cases = (("", S.SOURCE_ALL, 1, 1), ("?source=", S.SOURCE_ALL, 1, 1),
             ("?source=invalid", S.SOURCE_ALL, 1, 1), ("?source=all", S.SOURCE_ALL, 1, 1),
             ("?source=new", S.SOURCE_NEW, 1, 0), ("?source=legacy", S.SOURCE_LEGACY, 0, 1))
    for query, source, positive, negative in cases:
        response = c.get("/api/stats" + query)
        assert response.status_code == 200, query
        data = response.json()
        assert data["source"] == source, query
        assert (data["kpi"]["positive"], data["kpi"]["negative"], data["kpi"]["checked"]) == (
            positive, negative, positive + negative), query


def test_import_gate_only_with_explicit_env(monkeypatch):
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED", raising=False)
    assert importlib.reload(LR).IMPORT_ENABLED is False
    monkeypatch.setenv("QCP_LEGACY_IMPORT_ENABLED", "1")
    assert importlib.reload(LR).IMPORT_ENABLED is True
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED")
    assert importlib.reload(LR).IMPORT_ENABLED is False
