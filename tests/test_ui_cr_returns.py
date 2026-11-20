# -*- coding: utf-8 -*-
"""UI (2026-11-20): შეცვლის მოთხოვნის ორი განმარტება და „QC ოპერატორთან დაბრუნება“ / „ხელახლა გასავლელი“.
Backend-ის კონტრაქტამდე (templating.UI_CONTRACT = None) ახალი ნაწილები არ ჩანს და ძველი ფორმები იმავე ველებს
აგზავნის; კონტრაქტით — სწორად იხატება. მხოლოდ გამოგონილი მონაცემი; workflow-ში არაფერი იცვლება."""
import pytest

from app import config
from app import domain as D
from app import templating
from tests.test_decision_change import confirmed
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed

SV = 'name="note_for_surveyor_test"'


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def contract(monkeypatch, **kw):
    monkeypatch.setattr(templating, "UI_CONTRACT", {**templating.UI_CONTRACT, **kw})


def test_default_two_labels_same_fields_no_new_parts(db, people):
    it = confirmed(db, people, "7990001")
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    assert html.count("განმარტება QC მენეჯერისთვის") == 2                       # ორივე მოთხოვნაში
    assert 'id="cr-v-qcm" name="comment" required' in html and 'id="cr-d-qcm" name="reason" required' in html
    assert "განმარტება ამზომველისთვის" not in html and "cr-note-sv" not in html  # კონტრაქტამდე — არა
    assert 'class="cnt hot"' not in login(people["op"], D.QC_OPERATOR).get("/qc").text.split("</nav>")[0]
    qid = disputed(db, people, "7990002")
    qhtml = login(people["qcm"], D.QC_MANAGER).get(f"/items/{qid}").text
    assert 'id="qcm-decision"' in qhtml and 'id="qcm-return"' not in qhtml
    assert "dsp-sub" not in login(people["op"], D.QC_OPERATOR).get("/qc/disagreements").text


def test_surveyor_note_field_and_qcm_view(db, people, monkeypatch):
    contract(monkeypatch, cr_surveyor_field="note_for_surveyor_test",
             cr_surveyor_note=lambda r: "ამზომველს: ფოტო ხელახლა")
    it = confirmed(db, people, "7990003")
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    assert html.count(SV) == 2 and html.count("cr-notes cr-notes-2") == 2
    assert html.count("განმარტება ამზომველისთვის") == 2
    op = login(people["op"], D.QC_OPERATOR)
    from tests.test_decision_change import post
    assert "ok=" in post(op, f"/items/{it.id}/decision-change", reason="შიდა ახსნა").headers["location"]
    page = login(people["qcm"], D.QC_MANAGER).get("/qc/decision-changes").text
    assert "QC მენეჯერისთვის" in page and "შიდა ახსნა" in page and "ამზომველს: ფოტო ხელახლა" in page
    sv = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert "შიდა ახსნა" not in sv                                              # შიდა — ამზომველს არა


def test_return_to_operator_form_when_backend_action_available(db, people, monkeypatch):
    contract(monkeypatch, qcm_return_action="return_test_action")
    from app.routes import items as R
    real = R.available_actions
    monkeypatch.setattr(R, "available_actions",
                        lambda db_, it, u, role: real(db_, it, u, role) + (["return_test_action"]
                                                                            if role == D.QC_MANAGER else []))
    qid = disputed(db, people, "7990004")
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{qid}").text
    form = html.split('id="qcm-return"')[1].split("</details>")[0]
    assert "QC ოპერატორთან დაბრუნება" in html and "data-once" in form
    assert people["op"].full_name in form and 'name="comment" required' in form
    assert 'value="return_test_action"' in form and "data-details-close" in form and "დადასტურება" in form
    assert 'id="qcm-return"' not in login(people["op"], D.QC_OPERATOR).get(f"/items/{qid}").text


def test_operator_badge_counts_only_rework(db, people, monkeypatch):
    contract(monkeypatch, rework_count=lambda db_, ctx: 3)
    nav = login(people["op"], D.QC_OPERATOR).get("/qc").text.split("</nav>")[0]
    assert 'href="/qc/disagreements"' in nav and '<span class="cnt hot" title="ელოდება თქვენს რეაგირებას">3</span>' in nav
    contract(monkeypatch, rework_count=lambda db_, ctx: 0)
    nav = login(people["op"], D.QC_OPERATOR).get("/qc").text.split("</nav>")[0]
    assert 'class="cnt hot"' not in nav
    contract(monkeypatch, rework_count=lambda db_, ctx: 5)                          # სხვა როლს — არა
    assert "ელოდება თქვენს რეაგირებას\">5" not in login(people["sv"], D.SURVEYOR).get("/").text
