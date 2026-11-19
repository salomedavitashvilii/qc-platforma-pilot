# -*- coding: utf-8 -*-
"""ადმინი / QC მენეჯერი — გადაწყვეტილების პირდაპირ შეცვლა იგივე სამი არჩევანით (UI; Backend change_directly(to=…) უცვლელია).
ოპერატორის უფლებები უცვლელია. მხოლოდ გამოგონილი მონაცემი."""
import re

import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import AuditLog, DecisionChangeRequest, QcEvent, QcItem
from app.services import decision_change as C
from tests.test_decision_change import _do
from tests.test_decision_change_nofix import ack_item
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _direct_form(html):
    m = re.search(r'<form method="post" action="/items/\d+/decision-change/direct">(.*?)</form>', html, re.S)
    return m.group(1) if m else None


def test_admin_and_qcm_see_three_way_choice_operator_unchanged(db, people):
    it = ack_item(db, people, "7990001")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    for who, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER)):
        f = _direct_form(login(people[who], role).get(f"/items/{it.id}").text)
        assert f is not None, who
        vals = re.findall(r'name="to" value="(\w+)"', f)
        assert vals == [C.RETURN, C.NOFIX], (who, vals)                          # მიმდინარე (confirm) გამორიცხულია
        assert 'name="reason" required' in f and "data-confirm" in f
    op = login(people["op"], D.QC_OPERATOR)
    assert _direct_form(op.get(f"/items/{it.id}").text) is None                   # ოპერატორს — მხოლოდ მოთხოვნა
    r = op.post(f"/items/{it.id}/decision-change/direct", data={"to": C.NOFIX, "reason": "x"}, headers=SAME,
                follow_redirects=False)
    assert r.status_code == 403


def test_admin_direct_nofix_is_applied_and_logged_with_admin_author(db, people):
    it = ack_item(db, people, "7990002")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    r = login(people["admin"], D.ADMIN).post(f"/items/{it.id}/decision-change/direct",
                                              data={"to": C.NOFIX, "reason": "გამოსწორება შეუძლებელია"},
                                              headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert it.state == D.CLOSED and it.close_reason == D.CR_CLOSED_NO_FIX
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert req.direct and req.status == "approved" and req.requested_by_id == people["admin"].id \
        and req.decided_by_role == D.ADMIN and req.to_decision == C.NOFIX
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed"))
    assert ev.actor_id == people["admin"].id and ev.actor_role == D.ADMIN and ev.data["to"] == C.NOFIX
    assert db.scalar(select(AuditLog).where(AuditLog.entity_id == it.id, AuditLog.action == "decision_changed")
                     ).actor_id == people["admin"].id
