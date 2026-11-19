# -*- coding: utf-8 -*-
"""„დაიხურა გამოსწორების გარეშე“ (2026-11-19): მესამე შედეგი დაბრუნებულ პასუხზე — მხოლოდ უარყოფითი + ველის
„გავითვალისწინებთ“; ოქმი იხურება (დაბრუნებულების რიგიდან გამოდის), ვერდიქტი / კოდები რჩება; საფუძველი სავალდებულოა;
ისტორია + audit; სტატისტიკაში — ცალკე, „გასწორდა“ არა; „შესწორდა“ / „არ შესწორდა“ უცვლელი; შემდეგ დაბრუნებულზე
გადასვლა. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, QcEvent, QcItem, QcItemCode
from app.security import Ctx
from app.services import decision_change as DC
from app.services import stats as S
from app.workflow import WorkflowError, available_actions, apply
from tests.test_negative_acknowledge import act, negative
from tests.test_workflow_2026_11 import ORIGIN, login


def acknowledged(db, people, proto, response=D.R_ACKNOWLEDGE):
    it = negative(db, people, proto)
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=response,
        **({"comment": "არ ვეთანხმები"} if response == D.R_DISAGREE else {}))
    return it


def test_only_for_negative_with_acknowledge_and_qc_side(db, people):
    ok = acknowledged(db, people, "7960001")
    fixed = acknowledged(db, people, "7960002", response=D.R_CORRECTED)
    assert "qc_close_no_fix" in available_actions(db, ok, people["op"], D.QC_OPERATOR)
    assert {"qc_confirm", "qc_return"} <= set(available_actions(db, ok, people["op"], D.QC_OPERATOR))   # ორი — უცვლელი
    assert "qc_close_no_fix" not in available_actions(db, fixed, people["op"], D.QC_OPERATOR)          # „შესწორდა“
    for user, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR), ("op2", D.QC_OPERATOR)):
        assert "qc_close_no_fix" not in available_actions(db, ok, people[user], role), user
    with pytest.raises(WorkflowError):
        act(db, fixed, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="x")


def test_closes_keeps_verdict_and_codes_history_audit_reason_required(db, people):
    it = acknowledged(db, people, "7960003")
    codes = list(it.code_list)
    assert "GEO-01" in codes
    with pytest.raises(WorkflowError, match="რატომ"):
        act(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="  ")
    db.rollback()
    act(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="ნაკვეთი უკვე რეგისტრირებულია")
    assert it.state == D.CLOSED and it.close_reason == D.CR_CLOSED_NO_FIX and it.closed_at is not None
    assert it.verdict == D.NEGATIVE and it.code_list == codes and not it.corrected_confirmed
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "qc_closed_no_fix")).one()
    assert ev.actor_id == people["op"].id and ev.comment == "ნაკვეთი უკვე რეგისტრირებულია" and ev.at is not None
    assert ev.data["verdict"] == D.NEGATIVE and ev.data["codes"] == codes
    a = db.scalars(select(AuditLog).where(AuditLog.action == "qc_closed_no_fix", AuditLog.entity_id == it.id)).one()
    assert a.actor_id == people["op"].id and a.detail["reason"] == "ნაკვეთი უკვე რეგისტრირებულია"
    assert DC.can_request(db, it, people["op"], D.QC_OPERATOR) is False      # გადაწყვეტილების შეცვლა — არ ერევა


def test_leaves_returned_queue_and_opens_next(db, people):
    a = acknowledged(db, people, "7960004")
    b = acknowledged(db, people, "7960005")
    db.refresh(a)
    c = login(people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{a.id}/action", headers=ORIGIN, follow_redirects=False,
               data={"action": "qc_close_no_fix", "version": a.version, "comment": "გამოსწორება შეუძლებელია",
                     "back": "/qc?tab=returned"})
    loc = urlsplit(r.headers["location"])
    assert r.status_code == 303 and loc.path == f"/items/{b.id}"                # შემდეგი დაბრუნებული
    assert "გამოსწორების გარეშე" in parse_qs(loc.query)["ok"][0]
    html = c.get("/qc?tab=returned").text
    assert f"/items/{a.id}?" not in html and f"/items/{b.id}?" in html          # რიგიდან გამოვიდა


def test_stats_counted_separately_not_as_corrected(db, people):
    it = acknowledged(db, people, "7960006")
    act(db, it, people["op"], D.QC_OPERATOR, "qc_close_no_fix", comment="შეუძლებელია")
    rc = S.rechecks_by_operator(db)[people["op"].id]
    assert rc["closed_no_fix"] == 1 and rc["confirmed"] == 0 and rc["rechecked"] == 1
    kpi = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all").json()["kpi"]
    assert kpi["closed_no_fix"] == 1 and kpi["corrected"] == 0
