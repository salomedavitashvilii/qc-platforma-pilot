"""CI smoke for the rendered stats and plan pages on synthetic loopback only."""
import contextlib
import datetime as dt
import socket
import threading
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from app import domain as D
from app.main import app
from app.models import QcItem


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


def _fits_viewport(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")


def test_stats_and_plan_at_desktop_and_phone_widths(db, people):
    assert db.bind.url.get_backend_name() == "sqlite"
    day = dt.date.today() - dt.timedelta(days=7)
    day -= dt.timedelta(days=day.weekday())
    stamp = dt.datetime.combine(day, dt.time(12))
    operator = people["op"].id
    manager = people["qcm"].id
    db.add(QcItem(protocol_number="985101", cadcode="202.77.01.00.000.010", kind=D.SYSTEMATIC,
                  operator_id=operator, state=D.CLOSED, verdict=D.POSITIVE, original_verdict=D.POSITIVE,
                  checked_at=stamp, first_sent_at=stamp))
    db.commit()

    with _app_url() as origin, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for width, height in ((1440, 900), (390, 844)):
                context = browser.new_context(viewport={"width": width, "height": height})
                context.route("**/*", lambda route: route.continue_()
                              if route.request.url.startswith(origin + "/") else route.abort())
                login = context.request.post(
                    origin + "/login/demo", form={"user_id": str(manager), "role": D.QC_MANAGER},
                    headers={"Origin": origin}, max_redirects=0,
                )
                assert login.status == 303
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                with page.expect_response(lambda r: r.url.startswith(origin + "/api/stats?")) as loaded:
                    page.goto(origin + "/stats")
                assert loaded.value.ok
                expect(page.locator("#kpis")).to_contain_text("შემოწმებული")
                expect(page.locator("#s-source")).to_have_value("all")
                _fits_viewport(page)

                page.get_by_role("link", name="გეგმის კორექტირება").click()
                expect(page.locator("#p-form-card")).to_be_visible()
                expect(page.locator("#p-std-wrap")).to_be_hidden()
                _fits_viewport(page)
                if width == 390:
                    _save_and_check_history(page, origin, operator, day.isoformat())
                assert not errors, errors
                context.close()
        finally:
            browser.close()


def _save_and_check_history(page, origin, operator, day):
    page.locator("#p-ops-q").click()
    page.locator(f'#p-ops-list [data-id="{operator}"]').click()
    page.locator("#p-from").fill(day)
    page.locator("#p-to").fill(day)
    page.locator("#p-reason").select_option("duty")
    page.locator("#p-pct").fill("0")
    page.locator("#p-note").fill("Synthetic browser QA")
    with page.expect_response(lambda r: r.url == origin + "/api/stats/plan" and r.request.method == "POST") as saved:
        page.locator("#p-save").click()
    assert saved.value.ok
    page.reload()
    expect(page.locator("#p-list")).to_contain_text("Synthetic browser QA")
    expect(page.locator("#p-list")).to_contain_text("0%")
    expect(page.locator("#p-std-wrap")).to_be_hidden()
    _fits_viewport(page)
    revoke = page.locator("#p-list [data-rv]")
    revoke.click()
    with page.expect_response(origin + "/api/stats/plan/revoke") as canceled:
        revoke.click()
    assert canceled.value.ok
    page.locator("#p-all").check()
    expect(page.locator("#p-list")).to_contain_text("გაუქმებულია")
    expect(page.locator("#p-list")).to_contain_text("Synthetic browser QA")
