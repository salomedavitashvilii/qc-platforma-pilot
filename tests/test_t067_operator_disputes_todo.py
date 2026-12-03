# -*- coding: utf-8 -*-
"""T-067 (სალომე, 2026-12-03): QC ოპერატორის „არ დათანხმებულები“ — „გასავლელი“ (ნაგულისხმევი) მხოლოდ ჯერ გადაუწყვეტელს
აჩვენებს; „ხარვეზი რჩება“-ს შემდეგ ოქმი იქიდან ქრება (QC მენეჯრის „გადასამოწმებელში“ გადადის) და „ყველაში“ სანახავად რჩება.
მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from app.models import QcItem
from app.routes.qc import OP_SUBS
from app.services import dispute_operator as DO
from tests.conftest import inflight_return
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import STAND_NOTE, disagree


def rows(c, url):
    r = c.get(url)
    assert r.status_code == 200
    return r, [x.id for x in r.context["rows"]]


def test_stood_dispute_leaves_operator_todo_but_stays_in_all(db, people):
    stood = disagree(db, people, proto="7670001")
    waiting = disagree(db, people, proto="7670002")
    _do(db, stood, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    db.expire_all()
    assert db.get(QcItem, stood.id).state == D.AWAITING_QCM and not DO.waiting(db, db.get(QcItem, stood.id))

    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements")                                  # ნაგულისხმევი — „გასავლელი“
    assert r.context["sub"] == "todo" and ids == [waiting.id]
    assert r.context["op_subs"] == OP_SUBS and r.context["op_sub_counts"] == {"todo": 1, "all": 2}
    assert r.context["decide_total"] == 1 and r.context["returned_total"] == 0
    html = r.text
    assert "7670002" in html and "7670001" not in html
    assert 'href="/qc/disagreements?sub=todo"' in html and 'href="/qc/disagreements?sub=all"' in html
    assert "sub=returned" not in html                                     # ძველი დაბრუნება არ არის → ჩანართი არ ჩანს

    r, ids = rows(c, "/qc/disagreements?sub=all")                          # „ყველა“ — ჯერ გადასაწყვეტი, მერე დანარჩენი
    assert ids == [waiting.id, stood.id]

    # QC მენეჯერთან — „გადასამოწმებელში“ (T-064 უცვლელი)
    _, ids = rows(login(people["qcm"], D.QC_MANAGER), "/qc/disagreements")
    assert ids == [stood.id]


def test_kind_tabs_and_filter_keep_sub(db, people):
    it = disagree(db, people, proto="7670011")
    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements?kind=all&sub=all")
    assert ids == [it.id] and r.context["sub"] == "all"
    assert 'name="sub" value="all"' in r.text and "kind=systematic&sub=all" in r.text
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    r, ids = rows(c, "/qc/disagreements?kind=all")
    assert ids == [] and r.context["by_kind"] == {}                        # მიმართულების რიცხვები — მიმდინარე ჩანართით
    assert "გასავლელი არ დათანხმებული ოქმი არ გაქვთ." in r.text
    assert rows(c, "/qc/disagreements?sub=bogus")[0].context["sub"] == "todo"


def test_legacy_return_is_operator_todo_and_keeps_returned_tab(db, people):
    it = disagree(db, people, proto="7670021")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    inflight_return(db, it, people["qcm"], "ძველი დაბრუნება — გამოგონილი")
    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements")
    assert ids == [it.id] and r.context["returned_total"] == 1 and it.id in r.context["returned_ids"]
    assert "ხელახლა გასავლელი" in r.text and 'href="/qc/disagreements?sub=returned"' in r.text
    r, ids = rows(c, "/qc/disagreements?sub=returned")
    assert ids == [it.id] and r.context["sub"] == "returned"


def test_initial_dispute_is_not_labelled_as_qcm_return(db, people):
    it = disagree(db, people, proto="7670031")
    r, ids = rows(login(people["op"], D.QC_OPERATOR), "/qc/disagreements")
    assert ids == [it.id] and r.context["returned_ids"] == set()           # „ხელახლა გასავლელი“ ნიშანი — მხოლოდ დაბრუნებაზე
    assert "ხელახლა განხილვა" not in r.text
