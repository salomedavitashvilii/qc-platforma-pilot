# -*- coding: utf-8 -*-
"""T-023 S-02 (ნაწილი, S3 ინტეგრაცია): შესვლისა და ბარათის გადამისამართება მხოლოდ იმავე საიტზე.
გამოგონილი მონაცემი; Google-თან კავშირი არ ხდება."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routes import google_auth as google
from app.security import safe_path

OUTSIDE = ["//evil.example", "//evil.example/qc", "/\\evil.example", "/qc\\..\\x", "https://evil.example",
           "http:evil.example", "javascript:alert(1)", "qc", "", None, "/qc\r\nSet-Cookie: x=1"]
LOCAL = ["/", "/qc", "/qc?tab=todo&per=20", "/items/5?back=/qc%3Ftab%3Dtodo", "/%2F%2Fevil.example"]


@pytest.mark.parametrize("url", OUTSIDE)
def test_safe_path_rejects_outside_targets(url):
    assert safe_path(url) == "/"
    assert safe_path(url, "/field") == "/field"


@pytest.mark.parametrize("url", LOCAL)
def test_safe_path_keeps_local_paths(url):
    assert safe_path(url) == url


def _login(c, user, nxt):
    return c.post("/login/demo", data={"user_id": user.id, "role": "", "next": nxt}, follow_redirects=False)


@pytest.mark.parametrize("nxt,expected", [("//evil.example", "/"), ("/\\evil.example", "/"),
                                          ("https://evil.example", "/"), ("/qc?tab=sent", "/qc?tab=sent")])
def test_demo_login_redirects_only_locally(people, nxt, expected):
    r = _login(TestClient(app), people["admin"], nxt)
    assert r.status_code == 303
    assert r.headers["location"] == expected


@pytest.mark.parametrize("nxt,expected", [("//evil.example", "/"), ("https://evil.example", "/"),
                                          ("/field", "/field")])
def test_logged_in_login_page_redirects_only_locally(people, nxt, expected):
    c = TestClient(app)
    assert _login(c, people["admin"], "/").status_code == 303
    r = c.get("/login", params={"next": nxt}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == expected


def test_google_start_stores_only_local_next(monkeypatch):
    monkeypatch.setattr(google, "GOOGLE_CLIENT_ID", "synthetic-client")
    monkeypatch.setattr(google, "GOOGLE_CLIENT_SECRET", "synthetic-value")
    c = TestClient(app)
    r = c.get("/auth/google", params={"next": "//evil.example"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(google.AUTH_URL)
    assert google._signer.loads(c.cookies.get(google.OIDC_COOKIE))["next"] == "/"


def test_item_card_back_link_stays_local(people, item):
    c = TestClient(app)
    _login(c, people["admin"], "/")
    r = c.get(f"/items/{item.id}", params={"back": "//evil.example/qc"})
    assert r.status_code == 200
    assert "evil.example" not in r.text
