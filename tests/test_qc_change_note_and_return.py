# -*- coding: utf-8 -*-
"""2026-11-20: (A) სტატუსის / გადაწყვეტილების შეცვლის მოთხოვნა — ორი ტექსტი: QC მენეჯერისთვის (შიდა) და
ამზომველისთვის (ველს — მხოლოდ დამტკიცების შემდეგ); (B) „არ დათანხმებული“ ოქმის QC ოპერატორთან დაბრუნება —
მხოლოდ QC მენეჯერი, იმავე (აქტიურ) ოპერატორთან, ერთი აქტიური დავალება, badge მიმდინარე მდგომარეობით, ძველი
არ დათანხმებულები უცვლელი, სხვა ოპერატორს წვდომა არა. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import AuditLog, QcEvent, QcItem
from app.security import Ctx
from app.services import decision_change as C
from app.services import operator_return as OR
from app.workflow import WorkflowError, apply, available_actions
from tests.test_decision_change import _do, returned_item
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed
from tests.conftest import inflight_return  # T-064

QCM_TXT, SV_TXT = "შიდა: ოპერატორის ახსნა მენეჯერს", "ამზომველს: ფოტო საჭირო აღარ არის"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def field_texts(c, iid):
    return c.get(f"/items/{iid}").text


# ── A ──────────────────────────────────────────────────────────────────────
def test_verdict_request_two_notes_surveyor_sees_only_after_approval(db, people):
    it = returned_item(db, people, "7950001")                          # AWAITING_QC, ველზე გაგზავნილი
    _do(db, it, people["op"], D.QC_OPERATOR, "request_verdict_change", new_verdict=D.RECOMMENDATION,
        comment=QCM_TXT, surveyor_note=SV_TXT)
    with login(people["sv"], D.SURVEYOR) as c:
        t = field_texts(c, it.id)
        assert QCM_TXT not in t and SV_TXT not in t                    # განხილვამდე — არცერთი
    _do(db, it, people["qcm"], D.QC_MANAGER, "approve_verdict_change", comment="მენეჯერის შიდა კომენტარი")
    assert it.verdict == D.RECOMMENDATION
    with login(people["sv"], D.SURVEYOR) as c:
        t = field_texts(c, it.id)
        assert SV_TXT in t and QCM_TXT not in t and "მენეჯერის შიდა კომენტარი" not in t
    au = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == it.id))]
    assert "verdict_change_requested" in au and "approve_verdict_change" in au


def test_decision_change_two_notes(db, people):
    it = returned_item(db, people, "7950002")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    req = C.request(db, it, people["op"], D.QC_OPERATOR, QCM_TXT, to=C.RETURN, surveyor_note=SV_TXT)
    db.commit()
    with login(people["sv"], D.SURVEYOR) as c:
        assert QCM_TXT not in field_texts(c, it.id) and SV_TXT not in field_texts(c, it.id)
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER, "ok")
    db.commit()
    db.refresh(it)
    assert it.state == D.AWAITING_FIELD and it.returned_comment == SV_TXT      # ველს — ამზომველის ტექსტი
    with login(people["sv"], D.SURVEYOR) as c:
        t = field_texts(c, it.id)
        assert SV_TXT in t and QCM_TXT not in t


def test_field_manager_cannot_request(db, people):
    it = returned_item(db, people, "7950003")
    assert "request_verdict_change" not in available_actions(db, it, people["mgr"], D.FIELD_MANAGER)
    with pytest.raises(C.DecisionChangeError):
        C.request(db, it, people["mgr"], D.FIELD_MANAGER, "x")


# ── B ──────────────────────────────────────────────────────────────────────
def test_return_to_operator_full_cycle(db, people):
    iid = disputed(db, people, "7950010")
    old = disputed(db, people, "7950011")                              # ძველი არ დათანხმებული — სანახავად რჩება
    it = db.get(QcItem, iid)
    op, qcm = people["op"], people["qcm"]
    # T-064: მოქმედება მოხსნილია — არც QC მენეჯერს, არც ადმინს; route → 403. ოპერატორის ნაკადი in-flight-ზე — უცვლელი
    assert "qcm_return_to_operator" not in available_actions(db, it, qcm, D.QC_MANAGER)
    assert "qcm_return_to_operator" not in available_actions(db, it, people["admin"], D.ADMIN)
    with login(qcm, D.QC_MANAGER) as c:
        r = c.post(f"/items/{iid}/action", data={"action": "qcm_return_to_operator", "version": it.version,
                                                 "comment": "x"}, headers={"origin": "http://testserver"},
                   follow_redirects=False)
        assert r.status_code == 403
    inflight_return(db, it, qcm, "გადაამოწმე კოდი")                    # ძველი (in-flight) დაბრუნება
    assert it.state == D.AWAITING_QCM and it.operator_id == op.id     # იგივე ოპერატორი, იგივე მდგომარეობა
    assert OR.returned_count(db, Ctx(op, D.QC_OPERATOR)) == 1
    assert OR.returned_count(db, Ctx(op, D.QC_OPERATOR)) == 1          # განმეორებით წაკითხვა — არ ორმაგდება
    assert not OR.is_returned(db, db.get(QcItem, old))
    # განმეორებითი დაბრუნება — დაბლოკილი; QC მენეჯერის გადაწყვეტილება — ოპერატორის დასრულებამდე დაბლოკილი
    acts = available_actions(db, it, qcm, D.QC_MANAGER)
    assert "qcm_return_to_operator" not in acts and "qcm_submit" not in acts
    # ოპერატორი: edit + resubmit; სხვა ოპერატორი — არაფერი
    oa = available_actions(db, it, op, D.QC_OPERATOR)
    assert "edit" in oa and "operator_return_to_field" in oa
    assert "operator_return_to_field" not in available_actions(db, it, people["op2"], D.QC_OPERATOR)
    with login(people["op2"], D.QC_OPERATOR) as c:
        assert c.get(f"/items/{iid}").status_code in (403, 404)
    with login(op, D.QC_OPERATOR) as c:
        assert c.get("/api/qc/returned-to-operator/count").json() == {"returned": 1}
        r = c.get("/qc/disagreements?sub=returned")
        assert f"/items/{iid}" in r.text and f"/items/{old}" not in r.text
        assert "გადაამოწმე კოდი" in c.get(f"/items/{iid}").text      # დაბრუნების მიზეზი ოპერატორს უჩანს
    with login(people["sv"], D.SURVEYOR) as c:
        assert "გადაამოწმე კოდი" not in c.get(f"/items/{iid}").text  # ველს — არა (შიდა მოვლენა)
    _do(db, it, op, D.QC_OPERATOR, "operator_return_to_field", comment="კოდი გავასწორე")   # 2026-11-21 — ველზე
    assert OR.returned_count(db, Ctx(op, D.QC_OPERATOR)) == 0 and not OR.is_returned(db, it)
    assert it.state == D.AWAITING_FIELD and "qcm_submit" not in available_actions(db, it, qcm, D.QC_MANAGER)
    acts_log = [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == iid).order_by(QcEvent.id))]
    assert acts_log[-2:] == [OR.RETURN_EV, OR.RETURN_FIELD_EV]
    au = {a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == iid))}
    assert {OR.RETURN_EV, OR.RETURN_FIELD_EV} <= au


def test_inactive_operator_blocks_return_without_reassign(db, people):
    iid = disputed(db, people, "7950020")
    it = db.get(QcItem, iid)
    people["op"].active = False
    db.commit()
    assert "qcm_return_to_operator" not in available_actions(db, it, people["qcm"], D.QC_MANAGER)
    with pytest.raises(WorkflowError):
        apply(db, it, people["qcm"], D.QC_MANAGER, "qcm_return_to_operator", {"version": it.version, "comment": "x"})
    db.rollback()
    assert db.get(QcItem, iid).operator_id == people["op"].id         # სხვაზე არ გადანაწილდა


def test_return_to_operator_action_removed(db, people):
    """T-064: qcm_return_to_operator აღარ არსებობს — პირდაპირი apply-ითაც უარი, მოვლენა არ იწერება."""
    iid = disputed(db, people, "7950030")
    it = db.get(QcItem, iid)
    with pytest.raises(WorkflowError):
        apply(db, it, people["qcm"], D.QC_MANAGER, "qcm_return_to_operator", {"version": it.version, "comment": "x"})
    db.rollback()
    assert db.scalars(select(QcEvent).where(QcEvent.item_id == iid, QcEvent.action == OR.RETURN_EV)).all() == []
