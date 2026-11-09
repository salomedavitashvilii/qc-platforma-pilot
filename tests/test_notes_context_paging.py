# -*- coding: utf-8 -*-
"""შენიშვნების კონტექსტი: ბოლო 10 (უახლესი ზემოთ), „მეტის ნახვა“, ძებნა/ფილტრი სერვერზე მთელ ნებადართულ ნაკრებზე,
QC ოქმები — მხოლოდ არსებული წვდომით. სინთეტიკური მონაცემი."""
import datetime as dt

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.services import preqc_ingest as I
from conftest import make_item
from test_preqc_surveyor_name import send, team, token, visible  # noqa: F401 — fixtures

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def test_qc_items_latest_10_more_and_search_within_access(db, people):
    for n in range(12):                                                 # sv-ის 12 ოქმი (ველზე)
        it = make_item(db, people, protocol=str(6200000 + n), cad=f"202.51.12.40.002.{n:03d}")
        it.first_sent_at, it.state = dt.datetime.now(), D.AWAITING_FIELD
    foreign = make_item(db, people, protocol="6299999", cad="202.51.12.40.009.999", surveyors=("other",))
    foreign.first_sent_at, foreign.state = dt.datetime.now(), D.AWAITING_FIELD
    db.commit()
    sv = login(people["sv"], D.SURVEYOR)
    p1 = sv.get("/notes/items").json()
    assert len(p1["items"]) == 10 and p1["more"] and p1["items"][0]["protocol"] == "6200011"   # უახლესი ზემოთ
    p2 = sv.get(f"/notes/items?offset={p1['next']}").json()
    assert len(p2["items"]) == 2 and not p2["more"]
    assert "6299999" not in {i["protocol"] for i in p1["items"] + p2["items"]}            # სხვისი — არა
    assert [i["protocol"] for i in sv.get("/notes/items?q=6200003").json()["items"]] == ["6200003"]
    assert sv.get("/notes/items?q=6299999").json()["items"] == []
    assert [i["protocol"] for i in sv.get("/notes/items?q=202.51.12.40.002.007").json()["items"]] == ["6200007"]


def test_preqc_latest_10_and_server_side_filters(db, people, token, team, monkeypatch):
    for n in range(12):
        send(db, token, str(6300000 + n), None, seed=str(n))           # 12 შედეგი (ადმინისთვის)
    a = login(people["admin"], D.ADMIN)
    p1 = a.get("/notes/preqc").json()
    assert len(p1["items"]) == 10 and p1["more"]
    assert len(a.get(f"/notes/preqc?offset={p1['next']}").json()["items"]) == 2
    assert [v["protocol"] for v in a.get("/notes/preqc?q=6300011").json()["items"]] == ["6300011"]  # 1-ელ ათეულს გარეთაც
    assert a.get("/notes/preqc?status=pass").json()["items"] == []     # BASE = fail — ფილტრი სერვერზე
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", False)
    r = login(people["sv"], D.SURVEYOR).get("/notes/preqc").json()
    assert (r["allowed"], r["items"]) == (False, [])                   # ჩაკეტილი რჩება
