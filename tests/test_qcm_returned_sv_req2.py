# -*- coding: utf-8 -*-
"""QCM-RETURNED-SV req2 (ლუკა, 2026-12-01). მხოლოდ გამოგონილი მონაცემი.
1) QC მენეჯერი / ადმინი ამზომველს ცვლის ნებისმიერ მდგომარეობაში (მოლოდინი, დახურული, არქივი), მიზეზის გარეშე; ოქმი
   ძველი ამზომველიდან ახალზე გადადის (შემდგენიც) — ხილვადობა, KPI-ის ამზომველის ფილტრი; ისტორიასა და audit-ში BEFORE / AFTER.
2) „არ ვეთანხმები“ QC მენეჯერს ჩანს მხოლოდ პასუხამდე; ოპერატორთან დაბრუნების / დახურვის შემდეგ — აღარ, სანამ ახალი
   ჩართულობა არ მოვა (ახალი დავა, არააქტიური ოპერატორი). ქვეჩანართი „ოპერატორთან“ QC მენეჯერს აღარ აქვს."""
import pytest
from sqlalchemy import select

from app import domain as D
from app import scope
from app.models import AuditLog, QcEvent, QcItem
from app.security import Ctx
from app.services import stats as S
from app.workflow import apply, available_actions
from tests.conftest import make_item
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_qcm_returned_queue_and_surveyors import page, two  # noqa: F401  (fixture)
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

QCMS = [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)]


def _item(db, people, proto, state):
    it = make_item(db, people, protocol=proto, cad=f"202.62.12.40.{proto[-3:]}.001")    # შემდგენი sv; ამზომველები sv, sv2
    it.state = state
    db.commit()
    return it


def _change(db, it, user, role, ids):
    """QC მენეჯერის / ადმინის გზა: „ამზომველების შეცვლა“, ან (სადაც ის არის) „რედაქტირება“ ამზომველებით."""
    db.refresh(it)
    acts = available_actions(db, it, user, role)
    assert "set_surveyors" in acts or "edit" in acts, acts
    form = {"version": it.version, "surveyors": [str(i) for i in ids]}
    if "set_surveyors" in acts:
        apply(db, it, user, role, "set_surveyors", form)
    else:
        apply(db, it, user, role, "edit", {**form, "qc_comment": it.qc_comment or "ტესტის კომენტარი"})
    db.commit()
    db.refresh(it)


def _visible_to(db, people, who, role, item_id):
    return db.scalar(select(QcItem.id).where(QcItem.id == item_id, scope.item_filter(Ctx(people[who], role)))) is not None


@pytest.mark.parametrize("who,role", QCMS)
@pytest.mark.parametrize("state", [D.PENDING, D.AWAITING_FIELD, D.CLOSED, D.ARCHIVED])
def test_qcm_can_change_surveyors_in_any_state(db, people, who, role, state):
    it = _item(db, people, "6200001", state)
    _change(db, it, people[who], role, [people["other"].id])
    assert [p.user_id for p in it.surveyors] == [people["other"].id] and it.state == state


def test_archived_offers_only_the_surveyor_change(db, people):
    it = _item(db, people, "6200002", D.ARCHIVED)
    for who, role in QCMS:
        assert available_actions(db, it, people[who], role) == ["set_surveyors"]
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert available_actions(db, it, people[who], role) == []


def test_item_moves_to_the_new_surveyor(db, people):
    it = _item(db, people, "6200003", D.CLOSED)
    assert it.protocol_creator_id == people["sv"].id
    assert _visible_to(db, people, "sv", D.SURVEYOR, it.id) and not _visible_to(db, people, "other", D.SURVEYOR, it.id)
    _change(db, it, people["qcm"], D.QC_MANAGER, [people["other"].id])
    assert it.protocol_creator_id == people["other"].id
    assert not _visible_to(db, people, "sv", D.SURVEYOR, it.id) and not _visible_to(db, people, "sv2", D.SURVEYOR, it.id)
    assert _visible_to(db, people, "other", D.SURVEYOR, it.id)
    admin = Ctx(people["admin"], D.ADMIN)

    def by(sid):                                                          # KPI / სტატისტიკის ამზომველის ფილტრი
        return db.scalar(select(QcItem.id).where(QcItem.id == it.id,
                                                 *S.conditions(admin, {"surveyor": str(sid)}, checked_only=False)))
    assert by(people["other"].id) == it.id and by(people["sv"].id) is None
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id.desc())).first()
    assert ev.data["surveyors"]["creator"] == {"before": people["sv"].id, "after": people["other"].id}
    audit = db.scalars(select(AuditLog).where(AuditLog.action == "surveyors_changed").order_by(AuditLog.id)).all()[-1]
    assert audit.detail["creator"] == {"before": people["sv"].id, "after": people["other"].id}


def test_creator_kept_when_still_a_surveyor(db, people):
    it = _item(db, people, "6200004", D.CLOSED)
    _change(db, it, people["qcm"], D.QC_MANAGER, [people["sv"].id, people["other"].id])
    assert it.protocol_creator_id == people["sv"].id


def test_qcm_queue_only_until_answered(db, people, two):
    _, b = two                                                            # a — ოპერატორთან დაბრუნებული, b — გადასაწყვეტი
    for who, role in QCMS:
        html = page(people, who, role)
        assert listed(html, "7970002") and not listed(html, "7970001")
    _do(db, db.get(QcItem, b), people["qcm"], D.QC_MANAGER, "qcm_stand", comment="რჩება")    # პასუხი → აღარ ჩანს
    assert not listed(page(people, "qcm", D.QC_MANAGER), "7970002")
    assert login(people["qcm"], D.QC_MANAGER).get(f"/items/{b}").status_code == 200        # ოქმის გვერდი რჩება


def test_new_involvement_brings_it_back(db, people, two):
    a, _ = two
    assert not listed(page(people, "qcm", D.QC_MANAGER), "7970001")
    db.add(QcEvent(item_id=a, actor_id=people["mgr"].id, actor_role=D.FIELD_MANAGER, action="field_disagree_confirmed",
                   from_state=D.AWAITING_FIELD, to_state=D.AWAITING_QCM))          # ახალი „არ ვეთანხმები“ (ხელახლა შემოვიდა)
    db.commit()
    assert listed(page(people, "qcm", D.QC_MANAGER), "7970001")


def test_inactive_operator_brings_it_back_without_operator_tag(db, people, two):
    people["op"].active = False
    db.commit()
    html = page(people, "qcm", D.QC_MANAGER)
    # სალომე (2026-12-03): სტრიქონის ნიშნები და მოქმედების ღილაკი სიიდან მოიხსნა — ოქმი სიაშია, ნიშნის გარეშე
    assert listed(html, "7970001") and "ოპერატორთანაა" not in html


def test_operator_still_has_his_rework_subtab(db, people, two):
    html = page(people, "op", D.QC_OPERATOR, "/qc/disagreements?kind=all&sub=returned")
    assert listed(html, "7970001") and "ხელახლა გასავლელი" in html                    # ქვე-ჩანართის სახელი
