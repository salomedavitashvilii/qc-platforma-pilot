# -*- coding: utf-8 -*-
"""სტატისტიკა: „ოქმები“ — ახალი (ნაგულისხმევი) / ისტორიული / ყველა; ისტორიული იმპორტის ჩაწერა მხოლოდ CLI-ის ENV-ით."""
import importlib
import re

from app import domain as D
from app.services import legacy_review as LR
from app.services import stats as S
from test_preqc_access import login


def test_stats_page_has_source_select_new_first(db, people):
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get("/stats").text
    sel = re.search(r'<select id="s-source" name="source">(.*?)</select>', html, re.S).group(1)
    assert re.findall(r'value="(\w+)"', sel) == ["new", "legacy", "all"]           # first = default
    assert S.parse_filters({})["source"] == "new" and S.parse_filters({"source": "x"})["source"] == "new"


def test_import_gate_only_with_explicit_env(monkeypatch):
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED", raising=False)
    assert importlib.reload(LR).IMPORT_ENABLED is False
    monkeypatch.setenv("QCP_LEGACY_IMPORT_ENABLED", "1")
    assert importlib.reload(LR).IMPORT_ENABLED is True
    monkeypatch.delenv("QCP_LEGACY_IMPORT_ENABLED")
    assert importlib.reload(LR).IMPORT_ENABLED is False
