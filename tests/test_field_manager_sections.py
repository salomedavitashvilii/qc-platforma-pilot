# -*- coding: utf-8 -*-
"""2026-11-20: საველე მენეჯრის ორი დამოუკიდებელი სექცია — „არ ვეთანხმები“ (AWAITING_MANAGER, manager_required=false)
და „დაბრუნებული — დასავიზებელი“ (AWAITING_MANAGER, true). საკუთარი მრიცხველი / ფილტრი / pagination; უფლებები და
workflow — უცვლელი; ამზომველის პასუხამდე მენეჯრის ჩართულობით დაბრუნებული რიგში არ ჩანს. გამოგონილი მონაცემი."""
import re

from app import domain as D
from app.models import QcItem
from app.workflow import available_actions
from conftest import make_item
from tests.test_decision_change import _do, returned_item
from tests.test_field_return_type_filter import item as raw_item
from tests.test_manager_review import returned_mr
from tests.test_view_as_qcm import start
from tests.test_preqc_access import login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს


def protos(html):
    return set(row_protos(html))


def cnt(html, tab):
    # T-070: მრიცხველს შეიძლება ჰქონდეს title და ეკრანის წამკითხველის ტექსტი (sr-only)
    m = re.search(rf'href="/field\?tab={tab}"[^>]*>[^<]*<span class="cnt[^"]*"[^>]*>(\d+)', html)
    return int(m.group(1)) if m else None


def disagree(db, people, proto):
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები — გამოგონილი")
    assert it.state == D.AWAITING_MANAGER and not it.manager_required
    return it


def seed(db, people):
    d = disagree(db, people, "7991001")
    v = returned_mr(db, people, "7991002")
    _do(db, v, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)    # ამზომველმა უპასუხა → ვიზა
    w = returned_mr(db, people, "7991003")                                            # ჯერ AWAITING_FIELD — არა
    m = raw_item(db, people, "7991004", True, tag="51fb9f75f55d4ff9")                 # მიგრირებული, პასუხამდე — არა
    o = disagree(db, people, "7991005")
    o.field_manager_id = people["mgr2"].id                                            # სხვა გუნდის
    db.commit()
    return d, v, w, m


def test_two_sections_own_counts_and_rows(db, people):
    d, v, w, m = seed(db, people)
    c = login(people["mgr"], D.FIELD_MANAGER)
    a, b = c.get("/field?tab=disagree").text, c.get("/field?tab=visa").text
    assert protos(a) == {"7991001"} and protos(b) == {"7991002"}
    assert (cnt(a, "disagree"), cnt(a, "visa")) == (1, 1) and cnt(a, "legacy") is None   # ძველი — მხოლოდ თუ არის
    assert "1 შემთხვევა" in a and "1 შემთხვევა" in b
    assert protos(c.get("/field?tab=manager").text) == {"7991001"}                       # ძველი ბმული → „არ ვეთანხმები“
    assert protos(c.get("/field?tab=visa&protocol=7991001").text) == set()               # ფილტრი სექციის შიგნით
    assert protos(login(people["mgr2"], D.FIELD_MANAGER).get("/field?tab=disagree").text) == {"7991005"}
    assert "7991003" in protos(login(people["sv"], D.SURVEYOR).get("/field?tab=systematic").text)
    # ამზომველის პასუხის შემდეგ — ავტომატურად დასავიზებელში
    _do(db, w, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="გამოგონილი")
    assert protos(c.get("/field?tab=visa").text) == {"7991002", "7991003"}


def test_actions_unchanged(db, people):
    d, v, w, m = seed(db, people)
    for it in (d, v):
        assert {"manager_approve", "manager_reject"} <= set(available_actions(db, it, people["mgr"], D.FIELD_MANAGER))
    _do(db, w, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="გამოგონილი")
    op = v.operator_id
    _do(db, v, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert (v.state, v.operator_id) == (D.AWAITING_QC, op)                               # სხვა პასუხი → იგივე ოპერატორი
    _do(db, w, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert w.state == D.AWAITING_QCM                                                      # „არ ვეთანხმები“ → QC მენეჯერი
    _do(db, d, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment="მიზეზი — გამოგონილი")
    assert d.state == D.AWAITING_FIELD and d.field_response is None                      # დაბრუნება → ამზომველი


def test_pagination_and_htmx_and_view_as(db, people):
    for n in range(12):
        disagree(db, people, f"79920{n:02d}")
    c = login(people["mgr"], D.FIELD_MANAGER)
    p1, p2 = c.get("/field?tab=disagree&per=10").text, c.get("/field?tab=disagree&per=10&page=2").text
    assert len(protos(p1)) == 10 and len(protos(p2)) == 2 and "12 შემთხვევა" in p1 and "tab=disagree" in p1
    part = c.get("/field?tab=disagree", headers={"hx-request": "true"}).text
    assert "wtabs" not in part and len(protos(part)) == 10
    a = login(people["admin"], D.ADMIN)
    assert start(a, people["mgr"], D.FIELD_MANAGER).status_code in (302, 303)
    assert cnt(a.get("/field?tab=disagree").text, "disagree") == 12
