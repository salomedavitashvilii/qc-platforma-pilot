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
        assert d["field_manager_unresolved"] == {"kept": people["mgr"].id, "surveyor": lone.id, "reason": "no_team"}
        assert "field_manager" not in d


# ── Codex NO-GO c0c79d7 ──────────────────────────────────────────────────────────────────────────────────────
def test_namesakes_in_two_teams_get_their_own_manager(db, people, teams):
    """P1: ორი თანამოსახელე (ერთი name_key) სხვადასხვა გუნდში — მენეჯერი არჩეული user id-ის წევრობიდან."""
    a = make_user(db, "გიორგი თანამოსახელე", D.SURVEYOR)
    b = make_user(db, "გიორგი თანამოსახელე", D.SURVEYOR)
    assert a.name_key == b.name_key
    t1 = db.scalar(select(Team).where(Team.manager_id == people["mgr"].id))
    t2 = db.scalar(select(Team).where(Team.manager_id == people["mgr2"].id))
    db.add_all([TeamMember(team_id=t2.id, user_id=a.id), TeamMember(team_id=t1.id, user_id=b.id)])
    db.commit()
    it = _item(db, people, "6300007")                                      # mgr-ის ოქმი
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(a.id)])
    assert it.field_manager_id == people["mgr2"].id                        # a — mgr2-ის გუნდში
    assert _sees(db, people, "mgr2", D.FIELD_MANAGER, it) and not _sees(db, people, "mgr", D.FIELD_MANAGER, it)
    it2 = _item(db, people, "6300008")
    _act(db, it2, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(b.id)])
    assert it2.field_manager_id == people["mgr"].id                        # b — mgr-ის გუნდში: უცვლელი
    assert _sees(db, people, "mgr", D.FIELD_MANAGER, it2) and not _sees(db, people, "mgr2", D.FIELD_MANAGER, it2)


def test_ambiguous_membership_keeps_manager(db, people, teams):
    """P1: ამზომველი ორი აქტიური გუნდის წევრია → მენეჯერი არ იცვლება + unresolved (ambiguous)."""
    t2 = db.scalar(select(Team).where(Team.manager_id == people["mgr2"].id))
    m3 = make_user(db, "მესამე მენეჯერი", D.FIELD_MANAGER)
    t3 = Team(name="მესამე გუნდი", manager_id=m3.id, kind="field", active=True)
    db.add(t3)
    db.flush()
    both = make_user(db, "ორი გუნდის ამზომველი", D.SURVEYOR)
    db.add_all([TeamMember(team_id=t2.id, user_id=both.id), TeamMember(team_id=t3.id, user_id=both.id)])
    db.commit()
    it = _item(db, people, "6300009")
    _act(db, it, people["op"], D.QC_OPERATOR, "edit", qc_comment="", surveyors=[str(both.id)])
    assert it.field_manager_id == people["mgr"].id
    data, audit = _last_change(db, it)
    for d in (data, audit):
        assert d["field_manager_unresolved"]["reason"] == "ambiguous" and "field_manager" not in d


@pytest.mark.parametrize("extra", ["comment", "file"])
def test_archive_set_surveyors_rejects_comment_and_file(db, people, teams, monkeypatch, extra):
    """P2: არქივზე set_surveyors — მხოლოდ ამზომველები; კომენტარი / ფაილი → უარი, არაფერი არ იწერება."""
    from app import workflow
    from app.models import Attachment
    from tests.test_concurrency import ORIGIN, PNG, client
    monkeypatch.setattr(workflow, "UPLOADS_ENABLED", True)
    it = _item(db, people, "6300010", D.ARCHIVED)
    before = ([p.user_id for p in it.surveyors], it.version, it.qc_comment)
    n_ev = len(db.scalars(select(QcEvent).where(QcEvent.item_id == it.id)).all())
    data = {"action": "set_surveyors", "version": str(it.version), "surveyors_present": "1",
            "surveyors": str(people["other"].id)}
    kw = {}
    if extra == "comment":
        data["comment"] = "არ უნდა ჩაიწეროს"
    else:
        kw["files"] = [("files", ("a.png", PNG, "image/png"))]
    r = client(people["admin"], D.ADMIN).post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                                              data=data, **kw)
    assert r.status_code in (303, 302, 400) and "ok=" not in r.headers.get("location", "")
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert ([p.user_id for p in it.surveyors], it.version, it.qc_comment) == before
    assert len(db.scalars(select(QcEvent).where(QcEvent.item_id == it.id)).all()) == n_ev
    assert not db.scalars(select(Attachment).where(Attachment.item_id == it.id)).all()
    # იგივე მხოლოდ ამზომველებით — გადის
    data.pop("comment", None)
    r = client(people["admin"], D.ADMIN).post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                                              data=data)
    assert "ok=" in r.headers["location"]


# ── Codex NO-GO 3a98470: _assign_unresolved — მენეჯერი user id-ით ─────────────────────────────────────────
@pytest.mark.parametrize("who,role,action", [("op", D.QC_OPERATOR, "save_review"), ("op", D.QC_OPERATOR, "edit"),
                                             ("admin", D.ADMIN, "set_surveyors"), ("admin", D.ADMIN, "edit")])
def test_unresolved_sporadic_namesake_from_other_team_is_not_assigned(db, people, teams, who, role, action):
    """უპატრონო unresolved სპორადული ოქმი; არჩეულ ამზომველს გუნდი არ აქვს, მისი თანამოსახელე mgr2-ის გუნდშია →
    უცხო მენეჯერი არც owner-შია (field_manager_id), არც participant-ში; mgr2 ოქმს ვერ ხედავს; data — მიზეზი."""
    from tests.test_sporadic_unresolved_surveyor import _unresolved_item
    lone = make_user(db, "ნიკა ორეული", D.SURVEYOR)
    twin = make_user(db, "ნიკა ორეული", D.SURVEYOR)
    assert lone.name_key == twin.name_key
    t2 = db.scalar(select(Team).where(Team.manager_id == people["mgr2"].id))
    db.add(TeamMember(team_id=t2.id, user_id=twin.id))
    db.commit()
    it = _unresolved_item(db, people, "6300011")
    if action != "save_review":                    # set_surveyors — არქივზე (იქ edit არ არის), edit — ველზე
        it.state, it.verdict = (D.ARCHIVED if action == "set_surveyors" else D.AWAITING_FIELD), D.POSITIVE
        db.commit()
    form = {"surveyors": [str(lone.id)]}
    if action == "save_review":
        form.update(verdict=D.POSITIVE, qc_comment="")
    elif action == "edit":
        form.update(qc_comment="")
    _act(db, it, people[who], role, action, **form)
    assert it.field_manager_id is None
    assert not [p for p in it.people if p.kind == D.P_MANAGER]
    assert not _sees(db, people, "mgr2", D.FIELD_MANAGER, it) and _sees(db, people, "op", D.QC_OPERATOR, it)
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "surveyor_assigned")).first()
    assert ev is not None and ev.data["manager_unresolved"] == "no_team"
