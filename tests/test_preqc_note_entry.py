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


def test_surveyor_no_buttons_until_hmac_pilot_and_no_foreign_prefill(db, people, two, monkeypatch):
    """Field roles: closed until the HMAC pilot gate is complete; then only an own (surveyor_refs) result."""
    from test_preqc_hmac_pilot import KEY, PIDS, ref, send as send_ref
    from app import config
    mine_name, _ = two                                                                   # ძველი წესი (QC/სახელი)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    sv = login(people["sv"], D.SURVEYOR)
    assert "pq-note-btn" not in sv.get(f"/preqc/received/{mine_name}").text              # გასაღების გარეშე — ჩაკეტილი
    assert 'data-pre-vid=""' in sv.get(f"/notes?validation={mine_name}").text
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", KEY)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (people["mgr"].id, people["mgr2"].id))
    for k, pid in PIDS.items():
        people[k].personal_id = pid
    db.commit()
    mine, other = send_ref(db, "6100011", [ref("sv")]), send_ref(db, "6100012", [ref("other")])
    assert "pq-note-btn" not in sv.get(f"/preqc/received/{mine_name}").text              # ref-ის გარეშე — არა
    # 2026-11-16: ნიმუშის ერთადერთი ველზე ხილული ხარვეზი UNKNOWN იყო — აღარ ჩანს, ამიტომ ბარათის ღილაკი აღარ არის;
    # საკუთარი შედეგი იხსნება და შენიშვნის კონტექსტი მიიღება (ქვემოთ, data-pre-vid)
    assert sv.get(f"/preqc/received/{mine}").status_code == 200
    assert f'data-pre-vid="{mine}"' in sv.get(f"/notes?validation={mine}").text
    assert 'data-pre-vid=""' in sv.get(f"/notes?validation={other}").text                # სხვისი — იგნორირდება
    r = sv.post("/notes", headers=SAME, follow_redirects=False,
                data={"section": "preqc", "intent": "disagree", "text": "x", "validation_id": other})
    assert "err=" in r.headers["location"] and db.scalar(select(FeedbackNoteContext)) is None
