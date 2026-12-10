"""Excel full report under scheduled snapshots on loopback PostgreSQL 16 (synthetic data only).

Reproduces: period 2026-05-01 .. today, source=all. Compares the published-snapshot workbook with the live one.
"""
import datetime as dt
import io
import json

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from app import domain as D
from app.models import QcEvent
from app.services import stat_reports as SR
from app.services import stats_scheduler as Q
from app.services import stats_snapshot_store as STORE
from app.services import stats_snapshots as SNAP
from tests.conftest import make_item
from tests.test_preqc_access import login


@pytest.fixture()
def sched(db, people, monkeypatch):
    url = db.get_bind().url
    assert url.get_backend_name() == "postgresql" and url.host in {"localhost", "127.0.0.1"} \
        and url.database.startswith("qcp_test")
    for ddl in STORE.migration_sql():
        db.execute(text(ddl))
    for slot in STORE.SLOTS:
        db.execute(text(f"TRUNCATE {', '.join(slot + '.' + t for t in STORE.REQUIRED)}"))
    db.execute(text("DELETE FROM qcp_stats.refresh_state"))
    db.execute(text("INSERT INTO qcp_stats.refresh_state (singleton) VALUES (true)"))
    db.commit()
    monkeypatch.setenv("QCP_STATS_SCHEDULE_TOKEN", "isolated-synthetic-schedule-secret-123")
    SNAP.clear()


def _seed(db, people):
    today = dt.date.today()
    n = 0
    day = dt.date(2026, 5, 4)
    verdicts = (D.POSITIVE, D.NEGATIVE, D.RECOMMENDATION)
    while day < today:
        if day.weekday() < 5:
            for k, op in enumerate(("op", "op", "op2")):
                n += 1
                it = make_item(db, people, f"83{n:05d}", f"y.{n}")
                it.verdict = verdicts[(n + k) % 3]
                it.state = D.CLOSED
                it.is_legacy = day < dt.date(2026, 7, 1)
                it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(9, 0))
                it.operator_id = people[op].id
                if it.is_legacy:                    # historical import: Excel calendar (legacy_import event at checked_at)
                    db.flush()
                    db.add(QcEvent(item_id=it.id, at=it.checked_at, action="legacy_import", data={"date_unknown": False}))
                elif n % 2:                         # platform decision event by the operator
                    db.flush()
                    db.add(QcEvent(item_id=it.id, at=it.checked_at, actor_id=people[op].id, actor_role=D.QC_OPERATOR,
                                   action="sent", data={"verdict": it.verdict}))
        day += dt.timedelta(days=3 if day < today - dt.timedelta(days=21) else 1)
    db.commit()
    return n


def _sheets(client, url):
    r = client.get(url)
    assert r.status_code == 200, (r.status_code, r.text[:300])
    wb = load_workbook(io.BytesIO(r.content))
    return {ws.title: [list(row) for row in ws.iter_rows(values_only=True)] for ws in wb.worksheets}


def _nums(rows):
    return sum(v for r in rows for v in r if isinstance(v, (int, float)) and not isinstance(v, bool))


def test_full_report_period_with_published_snapshot(sched, db, people, monkeypatch, capsys):
    count = _seed(db, people)
    assert count > 50
    today = dt.date.today()
    url = f"/stats/full-report.xlsx?date_to={today.isoformat()}&date_from=2026-05-01&source=all"
    qcm = login(people["qcm"], D.QC_MANAGER)

    monkeypatch.delenv("QCP_STATS_SCHEDULED", raising=False)
    live = _sheets(qcm, url)

    monkeypatch.setenv("QCP_STATS_SCHEDULED", "1")
    db.execute(text("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp(), retry_at=NULL"))
    db.commit()
    assert Q.run_once() == "published"
    snap = _sheets(qcm, url)
    kinds = {}
    for kind in ("daily", "weekly", "decisions"):
        u = f"/stats/reports/{kind}.xlsx?date_from=2026-05-01&date_to={today.isoformat()}&source=all"
        kinds[kind] = _sheets(qcm, u)
        monkeypatch.delenv("QCP_STATS_SCHEDULED", raising=False)
        lv = _sheets(qcm, u)
        monkeypatch.setenv("QCP_STATS_SCHEDULED", "1")
        with capsys.disabled():
            for title, rows in kinds[kind].items():
                print(f"
### {kind}/{title}: snapshot sum={_nums(rows)} live sum={_nums(lv[title])} rows={len(rows)} cols={len(rows[0]) if rows else 0}")
                for r in rows[:4]:
                    print("ROW", json.dumps(r[:8] + r[-4:], default=str, ensure_ascii=False)[:300])

    with capsys.disabled():
        for title in live:
            print(f"\n=== {title}: live sum={_nums(live[title])} snapshot sum={_nums(snap.get(title, []))}")
            for a, b in list(zip(live[title], snap.get(title, [])))[:12]:
                print("LIVE", json.dumps(a, default=str, ensure_ascii=False)[:300])
                print("SNAP", json.dumps(b, default=str, ensure_ascii=False)[:300])
    for title in live:
        if "პასუხ" in title:
            continue                                # re-check events are not part of this synthetic set
        assert _nums(live[title]) > 0, title
        assert _nums(snap[title]) == _nums(live[title]), title
    for kind, sheets in kinds.items():
        assert all(_nums(rows) > 0 for rows in sheets.values()), kind
