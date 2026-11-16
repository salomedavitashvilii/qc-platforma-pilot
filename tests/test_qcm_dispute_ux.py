# -*- coding: utf-8 -*-
"""არ დათანხმებულის ბარათი QC მენეჯერისთვის: ორი ცალკე ნაწილი (ამზომველისთვის / ოპერატორისთვის), ორი ცალკე მოქმედება.
კონტრაქტი უცვლელია: code__<კოდი> = stand | field_right, action = qcm_codes | qcm_stand | qcm_field_right |
qcm_both_right | review. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from test_preqc_access import login
from test_qcm_code_decisions import disputed, post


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
    assert "ამზომველს, საველე მენეჯერს და QC ოპერატორს" in by_action["qcm_codes"]          # real visibility
    assert "ამზომველს, საველე მენეჯერს და QC ოპერატორს" in by_action["qcm_stand"]
    assert "ამზომველს არ უჩანს" in by_action["review"]
    assert 'name="confirm_field_right"' in by_action["qcm_codes"] and 'name="confirm_both_right"' in by_action["qcm_both_right"]


def test_item_without_codes_shows_the_unified_decision_open(db, people):
    iid = disputed(db, people, "7800099", codes=[])
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get(f"/items/{iid}").text
    assert 'value="qcm_codes"' not in html and '<details class="qcm-unified" open>' in html
    assert 'value="qcm_stand"' in html


def test_double_count_warning_and_unified_labels(db, people):
    iid = disputed(db, people)
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get(f"/items/{iid}").text
        f = {a: x for x in forms(html) for a in re.findall(r'name="action" value="(\w+)"', x)}
        assert "data-all-rejected-warn" in f["qcm_codes"] and "შეცდომა ორჯერ ჩაითვლება" in f["qcm_codes"]
        assert html.count('<span class="tag qcm-uni">ერთიანი</span>') == 3 and "ერთიანი გადაწყვეტილება — ყველა კოდზე ერთად" in html
        assert "აღარ მონიშნოთ" in f["qcm_field_right"]
        assert "ეს ოქმი უკვე ითვლება ოპერატორის შეცდომად" not in html                  # nothing decided yet
        r = post(c, db, iid, action="qcm_codes", comment="x", confirm_field_right="on",
                 **{"code__SLR-03": "field_right", "code__ATR-04": "field_right"})
        assert "ok=" in r.headers["location"]
        after = c.get(f"/items/{iid}").text
    review_form = next(x for x in forms(after) if 'value="review"' in x)
    assert "ეს ოქმი უკვე ითვლება ოპერატორის შეცდომად" in review_form               # warning next to the marks
    with login(people["qcm"], D.QC_MANAGER) as c:
        assert "კოდების მიხედვით (თითო კოდზე" in c.get("/qc/disagreements").text
