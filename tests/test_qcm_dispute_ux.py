# -*- coding: utf-8 -*-
"""არ დათანხმებულის ბარათი QC მენეჯერისთვის — ერთიანი ფორმა (2026-11-19): ① გადაწყვეტილება ამზომველისთვის
(სტატუსები + „განმარტება ამზომველისთვის“), ② QC ოპერატორის შეფასება (ერთი, მთელ ოქმზე + „შენიშვნა ოპერატორისთვის“),
ერთი „გაგზავნა“. კოდების მიხედვით შეფასება ფორმაში აღარ არის. ტექსტები — არსებული. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from test_preqc_access import login
from test_qcm_code_decisions import disputed


def forms(html):
    return re.findall(r'<form method="post" action="/items/\d+/action"[^>]*>(.*?)</form>', html, re.S)


def test_one_form_two_parts_one_submit_no_per_code(db, people):
    iid = disputed(db, people)
    with login(people["qcm"], D.QC_MANAGER) as c:
        html = c.get(f"/items/{iid}").text
    f = next(x for x in forms(html) if 'value="qcm_submit"' in x)
    assert "არ დათანხმებული — გადაწყვეტილება ამზომველისთვის" in f and "QC ოპერატორის შეფასება" in f
    for v, t in (("qcm_stand", "ხარვეზი რჩება"), ("qcm_field_right", "ველი მართალია"), ("qcm_both_right", "ორივე მართალია")):
        assert f'name="decision" value="{v}" required> {t}' in f
    assert all(f'value="{m}"' in f for m in D.REVIEW_MARKS) and 'name="marks"' in f
    assert 'name="surveyor_comment"' in f and 'name="operator_comment"' in f and "შენიშვნა ოპერატორისთვის" in f
    assert re.findall(r'name="action" value="(\w+)"', f) == ["qcm_submit"] and ">გაგზავნა</button>" in f
    assert "code__" not in html and 'value="qcm_codes"' not in html                # კოდების მიხედვით — აღარ
    assert 'value="review"' not in html and 'value="qcm_stand" type="submit"' not in html   # ცალკე ღილაკები — აღარ


def test_other_roles_see_no_form(db, people):
    iid = disputed(db, people, "7800098")
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)):
        with login(people[who], role) as c:
            assert 'value="qcm_submit"' not in c.get(f"/items/{iid}").text, who
