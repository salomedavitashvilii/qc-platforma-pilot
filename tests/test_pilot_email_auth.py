"""Offline email/OIDC regression. No real Google request, account or credential."""
import base64
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import SESSION_COOKIE
from app.main import app
from app.models import User
from app.routes import google_auth as google
from test_distributor_import import pilot


def callback(monkeypatch, pilot, changes=None, inactive=False):
    monkeypatch.setattr(google, "GOOGLE_CLIENT_ID", "synthetic-client")
    monkeypatch.setattr(google, "GOOGLE_CLIENT_SECRET", "synthetic-value")
    monkeypatch.setattr(google, "GOOGLE_ALLOWED_DOMAIN", "")
    c = TestClient(app)
    r = c.get("/auth/google?next=/qc", follow_redirects=False)
    assert r.status_code == 303
    query = parse_qs(urlsplit(r.headers["location"]).query)
    claims = {"iss": "https://accounts.google.com", "aud": "synthetic-client",
              "exp": time.time()+300, "nonce": query["nonce"][0],
              "email_verified": True, "email": pilot["op0"].email.upper()}
    claims.update(changes or {})
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    def fake_post(url, **kwargs):
        assert url == google.TOKEN_URL
        assert kwargs["data"]["grant_type"] == "authorization_code"
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"id_token": "synthetic."+payload+".synthetic"})
    monkeypatch.setattr(google.requests, "post", fake_post)
    r = c.get("/auth/google/callback", params={"code": "synthetic-code", "state": query["state"][0]},
              follow_redirects=False)
    return c, r


def test_registered_verified_email_case_insensitive_login(db, pilot, monkeypatch):
    before = db.scalar(select(func.count()).select_from(User))
    c, r = callback(monkeypatch, pilot)
    assert r.status_code == 303 and r.headers["location"] == "/qc"
    assert c.get("/api/me").json()["id"] == pilot["op0"].id
    assert c.get("/admin").status_code == 403
    assert db.scalar(select(func.count()).select_from(User)) == before


@pytest.mark.parametrize("changes", [
    {"iss": "https://untrusted.example.com"}, {"aud": "another-client"},
    {"exp": 1}, {"nonce": "incorrect"}, {"email_verified": False},
    {"email": "unregistered@example.com"},
])
def test_invalid_or_unregistered_email_denied(db, pilot, monkeypatch, changes):
    before = db.scalar(select(func.count()).select_from(User))
    c, r = callback(monkeypatch, pilot, changes)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    assert SESSION_COOKIE not in c.cookies
    assert db.scalar(select(func.count()).select_from(User)) == before


def test_inactive_registered_email_denied(db, pilot, monkeypatch):
    pilot["op0"].active = False
    db.commit()
    c, r = callback(monkeypatch, pilot)
    assert "err=not_registered" in r.headers["location"]
    assert SESSION_COOKIE not in c.cookies


def test_callback_without_state_cookie_never_contacts_google(db, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("No external token request without validated state")
    monkeypatch.setattr(google.requests, "post", forbidden)
    c = TestClient(app)
    r = c.get("/auth/google/callback?code=synthetic&state=synthetic", follow_redirects=False)
    assert "err=google_state" in r.headers["location"]
    assert SESSION_COOKIE not in c.cookies
