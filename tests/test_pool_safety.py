# -*- coding: utf-8 -*-
"""Production-ის გათიშვის (QueuePool limit 3 + 2) რეგრესია (2026-11-18): გვერდი ერთდროულად მხოლოდ ერთ კავშირს
იკავებს (მენიუს მრიცხველები — მოთხოვნის სესიით); მოთხოვნის შემდეგ ყველა კავშირი ბრუნდება; მძიმე სტატისტიკა
ლოდინისას კავშირს არ იკავებს და გადატვირთვაზე 503-ს აბრუნებს (საიტი არ ჩერდება); შედეგი უცვლელია."""
import threading

import pytest
from sqlalchemy import event

from app import domain as D
from app.db import engine
from app.services import heavy as H
from tests.conftest import make_item
from tests.test_preqc_access import login


class Meter:
    def __init__(self):
        self.now = self.peak = 0

    def out(self, *a):
        self.now += 1
        self.peak = max(self.peak, self.now)

    def back(self, *a):
        self.now -= 1


@pytest.fixture
def meter():
    m = Meter()
    event.listen(engine, "checkout", m.out)
    event.listen(engine, "checkin", m.back)
    yield m
    event.remove(engine, "checkout", m.out)
    event.remove(engine, "checkin", m.back)


@pytest.mark.parametrize("who,role,url", [
    ("qcm", D.QC_MANAGER, "/"), ("qcm", D.QC_MANAGER, "/qc"), ("qcm", D.QC_MANAGER, "/stats?source=all"),
    ("qcm", D.QC_MANAGER, "/qc/requests"), ("admin", D.ADMIN, "/stats"), ("op", D.QC_OPERATOR, "/qc"),
])
def test_page_uses_one_connection_and_releases_it(db, people, meter, who, role, url):
    make_item(db, people)
    c = login(people[who], role)
    meter.peak = 0
    r = c.get(url)
    assert r.status_code == 200, url
    assert meter.peak == 1, (url, meter.peak)          # ადრე: 2 (მოთხოვნა + მენიუს მრიცხველები)
    assert meter.now == 0 or engine.pool.checkedout() == 0


def test_stats_api_releases_connection_and_result_unchanged(db, people, meter):
    make_item(db, people)
    c = login(people["qcm"], D.QC_MANAGER)
    r = c.get("/api/stats?source=all")
    assert r.status_code == 200 and "kpi" in r.json()
    assert engine.pool.checkedout() == 0
    assert c.get("/api/stats/operators?by=week").status_code == 200 and engine.pool.checkedout() == 0


def test_busy_stats_returns_503_without_holding_a_connection(db, people, monkeypatch):
    c = login(people["qcm"], D.QC_MANAGER)
    slots = threading.BoundedSemaphore(1)
    slots.acquire()                                     # სხვა მძიმე მოთხოვნა „მიმდინარეობს“
    monkeypatch.setattr(H, "_slots", slots)
    monkeypatch.setattr(H, "WAIT_S", 0.05)
    r = c.get("/api/stats?source=all")
    assert r.status_code == 503 and H.BUSY in r.text
    assert engine.pool.checkedout() == 0               # ლოდინისას კავშირი pool-ში დაბრუნდა
    assert c.get("/").status_code == 200               # დანარჩენი საიტი მუშაობს
    slots.release()
    assert c.get("/api/stats?source=all").status_code == 200


def test_heavy_releases_slot_on_error(db):
    before = H._slots._value
    with pytest.raises(RuntimeError):
        with H.heavy(db):
            raise RuntimeError("x")
    assert H._slots._value == before



def test_waiting_request_holds_no_connection_while_waiting(db, people, monkeypatch):
    """ლოდინის დროს (slot დაკავებულია) მოთხოვნას DB კავშირი არ უჭირავს — იზომება ლოდინის შუაში."""
    import time
    c = login(people["qcm"], D.QC_MANAGER)
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(H, "_slots", slots)
    monkeypatch.setattr(H, "WAIT_S", 1.5)
    res = {}
    t = threading.Thread(target=lambda: res.setdefault("r", c.get("/api/stats?source=all")))
    t.start()
    time.sleep(0.6)                                     # მოთხოვნა ახლა ელოდება
    during = engine.pool.checkedout()
    slots.release()                                     # slot გათავისუფლდა → მოთხოვნა სრულდება
    t.join(10)
    assert during == 0 and res["r"].status_code == 200 and engine.pool.checkedout() == 0


def test_statement_timeout_becomes_503_and_frees_slot(db):
    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError
    before = H._slots._value
    with pytest.raises(HTTPException) as e:
        with H.heavy(db):
            raise OperationalError("SELECT 1", {}, Exception("canceling statement due to statement timeout"))
    assert e.value.status_code == 503 and H._slots._value == before
    with pytest.raises(OperationalError):               # სხვა DB შეცდომა — არ იმალება
        with H.heavy(db):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))
    assert H._slots._value == before and engine.pool.checkedout() == 0


def test_heavy_exports_return_503_when_busy(db, people, monkeypatch):
    c = login(people["qcm"], D.QC_MANAGER)
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(H, "_slots", slots)
    monkeypatch.setattr(H, "WAIT_S", 0.05)
    for url in ("/stats/full-report.xlsx", "/stats/reports/daily.xlsx", "/stats/export.xlsx",
                "/api/stats/operators?by=week", "/api/stats/reports/daily"):
        assert c.get(url).status_code == 503, url
    assert engine.pool.checkedout() == 0
    slots.release()
    assert c.get("/stats/full-report.xlsx").status_code == 200


def test_cache_scope_token_unchanged_normal_and_view_as(db, people):
    """ნიშანი = ძველი ფორმულა (read_session-ით) — Session Cache არ ნულდება; View As — სხვა ნიშანი."""
    import hashlib
    import hmac
    import re
    from app.security import CACHE_SCOPE_VERSION, SESSION_SECRET, read_session

    def old(cl, ctx_user, role, viewer=None):
        class R:
            cookies = cl.cookies
        s, real = read_session(R())
        msg = "|".join(map(str, (CACHE_SCOPE_VERSION, "stats", s.sid, real.id, ctx_user, role, viewer or "")))
        return hmac.new(SESSION_SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]

    def token(cl):
        return re.search(r'data-cache-scope="([0-9a-f]*)"', cl.get("/stats").text).group(1)
    q = login(people["qcm"], D.QC_MANAGER)
    assert token(q) == old(q, people["qcm"].id, D.QC_MANAGER)
    a = login(people["admin"], D.ADMIN)
    t_admin = token(a)
    a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER},
           headers={"origin": "http://testserver"}, follow_redirects=False)
    t_view = token(a)
    assert t_view == old(a, people["qcm"].id, D.QC_MANAGER, viewer=people["admin"].id)
    assert t_view not in (t_admin, token(q))
