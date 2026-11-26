# -*- coding: utf-8 -*-
"""T-047 — `edit_return_note`: QC-ის დაბრუნების შენიშვნის რედაქტირება ველის პასუხამდე. გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, EmailMessage, QcEvent, QcItemCode
from app.workflow import ConflictError, WorkflowError, apply, available_actions
from tests.test_negative_acknowledge import act, negative
from tests.test_workflow_2026_11 import ORIGIN, login

A = "edit_return_note"


def returned(db, people, proto, manager_required=False):
    it = negative(db, people, proto)
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    act(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="პირველი ტექსტი — გამოგონილი",
        **({"manager_required": "on"} if manager_required else {}))
    return it


def snap(it):
    return (it.state, it.verdict, it.qc_comment, it.return_count, it.field_response, it.manager_required,
            it.code_list)


def test_edit_changes_only_note_and_keeps_return_event(db, people):
    it = returned(db, people, "7970001", manager_required=True)
    before, v = snap(it), it.version
    ret = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "qc_returned"))
    ret_comment, ret_data = ret.comment, dict(ret.data)
    assert A in available_actions(db, it, people["op"], D.QC_OPERATOR)
    act(db, it, people["op"], D.QC_OPERATOR, A, comment="  ახალი ტექსტი — გამოგონილი  ")
    assert it.returned_comment == "ახალი ტექსტი — გამოგონილი" and it.version == v + 1
    assert snap(it) == before
    db.refresh(ret)
    assert ret.comment == ret_comment and ret.data == ret_data                    # ძველი მოვლენა უცვლელი
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "return_note_edited"))
    assert ev.data == {"return_event_id": ret.id, "before": {"comment": "პირველი ტექსტი — გამოგონილი"},
                       "after": {"comment": "ახალი ტექსტი — გამოგონილი"}}          # UI 9015636: data.before.comment
    assert ev.from_state == ev.to_state == D.AWAITING_FIELD
    au = db.scalar(select(AuditLog).where(AuditLog.action == "return_note_edited"))
    assert au.entity_id == it.id and au.detail["return_event_id"] == ret.id


def test_permissions(db, people):
    it = returned(db, people, "7970002")
    for u, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert A in available_actions(db, it, people[u], role), u
    for u, role in (("op2", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)):
        assert A not in available_actions(db, it, people[u], role), u
    # QC მენეჯერმა დააბრუნა → ოპერატორი ვერ არედაქტირებს (არა საკუთარი), QC მენეჯერი — კი
    it2 = negative(db, people, "7970003")
    act(db, it2, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    act(db, it2, people["qcm"], D.QC_MANAGER, "qc_return", comment="QCM-ის ტექსტი")
    assert A not in available_actions(db, it2, people["op"], D.QC_OPERATOR)
    assert A in available_actions(db, it2, people["qcm"], D.QC_MANAGER)


def test_blocked_after_field_answer(db, people):
    it = returned(db, people, "7970004")
    act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert A not in available_actions(db, it, people["op"], D.QC_OPERATOR)
    with pytest.raises(WorkflowError):
        apply(db, it, people["op"], D.QC_OPERATOR, A, {"version": it.version, "comment": "გვიან"})
    db.rollback()
    # manager_required: ამზომველმა უპასუხა, მენეჯერმა დააბრუნა → ბოლო დაბრუნებაზე პასუხი უკვე იყო
    it2 = returned(db, people, "7970005", manager_required=True)
    act(db, it2, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    act(db, it2, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment="ხელახლა")
    assert it2.state == D.AWAITING_FIELD and A not in available_actions(db, it2, people["op"], D.QC_OPERATOR)


def test_validation_and_version_conflict(db, people):
    it = returned(db, people, "7970006")
    for bad in ("", "   ", "პირველი ტექსტი — გამოგონილი", "x" * 2001):
        db.refresh(it)
        with pytest.raises(WorkflowError):
            apply(db, it, people["op"], D.QC_OPERATOR, A, {"version": it.version, "comment": bad})
        db.rollback()
    db.refresh(it)
    with pytest.raises(ConflictError):
        apply(db, it, people["op"], D.QC_OPERATOR, A, {"version": it.version - 1, "comment": "ძველი ფორმა"})
    db.rollback()
    db.refresh(it)
    assert it.returned_comment == "პირველი ტექსტი — გამოგონილი"


def test_route_sends_notification(db, people):
    it = returned(db, people, "7970007")
    c = login(people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{it.id}/action", data={"action": A, "version": str(it.version), "comment": "ახალი — ველს"},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"], r.headers.get("location")
    db.expire_all()
    m = db.scalars(select(EmailMessage).where(EmailMessage.item_id == it.id,
                                              EmailMessage.kind == "return_note_edited")).all()
    assert len(m) == 1 and m[0].to_user_id == people["mgr"].id                       # საველე მენეჯერი
    assert "ოპერატორი ერთი" not in m[0].html and "ახალი — ველს" in m[0].text        # QC ანონიმური


def legacy_returned(db, people, proto):
    it = returned(db, people, proto)                                                  # დაბრუნება — პლატფორმაში
    it.is_legacy = True                                                               # Excel-იდან იმპორტირებული ოქმი
    db.commit()
    db.refresh(it)
    return it


def test_legacy_item_platform_return_editable_repeatedly(db, people):                 # T-047b
    it = legacy_returned(db, people, "7970008")
    for u, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert A in available_actions(db, it, people[u], role), u
    assert A not in available_actions(db, it, people["op2"], D.QC_OPERATOR)          # სხვა უფლებები უცვლელი
    act(db, it, people["op"], D.QC_OPERATOR, A, comment="პირველი შესწორება")
    assert A in available_actions(db, it, people["op"], D.QC_OPERATOR)               # მეორედაც
    act(db, it, people["op"], D.QC_OPERATOR, A, comment="მეორე შესწორება")
    assert it.returned_comment == "მეორე შესწორება"
    evs = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "return_note_edited")
                     .order_by(QcEvent.id)).all()
    assert [e.data["before"]["comment"] for e in evs] == ["პირველი ტექსტი — გამოგონილი", "პირველი შესწორება"]


def test_legacy_item_imported_text_stays_protected(db, people):                      # 🔐 Excel-ის ტექსტი
    roles = (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN))
    # (ა) ტექსტი დაბრუნების შემდეგ სხვა გზით შეიცვალა (იმპორტი მოვლენის გარეშე) — დამთხვევა აღარ არის
    a = legacy_returned(db, people, "7970009")
    a.returned_comment = "Excel-ის ძველი ტექსტი"
    db.commit()
    # (ბ) დაბრუნების შემდეგ იმპორტის მოვლენა — ტექსტი იგივეა, მაგრამ წარმომავლობა გაწყვეტილია
    b = legacy_returned(db, people, "7970010")
    db.add(QcEvent(item_id=b.id, action="legacy_note", comment="იმპორტი"))
    db.commit()
    # (გ) „დაბრუნება“ თავად იმპორტირებულია (import_run) — პლატფორმის მოვლენა არ არის
    c = legacy_returned(db, people, "7970011")
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == c.id, QcEvent.action == "qc_returned"))
    ev.data = {**(ev.data or {}), "import_run": 1}
    db.commit()
    for it in (a, b, c):
        db.refresh(it)
        for u, role in roles:
            assert A not in available_actions(db, it, people[u], role), (it.protocol_number, u)
        with pytest.raises(WorkflowError):
            apply(db, it, people["admin"], D.ADMIN, A, {"version": it.version, "comment": "ცდა"})
        db.rollback()
