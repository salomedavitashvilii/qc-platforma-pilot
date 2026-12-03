# -*- coding: utf-8 -*-
"""სალომე, 2026-12-01:
1) ოპერატორთან დაბრუნებული „არ დათანხმებული“ QC მენეჯერის „გადასაწყვეტში“ აღარ ჩანს (სია, ჩანართების რიცხვი, მთავარი
   გვერდის რიცხვი, „შემდეგი“) — მხოლოდ ქვეჩანართში „ოპერატორთან“. ოპერატორი არააქტიურია → ისევ „გადასაწყვეტშია“.
2) QC მენეჯერი / ადმინი ამზომველებს ცვლის დაბლოკილ (დაბრუნებულ) ოქმზეც — `set_surveyors`: მხოლოდ ამზომველები,
   BEFORE / AFTER ისტორიაში და audit-ში; ვერდიქტი, კომენტარი, კოდები, სტატუსი უცვლელია. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, QcEvent, QcItem
from app.routes.qc import next_dispute
from app.security import Ctx
from app.workflow import WorkflowError, apply, available_actions
from tests.test_decision_change import _do, post
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import disputed
from tests.conftest import inflight_return  # T-064
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს


@pytest.fixture
def two(db, people):
    """ორი „არ დათანხმებული“: a — ოპერატორთან დაბრუნებული, b — გადასაწყვეტი."""
    a, b = disputed(db, people, "7970001"), disputed(db, people, "7970002")
    inflight_return(db, db.get(QcItem, a), people["qcm"], "გადაამოწმე")
    return a, b


def page(people, who, role, url="/qc/disagreements?kind=all"):
    return login(people[who], role).get(url).text


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_returned_item_leaves_the_qcm_queue(db, people, two, who, role):
    html = page(people, who, role)
    assert listed(html, "7970002") and not listed(html, "7970001")
    # ლუკა, 2026-12-01: ქვეჩანართი „ოპერატორთან“ აღარ არის — sub=returned QC მენეჯერისთვის იგივე სიაა
    assert not listed(page(people, who, role, "/qc/disagreements?kind=all&sub=returned"), "7970001")
    assert next_dispute(db, Ctx(people[who], role), None) == two[1]


def test_home_count_excludes_the_returned(db, people, two):
    html = login(people["qcm"], D.QC_MANAGER).get("/").text
    assert "გადასაწყვეტია <b class=\"v-negative\">1</b>" in html


def test_operator_still_sees_his_returned_item(db, people, two):
    assert listed(page(people, "op", D.QC_OPERATOR), "7970001")


def test_inactive_operator_puts_it_back_in_the_queue(db, people, two):
    people["op"].active = False
    db.commit()
    assert listed(page(people, "qcm", D.QC_MANAGER), "7970001")


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_surveyors_can_be_changed_on_a_locked_item(db, people, two, who, role):
    it = db.get(QcItem, two[0])
    acts = available_actions(db, it, people[who], role)
    assert "set_surveyors" in acts and "edit" not in acts and "change_verdict" not in acts
    before = (it.verdict, it.qc_comment, it.state, it.code_list, it.operator_id)
    c = login(people[who], role)
    r = post(c, f"/items/{it.id}/action", action="set_surveyors", version=it.version, surveyors_present="1",
             surveyors=[str(people["other"].id)], verdict=D.POSITIVE, qc_comment="არ უნდა შეიცვალოს")
    assert "ok=" in r.headers["location"], r.headers["location"]
    db.expire_all()
    it = db.get(QcItem, two[0])
    assert [p.user_id for p in it.surveyors] == [people["other"].id]
    assert (it.verdict, it.qc_comment, it.state, it.code_list, it.operator_id) == before
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id.desc()).limit(1))
    assert ev.action == "edited" and set(ev.data) == {"surveyors"}
    assert db.scalar(select(AuditLog).where(AuditLog.action == "surveyors_changed", AuditLog.entity_id == it.id))



def test_set_surveyors_rules(db, people, two):
    it = db.get(QcItem, two[0])
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert "set_surveyors" not in available_actions(db, it, people[who], role)
        with pytest.raises(WorkflowError):
            apply(db, it, people[who], role, "set_surveyors", {"version": it.version, "surveyors": [people["other"].id]})
        db.rollback()
    for form, why in (({}, "სია არ მოვიდა"), ({"surveyors": []}, "მინიმუმ ერთი"),
                      ({"surveyors": [str(p.user_id) for p in it.surveyors]}, "არ შეცვლილა")):
        db.refresh(it)
        with pytest.raises(WorkflowError):
            apply(db, it, people["qcm"], D.QC_MANAGER, "set_surveyors", {"version": it.version, **form})
        db.rollback()
    open_item = db.get(QcItem, two[1])                     # დაუბლოკავზე — ჩვეულებრივი „რედაქტირება“, დუბლი არა
    acts = available_actions(db, open_item, people["qcm"], D.QC_MANAGER)
    assert "edit" in acts and "set_surveyors" not in acts
