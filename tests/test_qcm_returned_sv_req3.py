# -*- coding: utf-8 -*-
"""QCM-RETURNED-SV req3 (ლუკა, 2026-12-01): ამზომველის შეცვლა ნებისმიერი გზით (ოპერატორის edit, save_review,
QC მენეჯერის set_surveyors) ოქმს ახალ ამზომველზე გადაიტანს — შემდგენი და, თუ ამზომველი სხვა გუნდიდანაა, საველე
მენეჯერიც (პირველი არჩეულის მენეჯერი). ვერ დადგინდა → ძველი რჩება + შენიშვნა. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app import scope
from app.models import AuditLog, QcEvent, QcItem, Team, TeamMember
from app.security import Ctx
from app.workflow import apply
from tests.conftest import make_item, make_user


@pytest.fixture
def teams(db, people):
    """mgr — sv, sv2; mgr2 — other."""
    for mgr, members in (("mgr", ("sv", "sv2")), ("mgr2", ("other",))):
        t = Team(name=f"გუნდი {mgr}", manager_id=people[mgr].id, kind="field", active=True)
        db.add(t)
        db.flush()
        for m in members:
            db.add(TeamMember(team_id=t.id, user_id=people[m].id))
    db.commit()


def _item(db, people, proto, state=D.AWAITING_FIELD):
    it = make_item(db, people, protocol=proto, cad=f"202.63.12.40.{proto[-3:]}.001")   # შემდგენი sv; ამზომველები sv, sv2; mgr
    it.state, it.verdict = state, D.POSITIVE
    db.commit()
    return it


def _act(db, it, user, role, action, **form):
    db.refresh(it)
    apply(db, it, user, role, action, {"version": it.version, **form})
    db.commit()
    db.refresh(it)


def _last_change(db, it):
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id.desc())).first()
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "surveyors_changed", AuditLog.entity_id == it.id)
                       .order_by(AuditLog.id.desc())).first()
    return ev.data["surveyors"], audit.detail


def _sees(db, people, who, role, it):
    return db.scalar(select(QcItem.id).where(QcItem.id == it.id, scope.item_filter(Ctx(people[who], role)))) is not None


def test_operator_edit_moves_creator_and_manager_across_teams(db, people, teams):
    it = _item(db, people, "6300001")
    assert _sees(db, people, "mgr", D.FIELD_MANAGER, it) and not _sees(db, people, "mgr2", D.FIELD_MANAGER, it)
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(people["other"].id)])
    assert it.protocol_creator_id == people["other"].id and it.field_manager_id == people["mgr2"].id
    mgrs = [(p.user_id, p.is_primary) for p in it.people if p.kind == D.P_MANAGER]
    assert mgrs == [(people["mgr2"].id, True)]                     # ძველი მენეჯერის მონაწილეობა გადავიდა, დუბლი არა
    assert not _sees(db, people, "mgr", D.FIELD_MANAGER, it) and _sees(db, people, "mgr2", D.FIELD_MANAGER, it)
    assert not _sees(db, people, "sv", D.SURVEYOR, it) and _sees(db, people, "other", D.SURVEYOR, it)
    data, audit = _last_change(db, it)
    for d in (data, audit):
        assert d["creator"] == {"before": people["sv"].id, "after": people["other"].id}
        assert d["field_manager"] == {"before": people["mgr"].id, "after": people["mgr2"].id}


def test_qcm_set_surveyors_on_closed_moves_manager(db, people, teams):
    it = _item(db, people, "6300002", D.CLOSED)
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        db.refresh(it)
        from app.workflow import available_actions
        acts = available_actions(db, it, people[who], role)
        assert "set_surveyors" in acts or "edit" in acts
    action = "set_surveyors" if "set_surveyors" in acts else "edit"
    extra = {} if action == "set_surveyors" else {"qc_comment": ""}
    _act(db, it, people["admin"], D.ADMIN, action, surveyors=[str(people["other"].id)], **extra)
    assert it.field_manager_id == people["mgr2"].id and it.state == D.CLOSED


def test_save_review_path_moves_too(db, people, teams):
    it = _item(db, people, "6300003", D.PENDING)
    it.verdict = None
    db.commit()
    _act(db, it, people["op"], D.QC_OPERATOR, "save_review", verdict=D.POSITIVE, qc_comment="",
         surveyors=[str(people["other"].id)])
    assert it.protocol_creator_id == people["other"].id and it.field_manager_id == people["mgr2"].id


def test_same_team_keeps_manager(db, people, teams):
    it = _item(db, people, "6300004")
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(people["sv2"].id)])
    assert it.field_manager_id == people["mgr"].id and it.protocol_creator_id == people["sv2"].id
    data, _ = _last_change(db, it)
    assert "field_manager" not in data and "field_manager_unresolved" not in data


def test_manager_kept_while_one_new_surveyor_is_in_his_team(db, people, teams):
    it = _item(db, people, "6300005")
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="",
         surveyors=[str(people["other"].id), str(people["sv2"].id)])
    assert it.field_manager_id == people["mgr"].id                     # sv2 ისევ mgr-ის გუნდშია
    assert it.protocol_creator_id == people["other"].id


def test_unresolved_manager_is_kept_with_a_note(db, people, teams):
    lone = make_user(db, "გუნდის გარეშე ამზომველი", D.SURVEYOR)
    db.commit()
    it = _item(db, people, "6300006")
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(lone.id)])
    assert it.field_manager_id == people["mgr"].id and it.protocol_creator_id == lone.id
    data, audit = _last_change(db, it)
    for d in (data, audit):
        assert d["field_manager_unresolved"] == {"kept": people["mgr"].id, "surveyor": lone.id}
        assert "field_manager" not in d
