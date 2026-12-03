# -*- coding: utf-8 -*-
"""UI ↔ Backend (b78a9e0, 2026-11-20): შეცვლის მოთხოვნის ორი განმარტება (comment / reason + surveyor_note) და
„QC ოპერატორთან დაბრუნება“ (qcm_return_to_operator) → „ხელახლა გასავლელი“ (sub=returned) → operator_return_to_field (2026-11-21);
badge — operator_return.returned_count. HTTP-ით, ბრაუზერის ფორმის ველებით. მხოლოდ გამოგონილი მონაცემი."""
import re

import pytest

from app import config
from app import domain as D
from app.models import QcItem
from tests.test_decision_change import confirmed, post
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed
from tests.conftest import inflight_return  # T-064

# T-063c: QC ოპერატორს მენიუში „არ დათანხმებულები“ აღარ აქვს — „ხელახლა გასავლელის“ badge „ხარისხის კონტროლის“ (/qc)
# პუნქტზეა; ბმული — /qc?tab=disputed-ის შეტყობინებაში. badge მხოლოდ ამ ერთ <a>-ში იძებნება (სხვა პუნქტის მრიცხველი — არა).
QC_NAV = re.compile(r'<a href="/qc" class="nav-item[^"]*"[^>]*>(.*?)</a>', re.S)
HOT = re.compile(r'<span class="cnt hot"[^>]*>(\d+)</span>')


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def nav(c):
    return c.get("/qc").text.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]


def badge(c):
    html = nav(c)
    assert 'href="/qc/disagreements"' not in html                     # T-063c: ოპერატორის მენიუში აღარ არის
    m = QC_NAV.search(html)
    assert m, "QC ოპერატორის მენიუში „ხარისხის კონტროლი“ არ არის"
    n = HOT.search(m.group(1))
    if n:                                                             # badge-ის ბმული — „არ დათანხმებული“ ჩანართზე
        page = c.get("/qc?tab=disputed").text
        assert 'href="/qc/disagreements?sub=returned"' in page and f"<b>{n.group(1)}</b>" in page
    return int(n.group(1)) if n else 0


def test_both_change_requests_have_two_notes_qcm_sees_both_surveyor_neither_before_approval(db, people):
    it = confirmed(db, people, "7990001")
    op = login(people["op"], D.QC_OPERATOR)
    html = op.get(f"/items/{it.id}").text
    assert html.count('name="surveyor_note"') == 2 and html.count("cr-notes cr-notes-2") == 2
    assert 'id="cr-v-qcm" name="comment" required' in html and 'id="cr-d-qcm" name="reason" required' in html
    assert "ok=" in post(op, f"/items/{it.id}/decision-change", reason="შიდა ახსნა D",
                         surveyor_note="ამზომველს D").headers["location"]
    db.expire_all()
    v = db.get(QcItem, it.id).version
    assert "ok=" in post(op, f"/items/{it.id}/action", action="request_verdict_change", version=v,
                         new_verdict=D.POSITIVE, comment="შიდა ახსნა V", surveyor_note="ამზომველს V").headers["location"]
    qcm = login(people["qcm"], D.QC_MANAGER)
    page = qcm.get("/qc/decision-changes").text
    assert "შიდა ახსნა D" in page and "ამზომველს D" in page and "ამზომველისთვის" in page
    assert "შიდა ახსნა V" in qcm.get("/qc/requests").text and "ამზომველს V" in qcm.get("/qc/requests").text
    det = qcm.get(f"/items/{it.id}").text
    assert all(t in det for t in ("შიდა ახსნა D", "ამზომველს D", "შიდა ახსნა V", "ამზომველს V"))
    sv = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert not any(t in sv for t in ("შიდა ახსნა", "ამზომველს D", "ამზომველს V"))   # დამტკიცებამდე — არაფერი


def test_return_resubmit_cycle_ui(db, people):
    iid = disputed(db, people, "7990010")
    old = disputed(db, people, "7990011")
    op, qcm, adm = (login(people["op"], D.QC_OPERATOR), login(people["qcm"], D.QC_MANAGER),
                    login(people["admin"], D.ADMIN))
    assert badge(op) == 0
    assert 'id="qcm-return"' not in adm.get(f"/items/{iid}").text                     # ადმინი — არა
    o = op.get(f"/items/{old}").text                                                    # ჩვეულებრივი — View Mode
    assert 'value="operator_return_to_field"' not in o and 'value="edit"' not in o
    html = qcm.get(f"/items/{iid}").text
    assert 'value="qcm_return_to_operator"' not in html                                 # T-064: მოქმედება მოხსნილია
    v = db.get(QcItem, iid).version
    assert post(qcm, f"/items/{iid}/action", action="qcm_return_to_operator", version=v,
                comment="x").status_code == 403
    inflight_return(db, db.get(QcItem, iid), people["qcm"], "გადაამოწმე კოდი 3.2")     # ძველი (in-flight)
    db.expire_all()
    q = qcm.get(f"/items/{iid}").text
    assert 'id="qcm-return-note"' in q and "გადაამოწმე კოდი 3.2" in q and 'id="qcm-return"' not in q
    assert 'id="qcm-decision"' not in q                                                 # გადაწყვეტილება დაბლოკილია
    assert badge(op) == 1
    lst = op.get("/qc/disagreements?sub=returned").text
    assert "dsp-sub" in lst and f"/items/{iid}?" in lst and f"/items/{old}?" not in lst and "ხელახლა განხილვა →" not in lst  # სალომე: ღილაკის სვეტი მოიხსნა
    allp = op.get("/qc/disagreements?sub=all").text                 # T-067: „ყველა“ — სანახავად, ძველის ჩათვლით
    assert f"/items/{old}?" in allp and f"/items/{iid}?" in allp
    todo = op.get("/qc/disagreements").text                         # T-067: ნაგულისხმევი „გასავლელი“ — მხოლოდ სამუშაო
    assert f"/items/{iid}?" in todo and f"/items/{old}?" not in todo
    d = op.get(f"/items/{iid}").text
    assert "QC მენეჯერმა ხელახლა გასავლელად დაგიბრუნათ" in d and "გადაამოწმე კოდი 3.2" in d
    assert 'value="operator_return_to_field"' in d and 'value="edit"' in d and "ამზომველთან დაბრუნება" in d
    assert "შენიშვნა ამზომველისთვის" in d
    assert "გადაამოწმე კოდი 3.2" not in login(people["sv"], D.SURVEYOR).get(f"/items/{iid}").text
    v = db.get(QcItem, iid).version
    assert "ok=" in post(op, f"/items/{iid}/action", action="operator_return_to_field", version=v,
                         comment="კოდი გავასწორე").headers["location"]
    db.expire_all()
    assert badge(op) == 0
    assert 'id="qcm-decision"' not in qcm.get(f"/items/{iid}").text                      # QC მენეჯერთან — აღარ
    hist = qcm.get(f"/items/{iid}").text
    assert D.EVENT_LABELS["qcm_returned_to_operator"] in hist and D.EVENT_LABELS["operator_returned_to_field"] in hist
