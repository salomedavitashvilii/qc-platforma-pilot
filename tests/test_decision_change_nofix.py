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


# ── Codex blocker (2026-11-19): მიგრაციამდე — ორივე მიმართულება დაცულია ──
def test_before_migration_both_directions_blocked_with_clear_reason(db, people, monkeypatch):
    monkeypatch.setattr(C, "nofix_supported", lambda db: False)
    a = ack_item(db, people, "7980011")
    _do(db, a, people["op"], D.QC_OPERATOR, "qc_confirm")                  # → nofix — ვარიანტი გამორთული
    assert keys(db, a, ok=False) == [C.NOFIX] and keys(db, a, ok=True) == [C.RETURN]
    with pytest.raises(C.DecisionChangeError, match="ბაზის განახლება"):
        C.request(db, a, people["op"], D.QC_OPERATOR, "x", to=C.NOFIX)
    db.rollback()
    b = ack_item(db, people, "7980012")
    _do(db, b, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="შეუძლებელია")   # nofix → confirm / return
    ev, dec = C.last_decision(db, b.id)
    assert dec == C.NOFIX and "ბაზის განახლება" in C.blocked_reason(db, b, ev, dec)
    assert C.can_request(db, b, people["op"], D.QC_OPERATOR) is False
    assert C.can_change_directly(db, b, people["qcm"], D.QC_MANAGER) is False
    for to in (C.CONFIRM, C.RETURN):
        with pytest.raises(C.DecisionChangeError, match="ბაზის განახლება"):
            C.request(db, b, people["op"], D.QC_OPERATOR, "x", to=to)
        db.rollback()
        with pytest.raises(C.DecisionChangeError, match="ბაზის განახლება"):
            C.change_directly(db, b, people["qcm"], D.QC_MANAGER, "x", to=to)
        db.rollback()
    op = login(people["op"], D.QC_OPERATOR)
    r = post(op, f"/items/{b.id}/decision-change", to=C.CONFIRM, reason="x")
    assert "err=" in r.headers["location"] and "უკვე" not in r.headers["location"]       # არა „უკვე არსებობს“
    assert login(people["qcm"], D.QC_MANAGER).post(
        f"/items/{b.id}/decision-change/direct", data={"to": C.RETURN, "reason": "x"},
        headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303   # 500 არა
    assert db.scalars(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == b.id)).all() == []


def test_after_migration_nofix_to_return_by_operator_request(db, people):
    it = ack_item(db, people, "7980013")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="შეუძლებელია")
    req = C.request(db, it, people["op"], D.QC_OPERATOR, "მაინც გასასწორებელია", to=C.RETURN)
    db.commit()
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER)
    db.commit()
    assert snapshot(db, it)[0] == D.AWAITING_FIELD and (req.from_decision, req.to_decision) == (C.NOFIX, C.RETURN)


def test_check_violation_maps_to_readiness_message():
    class E(Exception):
        orig = 'new row violates check constraint "ck_decision_change_values"'
    assert "ბაზის განახლება" in str(C._insert_failed(E()))
    class U(Exception):
        orig = 'duplicate key value violates unique constraint "uq_decision_change_pending"'
    assert "უკვე" in str(C._insert_failed(U()))


# ── რეკომენდაცია / „გავითვალისწინებთ“: „დადასტურება“ = „გათვალისწინებულია“ (2026-11-19) ──
def test_confirm_label_follows_real_verdict(db, people):
    rec = make_item(db, people, protocol="7980021")
    _do(db, rec, people["op"], D.QC_OPERATOR, "send", verdict=D.RECOMMENDATION, qc_comment="რჩევა — გამოგონილი")
    _do(db, rec, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    _do(db, rec, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ — გამოგონილი")
    ctx_page = login(people["op"], D.QC_OPERATOR).get(f"/items/{rec.id}")
    dc = ctx_page.context["decision_change"]
    assert dc["decision_label"] == C.LABELS[C.RETURN] and dc["target_label"] == C.ACK_CONFIRM_LABEL
    assert any(t["key"] == C.CONFIRM and t["label"] == C.ACK_CONFIRM_LABEL for t in dc["targets"])
    assert C.ACK_CONFIRM_LABEL in ctx_page.text and "გასწორდა — დადასტურება" not in ctx_page.text
    req = C.request(db, rec, people["op"], D.QC_OPERATOR, "მიღებულია", to=C.CONFIRM)
    db.commit()
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER)
    db.commit()
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == rec.id, QcEvent.action == "decision_changed")).one()
    assert ev.comment == C.ACK_CANCELLED_TEXT                                       # ველის შეტყობინება
    assert db.get(QcItem, rec.id).close_reason == D.CR_ACKNOWLEDGED                 # ბიზნეს-ლოგიკა — უცვლელი
    neg = confirmed(db, people, "7980022")                                           # უარყოფითი + „შესწორდა“
    d2 = login(people["op"], D.QC_OPERATOR).get(f"/items/{neg.id}").context["decision_change"]
    assert d2["decision_label"] == C.LABELS[C.CONFIRM]                               # „გასწორდა — დადასტურება“
