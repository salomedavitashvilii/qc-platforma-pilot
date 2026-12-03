# -*- coding: utf-8 -*-
"""T-067e (Codex NO-GO 0af6b22, P2): operator_return.returned_clause — შიდა EXISTS ცხადად correlate-ია გარე დაბრუნების
მოვლენასთან. სხვა ოქმის შემდგომი reentry (AWAITING_QCM-ში შესვლა) / resubmission A ოქმის in-flight დაბრუნებას აღარ
„აუქმებს“: A რჩება Todo-ში, ?sub=returned-ში და რიცხვებში (returned_total, badge). მხოლოდ გამოგონილი მონაცემი."""
import re

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite

from app import domain as D
from app.models import QcItem
from app.services import dispute_operator as DO
from app.services import operator_return as OR
from tests.conftest import inflight_return
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import STAND_NOTE, disagree


def ids_of(c, url):
    r = c.get(url)
    assert r.status_code == 200, url
    return r, [x.id for x in r.context["rows"]]


def test_compiled_inner_exists_has_no_extra_qc_items():
    for d in (postgresql.dialect(), sqlite.dialect()):
        sql = str(select(QcItem.id).where(OR.returned_clause()).compile(dialect=d))
        assert len(re.findall(r"\bqc_items\b(?!\.)", sql)) == 1, (d.name, sql)   # მხოლოდ გარე FROM qc_items
        assert not re.search(r"FROM qc_events AS \w+, qc_items", sql), (d.name, sql)


def test_other_item_reentry_does_not_cancel_return(db, people):
    a = disagree(db, people, proto="7675001")
    _do(db, a, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    inflight_return(db, a, people["qcm"], "ძველი დაბრუნება A — გამოგონილი")
    db.expire_all()
    assert db.scalar(select(QcItem.id).where(QcItem.id == a.id, OR.returned_clause())) == a.id

    # B — სხვა, დამოუკიდებელი ოქმი: მენეჯრის დადასტურება → AWAITING_QCM (reentry მოვლენა A-ს დაბრუნების შემდეგ)
    b = disagree(db, people, proto="7675002")
    db.expire_all()
    assert set(db.scalars(select(QcItem.id).where(OR.returned_clause()))) == {a.id}

    op = login(people["op"], D.QC_OPERATOR)
    r, ids = ids_of(op, "/qc/disagreements")                               # Todo
    assert set(ids) == {a.id, b.id} and r.context["returned_total"] == 1 and r.context["returned_ids"] == {a.id}
    assert r.context["op_sub_counts"]["todo"] == 2
    r, ids = ids_of(op, "/qc/disagreements?sub=returned")
    assert ids == [a.id] and r.context["returned_total"] == 1
    assert op.get("/api/qc/returned-to-operator/count").json() == {"returned": 1}   # badge

    # QC მენეჯერი / ადმინი: A — „ოპერატორთან“ (დაბლოკილი), არა „გადასამოწმებელში“; B — ოპერატორთან (ჯერ უპასუხო)
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        _, review = ids_of(c, "/qc/disagreements")
        _, at_op = ids_of(c, "/qc/disagreements?sub=operator")
        assert a.id not in review and b.id not in review, who
        assert set(at_op) == {a.id, b.id}, who


def test_other_item_operator_finish_does_not_cancel_return(db, people):
    """სხვა ოქმზე ოპერატორის დასრულება (operator_returned_to_field) A-ს დაბრუნებას არ ეხება; A-ზე — ეხება."""
    a = disagree(db, people, proto="7675011")
    b = disagree(db, people, proto="7675012")
    for it, note in ((a, "A"), (b, "B")):
        _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
        inflight_return(db, it, people["qcm"], f"ძველი დაბრუნება {note} — გამოგონილი")
    db.expire_all()
    _do(db, db.get(QcItem, b.id), people["op"], D.QC_OPERATOR, "operator_return_to_field", comment="გამოგონილი")
    db.expire_all()
    assert set(db.scalars(select(QcItem.id).where(OR.returned_clause()))) == {a.id}
    op = login(people["op"], D.QC_OPERATOR)
    r, ids = ids_of(op, "/qc/disagreements?sub=returned")
    assert ids == [a.id] and r.context["returned_total"] == 1
