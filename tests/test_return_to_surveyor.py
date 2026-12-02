# -*- coding: utf-8 -*-
"""2026-11-21: QC მენეჯერის მიერ ოპერატორთან დაბრუნებული „არ დათანხმებული“ — ოპერატორი პირდაპირ ამზომველს უბრუნებს
(operator_return_to_field), სავალდებულო შენიშვნით, QC მენეჯრის ხელახალი განხილვის გარეშე. ველს — მხოლოდ ოპერატორის
შენიშვნა; უფლება — მხოლოდ ოქმის QC ოპერატორს (პირდაპირი POST-იც); ძველი დაბრუნებულიც ახალი წესით. გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import AuditLog, EmailMessage, QcEvent, QcItem
from app.security import Ctx
from app.services import operator_return as OR
from app.workflow import WorkflowError, apply, available_actions
from tests.test_decision_change import _do, post
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed
from tests.conftest import inflight_return  # T-064

QCM_REASON, NOTE = "შიდა: კოდი 3.2 გადაამოწმე", "ფოტოზე საზღვარი ისევ არ ემთხვევა — გაასწორეთ"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def returned(db, people, proto):
    iid = disputed(db, people, proto)
    it = db.get(QcItem, iid)
    inflight_return(db, it, people["qcm"], QCM_REASON)
    return it


def test_operator_returns_straight_to_surveyor_skipping_qcm(db, people):
    it = returned(db, people, "7980001")
    op = login(people["op"], D.QC_OPERATOR)
    assert "ok=" in post(op, f"/items/{it.id}/action", action="operator_return_to_field", version=it.version,
                         comment=NOTE, notify="on").headers["location"]
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert (it.state, it.returned_comment, it.operator_id, it.field_response) == \
        (D.AWAITING_FIELD, NOTE, people["op"].id, None)
    assert OR.returned_count(db, Ctx(people["op"], D.QC_OPERATOR)) == 0
    qa = available_actions(db, it, people["qcm"], D.QC_MANAGER)
    assert not {"qcm_submit", "qcm_stand", "qcm_return_to_operator"} & set(qa)           # QC მენეჯრის რიგი — არა
    assert f"/items/{it.id}?" not in login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements").text
    log = [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id))]
    assert log[-2:] == [OR.RETURN_EV, OR.RETURN_FIELD_EV] and OR.RESUBMIT_EV not in log
    assert db.scalar(select(AuditLog.id).where(AuditLog.entity_id == it.id, AuditLog.action == OR.RETURN_FIELD_EV))
    assert db.scalar(select(EmailMessage.kind).where(EmailMessage.item_id == it.id)) == OR.RETURN_FIELD_EV
    # ამზომველი პასუხობს → ჩვეულებრივ ოპერატორთან (AWAITING_QC), არა QC მენეჯერთან
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_QC and "qc_confirm" in available_actions(db, it, people["op"], D.QC_OPERATOR)


def test_surveyor_sees_only_operator_note(db, people):
    it = returned(db, people, "7980002")
    _do(db, it, people["op"], D.QC_OPERATOR, "operator_return_to_field", comment=NOTE)
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert NOTE in html and QCM_REASON not in html
    assert "field_respond" in available_actions(db, it, people["sv"], D.SURVEYOR)


def test_only_the_item_operator_and_note_required(db, people):
    it = returned(db, people, "7980003")
    for who, role in (("op2", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN), ("sv", D.SURVEYOR)):
        assert "operator_return_to_field" not in available_actions(db, it, people[who], role)
        db.refresh(it)
        with pytest.raises(WorkflowError):
            apply(db, it, people[who], role, "operator_return_to_field", {"version": it.version, "comment": NOTE})
        db.rollback()
    for empty in ("", "   "):
        db.refresh(it)
        with pytest.raises(WorkflowError):
            apply(db, it, people["op"], D.QC_OPERATOR, "operator_return_to_field",
                  {"version": it.version, "comment": empty})
        db.rollback()
    r = post(login(people["op"], D.QC_OPERATOR), f"/items/{it.id}/action", action="operator_return_to_field",
             version=it.version, comment=" ")
    assert "ok=" not in r.headers.get("location", "")
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_QCM and OR.is_returned(db, db.get(QcItem, it.id))


def test_old_resubmit_path_closed_and_plain_dispute_untouched(db, people):
    it = returned(db, people, "7980004")
    db.refresh(it)
    with pytest.raises(WorkflowError):                                   # ძველი „QC მენეჯერთან ხელახლა“ — აღარ
        apply(db, it, people["op"], D.QC_OPERATOR, "operator_resubmit", {"version": it.version, "comment": "x"})
    db.rollback()
    plain = db.get(QcItem, disputed(db, people, "7980005"))              # ჩვეულებრივი არ დათანხმებული — View Mode
    assert "operator_return_to_field" not in available_actions(db, plain, people["op"], D.QC_OPERATOR)
