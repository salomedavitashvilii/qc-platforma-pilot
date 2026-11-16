# -*- coding: utf-8 -*-
"""არ დათანხმებულის ბარათი QC მენეჯერისთვის: ორი ცალკე ნაწილი (ამზომველისთვის / ოპერატორისთვის), ორი ცალკე მოქმედება.
კონტრაქტი უცვლელია: code__<კოდი> = stand | field_right, action = qcm_codes | qcm_stand | qcm_field_right |
qcm_both_right | review. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from test_preqc_access import login
from test_qcm_code_decisions import disputed


def forms(html):
    return re.findall(r'<form method="post" action="/items/\d+/action"[^>]*>(.*?)</form>', html, re.S)


def test_two_parts_two_separate_actions_and_unchanged_contract(db, people):
    iid = disputed(db, people)
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get(f"/items/{iid}").text
    assert "გადაწყვეტილება ამზომველისთვის" in html and "QC ოპერატორის შეფასება" in html
    assert html.index('id="qcm-decision"') < html.index('id="qc-review"') and 'href="#qc-review"' in html
    for code in ("ATR-04", "SLR-03"):                                            # same field names / values
        assert f'name="code__{code}" value="stand" required> ხარვეზი დადასტურდა' in html
        assert f'name="code__{code}" value="field_right" required> ხარვეზი არ დადასტურდა' in html
    by_action = {}
    for f in forms(html):
        for a in re.findall(r'name="action" value="(\w+)"', f):
            by_action[a] = f
    assert {"qcm_codes", "qcm_stand", "qcm_field_right", "qcm_both_right", "review"} <= set(by_action)
    assert by_action["review"] is not by_action["qcm_codes"] and by_action["review"] is not by_action["qcm_stand"]
    assert 'name="marks"' in by_action["review"] and 'name="marks"' not in by_action["qcm_codes"]
    assert "code__" not in by_action["review"]                                     # no fake combined save
    assert "ჩანს ამზომველსა და საველე მენეჯერს" in by_action["qcm_codes"]
    assert "ამზომველს არ უჩანს" in by_action["review"]
    assert 'name="confirm_field_right"' in by_action["qcm_codes"] and 'name="confirm_both_right"' in by_action["qcm_both_right"]


def test_item_without_codes_shows_the_unified_decision_open(db, people):
    iid = disputed(db, people, "7800099", codes=[])
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get(f"/items/{iid}").text
    assert 'value="qcm_codes"' not in html and '<details class="qcm-unified" open>' in html
    assert 'value="qcm_stand"' in html
