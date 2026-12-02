# -*- coding: utf-8 -*-
"""Codex NO-GO (2026-11-20), ორი P1:
1) შიდა ტექსტი ველს არ ჟონავს: ახალ (notes_v2) მოთხოვნაზე ცარიელი surveyor_note არასოდეს იცვლება reason-ით ან QC
   მენეჯერის კომენტარით (returned_comment, ველის ისტორია); legacy (notes_v2-ის გარეშე) — ძველი წესი, მხოლოდ მასზე.
2) QC ოპერატორთან დაბრუნებულ ოქმზე QC მენეჯერს / ადმინს გადაწყვეტილების არცერთი გზა ხელახალ წარდგენამდე —
   პირდაპირი POST-იც. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcEvent, QcItem, VerdictRequest
from app.services import decision_change as C
from app.workflow import WorkflowError, apply, available_actions
from tests.test_decision_change import _do, confirmed, post
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed
from tests.conftest import inflight_return  # T-064

INTERNAL, MGR = "შიდა: მხოლოდ QC მენეჯერს", "მენეჯერის შიდა კომენტარი"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def field_page(people, iid):
    return login(people["sv"], D.SURVEYOR).get(f"/items/{iid}").text


# ── 1. გაჟონვა ──
def test_new_decision_change_without_surveyor_note_leaks_nothing(db, people):
    it = confirmed(db, people, "7960001")
    C.request(db, it, people["op"], D.QC_OPERATOR, INTERNAL, to=C.RETURN, surveyor_note="  ")
    db.commit()
    rid = C.pending(db, it.id).id
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/qc/decision-changes/{rid}/approve",
                         comment=MGR).headers["location"]
    db.expire_all()
    i = db.get(QcItem, it.id)
    assert i.state == D.AWAITING_FIELD and i.returned_comment is None
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed")).one()
    assert ev.comment and INTERNAL not in ev.comment and MGR not in ev.comment
    html = field_page(people, it.id)
    assert INTERNAL not in html and MGR not in html


def test_legacy_decision_change_keeps_old_rule(db, people):
    it = confirmed(db, people, "7960002")
    C.request(db, it, people["op"], D.QC_OPERATOR, "ძველი მოთხოვნის მიზეზი", to=C.RETURN)
    db.commit()
    req = C.pending(db, it.id)
    req.data = {k: v for k, v in (req.data or {}).items() if k != C.NOTES_V2}   # deploy-მდე შექმნილი ჩანაწერი
    db.commit()
    assert C.is_legacy(req)
    C.approve(db, req.id, people["qcm"], D.QC_MANAGER, "ok")
    db.commit()
    assert db.get(QcItem, it.id).returned_comment == "ძველი მოთხოვნის მიზეზი"


def test_new_verdict_request_approval_shows_field_only_surveyor_note(db, people):
    it = confirmed(db, people, "7960003")
    _do(db, it, people["op"], D.QC_OPERATOR, "request_verdict_change", new_verdict=D.RECOMMENDATION,
        comment=INTERNAL, surveyor_note="")
    _do(db, it, people["qcm"], D.QC_MANAGER, "approve_verdict_change", comment=MGR)
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id,
                                          QcEvent.action == "verdict_change_approved")).one()
    assert ev.comment is None
    assert db.scalars(select(VerdictRequest).where(VerdictRequest.item_id == it.id)).one().decision_comment == MGR
    html = field_page(people, it.id)
    assert INTERNAL not in html and MGR not in html


def test_legacy_verdict_request_keeps_manager_comment(db, people):
    it = confirmed(db, people, "7960004")
    db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, from_verdict=it.verdict,
                          to_verdict=D.RECOMMENDATION, comment="ძველი"))      # deploy-მდე: მოვლენაში request_id არ არის
    db.commit()
    _do(db, it, people["qcm"], D.QC_MANAGER, "approve_verdict_change", comment="ძველი წესით")
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id,
                                          QcEvent.action == "verdict_change_approved")).one()
    assert ev.comment == "ძველი წესით"


# ── 2. დაბრუნებულის bypass ──
BLOCKED = ("change_verdict", "review", "edit", "reassign", "approve_verdict_change", "reject_verdict_change",
           "qcm_submit", "qcm_stand")


def test_returned_item_locks_every_decision_path_until_resubmit(db, people):
    iid = disputed(db, people, "7960010")
    it = db.get(QcItem, iid)
    db.add(VerdictRequest(item_id=iid, requested_by_id=people["op"].id, from_verdict=it.verdict,
                          to_verdict=D.RECOMMENDATION, comment="ღია მოთხოვნა"))
    db.commit()
    inflight_return(db, it, people["qcm"], "გადაამოწმე")
    verdict, op = it.verdict, it.operator_id
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        acts = available_actions(db, it, people[who], role)
        assert not set(BLOCKED) & set(acts), (who, acts)
        for action, form in (("change_verdict", {"new_verdict": D.POSITIVE, "comment": "x"}),
                             ("review", {"marks": [D.MARK_CORRECT]}),
                             ("reassign", {"operator_id": str(people["op2"].id), "comment": "x"}),
                             ("approve_verdict_change", {"comment": "x"}),
                             ("edit", {"qc_comment": "შეცვლილი"})):
            db.refresh(it)
            with pytest.raises(WorkflowError):                          # პირდაპირი მოქმედება / POST — იბლოკება
                apply(db, it, people[who], role, action, {"version": it.version, **form})
            db.rollback()
        c = login(people[who], role)
        db.refresh(it)
        r = post(c, f"/items/{iid}/action", action="change_verdict", version=it.version,
                 new_verdict=D.POSITIVE, comment="x")
        assert "ok=" not in r.headers.get("location", "")
    db.expire_all()
    it = db.get(QcItem, iid)
    assert (it.verdict, it.operator_id, it.state) == (verdict, op, D.AWAITING_QCM)
    assert "change_verdict" not in available_actions(db, it, people["qcm"], D.QC_MANAGER)
    _do(db, it, people["op"], D.QC_OPERATOR, "operator_return_to_field", comment="გადავამოწმე")   # 2026-11-21
    acts = available_actions(db, it, people["qcm"], D.QC_MANAGER)
    assert it.state == D.AWAITING_FIELD and {"change_verdict", "review", "reassign"} <= set(acts)   # ლოკი მოიხსნა
    assert "qcm_submit" not in acts                                                         # QC მენეჯერთან — აღარ
    log = [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == iid).order_by(QcEvent.id))]
    assert log[-2:] == ["qcm_returned_to_operator", "operator_returned_to_field"]           # audit trail
