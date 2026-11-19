# -*- coding: utf-8 -*-
"""გადამოწმების გადაწყვეტილების შეცვლა — მესამე ვარიანტი „დაიხურა გამოსწორების გარეშე“ (2026-11-19): არჩევა
ღილაკებით; მესამე — მხოლოდ უარყოფითზე, როცა ამ ციკლში ველმა უპასუხა „გავითვალისწინებთ“; მიზეზი სავალდებულოა;
მოთხოვნა ოქმს არ ცვლის — QC მენეჯერი წყვეტს; ძველი ორი შეცვლა უცვლელად მუშაობს; „გასწორდა“-ში არ ითვლება.
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcEvent, QcItem
from app.services import decision_change as C
from app.services import stats as S
from tests.conftest import make_item
from tests.test_decision_change import _do, confirmed, post, snapshot
from tests.test_preqc_access import login


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def ack_item(db, people, proto):
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    return it


def keys(db, it, ok=None):
    ev, dec = C.last_decision(db, it.id)
    return [t["key"] for t in C.targets(db, it, ev, dec) if ok is None or t["ok"] == ok]


def test_confirmed_acknowledge_to_nofix_request_then_qcm_approves(db, people):
    it = ack_item(db, people, "7980001")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")                 # „გათვალისწინებულია“ — დახურული
    assert keys(db, it, ok=True) == [C.RETURN, C.NOFIX]
    op = login(people["op"], D.QC_OPERATOR)
    page = op.get(f"/items/{it.id}").text
    assert 'name="to" value="close_no_fix"' in page and 'name="to" value="return"' in page
    assert "err=" in post(op, f"/items/{it.id}/decision-change", to="close_no_fix", reason=" ").headers["location"]
    before = snapshot(db, it)
    assert "ok=" in post(op, f"/items/{it.id}/decision-change", to="close_no_fix", reason="გამოსწორება შეუძლებელია"
                         ).headers["location"]
    assert snapshot(db, it) == before                                       # მოთხოვნა ოქმს არ ცვლის
    req = db.scalars(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id)).one()
    assert (req.from_decision, req.to_decision, req.status) == (C.CONFIRM, C.NOFIX, "pending")
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER)
    db.commit()
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert it.state == D.CLOSED and it.close_reason == D.CR_CLOSED_NO_FIX and it.verdict == D.NEGATIVE
    assert not it.corrected_confirmed
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed")).one()
    assert ev.data["to"] == C.NOFIX and ev.comment == C.LABELS[C.NOFIX] + "."
    adj = C.changed_by_operator(db)[people["op"].id]
    assert adj["confirmed"] == -1 and adj["closed_no_fix"] == 1 and adj["changed"] == 1
    rc = S.rechecks_by_operator(db)[people["op"].id]
    assert rc["confirmed"] == 0 and rc["closed_no_fix"] == 1 and rc["rechecked"] == 1       # „გასწორდა“ — არა


def test_corrected_cannot_go_nofix_old_two_still_work(db, people):
    it = confirmed(db, people, "7980002")                                    # ველი „შესწორდა“ → დადასტურება
    assert keys(db, it, ok=True) == [C.RETURN] and keys(db, it, ok=False) == [C.NOFIX]
    op = login(people["op"], D.QC_OPERATOR)
    page = op.get(f"/items/{it.id}").text
    assert 'value="close_no_fix" required disabled' in page and "გავითვალისწინებთ" in page          # მიზეზით
    assert "err=" in post(op, f"/items/{it.id}/decision-change", to="close_no_fix", reason="x").headers["location"]
    assert "ok=" in post(op, f"/items/{it.id}/decision-change", reason="ხარვეზი რჩება").headers["location"]  # ძველი
    req = db.scalars(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id)).one()
    assert req.to_decision == C.RETURN
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER)
    db.commit()
    assert snapshot(db, it)[0] == D.AWAITING_FIELD


def test_returned_acknowledge_to_nofix_restores_counters(db, people):
    it = ack_item(db, people, "7980003")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ — გამოგონილი")
    assert it.return_count == 1 and keys(db, it, ok=True) == [C.CONFIRM, C.NOFIX]
    req = C.request(db, it, people["op"], D.QC_OPERATOR, "შეუძლებელია", to=C.NOFIX)
    db.commit()
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER)
    db.commit()
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert it.state == D.CLOSED and it.close_reason == D.CR_CLOSED_NO_FIX and it.return_count == 0
    assert it.field_response == D.R_ACKNOWLEDGE


def test_from_closed_no_fix_back_to_confirm_and_qcm_direct(db, people):
    it = ack_item(db, people, "7980004")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="შეუძლებელია")
    assert keys(db, it, ok=True) == [C.CONFIRM, C.RETURN]
    req, _ = C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "შეცდომით დაიხურა", to=C.CONFIRM)
    db.commit()
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert req.direct and it.close_reason == D.CR_ACKNOWLEDGED and it.corrected_confirmed
