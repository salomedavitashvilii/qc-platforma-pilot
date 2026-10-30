"""Synthetic browser-origin/security regressions for the isolated S4 merge."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import domain as D
from app import security
from app.main import app
from app.models import Presence

def login(user):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": user.id, "role": D.QC_OPERATOR},
               headers={"origin": "http://testserver"}, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    assert "httponly" in r.headers["set-cookie"].lower()
    assert "samesite=lax" in r.headers["set-cookie"].lower()
    return c


@pytest.mark.parametrize("body", ["form", "json"])
@pytest.mark.parametrize("headers", [
    {"origin": "https://testserver"},  # Different scheme is a different origin.
    {"origin": "http://testserver:0"},
    {"origin": "ftp://testserver"},
    {"origin": "http://testserver/path"},
    {"origin": "http://testserver?query=1"},
    {"origin": "http://testserver#fragment"},
    {"origin": "", "referer": "http://testserver/qc"},
    {"origin": "null", "referer": "http://testserver/qc"},
    {"origin": "http://testserver.evil.example"},
    {"origin": "http://evil.example", "referer": "http://testserver/qc"},
    {"origin": "http://testserver", "sec-fetch-site": "same-site"},
    {"origin": "http://testserver", "sec-fetch-site": "cross-site"},
    {"origin": "http://testserver", "sec-fetch-site": "unexpected"},
])
def test_malformed_or_cross_origin_cannot_change_presence(db, people, item, headers, body):
    c = login(people["op"])
    before = db.scalar(select(func.count()).select_from(Presence))
    kwargs = {"json": {"synthetic": True}} if body == "json" else {"data": {"synthetic": "1"}}
    r = c.post(f"/api/presence/{item.id}", headers=headers, **kwargs)
    assert r.status_code == 403
    assert db.scalar(select(func.count()).select_from(Presence)) == before


@pytest.mark.parametrize("header", ["origin", "referer"])
def test_duplicate_source_headers_rejected(db, people, item, header):
    c = login(people["op"])
    r = c.post(f"/api/presence/{item.id}",
               headers=[(header, "http://testserver"), (header, "http://evil.example")])
    assert r.status_code == 403


@pytest.mark.parametrize("headers", [
    {"origin": "http://TESTSERVER"},
    {"origin": "http://testserver:80"},
    {"referer": "http://testserver/qc?tab=todo"},
    {"origin": "http://testserver", "sec-fetch-site": "same-origin"},
])
@pytest.mark.parametrize("body", ["json", "form"])
def test_valid_browser_origin_and_legacy_referer_work(db, people, item, headers, body):
    c = login(people["op"])
    kwargs = {"json": {}} if body == "json" else {"data": {}}
    assert c.post(f"/api/presence/{item.id}", headers=headers, **kwargs).status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_all_unsafe_methods_require_source_with_session(db, people, method):
    c = login(people["op"])
    r = c.request(method, "/no-such-synthetic-route", json={})
    assert r.status_code == 403


@pytest.mark.parametrize("cookie", ["", "invalid-synthetic-session"])
def test_invalid_session_cookie_does_not_enable_headerless_post(db, cookie):
    from app.config import SESSION_COOKIE
    c = TestClient(app)
    c.cookies.set(SESSION_COOKIE, cookie)
    assert c.post("/role", data={"role": D.ADMIN}, follow_redirects=False).status_code == 403


def test_configured_public_origin_is_authoritative(db, people, item, monkeypatch):
    c = login(people["op"])
    monkeypatch.setattr(security, "BASE_URL", "https://pilot.example.com/app", raising=False)
    assert c.post(f"/api/presence/{item.id}", headers={"origin": "http://testserver"}).status_code == 403
    assert c.post(f"/api/presence/{item.id}", headers={"origin": "https://pilot.example.com"}).status_code == 200


def test_forwarded_header_alone_cannot_change_trusted_origin(db, people, item):
    c = login(people["op"])
    assert c.post(f"/api/presence/{item.id}", headers={"origin": "https://evil.example",
        "x-forwarded-host": "evil.example", "x-forwarded-proto": "https"}).status_code == 403


@pytest.mark.parametrize("target", ["///evil.example", "/\\evil.example", "//evil.example", "\n//evil.example",
    "https://evil.example", "javascript:alert(1)", "/\x7fevil"])
def test_additional_redirect_targets_stay_local(target):
    assert security.safe_path(target) == "/"


@pytest.mark.parametrize("target", ["/%2F%2Fevil.example", "/%5cevil.example", "/qc?next=https://evil.example"])
def test_encoded_paths_do_not_change_redirect_authority(target):
    from urllib.parse import urljoin, urlsplit
    result = security.safe_path(target)
    assert urlsplit(urljoin("http://testserver/", result)).netloc == "testserver"
