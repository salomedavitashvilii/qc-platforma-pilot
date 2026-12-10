# -*- coding: utf-8 -*-
"""Statistics source selection and the historical import write gate."""
import importlib
from app.services import legacy_review as LR
from app.services import stats as S


def test_statistics_source_default_and_explicit_selection():
    assert S.parse_filters({})["source"] == S.SOURCE_ALL
    assert S.parse_filters({"source": "x"})["source"] == S.SOURCE_ALL
    for source in S.SOURCES:
        assert S.parse_filters({"source": source})["source"] == source


def test_import_gate_only_with_explicit_env(monkeypatch):
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED", raising=False)
    assert importlib.reload(LR).IMPORT_ENABLED is False
    monkeypatch.setenv("QCP_LEGACY_IMPORT_ENABLED", "1")
    assert importlib.reload(LR).IMPORT_ENABLED is True
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED")
    assert importlib.reload(LR).IMPORT_ENABLED is False
