# -*- coding: utf-8 -*-
"""QC ოპერატორის ერთიანი ბარათი „გადაწყვეტილების შეცვლის მოთხოვნა“ (2026-11-19): ორი არსებული მოთხოვნა ერთ ადგილას —
საწყისი შეფასება (verdict_requests) და გადამოწმების გადაწყვეტილება (decision_change_requests); ჩანს მხოლოდ დასაშვები
მოქმედება, სხვაზე — მიზეზი; მიზეზი სავალდებულოა; QC მენეჯერთან არსებული წესით; QC მენეჯერის / ადმინის ხედი უცვლელი;
View As — მხოლოდ ნახვა. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcItem, VerdictRequest
from tests.conftest import make_item
from tests.test_decision_change import SAME, confirmed, post, returned_item
from tests.test_preqc_access import login

FORM_V = 'value="request_verdict_change"'
FORM_D = 'action="/items/{}/decision-change"'


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def card(people, it, who="op", role=D.QC_OPERATOR):
    r = login(people[who], role).get(f"/items/{it.id}")
    return r, r.context.get("change_card")


def test_sent_without_recheck_verdict_form_and_decision_explained(db, people):
    it = returned_item(db, people, "7970001")                       # გაგზავნილი, ველმა უპასუხა — გადამოწმება ჯერ არა
    r, c = card(people, it)
    assert c["verdict"]["ok"] and not c["decision"]["ok"]
    assert "გადამოწმების გადაწყვეტილება" in c["decision"]["why"] and "არ აქვს" in c["decision"]["why"]
    html = r.text
    assert 'id="change-request"' in html and FORM_V in html and FORM_D.format(it.id) not in html
    assert "სტატუსის შეცვლის მოთხოვნა — QC მენეჯერის დადასტურებით" not in html   # ძველი ფორმა ოპერატორს — აღარ
    assert html.count(FORM_V) == 1                                              # ერთი ფორმა, დუბლიკატის გარეშე


def test_after_recheck_both_requests_go_to_their_existing_tables(db, people):
    it = confirmed(db, people, "7970002")                           # „შესწორდა“ → დახურული
    r, c = card(people, it)
    assert c["verdict"]["ok"] and c["decision"]["ok"]
    assert FORM_V in r.text and FORM_D.format(it.id) in r.text
    op = login(people["op"], D.QC_OPERATOR)
    assert "err=" in post(op, f"/items/{it.id}/decision-change", reason="  ").headers["location"]     # მიზეზი
    assert "ok=" in post(op, f"/items/{it.id}/decision-change", reason="ფოტოზე ხარვეზი ჩანს").headers["location"]
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert "err=" in post(op, f"/items/{it.id}/action", action="request_verdict_change", version=it.version,
                          new_verdict=D.POSITIVE, comment="").headers["location"]                    # მიზეზი
    assert "ok=" in post(op, f"/items/{it.id}/action", action="request_verdict_change", version=it.version,
                         new_verdict=D.POSITIVE, comment="ხარვეზი არ იყო").headers["location"]
    db.expire_all()
    dreq = db.scalars(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id)).one()
    vreq = db.scalars(select(VerdictRequest).where(VerdictRequest.item_id == it.id)).one()
    assert dreq.status == "pending" and dreq.requested_by_id == people["op"].id
    assert vreq.status == "pending" and vreq.to_verdict == D.POSITIVE
    assert db.get(QcItem, it.id).state == D.CLOSED                   # განხილვამდე — უცვლელი
    _, c = card(people, it)
    assert not c["verdict"]["ok"] and "განსახილველია" in c["verdict"]["why"]
    assert not c["decision"]["ok"] and "განსახილველია" in c["decision"]["why"]
    qcm = login(people["qcm"], D.QC_MANAGER).get("/qc/decision-changes")
    assert qcm.status_code == 200                                    # QC მენეჯერთან — არსებული გვერდით


def test_unsent_and_dispute_show_reasons(db, people):
    it = make_item(db, people, protocol="7970003")                   # გასავლელი, ჯერ არ გაგზავნილა
    _, c = card(people, it)
    assert not c["verdict"]["ok"] and "არ გაგზავნილა" in c["verdict"]["why"]
    it.state, it.verdict, it.first_sent_at = D.AWAITING_QCM, D.NEGATIVE, it.created_at
    db.commit()
    _, c = card(people, it)
    assert not c["verdict"]["ok"] and "დავაშია" in c["verdict"]["why"]


def test_other_roles_unchanged_and_view_as_read_only(db, people):
    it = confirmed(db, people, "7970004")
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        r, c = card(people, it, who, role)
        assert c is None and 'id="change-request"' not in r.text, who
        assert "სტატუსის შეცვლა (QC მენეჯერი)" in r.text, who               # მათი არსებული ფორმა
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)):
        assert 'id="change-request"' not in login(people[who], role).get(f"/items/{it.id}").text, who
    a = login(people["admin"], D.ADMIN)
    a.post("/view-as/start", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR}, headers=SAME,
           follow_redirects=False)
    html = a.get(f"/items/{it.id}").text
    assert 'id="change-request"' in html and FORM_V not in html and FORM_D.format(it.id) not in html
    assert post(a, f"/items/{it.id}/decision-change", reason="x").status_code == 403
