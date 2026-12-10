# -*- coding: utf-8 -*-
"""Focused regression coverage for statistics data and the shared status ledger."""
import datetime as dt
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import domain as D
from app.main import app
from app.models import QcEvent, QcItem, ReportAdjustment
from app.security import Ctx
from app.services import checked_answers as CA
from app.services import operator_stats as OS
from app.services import plan_adjustments as PA
from app.services import report_adjustments as RA
from app.services import stat_reports as SR
from app.services import stats as S


def _item(db, operator, seq, verdict, stamp=None, legacy=False):
    item = QcItem(protocol_number=f"9900{seq}", cadcode=f"202.77.01.00.000.{seq:03}",
                  operator_id=operator, kind=D.SYSTEMATIC, state=D.CLOSED, verdict=verdict,
                  original_verdict=verdict, checked_at=stamp, first_sent_at=stamp, is_legacy=legacy)
    db.add(item)
    db.flush()
    return item


def test_calendar_source_and_reports_match(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    op = people["op"].id
    excel = _item(db, op, 1, D.POSITIVE, dt.datetime(2026, 11, 8, 23, 30), legacy=True)
    _item(db, op, 2, D.NEGATIVE, dt.datetime(2026, 11, 8, 20, 15))
    _item(db, None, 3, D.RECOMMENDATION, legacy=True)
    db.add(QcEvent(item_id=excel.id, action="legacy_import", at=excel.checked_at, data={"date_unknown": False}))
    db.commit()
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    f = S.parse_filters({"date_from": "2026-11-08", "date_to": "2026-11-09"})
    assert f["source"] == S.SOURCE_ALL and S.parse_filters({"source": ""})["source"] == S.SOURCE_ALL
    days = S.decision_days(db, ctx, f)
    assert days[dt.date(2026, 11, 8)]["positive"] == days[dt.date(2026, 11, 9)]["negative"] == 1
    for by in ("day", "week", "month"):
        assert sum(row["checked"] for row in S.trend(db, ctx, f, by)) == S.kpi(db, ctx, f)["checked"] == 2
    for day in ("2026-11-08", "2026-11-09"):
        one = {**f, "date_from": day, "date_to": day}
        assert S.kpi(db, ctx, one)["checked"] == 1
    report = SR.build(db, ctx, f, "decisions")
    assert report["totals"]["checked"] == 2 and report["undated"]["recommendation"] == 1
    workbook = SR.workbook(report)
    raw = io.BytesIO()
    workbook.save(raw)
    raw.seek(0)
    assert load_workbook(raw).active.cell(5, 4).value == report["totals"]["checked"]
    assert S.kpi(db, ctx, {**f, "source": "new"})["checked"] == 1
    assert S.kpi(db, ctx, {**f, "source": "legacy"})["checked"] == 1


def test_completed_work_stays_with_the_actor(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    first, second = people["op"].id, people["op2"].id
    stamp = dt.datetime(2026, 11, 9, 10)
    item = _item(db, second, 4, D.NEGATIVE, stamp)
    item.qc_error = True
    db.add_all([
        QcEvent(item_id=item.id, action="sent", actor_id=first, actor_role=D.QC_OPERATOR,
                data={"verdict": D.NEGATIVE}, at=stamp),
        QcEvent(item_id=item.id, action="reassigned", data={"from": first, "to": second}, at=stamp),
        QcEvent(item_id=item.id, action="qc_returned", actor_id=second, actor_role=D.QC_OPERATOR, at=stamp),
        QcEvent(item_id=item.id, action="qc_confirmed", actor_id=second, actor_role=D.QC_OPERATOR,
                at=stamp + dt.timedelta(days=1)),
    ])
    db.commit()
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    f = S.parse_filters({"date_from": "2026-11-09", "date_to": "2026-11-10"})
    rows = {r["id"]: r for r in S.by_operator(db, ctx, f)}
    assert (rows[first]["passed"], rows[first]["checked"], rows[second]["recheck_rechecked"]) == (1, 1, 2)
    assert rows[second]["checked"] == 0
    filtered = {**f, "operator": str(second)}
    result = OS.series(db, ctx, filtered, "day")["operators"][0]["totals"]
    assert (result["checked"], result["rechecked"], result["rechecked_items"]) == (0, 2, 1)
    report = SR.build(db, ctx, filtered, "daily")
    assert report["totals"]["total"] == 0
    assert report["rows"][0]["rechecked_total"] == 2
    answers = CA.for_filters(db, filtered, ctx)["period"]
    assert (answers["total_events"], answers["unique_items"]) == (2, 1)
    assert S.restricted(db, ctx, f)["qc_errors"][0]["id"] == first
    assert SR.error_rates(db, ctx, f, stamp.date(), stamp.date()) == {first: (1, 1)}


def test_shared_plan_ledger_preview_edit_revoke(db, people):
    op, op2, author = people["op"].id, people["op2"].id, people["qcm"]
    day = dt.date(2026, 7, 1)
    RA.add(db, author, D.QC_MANAGER, op, D.ADJ_VACATION, day, day, "Legacy status")
    db.commit()
    body = {"operators": [op, op2], "date_from": day.isoformat(), "reason": "field", "pct": 0}
    pv = PA.preview(db, D.QC_MANAGER, body)
    assert len(pv["conflicts"]) == 1 and pv["standard_per_day"] is None
    result = PA.apply(db, author, D.QC_MANAGER, {**body, "version": pv["version"], "mode": "skip"})
    db.commit()
    assert (result["created"], result["skipped"]) == (1, 1)
    with pytest.raises(PA.Conflict):
        PA.apply(db, author, D.QC_MANAGER, {**body, "version": pv["version"], "mode": "skip"})
    db.rollback()
    edit = {**body, "pct": 25, "edit_group": result["group"]}
    pv = PA.preview(db, D.ADMIN, edit)
    updated = PA.apply(db, people["admin"], D.ADMIN, {**edit, "version": pv["version"], "mode": "replace"})
    db.commit()
    state = PA.state(db, D.QC_MANAGER)
    live = [r for r in state["entries"] if r["revoked_at"] is None]
    assert len(live) == 2 and all(r["pct"] == 25 and r["group"] == updated["group"] for r in live)
    assert next(r for r in state["entries"] if r["reason"] == D.ADJ_VACATION)["comment"] == "Legacy status"
    assert any(r["pct"] == 0 and r["revoked_at"] for r in state["entries"])
    assert [r["action"] for r in state["log"]] == ["plan_adjustment_added", "plan_adjustment_edited"]
    db.add(ReportAdjustment(operator_id=op, day=day, kind=D.ADJ_SICK))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    assert PA.revoke(db, author, D.QC_MANAGER, {"group": updated["group"], "active_ids": [r["id"] for r in live]}) == {
        "revoked": 2}
    db.commit()
    assert all(r.revoked_at is not None for r in db.scalars(select(ReportAdjustment)))


def test_plan_api_permissions(db, people):
    origin = {"origin": "http://testserver"}
    roles = dict(zip(D.ROLES, ("coord", "head", "mgr", "qcm", "op", "sv", "admin")))
    for role, key in roles.items():
        client = TestClient(app)
        assert client.post("/login/demo", data={"user_id": people[key].id, "role": role}, headers=origin,
                           follow_redirects=False).status_code == 303
        got = client.get("/api/stats/plan")
        preview = client.post("/api/stats/plan/preview", json={
            "operators": [people["op"].id], "date_from": "2026-07-01", "reason": "duty", "pct": 75,
        }, headers=origin)
        wanted = 200 if role in RA.MANAGERS else 403
        assert (got.status_code, preview.status_code) == (wanted, wanted), (
            role, got.status_code, preview.status_code, preview.text[:300])
