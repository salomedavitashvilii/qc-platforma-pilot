# -*- coding: utf-8 -*-
"""საბოლოო აუდიტის გასწორებები (2026-11-20): P1 — ისტორიაში QC ოპერატორის ვინაობა ველს დაფარული; P2-1 — მენეჯრის
მთავარი გვერდის ბარათი = ჩანართის სია; P2-2 — არქივი ველის სიაში არა; P2-3 — manager_required ყოველ ახალ ციკლში
თავიდან (არჩევანის გარეშე — False). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.models import QcEvent
from app.security import Ctx
from app.services import response_history as RH
from tests.conftest import make_item
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს


def legacy_mig(db, people, proto, ret, prev_comment="ok"):
    it = make_item(db, people, protocol=proto)
    it.is_legacy, it.verdict, it.first_sent_at = True, D.NEGATIVE, dt.datetime(2026, 9, 1)
    it.state, it.manager_required, it.returned_comment = D.AWAITING_FIELD, True, ret
    db.add(QcEvent(item_id=it.id, at=dt.datetime(2026, 11, 20, 10), actor_role="system", action="state_migrated",
                   from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                   data={"tag": "t", "prev": {"field_response": D.R_ACKNOWLEDGE, "field_comment": prev_comment,
                                              "field_responder_id": people["sv"].id}}))
    db.commit()
    return it


def block(html):
    m = re.search(r'<details class="edit-box rh".*?</details>', html, re.S)
    return m.group(0) if m else ""


def test_p1_history_masks_qc_operator_for_field_only(db, people):
    name = people["op"].full_name
    it = legacy_mig(db, people, "6109101", f"{name} — ისევ არ არის გასწორებული", prev_comment=f"{name}-ს ვუთხარით")
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        b = block(login(people[who], role).get(f"/items/{it.id}").text)
        assert b and name not in b and D.QC_ANON_LABEL in b and "ისევ არ არის გასწორებული" in b, who
    h = RH.history(db, Ctx(people["qcm"], D.QC_MANAGER), it)                  # QC-ის ხედი — უცვლელი
    assert any(name in (x["comment"] or "") for x in h)


def disagree(db, people, proto):
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არა")
    return it


def visa(db, people, proto):
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ", manager_required="on")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_MANAGER and it.manager_required
    return it


def card(html, tab):
    m = re.search(rf'href="/field\?tab={tab}"><span class="att__v">(\d+)', html)
    return int(m.group(1)) if m else None


def rows(html):
    return len(row_protos(html))


def test_p2_1_home_cards_match_tabs(db, people):
    disagree(db, people, "6109201")
    disagree(db, people, "6109202")
    visa(db, people, "6109203")
    other = disagree(db, people, "6109204")
    other.field_manager_id = people["mgr2"].id                                   # სხვისი (CC) — არ ითვლება
    db.commit()
    c = login(people["mgr"], D.FIELD_MANAGER)
    home = c.get("/").text
    for tab, n in (("disagree", 2), ("visa", 1)):
        assert card(home, tab) == n == rows(c.get(f"/field?tab={tab}").text), tab
    assert card(home, "legacy") is None                                          # ძველი — მხოლოდ თუ არის
    assert card(login(people["mgr2"], D.FIELD_MANAGER).get("/").text, "disagree") == 1


def test_p2_2_archived_not_in_field_lists(db, people):
    it = make_item(db, people, protocol="6109301")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    live = make_item(db, people, protocol="6109302", cad="202.51.12.40.302.001")
    _do(db, live, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    it.state = D.ARCHIVED
    db.commit()
    c = login(people["sv"], D.SURVEYOR)
    for q in ("tab=systematic", "tab=systematic&protocol=6109301", "tab=systematic&state=archived"):
        assert not listed(c.get(f"/field?{q}").text, "6109301"), q
    html = c.get("/field?tab=systematic").text
    assert listed(html, "6109302") and "1 შემთხვევა" in html


def test_p2_3_manager_required_reset_on_new_cycle(db, people):
    it = visa(db, people, "6109401")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QC and it.manager_required
    _do(db, it, people["qcm"], D.QC_MANAGER, "change_verdict", new_verdict=D.RECOMMENDATION, comment="x")
    assert it.state == D.AWAITING_FIELD and it.manager_required is False          # არჩევანი არ აქვს → False
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    assert it.state == D.AWAITING_QC                                               # ვიზაზე აღარ მიდის
    # qc_return — საკუთარი არჩევანით (ჩართულიც, გამორთულიც)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ", manager_required="on")
    assert it.manager_required is True
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment="მიზეზი")   # იგივე ციკლი — mr რჩება
    assert it.state == D.AWAITING_FIELD and it.manager_required is True
    # ვერდიქტის მოთხოვნის დამტკიცება — ახალი ციკლი, არჩევანის გარეშე
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    _do(db, it, people["op"], D.QC_OPERATOR, "request_verdict_change", new_verdict=D.NEGATIVE
        if it.verdict != D.NEGATIVE else D.RECOMMENDATION, comment="x")
    _do(db, it, people["qcm"], D.QC_MANAGER, "approve_verdict_change", comment="ok")
    assert it.state == D.AWAITING_FIELD and it.manager_required is False


def test_p2_3_migrated_item_keeps_flag_until_new_cycle(db, people):
    it = legacy_mig(db, people, "6109501", "დაბრუნება")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_MANAGER and it.manager_required                   # მიმდინარე ციკლი — ვიზაზე
