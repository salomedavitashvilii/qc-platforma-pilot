"""Responsive UI contract that server-rendered HTML and static files can prove (synthetic data only)."""
from pathlib import Path
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import PreqcCheck
from test_preqc_access import login

EMPTY = "ამ ფილტრით ჩანაწერები ვერ მოიძებნა"
STATIC = Path(__file__).parents[1] / "app/static"


def demo_details(html):
    return html.split('<details class="edit-box preqc-demo"', 1)[1].split(">", 1)[0]


def validator_section(html):
    return html.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize("query", ["v_protocol=000000", "v_status=pass", "v_code=NOPE", "v_day=2001-01-01"])
def test_validator_filter_without_results_says_so(db, people, query):
    with login(people["admin"], D.ADMIN) as c:
        assert EMPTY in validator_section(c.get("/preqc?" + query).text)


def test_validator_without_filter_keeps_general_message(db, people):
    with login(people["admin"], D.ADMIN) as c:
        section = validator_section(c.get("/preqc").text)
    assert EMPTY not in section and "ჯერ არ არის" in section


def test_demo_section_collapses_until_it_is_being_used(db, people):
    db.add(PreqcCheck(protocol_number="8333300", surveyor_id=people["sv"].id, field_manager_id=people["mgr"].id,
                      score=40, status="fail", checked_on=dt.date(2026, 11, 3), protocol_date=dt.date(2026, 11, 1)))
    db.commit()
    with login(people["admin"], D.ADMIN) as c:
        plain = c.get("/preqc").text
        assert "open" not in demo_details(plain)
        assert "8333300" in plain                     # ჩაკეცილია, მაგრამ მონაცემი არ იკარგება
        for query in ("status=fail", "code=DOC-01", f"surveyor={people['sv'].id}", "day=2026-11-01", "page=1"):
            assert "open" in demo_details(c.get("/preqc?" + query).text), query
        assert EMPTY in c.get("/preqc?status=warn").text


def test_add_user_form_is_not_collapsed_as_a_filter(db, people):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/admin").text
    assert '<form class="filters always-open" method="post" action="/admin/users">' in html
    assert "always-open" in (STATIC / "css/app.css").read_text(encoding="utf-8")
    assert "always-open" in (STATIC / "js/app.js").read_text(encoding="utf-8")


def test_login_has_an_icon_so_browser_does_not_request_a_missing_one(db):
    with TestClient(app) as c:
        html = c.get("/login").text
    assert '<link rel="icon"' in html


def test_stats_filter_is_no_longer_sticky_and_collapses_on_tablet():
    css = (STATIC / "css/app.css").read_text(encoding="utf-8")
    rule = css.split(".filterbar {", 1)[1].split("}", 1)[0]
    assert "sticky" not in rule and "fixed" not in rule
    assert ".filterbar form.filters:not(.open) { display: none; }" in css


def test_css_and_js_share_one_menu_breakpoint():
    query = "(max-width: 1100px), (pointer: coarse) and (max-width: 1280px)"
    assert "@media " + query in (STATIC / "css/app.css").read_text(encoding="utf-8")
    assert f"matchMedia('{query}')" in (STATIC / "js/app.js").read_text(encoding="utf-8")
