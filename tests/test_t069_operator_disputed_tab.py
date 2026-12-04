# -*- coding: utf-8 -*-
"""T-069 (ლუკა, 2026-12-04): QC ოპერატორის /qc?tab=disputed „არ დათანხმებული“ — სტრიქონები და ჩანართის მრიცხველი მხოლოდ
ოპერატორის მხარეს მყოფი ოქმებია (= /qc/disagreements „გასავლელი“, op_todo_clause). QC მენეჯერთან მყოფი „ხარვეზი რჩება“
აქ აღარ ჩანს. QC მენეჯერი / ადმინი — უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from app.models import QcItem
from app.services import dispute_operator as DO
from tests.conftest import inflight_return
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import STAND_NOTE, disagree


def ids_of(c, url):
    r = c.get(url)
    assert r.status_code == 200, url
    return r, [x.id for x in r.context["rows"]]


def three(db, people):
    at_op = disagree(db, people, proto="7690001")                         # ოპერატორს ჯერ არ უპასუხია
    ret = disagree(db, people, proto="7690002")                           # QC მენეჯერის in-flight დაბრუნება
    _do(db, ret, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    inflight_return(db, ret, people["qcm"], "დაბრუნება — გამოგონილი")
    stood = disagree(db, people, proto="7690003")                         # „ხარვეზი რჩება“ → QC მენეჯერთან
    _do(db, stood, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    db.expire_all()
    for it in (at_op, ret, stood):
        assert db.get(QcItem, it.id).state == D.AWAITING_QCM
    return at_op, ret, stood


def test_operator_disputed_tab_hides_items_with_qc_manager(db, people):
    at_op, ret, stood = three(db, people)
    op = login(people["op"], D.QC_OPERATOR)
    r, ids = ids_of(op, "/qc?tab=disputed&kind=all")
    assert set(ids) == {at_op.id, ret.id} and r.context["total"] == 2
    assert r.context["counts"]["disputed"] == 2
    # HTMX-ის პასუხი (მხოლოდ ცხრილი) — იგივე სტრიქონები
    r = op.get("/qc?tab=disputed&kind=all", headers={"hx-request": "true"})
    assert r.status_code == 200 and {x.id for x in r.context["rows"]} == {at_op.id, ret.id}

    # ერთი წყარო: ჩანართის მრიცხველი = /qc/disagreements „გასავლელი“ = ნაჩვენები სტრიქონები
    d, dids = ids_of(op, "/qc/disagreements?kind=all")
    assert d.context["sub"] == "todo" and set(dids) == {at_op.id, ret.id}
    assert d.context["op_sub_counts"]["todo"] == 2 == r.context["total"]

    # სხვა ჩანართები / ქვე-ჩანართები — უცვლელი
    _, all_ids = ids_of(op, "/qc/disagreements?kind=all&sub=all")
    assert set(all_ids) == {at_op.id, ret.id, stood.id}
    _, all_tab = ids_of(op, "/qc?tab=all&kind=all")
    assert {at_op.id, ret.id, stood.id} <= set(all_tab)


def test_qc_manager_and_admin_disputed_tab_unchanged(db, people):
    at_op, ret, stood = three(db, people)
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        r, ids = ids_of(c, "/qc?tab=disputed&kind=all")
        assert set(ids) == {at_op.id, ret.id, stood.id}, who
        assert r.context["counts"]["disputed"] == 3, who


def test_operator_disputed_count_zero_when_all_with_qc_manager(db, people):
    stood = disagree(db, people, proto="7690011")
    _do(db, stood, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    op = login(people["op"], D.QC_OPERATOR)
    r, ids = ids_of(op, "/qc?tab=disputed&kind=all")
    assert ids == [] and r.context["counts"]["disputed"] == 0
    assert 'href="/qc?tab=disputed' in r.text
    # „hot“ ნიშანი მრიცხველზე აღარ ანთია
    i = r.text.index('href="/qc?tab=disputed')
    assert 'class="cnt hot"' not in r.text[i:i + 300]
