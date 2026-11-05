"""UI Quality Gate without a browser: what each role really gets from the server. The browser half (overflow, contrast,
touch size, crushed text, both themes) is scripts/smoke_ui_quality.py. Synthetic data only."""
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

import pytest

from app import domain as D
from app import templating
from test_preqc_access import login

ROOT = Path(__file__).parents[1]
START = ("/", "/qc", "/qc/disagreements", "/qc/requests", "/checked", "/field", "/preqc", "/stats", "/distribution",
         "/distribution/sporadic", "/distribution/unsorted", "/distribution/import", "/admin", "/admin/teams",
         "/admin/codes", "/admin/settings", "/admin/import", "/admin/emails", "/admin/audit", "/admin/preqc-tokens",
         "/about", "/help")
ROLES = [("admin", D.ADMIN), ("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)]
LEAK = re.compile(r">[^<]*\b(None|undefined|NaN|Traceback)\b[^<]*<|\{\{|\{%")
LINK = re.compile(r'<a\b[^>]*\bhref="([^"#]+)"')
SKIP = re.compile(r"^(mailto:|tel:|https?:)|/logout|/export|\.xlsx|\.pdf|/static/|/print|/login")


def pages_of(client):
    """Every start page this role may open, with its HTML."""
    out = {}
    for path in START:
        r = client.get(path, follow_redirects=False)
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            out[path] = r.text
    return out


@pytest.mark.parametrize("key,role", ROLES)
def test_no_raw_values_reach_the_page(db, people, item, key, role):
    with login(people[key], role) as c:
        pages = pages_of(c)
    assert pages
    for path, html in pages.items():
        body = html.split("<body", 1)[1]
        body = re.sub(r"<script\b.*?</script>", "", body, flags=re.S)
        assert not LEAK.search(body), (path, LEAK.search(body).group(0)[:80])


@pytest.mark.parametrize("key,role", ROLES)
def test_every_link_a_role_sees_opens(db, people, item, key, role):
    with login(people[key], role) as c:
        pages = pages_of(c)
        links = {urljoin(path, h) for path, html in pages.items() for h in LINK.findall(html) if not SKIP.search(h)}
        broken = {}
        for link in sorted(links):
            r = c.get(link, follow_redirects=True)
            if r.status_code >= 400:
                broken[link] = r.status_code
    assert not broken


def test_production_is_not_called_a_local_prototype(db, people, item):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/").text                                       # the test host is not a local address
    assert "საპილოტო ვერსია" in html
    for wrong in ("· localhost", "<b>localhost</b>", "ლოკალურ ბაზაში ინახება", "ლოკალური გარემო"):
        assert wrong not in html


def test_api_docs_link_follows_the_flag(db, people, item, monkeypatch):
    with login(people["admin"], D.ADMIN) as c:
        monkeypatch.setitem(templating.templates.env.globals, "API_DOCS", False)
        assert 'href="/docs"' not in c.get("/admin").text + c.get("/about").text
        monkeypatch.setitem(templating.templates.env.globals, "API_DOCS", True)
        assert 'href="/docs"' in c.get("/admin").text


def test_screens_carry_no_internal_names_or_people():
    """Field names and file names belong in docs; a surname in a hint is someone's personal data."""
    person = re.compile(r"[ა-ჰ]{3,}შვილ")
    internal = re.compile(r"FIELD_GROUP_|SURVEY_DAY|rules\.gs")                  # Admin pages may name a source to explain it
    for path in (ROOT / "app/templates").rglob("*.html"):
        text = re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.S)
        text = re.sub(r"<script\b.*?</script>", "", text, flags=re.S)
        if path.name == "login.html":                                # the administrators' contact names: deliberate, Lead decides
            text = re.sub(r"'not_registered':[^,]*,", "", text)
        found = person.search(text) or ("admin" not in path.parts and internal.search(text))
        assert not found, (path.name, found and found.group(0))


def test_every_status_has_one_georgian_label():
    labels = templating.templates.env.globals["PREQC_STATUS"]
    assert set(labels) == {"fail", "warn", "review", "pass", "unknown"} and len(set(labels.values())) == 5
    assert all(re.search("[ა-ჰ]", v) for v in labels.values())


def test_internal_links_are_not_external_by_accident():
    """Only the approved map sources may name another host in page scripts (see test_preqc_map_ui)."""
    for path in (ROOT / "app/templates").rglob("*.html"):
        for h in LINK.findall(path.read_text(encoding="utf-8")):
            host = urlparse(h).netloc
            assert not host or "{{" in h, (path.name, h)
