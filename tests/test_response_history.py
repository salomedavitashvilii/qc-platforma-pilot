# -*- coding: utf-8 -*-
"""„წინა პასუხები / რეაგირების ისტორია“ (2026-11-20): მიგრირებული ოქმის ძველი პასუხი (state_migrated.prev) და
ისტორიული QC-ის დაბრუნება ჩანს; ჩვეულებრივ ციკლში — წინა პასუხი + დაბრუნება; მიმდინარე პასუხი აქ არ მეორდება;
ველს QC-ის ავტორი ანონიმურია; ოქმი არ იცვლება. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from app import domain as D
from app.models import QcEvent
from app.security import Ctx
from app.services import response_history as RH
from tests.conftest import make_item
from tests.test_decision_change import _do


def test_migrated_legacy_item_shows_previous_answer_and_qc_return(db, people):
    it = make_item(db, people, protocol="6102519")
    it.is_legacy, it.verdict, it.first_sent_at = True, D.NEGATIVE, dt.datetime(2026, 9, 1)
    it.state, it.manager_required, it.field_response = D.AWAITING_FIELD, True, None
    it.returned_comment, it.field_comment = "ისევ არ არის გასწორებული", "გავითვალისწინებთ შემდეგში"
    db.add(QcEvent(item_id=it.id, at=dt.datetime(2026, 11, 20, 10), actor_role="system", action="state_migrated",
                   from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                   data={"migration": "returned_to_manager", "tag": "t", "prev": {
                       "field_response": D.R_ACKNOWLEDGE, "field_comment": "გავითვალისწინებთ შემდეგში",
                       "field_responder_id": people["sv"].id, "field_responded_at": "2026-09-05T12:00:00"}}))
    db.commit()
    v = it.version
    h = RH.history(db, Ctx(people["sv"], D.SURVEYOR), it)
    assert [x["kind"] for x in h] == ["response", "qc_return"]                     # პასუხი → QC-ის დაბრუნება
    assert h[0]["response"] == D.R_ACKNOWLEDGE and h[0]["at"] == dt.datetime(2026, 9, 5, 12)
    assert h[0]["comment"] == "გავითვალისწინებთ შემდეგში" and h[0]["source"] == "migration"
    assert h[1]["comment"] == "ისევ არ არის გასწორებული" and h[1]["author"] == D.QC_ANON_LABEL
    db.refresh(it)
    assert it.field_response is None and it.version == v                           # ძველი ახალ პასუხად — არა


def test_regular_cycle_previous_answer_and_return_current_not_repeated(db, people):
    it = make_item(db, people, protocol="6102520")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert RH.history(db, Ctx(people["sv"], D.SURVEYOR), it) == []                # მიმდინარე — მხოლოდ ბარათში
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ აკლია")
    h = RH.history(db, Ctx(people["sv"], D.SURVEYOR), it)
    assert [(x["kind"], x["response"]) for x in h] == [("response", D.R_CORRECTED), ("qc_return", None)]
    assert h[1]["comment"] == "ისევ აკლია" and h[1]["author"] == D.QC_ANON_LABEL      # ველს — ანონიმურად
    assert RH.history(db, Ctx(people["op"], D.QC_OPERATOR), it)[1]["author"] != D.QC_ANON_LABEL


def test_detail_page_context_has_history(db, people):
    from tests.test_preqc_access import login
    it = make_item(db, people, protocol="6102521")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ")
    with login(people["sv"], D.SURVEYOR) as c:
        r = c.get(f"/items/{it.id}")
    assert r.status_code == 200 and len(r.context["response_history"]) == 2
