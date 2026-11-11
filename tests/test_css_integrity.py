# -*- coding: utf-8 -*-
"""app.css-ის მთლიანობა: გაუხსნელი/დაუხურავი `{}` merge-ის შემდეგ მთელ ბოლო ნაწილს @media-ში „ჩამალავს“
(a34ed72: REVIEW-ის `@media (max-width: 720px)` დაუხურავი დარჩა → სტატისტიკის CSS desktop-ზე არ მოქმედებდა)."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


def _strip(s):
    s = re.sub(r"/\*.*?\*/", "", s, flags=re.S)
    return re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', s)


def test_braces_balanced_and_never_negative():
    depth = 0
    for ch in _strip(CSS):
        depth += (ch == "{") - (ch == "}")
        assert depth >= 0
    assert depth == 0


def test_stats_rules_are_top_level():
    """`.tipbox` და `.info-btn` ყველა სიგანეზე უნდა მოქმედებდეს — არა რომელიმე @media-ს შიგნით."""
    s = _strip(CSS)
    for sel in (".tipbox {", ".info-btn {", ".scrollbox {", "#kpis .kpi-groups {"):
        i = s.index(sel)
        before = s[:i]
        assert before.count("{") == before.count("}"), sel
