# -*- coding: utf-8 -*-
"""P1 data integrity (2026-11-20): ამზომველების ცვლილება აღარ არის უკვალო — edited / sent მოვლენაში და AuditLog-ში
BEFORE / AFTER (user_id, სახელი, კავშირი); დაუკავშირებელი სახელი ჩანაცვლებისას ისტორიაში რჩება, უბრალო
რედაქტირებაზე — ხელუხლებელია; მიბმა / ჩანაცვლება / ორი ამზომველი — როგორც აქამდე. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, ItemPerson, QcEvent
from app.workflow import WorkflowError
from tests.conftest import make_item
from tests.test_decision_change import _do

RAW = "Unlinked Raw Surveyor"


def with_raw(db, people, proto, linked=("sv",)):
    it = make_item(db, people, protocol=proto, surveyors=linked) if linked else make_item(db, people, protocol=proto)
    if not linked:
        it.people = [p for p in it.people if p.kind != D.P_SURVEYOR]
    it.people.append(ItemPerson(kind=D.P_SURVEYOR, user_id=None, name=RAW, position=5, source="legacy"))
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    return it


def names(db, it):
    return sorted(((p.user_id, p.name) for p in db.scalars(select(ItemPerson).where(
        ItemPerson.item_id == it.id, ItemPerson.kind == D.P_SURVEYOR))), key=lambda t: (t[0] or 0, t[1] or ""))


def last(db, it, action):
    return db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == action)
                      .order_by(QcEvent.id.desc())).first()


def audits(db, it):
    return db.scalars(select(AuditLog).where(AuditLog.entity_id == it.id, AuditLog.action == "surveyors_changed")).all()


def test_plain_edit_keeps_unlinked_name_and_logs_nothing(db, people):
    it = with_raw(db, people, "6108001")
    _do(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="ახალი", surveyors=[str(people["sv"].id)])
    assert (None, RAW) in names(db, it)                                     # ჩუმად აღარ იშლება
    assert "surveyors" not in (last(db, it, "edited").data or {}) and not audits(db, it)


def test_replacing_unlinked_name_is_recorded_before_after(db, people):
    it = with_raw(db, people, "6108002", linked=None)
    _do(db, it, people["qcm"], D.QC_MANAGER, "edit", qc_comment="x", surveyors=[str(people["sv2"].id)])
    assert names(db, it) == [(people["sv2"].id, None)]                       # არასწორი/ნედლი — აქტიურ კავშირში არა
    ch = last(db, it, "edited").data["surveyors"]
    assert [(x["user_id"], x["name"], x["linked"]) for x in ch["before"]] == [(None, RAW, False)]
    assert [(x["user_id"], x["name"], x["linked"]) for x in ch["after"]] == \
        [(people["sv2"].id, people["sv2"].full_name, True)]
    assert ch["removed_unlinked"] == [RAW]
    (a,) = audits(db, it)
    assert a.actor_id == people["qcm"].id and a.at is not None and a.detail["role"] == D.QC_MANAGER
    assert a.detail["before"] == ch["before"] and a.detail["after"] == ch["after"]


def test_link_replace_and_two_surveyors_still_work_and_are_logged(db, people):
    it = make_item(db, people, protocol="6108003", surveyors=("sv",))
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    _do(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="x",
        surveyors=[str(people["sv"].id), str(people["sv2"].id)])                  # დამატება — ორი
    assert names(db, it) == sorted([(people["sv"].id, None), (people["sv2"].id, None)])
    _do(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="x", surveyors=[str(people["sv2"].id)])   # მოხსნა
    assert names(db, it) == [(people["sv2"].id, None)]
    ch = last(db, it, "edited").data["surveyors"]
    assert {x["user_id"] for x in ch["before"]} == {people["sv"].id, people["sv2"].id}
    assert [x["is_primary"] for x in ch["after"]] == [True]
    assert len(audits(db, it)) == 2
    with pytest.raises(WorkflowError):                                            # მინიმუმ ერთი — უცვლელი წესი
        _do(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="x", surveyors=[])
    db.rollback()


def test_send_with_surveyors_records_change(db, people):
    it = make_item(db, people, protocol="6108004", surveyors=("sv",))
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x",
        surveyors=[str(people["sv2"].id)])
    ch = last(db, it, "sent").data["surveyors"]
    assert [x["user_id"] for x in ch["before"]] == [people["sv"].id]
    assert [x["user_id"] for x in ch["after"]] == [people["sv2"].id] and len(audits(db, it)) == 1
