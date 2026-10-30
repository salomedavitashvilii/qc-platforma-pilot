# -*- coding: utf-8 -*-
"""S4 — CSRF: შესულ მომხმარებელზე მდგომარეობის შემცვლელი მოთხოვნა მხოლოდ იმავე საიტიდან (security.same_origin + middleware)."""
import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app

SAME = {"origin": "http://testserver"}


def logged_in(user, role=D.QC_OPERATOR):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return c


@pytest.mark.parametrize("headers", [
    {},                                                         # არც Origin, არც Referer
    {"origin": "http://evil.example.com"},
    {"origin": "null"},
    {"referer": "http://evil.example.com/page"},
    {"origin": "http://testserver", "sec-fetch-site": "cross-site"},
])
def test_logged_in_unsafe_request_blocked(db, people, item, headers):
    c = logged_in(people["op"])
    r = c.post("/role", data={"role": D.QC_OPERATOR}, headers=headers, follow_redirects=False)
    assert r.status_code == 403
    r = c.post(f"/api/presence/{item.id}", headers=headers)
    assert r.status_code == 403 and "error" in r.json()


@pytest.mark.parametrize("headers", [SAME, {"referer": "http://testserver/qc"},
                                     {"origin": "http://testserver", "sec-fetch-site": "same-origin"}])
def test_same_site_allowed(db, people, item, headers):
    c = logged_in(people["op"])
    assert c.post(f"/api/presence/{item.id}", headers=headers).status_code == 200


def test_middleware_covers_routes_without_same_origin(db, people):
    """route-მდე ჩერდება: არარსებულ მისამართზეც 403 და არა 404."""
    c = logged_in(people["op"])
    for m in ("post", "put", "patch", "delete"):
        assert getattr(c, m)("/no-such-route").status_code == 403
    assert c.get("/qc").status_code == 200                      # GET-ს არ ეხება


def test_login_without_cookie_still_works(db, people):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR}, follow_redirects=False)
    assert r.status_code == 303
    r = TestClient(app).post("/login/demo", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR},
                             headers={"origin": "http://evil.example.com"}, follow_redirects=False)
    assert r.status_code == 403
