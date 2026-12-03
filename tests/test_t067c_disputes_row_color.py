# -*- coding: utf-8 -*-
"""T-067c (UI): QC ოპერატორის „ყველა“ — FIELD_RIGHT-ით დახურული ოქმის სტრიქონი წითლად (r-disputed) აღარ ჩანს;
ღია „არ დათანხმებული“ (AWAITING_QCM) — წითლად. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import disagree


def row_class(html, item_id):
    m = re.search(r'<tr class="clickable ([^"]*)" data-id="%d"' % item_id, html)
    assert m, f"სტრიქონი {item_id} არ ჩანს"
    return m.group(1).split()


def test_closed_dispute_row_not_red_open_one_red(db, people):
    closed = disagree(db, people, proto="7670001")
    _do(db, closed, people["op"], D.QC_OPERATOR, "operator_dispute_field_right")
    assert closed.state == D.CLOSED
    open_ = disagree(db, people, proto="7670002")
    html = login(people["op"], D.QC_OPERATOR).get("/qc/disagreements?sub=all").text
    # T-067d (ლუკა, 2026-12-03): „ყველა“ — მხოლოდ აქტიური; დახურული იქ საერთოდ აღარ ჩანს
    assert f'data-id="{closed.id}"' not in html
    assert "r-disputed" in row_class(html, open_.id)
    # „გასავლელი“ — მხოლოდ ღია, წითლად
    todo = login(people["op"], D.QC_OPERATOR).get("/qc/disagreements").text
    assert f'data-id="{closed.id}"' not in todo and "r-disputed" in row_class(todo, open_.id)
