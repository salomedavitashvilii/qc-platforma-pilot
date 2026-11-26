"""T-051: განაწილების ნავიგაცია — აუზი და Desktop-ის განაწილება ინტერფეისიდან მისაწვდომია მხოლოდ ადმინისთვის,
მხოლოდ მაშინ, როცა გვერდი იხსნება; სხვა როლებს / View As-ს ქცევა უცვლელია. გამოგონილი მონაცემი."""
import re

from app import config
from app import domain as D
from app.services import pool as P
from test_pool import pw  # noqa: F401  (fixture; uses test_distribution_api.w)
from test_distribution_api import w  # noqa: F401
from test_workflow_2026_11 import ORIGIN, login

POOL, DESK = 'href="/distribution/pool"', 'href="/admin/desktop-runs"'
TABS = ("/distribution", "/distribution/sporadic", "/distribution/unsorted", "/distribution/import")


def _tabs(html):
    m = re.search(r'<nav class="wtabs"[^>]*>(.*?)</nav>', html, re.S)
    return re.findall(r'href="([^"]+)"', m.group(1)) if m else []


def test_admin_sees_pool_and_desktop_tabs_and_links_open(pw):
    a = login(pw["admin"], D.ADMIN)
    tabs = _tabs(a.get("/distribution").text)
    assert tabs == [*TABS, "/distribution/pool", "/admin/desktop-runs"]
    for href in tabs:                                   # every link in the menu opens for the role that sees it
        assert a.get(href).status_code == 200, href


def test_pool_and_desktop_pages_show_subnav_with_active_tab(pw):
    a = login(pw["admin"], D.ADMIN)
    for url, key in (("/distribution/pool", "/distribution/pool"), ("/admin/desktop-runs", "/admin/desktop-runs")):
        html = a.get(url).text
        assert _tabs(html)[:4] == list(TABS), url
        assert re.search(r'class="wtab active" aria-current="page" href="%s"' % re.escape(key), html), url
        assert re.search(r'class="[^"]*active[^"]*"[^>]*href="/distribution"|href="/distribution"[^>]*aria-current',
                         html), url                    # main menu highlights „განაწილება“


def test_qc_manager_menu_unchanged_and_pages_still_closed(pw):
    q = login(pw["qcm"], D.QC_MANAGER)
    html = q.get("/distribution").text
    assert _tabs(html) == list(TABS) and POOL not in html and DESK not in html
    assert q.get("/distribution/pool").status_code in (403, 404)
    assert q.get("/admin/desktop-runs", follow_redirects=False).status_code in (302, 303, 403)


def test_other_roles_have_no_distribution_links(pw):
    for who, role in (("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv_a", D.SURVEYOR)):
        html = login(pw[who], role).get("/").text
        assert POOL not in html and DESK not in html and 'href="/distribution"' not in html, who


def test_pool_tab_hidden_when_pool_disabled(pw, monkeypatch):
    monkeypatch.setattr(config, "DIST_POOL", False)
    a = login(pw["admin"], D.ADMIN)
    tabs = _tabs(a.get("/distribution").text)
    assert "/distribution/pool" not in tabs and "/admin/desktop-runs" in tabs
    assert a.get("/distribution/pool").status_code == 404           # gate unchanged


def test_pool_tab_hidden_when_tables_missing(pw, monkeypatch):
    monkeypatch.setattr(P, "present", lambda: False)
    tabs = _tabs(login(pw["admin"], D.ADMIN).get("/distribution").text)
    assert "/distribution/pool" not in tabs


def test_view_as_qc_manager_sees_qc_manager_menu(pw):
    a = login(pw["admin"], D.ADMIN)
    r = a.post("/view-as/start", data={"user_id": str(pw["qcm"].id), "role": D.QC_MANAGER}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code in (302, 303)
    html = a.get("/distribution").text
    assert "view-as-bar" in html and _tabs(html) == list(TABS) and POOL not in html
    a.post("/view-as/stop", headers=ORIGIN, follow_redirects=False)
    assert "/distribution/pool" in _tabs(a.get("/distribution").text)   # back to own admin menu
