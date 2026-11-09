# -*- coding: utf-8 -*-
"""შენიშვნები ↔ Pre-QC (ვალიდაცია + წესები): სერვერული ჩამკეტი, საკუთრება, წესების გადამოწმება. სინთეტიკური მონაცემი."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import FeedbackNote, FeedbackNoteContext
from app.services import preqc_ingest as I
from test_preqc_surveyor_name import case, send, team, token, visible  # noqa: F401 — fixtures

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def note(c, **kw):
    data = {"section": "preqc", "intent": "disagree", "text": "ტესტის შენიშვნა", **kw}
    return c.post("/notes", data=data, headers=SAME, follow_redirects=False)


@pytest.fixture
def two(db, people, token, team):
    case(db, people)
    mine, _ = send(db, token, "6100001", people["sv"].full_name)        # sv-ის (matched)
    other, _ = send(db, token, "6199999", people["other"].full_name)    # სხვა ამზომველის (QC-მდე)
    return mine, other


def test_admin_lists_details_and_links_rules(db, people, two):
    mine, _ = two
    a = login(people["admin"], D.ADMIN)
    assert {v["id"] for v in a.get("/notes/preqc").json()["items"]} == set(two)
    d = a.get(f"/notes/preqc/{mine}").json()
    codes = [r["code"] for r in d["rules"]]
    assert codes and d["protocol"] == "6100001"
    r = note(a, validation_id=mine, rule=codes[:2])
    assert "ok=" in r.headers["location"]
    ctx = db.scalar(select(FeedbackNoteContext))
    assert (ctx.validation_id, ctx.intent, ctx.rules) == (mine, "disagree", sorted(codes[:2]))
    assert db.scalar(select(FeedbackNote)).kind == "wrong_check"
    assert "err=" in note(a, validation_id=mine, rule=["NOT_A_RULE"]).headers["location"]
    assert "err=" in note(a, rule=[codes[0]]).headers["location"]                 # წესი ვალიდაციის გარეშე
    assert "err=" in note(a, intent="x").headers["location"]


def test_surveyor_locked_until_strict_identity(db, people, two, monkeypatch):
    mine, _ = two
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", False)              # ხილვადობა ჩართულია, მკაცრი რეჟიმი — არა
    sv = login(people["sv"], D.SURVEYOR)
    r = sv.get("/notes/preqc").json()
    assert (r["allowed"], r["items"], r["more"]) == (False, [], False)
    assert sv.get(f"/notes/preqc/{mine}").status_code == 404
    assert "err=" in note(sv, validation_id=mine).headers["location"]
    assert "Pre-QC შედეგები ამ ეტაპზე ჯერ არ არის ხელმისაწვდომი" in sv.get("/notes").text
    assert "ok=" in note(sv).headers["location"]                         # ზოგადი Pre-QC შენიშვნა — შესაძლებელია


def test_strict_mode_only_own_and_team(db, people, two, monkeypatch):
    mine, other = two
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    sv = login(people["sv"], D.SURVEYOR)
    assert [v["id"] for v in sv.get("/notes/preqc").json()["items"]] == [mine]
    assert sv.get(f"/notes/preqc/{other}").status_code == 404
    assert "err=" in note(sv, validation_id=other).headers["location"]
    assert "ok=" in note(sv, validation_id=mine).headers["location"]
    assert [v["id"] for v in login(people["mgr"], D.FIELD_MANAGER).get("/notes/preqc").json()["items"]] == [mine]
    assert login(people["mgr2"], D.FIELD_MANAGER).get("/notes/preqc").json()["items"] == []
    assert login(people["op"], D.QC_OPERATOR).get("/notes/preqc").json()["items"] == []
    page = login(people["mgr"], D.FIELD_MANAGER).get("/notes").text
    assert f"/preqc/received/{mine}" in page                            # გუნდის წევრის შენიშვნა — ბმულით


def test_history_hides_validation_link_without_access(db, people, two, monkeypatch):
    mine, _ = two
    note(login(people["admin"], D.ADMIN), validation_id=mine)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", False)
    page = login(people["qcm"], D.QC_MANAGER).get("/notes").text         # QC მენეჯერი Pre-QC-ს ვერ ხედავს
    assert "დაკავშირებულია (წვდომა არ გაქვთ)" in page and f"/preqc/received/{mine}" not in page
