# -*- coding: utf-8 -*-
"""„დაიხურა გამოსწორების გარეშე“ — UI: მესამე ღილაკი მხოლოდ უარყოფით + „გავითვალისწინებთ“ დაბრუნებულზე; საფუძველი სავალდებულოა
(მინიშნება, data-require, დადასტურება); ისტორიაში წარწერა; სტატისტიკაში ცალკე. გამოგონილი მონაცემი."""
from app import domain as D
from tests.test_closed_no_fix import acknowledged
from tests.test_negative_acknowledge import act
from tests.test_workflow_2026_11 import login

BTN = 'value="qc_close_no_fix"'


def test_button_only_on_acknowledged_negative_for_qc(db, people):
    ok = acknowledged(db, people, "7970001")
    fixed = acknowledged(db, people, "7970002", response=D.R_CORRECTED)
    h = login(people["op"], D.QC_OPERATOR).get(f"/items/{ok.id}").text
    assert BTN in h and 'value="qc_confirm"' in h and 'value="qc_return"' in h
    assert 'data-require="#c-q"' in h and "data-confirm=\"ოქმი დაიხუროს გამოსწორების გარეშე?" in h
    assert 'id="h-no-fix"' in h and "სავალდებულო საფუძველი" in h
    assert BTN not in login(people["op"], D.QC_OPERATOR).get(f"/items/{fixed.id}").text
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert BTN not in login(people[who], role).get(f"/items/{ok.id}").text, who


def test_closed_event_label_in_history(db, people):
    it = acknowledged(db, people, "7970003")
    act(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="საფუძველი: ობიექტი უკვე რეგისტრირებულია")
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        h = login(people[who], role).get(f"/items/{it.id}").text
        assert "QC: დაიხურა გამოსწორების გარეშე" in h and ">qc_closed_no_fix" not in h, who   # წარწერა, არა იდენტიფიკატორი
        assert BTN not in h, who
