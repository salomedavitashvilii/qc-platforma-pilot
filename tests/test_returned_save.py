"""უკან მობრუნებული ოქმი (AWAITING_QC): „შენახვა“ — შუალედური სამუშაო, გადამოწმების დასრულების გარეშე (2026-11-25).
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import QcEvent, QcItem
from app.workflow import WorkflowError, apply, available_actions, returned_draft
from conftest import make_item


def _returned(db, people):
    it = make_item(db, people, surveyors=("sv",))
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE,
                                                         "qc_comment": "გასასწორებელია"})
    db.commit()
    it = db.get(QcItem, it.id)
    apply(db, it, people["sv"], D.SURVEYOR, "field_respond", {"version": it.version, "response": D.R_CORRECTED,
                                                               "comment": "შესწორდა"})
    db.commit()
    it = db.get(QcItem, it.id)
    assert it.state == D.AWAITING_QC
    return it


def _client(people, who, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people[who].id, "role": role},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    return c


def _snap(db, it):
    db.expire_all()
    it = db.get(QcItem, it.id)
    return (it.state, it.field_response, it.field_comment, it.verdict, it.qc_comment, it.returned_comment,
            it.manager_required, it.corrected_confirmed, it.return_count, it.draft_saved_at, it.close_reason)


def test_save_keeps_state_and_restores_on_reopen(db, people):
    it = _returned(db, people)
    before = _snap(db, it)
    events_before = [(e.id, e.action, e.comment) for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id))]
    c = _client(people, "op", D.QC_OPERATOR)
    html = c.get(f"/items/{it.id}").text
    assert 'name="action" value="save_returned"' in html
    v = db.get(QcItem, it.id).version
    r = c.post(f"/items/{it.id}/action", data={"version": v, "action": "save_returned", "comment": "ჯერ ვამოწმებ",
                                              "manager_required": "on"},
               headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/items/{it.id}")
    assert _snap(db, it) == before                                        # სტატუსი / ველის პასუხი / ველები — უცვლელი
    evs = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id)).all()
    assert [(e.id, e.action, e.comment) for e in evs[:-1]] == events_before      # არსებული ისტორია — უცვლელი
    assert evs[-1].action == "review_saved" and evs[-1].from_state == evs[-1].to_state == D.AWAITING_QC
    assert evs[-1].comment is None
    html = c.get(f"/items/{it.id}").text                                  # ხელახლა გახსნა → აღდგება
    assert ">ჯერ ვამოწმებ</textarea>" in html
    assert 'name="manager_required" value="on" checked' in html
    # მეორე შენახვა — ბოლო ვერსია
    v = db.get(QcItem, it.id).version
    c.post(f"/items/{it.id}/action", data={"version": v, "action": "save_returned", "comment": "განახლებული"},
           headers={"origin": "http://testserver"}, follow_redirects=False)
    assert returned_draft(db, db.get(QcItem, it.id)) == {"comment": "განახლებული", "manager_required": False,
                                                         "notify": False}


def test_field_does_not_see_saved_draft(db, people):
    it = _returned(db, people)
    apply(db, it, people["op"], D.QC_OPERATOR, "save_returned", {"version": it.version, "comment": "შიდა შენიშვნა"})
    db.commit()
    html = _client(people, "sv", D.SURVEYOR).get(f"/items/{it.id}").text
    assert "შიდა შენიშვნა" not in html and D.EVENT_LABELS["review_saved"] not in html


def test_final_decision_after_save_and_draft_not_reused_next_cycle(db, people):
    it = _returned(db, people)
    apply(db, it, people["op"], D.QC_OPERATOR, "save_returned", {"version": it.version, "comment": "ძველი დრაფტი"})
    db.commit()
    it = db.get(QcItem, it.id)
    apply(db, it, people["op"], D.QC_OPERATOR, "qc_return", {"version": it.version, "comment": "ისევ გასასწორებელია"})
    db.commit()
    it = db.get(QcItem, it.id)
    assert it.state == D.AWAITING_FIELD
    apply(db, it, people["sv"], D.SURVEYOR, "field_respond", {"version": it.version, "response": D.R_CORRECTED,
                                                               "comment": "ახლა შესწორდა"})
    db.commit()
    it = db.get(QcItem, it.id)
    assert it.state == D.AWAITING_QC and returned_draft(db, it) is None   # ახალი ციკლი — წინა დრაფტი არ აღდგება


def test_permissions_unchanged(db, people):
    it = _returned(db, people)
    assert "save_returned" in available_actions(db, it, people["op"], D.QC_OPERATOR)
    for who, role in (("op2", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)):
        assert "save_returned" not in available_actions(db, it, people[who], role)
        with pytest.raises(WorkflowError):
            apply(db, it, people[who], role, "save_returned", {"version": it.version, "comment": "x"})
        db.rollback()
        it = db.get(QcItem, it.id)
    pending = make_item(db, people, protocol="6100002", surveyors=("sv",))
    assert "save_returned" not in available_actions(db, pending, people["op"], D.QC_OPERATOR)
