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


# ── QA NO-GO (2026-12-09) — რეგრესიული ტესტები ─────────────────────────────────────────────────────────────────────

def test_p1_legacy_item_masks_qc_names_for_field_keeps_defect_text(db, people):
    """P1: ისტორიულ ოქმზე პირდაპირი დაბრუნების მიზეზში QC-ის სახელი ველს დაფარული უჩანს (legacy_privacy-ის ნიღაბი);
    ხარვეზის შინაარსი სრულად ჩანს. QC-ს — უცვლელად."""
    from app.services import legacy_privacy as LP
    from tests.conftest import make_user
    qc = make_user(db, "ნინო ზოიძე", D.QC_OPERATOR)
    db.commit()
    it = ack_item(db, people, "7311006")
    it.is_legacy = True
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    reason = "ოქმი ხელმოწერის გარეშეა 7311. ნინო ზოიძემ შეამოწმა, ზოიძის შენიშვნა: დაკავშირება დაასაბუთეთ."
    r = login(people["qcm"], D.QC_MANAGER).post(f"/items/{it.id}/decision-change/direct",
                                                data={"to": C.RETURN, "reason": reason}, headers=SAME,
                                                follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html = login(people[key], role).get(f"/items/{it.id}").text
        assert HEAD in html, key
        assert "ოქმი ხელმოწერის გარეშეა 7311." in html and "დაკავშირება დაასაბუთეთ." in html, key   # შინაარსი სრულად
        assert "ნინო" not in html and "ზოიძე" not in html and "ზოიძის" not in html, key             # 🔐 სახელი — არა
        assert f"{LP.MASK} შეამოწმა" in html, key
    qhtml = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "ნინო ზოიძემ შეამოწმა" in qhtml                                                         # QC — უცვლელად


def test_p2_after_qcm_field_right_old_return_reason_not_current(db, people):
    """P2: დაბრუნების შემდეგ QC მენეჯრის „ველი მართალია“ → ძველი მიზეზი მიმდინარე შენიშვნად აღარ ჩანს;
    ისტორია (decision_changed, მოთხოვნა) უცვლელია."""
    from app.models import QcEvent
    it = _direct_return(db, people, "7311007")
    assert REASON in login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text      # მანამდე — ჩანს
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები 7311")
    if it.state == D.AWAITING_MANAGER:
        _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    if it.state != D.AWAITING_QCM:
        _do(db, it, people["op"], D.QC_OPERATOR, "operator_dispute_stand", comment="ხარვეზი რჩება 7311")
    assert it.state == D.AWAITING_QCM, it.state
    _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_field_right", confirm_positive="on", comment="ველი მართალია 7311")
    assert it.state == D.CLOSED and it.qcm_decision == D.QCM_FIELD_RIGHT
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("qcm", D.QC_MANAGER)):
        html = login(people[key], role).get(f"/items/{it.id}").text
        assert HEAD not in html, key                     # მიმდინარე შენიშვნა — არა (ძველი დაბრუნება რეაგირების ისტორიაში რჩება)
        if key != "qcm":
            assert REASON not in html, key
    assert "მიზეზი: " + REASON in html                                                           # QC-ის ისტორიაში რჩება
    assert db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed"))
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert req.reason == REASON and req.status == "approved"                                     # ჩანაწერი უცვლელი
