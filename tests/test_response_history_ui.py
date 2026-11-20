# -*- coding: utf-8 -*-
"""UI: „წინა პასუხები / რეაგირების ისტორია“ ოქმის გვერდზე (Backend c1354a3). პასუხი, ავტორი, თარიღი / „თარიღი
უცნობია“, კომენტარი, QC-ის დაბრუნება; ველს QC-ის თანამშრომლის სახელი — არა; მიმდინარე პასუხი — არ მეორდება.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.models import QcEvent
from tests.conftest import make_item
from tests.test_decision_change import _do
from tests.test_preqc_access import login

TITLE = "წინა პასუხები / რეაგირების ისტორია"


def block(html):
    m = re.search(r'<details class="edit-box rh".*?</details>', html, re.S)
    return m.group(0) if m else ""


def cycle(db, people, proto):
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    return it


def test_no_block_when_only_current_answer(db, people):
    it = cycle(db, people, "6103001")
    assert TITLE not in login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text


def test_previous_answer_and_qc_return_per_role(db, people):
    it = cycle(db, people, "6103002")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ აკლია — გამოგონილი")
    op_name = people["op"].full_name
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        b = block(login(people[who], role).get(f"/items/{it.id}").text)
        assert TITLE in b and D.RESPONSE_LABELS[D.R_CORRECTED] in b and "ისევ აკლია — გამოგონილი" in b
        assert "ხარისხის კონტროლმა ხარვეზი კვლავ დააფიქსირა" in b and "QC-მ" not in b
        assert op_name not in b and D.QC_ANON_LABEL in b, who                              # QC-ის ვინაობა — არა
        assert people["sv"].full_name in b and "თარიღი უცნობია" not in b
    b = block(login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text)
    assert "QC-მ ხარვეზი კვლავ დააფიქსირა" in b and op_name in b
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE, comment="ახალი — გამოგონილი")
    b = block(login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text)
    assert "ახალი — გამოგონილი" not in b and D.RESPONSE_LABELS[D.R_CORRECTED] in b       # მიმდინარე — არ მეორდება


def test_legacy_unknown_date(db, people):
    it = make_item(db, people, protocol="6103003")
    it.is_legacy, it.verdict, it.first_sent_at = True, D.NEGATIVE, dt.datetime(2026, 9, 1)
    it.state, it.manager_required, it.returned_comment = D.AWAITING_FIELD, True, "ძველი დაბრუნება — გამოგონილი"
    db.add(QcEvent(item_id=it.id, at=dt.datetime(2026, 11, 20, 10), actor_role="system", action="state_migrated",
                   from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                   data={"tag": "t", "prev": {"field_response": D.R_ACKNOWLEDGE, "field_comment": "ძველი პასუხი",
                                              "field_responder_id": people["sv"].id, "field_responded_at": None}}))
    db.commit()
    b = block(login(people["mgr"], D.FIELD_MANAGER).get(f"/items/{it.id}").text)
    assert b.count("თარიღი უცნობია") == 2 and "ტექნიკურ გადაყვანამდე" in b
    assert "ძველი პასუხი" in b and "ძველი დაბრუნება — გამოგონილი" in b
