# -*- coding: utf-8 -*-
"""სტატისტიკის Session Cache-ის ნიშანი (2026-11-17): data-cache-scope — HMAC; sid არ ჩანს; განსხვავდება მომხმარებლით,
როლით, View As-ით და სესიით (გასვლა / შესვლა); იმავე სესიაში — სტაბილურია. API უცვლელია. გამოგონილი მონაცემი."""
import re

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.security import SESSION_COOKIE
from tests.conftest import make_user

ORIGIN = {"origin": "http://testserver"}


def _login(c, user, role):
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303


def _scope(c):
    r = c.get("/stats")
    assert r.status_code == 200
    m = re.search(r'data-cache-scope="([0-9a-f]*)"', r.text)
    assert m, "data-cache-scope missing"
    return m.group(1)


def test_cache_scope_isolation(db, people):
    both = make_user(db, "ორი როლი", D.QC_MANAGER, D.ADMIN)
    db.commit()
    c = TestClient(app)
    _login(c, people["qcm"], D.QC_MANAGER)
    s1 = _scope(c)
    assert re.fullmatch(r"[0-9a-f]{32}", s1) and _scope(c) == s1               # იმავე სესიაში — სტაბილური
    cookie = c.cookies.get(SESSION_COOKIE)
    assert cookie and cookie not in c.get("/stats").text                        # სესიის cookie / sid არ ჩანს
    assert c.get("/api/stats").json()["role"] == D.QC_MANAGER                   # API — უცვლელი
    c.post("/logout", headers=ORIGIN, follow_redirects=False)
    _login(c, people["qcm"], D.QC_MANAGER)
    s2 = _scope(c)
    assert s2 != s1                                                             # ახალი სესია → ახალი ნიშანი
    d = TestClient(app)
    _login(d, people["coord"], D.COORDINATOR)
    assert _scope(d) not in (s1, s2)                                            # სხვა მომხმარებელი
    e = TestClient(app)
    _login(e, both, D.QC_MANAGER)
    r1 = _scope(e)
    assert e.post("/role", data={"role": D.ADMIN}, headers=ORIGIN, follow_redirects=False).status_code in (303, 302)
    r2 = _scope(e)
    assert r2 != r1                                                             # როლის შეცვლა იმავე სესიაში
    assert e.post("/view-as/start", data={"user_id": people["op"].id, "role": D.QC_OPERATOR}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303
    v = _scope(e)
    assert v not in (r1, r2)                                                    # View As → სხვა ნიშანი
    f = TestClient(app)
    _login(f, people["op"], D.QC_OPERATOR)
    assert _scope(f) != v                                                       # ოპერატორის საკუთარი ≠ ადმინის View As
    e.post("/view-as/stop", headers=ORIGIN, follow_redirects=False)
    assert _scope(e) == r2                                                      # View As-ის შემდეგ — ადმინის თავისი


def test_no_session_no_scope():
    from types import SimpleNamespace
    from app.security import cache_scope
    req = SimpleNamespace(cookies={})
    assert cache_scope(req, SimpleNamespace(viewer=None, user=SimpleNamespace(id=1), role="admin")) == ""
