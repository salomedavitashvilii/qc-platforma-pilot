# -*- coding: utf-8 -*-
"""Focused regression coverage for statistics data and the shared status ledger."""
import datetime as dt
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select, text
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
from app.services import stats_snapshots as SNAP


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


def test_restricted_preserves_unresolved_actor_error_counts(db, people):
    op = people["op"].id
    stamp = dt.datetime(2026, 11, 9, 10)
    unresolved = _item(db, op, 5, D.NEGATIVE, stamp)
    missing_user = _item(db, op, 6, D.NEGATIVE, stamp)
    resolved = _item(db, op, 7, D.NEGATIVE, stamp)
    for item in (unresolved, missing_user, resolved):
        item.qc_error = True
    db.add_all([
        QcEvent(item_id=unresolved.id, action="sent", actor_role=D.QC_MANAGER,
                data={"verdict": D.NEGATIVE}, at=stamp),
        QcEvent(item_id=missing_user.id, action="reassigned", data={"from": 999_999}, at=stamp),
    ])
    db.commit()

    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    rows = {r["id"]: r for r in S.restricted(db, ctx, S.parse_filters({}))["qc_errors"]}
    assert (rows[None]["checked"], rows[None]["qc_errors"], rows[None]["error_items"]) == (2, 2, 1)
    assert rows[None]["error_rate"] == 50.0
    assert (rows[op]["checked"], rows[op]["error_items"]) == (1, 1)


def test_response_time_stream_retains_original_denominator(db, people):
    op = people["op"].id
    manager = people["mgr"].id
    stamp = dt.datetime(2026, 11, 9, 10)
    for i, (days, legacy) in enumerate(((2, False), (4, True), (-1, True)), start=8):
        item = _item(db, op, i, D.NEGATIVE, stamp, legacy=legacy)
        item.sent_at, item.field_responded_at = stamp, stamp + dt.timedelta(days=days)
        item.field_manager_id = manager
    db.commit()

    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    filters = S.parse_filters({})
    assert S.response_times(db, ctx, filters) == {
        "response_median": 3.0, "response_p75": 2.0, "response_n": 2, "response_legacy_share": 67,
    }
    assert S.response_times(db, ctx, filters, group="manager") == {manager: 3.0}


def test_dashboard_jit_change_stays_within_its_postgresql_transaction(db, monkeypatch):
    if db.get_bind().dialect.name != "postgresql":
        pytest.skip("PostgreSQL session setting")
    original = db.scalar(text("SHOW jit"))
    show_jit = lambda session, *_args: session.scalar(text("SHOW jit"))
    monkeypatch.setitem(SNAP._computers, "stats", show_jit)
    monkeypatch.setitem(SNAP._computers, "reports", show_jit)

    assert SNAP._compute_with(db, "stats", None, {}, ()) == "off"
    assert db.scalar(text("SHOW jit")) == original
    assert SNAP._compute_with(db, "reports", None, {}, ()) == original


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
        page = client.get("/stats/plan")
        preview = client.post("/api/stats/plan/preview", json={
            "operators": [people["op"].id], "date_from": "2026-07-01", "reason": "duty", "pct": 75,
        }, headers=origin)
        wanted = 200 if role in RA.MANAGERS else 403
        assert (got.status_code, page.status_code, preview.status_code) == (wanted,) * 3, (
            role, got.status_code, page.status_code, preview.status_code)
        if wanted == 200:
            assert 'data-api="/api/stats/plan"' in page.text


def test_integrated_statistics_and_plan_requests(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    stamp = dt.datetime(2026, 11, 9, 12)
    op = people["op"].id
    _item(db, op, 7, D.POSITIVE, stamp)
    old = _item(db, op, 8, D.NEGATIVE, stamp, legacy=True)
    db.add(QcEvent(item_id=old.id, action="legacy_import", at=stamp, data={"date_unknown": False}))
    db.commit()
    client, origin = TestClient(app), {"origin": "http://testserver"}
    client.post("/login/demo", data={"user_id": people["qcm"].id, "role": D.QC_MANAGER}, headers=origin)
    page = client.get("/stats")
    assert page.status_code == 200 and '<option value="all" selected>' in page.text
    assert 'href="/stats/plan"' in page.text and 'id="chk-kpis"' in page.text
    query = "?date_from=2026-11-09&date_to=2026-11-09"
    stats = client.get("/api/stats" + query).json()
    assert stats["source"] == "all" and stats["kpi"]["checked"] == 2
    assert stats["trend_monthly"][0]["checked"] == stats["operators"][0]["checked"] == 2
    for kind in SR.KINDS:
        rep = client.get(f"/api/stats/reports/{kind}{query}").json()
        downloaded = client.get(f"/stats/reports/{kind}.xlsx{query}")
        assert rep["source"] == "all" and downloaded.status_code == 200
        sheet = load_workbook(io.BytesIO(downloaded.content)).active
        if kind == "decisions":
            assert sheet.cell(5, 2).value == rep["totals"]["checked"] == 2
        else:
            assert sum(r["values"][0] for r in rep["rows"]) == sum(
                sheet.cell(row, 2).value for row in range(2, 2 + len(rep["rows"]))) == 2
    for path in ("/stats/export.xlsx", "/stats/full-report.xlsx"):
        resp = client.get(path + query)
        assert resp.status_code == 200 and load_workbook(io.BytesIO(resp.content)).worksheets

    body = {"date_from": "2026-11-09", "operators": [op], "reason": "duty", "pct": 0}
    preview = client.post("/api/stats/plan/preview", json=body, headers=origin)
    payload = {**body, "version": preview.json()["version"]}
    saved = client.post("/api/stats/plan", json=payload, headers=origin)
    assert saved.status_code == 200 and saved.json()["entries"][0]["pct"] == 0
    active = saved.json()["entries"][0]
    again = client.post("/api/stats/plan", json=payload, headers=origin)
    assert again.status_code == 409
    assert client.get("/api/stats" + query).json()["kpi"]["checked"] == 2
    revoked = client.post("/api/stats/plan/revoke", headers=origin,
                          json={"group": active["group"], "active_ids": [active["id"]]})
    assert revoked.status_code == 200 and revoked.json()["revoked"] == 1
    for key, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        field = TestClient(app)
        field.post("/login/demo", data={"user_id": people[key].id, "role": role}, headers=origin)
        data = field.get("/api/stats" + query).json()
        assert not {"operators", "checked_answers", "report_exports"} & data.keys()
        assert "qc_errors" not in data.get("restricted", {})
        assert field.get("/stats/full-report.xlsx" + query).status_code == 403


def test_plan_revoke_accepts_group_or_entry_ids(db, people):
    client, origin = TestClient(app), {"origin": "http://testserver"}
    assert client.post("/login/demo", data={"user_id": people["qcm"].id, "role": D.QC_MANAGER}, headers=origin,
                       follow_redirects=False).status_code == 303
    api = "/api/stats/plan"
    body = {"operators": [people["op"].id], "date_from": "2026-11-09", "date_to": "2026-11-10",
            "reason": "duty", "pct": 25}
    preview = client.post(api + "/preview", json=body, headers=origin)
    saved = client.post(api, json={**body, "version": preview.json()["version"]}, headers=origin)
    assert saved.status_code == 200
    group, entries = saved.json()["group"], saved.json()["entries"]
    ids = {"ids": [entries[0]["id"]], "note": "synthetic cancellation"}
    single = client.post(api + "/revoke", json=ids, headers=origin)
    assert single.status_code == 200 and single.json()["revoked"] == 1
    assert not single.json()["entries"][1]["revoked_at"]
    assert client.post(api + "/revoke", json=ids, headers=origin).status_code == 409
    rest = client.post(api + "/revoke", json={"group": group}, headers=origin)
    assert rest.status_code == 200 and rest.json()["revoked"] == 1
    assert all(e["revoked_at"] for e in rest.json()["entries"])
