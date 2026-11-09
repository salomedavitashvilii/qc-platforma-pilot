# -*- coding: utf-8 -*-
"""Pre-QC დეტალების გვერდიდან შენიშვნა: ღილაკები მხოლოდ ჩამკეტით, წინასწარი კონტექსტი მხოლოდ ხელმისაწვდომზე,
პარამეტრის შეცვლით სხვისი ვალიდაცია / წესი არ მიებმება. სინთეტიკური მონაცემი."""
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import FeedbackNoteContext
from app.services import preqc_ingest as I
from test_feedback_preqc import two  # noqa: F401 — fixture
from test_preqc_surveyor_name import case, send, team, token, visible  # noqa: F401 — fixtures

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def test_admin_sees_buttons_and_prefill(db, people, two):
    mine, _ = two
    a = login(people["admin"], D.ADMIN)
    page = a.get(f"/preqc/received/{mine}").text
    assert "✎ შენიშვნის დატოვება" in page and "pq-note-btn" in page and "data-note-drawer" in page
    rule = a.get(f"/notes/preqc/{mine}").json()["rules"][0]["code"]
    n = a.get(f"/notes?validation={mine}&rule={rule}").text
    assert f'data-pre-vid="{mine}"' in n and f'data-pre-rule="{rule}"' in n
    assert 'data-pre-rule=""' in a.get(f"/notes?validation={mine}&rule=FAKE").text      # უცნობი წესი იგნორირდება
    r = a.post("/notes", headers=SAME, follow_redirects=False,
               data={"section": "preqc", "intent": "clarify", "text": "განმარტება მჭირდება", "validation_id": mine, "rule": rule})
    assert "ok=" in r.headers["location"]
    c = db.scalar(select(FeedbackNoteContext))
    assert (c.validation_id, c.rules, c.intent) == (mine, [rule], "clarify")


def test_surveyor_no_buttons_until_strict_and_no_foreign_prefill(db, people, two, monkeypatch):
    mine, other = two
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", False)
    sv = login(people["sv"], D.SURVEYOR)
    assert "pq-note-btn" not in sv.get(f"/preqc/received/{mine}").text                   # ჩაკეტილია
    assert 'data-pre-vid=""' in sv.get(f"/notes?validation={mine}").text
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    page = sv.get(f"/preqc/received/{mine}").text
    assert "pq-note-btn" in page
    assert 'data-pre-vid=""' in sv.get(f"/notes?validation={other}").text                # სხვისი — იგნორირდება
    r = sv.post("/notes", headers=SAME, follow_redirects=False,
                data={"section": "preqc", "intent": "disagree", "text": "x", "validation_id": other})
    assert "err=" in r.headers["location"] and db.scalar(select(FeedbackNoteContext)) is None
