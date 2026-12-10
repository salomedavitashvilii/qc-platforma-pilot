"""Integrated UI + scheduled statistics snapshots on loopback PostgreSQL 16 (synthetic data only)."""
import contextlib
import datetime as dt
import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import text

from app import domain as D
from app.main import app
from app.models import QcItem
from app.services import stats_scheduler as Q
from app.services import stats_snapshot_store as STORE
from app.services import stats_snapshots as SNAP


@contextlib.contextmanager
def _app_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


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
    stamp = dt.datetime.now().replace(microsecond=0)
    db.add(QcItem(protocol_number="9900151", cadcode="202.77.00.01.000.011", operator_id=people["op"].id,
                  field_manager_id=people["mgr"].id, protocol_creator_id=people["sv"].id, zone="01",
                  kind=D.SYSTEMATIC, state=D.CLOSED, verdict=D.POSITIVE, original_verdict=D.POSITIVE,
                  checked_at=stamp, first_sent_at=stamp))
    db.commit()
    monkeypatch.setenv("QCP_STATS_SCHEDULED", "1")
    monkeypatch.setenv("QCP_STATS_SCHEDULE_TOKEN", "isolated-synthetic-schedule-secret-123")
    SNAP.clear()


def _login(browser, origin, user_id, role, width=1440):
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    res = ctx.request.post(origin + "/login/demo", form={"user_id": str(user_id), "role": role},
                           headers={"Origin": origin}, max_redirects=0)
    assert res.status == 303
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return ctx, page, errors


def _fail(*_a, **_k):
    raise RuntimeError("intentional QA publication failure")


def test_scheduled_refresh_ui_with_real_backend(sched, db, people):
    with _app_url() as origin, sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            ctx, page, errors = _login(browser, origin, people["admin"].id, D.ADMIN)
            # 1. before the first publication: distinct "not prepared" state, button available to ADMIN
            page.goto(origin + "/stats")
            asof = page.locator("#stats-asof")
            expect(asof).to_contain_text("ჯერ არ მომზადებულა", timeout=15000)
            btn = page.locator("#stats-refresh")
            expect(btn).to_be_visible()
            # 2. manual refresh: 202 queued, progress indicator, no synchronous computation
            with page.expect_response(lambda r: r.url == origin + "/api/stats/refresh") as posted:
                btn.click()
            assert posted.value.status == 202
            expect(asof).to_contain_text("მიმდინარეობს განახლება")
            expect(btn).to_be_disabled()
            assert Q.run_once() == "published"
            # 3. poll picks up the new success time and reloads the data once
            expect(asof).to_contain_text("განახლდა", timeout=40000)
            expect(asof).to_contain_text("შემდეგი განახლება")
            expect(page.locator("#kpis")).to_contain_text("შემოწმებული")
            # 4. page refresh: published snapshot, no heavy computation
            with page.expect_response(lambda r: r.url.startswith(origin + "/api/stats?")) as loaded:
                page.reload()
            assert loaded.value.ok and loaded.value.headers.get("x-stats-snapshot") == "published"
            expect(page.locator("#s-source")).to_have_value("all")
            # 5. exact filter on the published generation
            page.locator("#s-source").select_option("new")
            with page.expect_response(lambda r: r.url.startswith(origin + "/api/stats?") and "source=new" in r.url) as filt:
                page.locator('#stats-filters button[type="submit"]').click()
            assert filt.value.status in (200, 503)
            # 6. failed refresh keeps last-good data and explains it
            db.execute(text("UPDATE qcp_stats.refresh_state SET manual_requested_at=clock_timestamp(), retry_at=NULL"))
            db.commit()
            assert Q.run_once(prepare=_fail) == "failed"
            page.goto(origin + "/stats?source=all")
            expect(page.locator("#stats-status")).to_contain_text("ვერ შესრულდა", timeout=15000)
            expect(page.locator("#kpis")).to_contain_text("შემოწმებული")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
            assert not errors, errors
            ctx.close()
            # 7. role: QC operator cannot refresh (no button, POST denied)
            ctx, page, errors = _login(browser, origin, people["op"].id, D.QC_OPERATOR, width=390)
            page.goto(origin + "/stats")
            expect(page.locator("#stats-asof")).to_contain_text("განახლდა", timeout=15000)
            expect(page.locator("#stats-refresh")).to_be_hidden()
            denied = ctx.request.post(origin + "/api/stats/refresh", headers={"Origin": origin})
            assert denied.status == 403
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
            assert not errors, errors
            ctx.close()
        finally:
            browser.close()
