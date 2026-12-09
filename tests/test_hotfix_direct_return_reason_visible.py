# -*- coding: utf-8 -*-
"""HOTFIX 2026-12-09: QC მენეჯრის / ადმინის პირდაპირი „დაბრუნების“ მიზეზი ამზომველსა და საველე მენეჯერს ოქმის ბარათზე უჩანს
(„QC-ის შენიშვნა — რა დარჩა გასასწორებელი“), ავტორის გარეშე. ოპერატორის მოთხოვნის შიდა მიზეზი — არა. ბაზა არ იცვლება.
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcItem
from app.services import decision_change as C
from tests.test_decision_change import _do
from tests.test_decision_change_nofix import ack_item
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}
REASON = "ოქმი ხელმოწერის გარეშეა — გამოგონილი მიზეზი 7311"
HEAD = "QC-ის შენიშვნა — რა დარჩა გასასწორებელი"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _direct_return(db, people, proto, who="qcm", role=D.QC_MANAGER, **extra):
    it = ack_item(db, people, proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    r = login(people[who], role).post(f"/items/{it.id}/decision-change/direct",
                                      data={"to": C.RETURN, "reason": REASON, **extra},
                                      headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"], r.headers.get("location")
    db.expire_all()
    return db.get(QcItem, it.id)


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_direct_return_reason_visible_to_surveyor_and_field_manager(db, people, who, role):
    it = _direct_return(db, people, "7311001" if who == "qcm" else "7311002", who, role)
    assert it.state == D.AWAITING_FIELD and it.returned_comment is None           # ბაზა — უცვლელი წესით
    snap = (it.state, it.verdict, it.return_count, it.returned_comment, it.version)
    for key, r in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html = login(people[key], r).get(f"/items/{it.id}").text
        assert HEAD in html and REASON in html, key
        assert people[who].full_name not in html and people["op"].full_name not in html, key   # 🔐 QC ანონიმურია
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert (it.state, it.verdict, it.return_count, it.returned_comment, it.version) == snap   # ჩვენება ბაზას არ ცვლის


def test_surveyor_note_still_wins_over_reason(db, people):
    it = _direct_return(db, people, "7311003", surveyor_note="ამზომველს — ცალკე განმარტება 7311")
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert "ამზომველს — ცალკე განმარტება 7311" in html and REASON not in html


def test_operator_request_internal_reason_stays_hidden(db, people):
    it = ack_item(db, people, "7311004")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შიდა მიზეზი მენეჯერს 7311", to=C.RETURN)
    C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert not req.direct and req.status == "approved"
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert "შიდა მიზეზი მენეჯერს 7311" not in html


def test_not_shown_after_later_confirm(db, people):
    it = _direct_return(db, people, "7311005")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    db.expire_all()
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert REASON not in html
