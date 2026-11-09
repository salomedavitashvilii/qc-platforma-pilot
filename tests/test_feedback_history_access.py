# -*- coding: utf-8 -*-
"""შენიშვნების ისტორია — წვდომა ყველა სამენეჯეროში (სერვერზე): ორი ამზომველი ერთ გუნდში, ორი გუნდის მენეჯერები,
ადმინი, QC ოპერატორი, კოორდინატორი; ფილტრები ვერ აფართოებს უფლებას; View As — სამიზნის, არა ადმინის ხედვა."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import FeedbackNote, Team, TeamMember

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


@pytest.fixture
def teams(db, people):
    for mgr, members in (("mgr", ("sv", "sv2")), ("mgr2", ("other",))):
        t = Team(name=f"გუნდი {mgr}", manager_id=people[mgr].id, active=True)
        db.add(t)
        db.flush()
        for m in members:
            db.add(TeamMember(team_id=t.id, user_id=people[m].id, valid_from=dt.date(2026, 1, 1)))
    db.commit()


TEXTS = {"sv": "N-sv-ერთი", "sv2": "N-sv2-ორი", "other": "N-other-სხვა", "mgr": "N-mgr-მენეჯერი",
         "mgr2": "N-mgr2-მენეჯერი", "op": "N-op-ოპერატორი"}
ROLE = {"sv": D.SURVEYOR, "sv2": D.SURVEYOR, "other": D.SURVEYOR, "mgr": D.FIELD_MANAGER, "mgr2": D.FIELD_MANAGER,
        "op": D.QC_OPERATOR}


@pytest.fixture
def notes(db, people, teams):
    for key, text in TEXTS.items():
        r = login(people[key], ROLE[key]).post("/notes", headers=SAME, follow_redirects=False,
                                               data={"section": "other", "kind": "idea", "text": text})
        assert "ok=" in r.headers["location"]
    return {n.text: n for n in db.scalars(select(FeedbackNote))}


def seen(c, query=""):
    page = c.get("/notes" + query).text
    return {k for k, t in TEXTS.items() if t in page}


def test_history_scope_per_role(db, people, notes):
    assert seen(login(people["sv"], D.SURVEYOR)) == {"sv"}                        # იმავე გუნდის sv2 — არა
    assert seen(login(people["sv2"], D.SURVEYOR)) == {"sv2"}
    assert seen(login(people["mgr"], D.FIELD_MANAGER)) == {"mgr", "sv", "sv2"}     # მხოლოდ საკუთარი გუნდი
    assert seen(login(people["mgr2"], D.FIELD_MANAGER)) == {"mgr2", "other"}
    assert seen(login(people["op"], D.QC_OPERATOR)) == {"op"}
    assert seen(login(people["admin"], D.ADMIN)) == set(TEXTS)
    coord = login(people["coord"], D.COORDINATOR)
    assert coord.get("/notes").status_code == 200 and seen(coord) == set()


def test_manager_sees_author_and_cannot_touch_other_team(db, people, notes):
    m = login(people["mgr"], D.FIELD_MANAGER)
    assert people["sv2"].full_name in m.get("/notes").text                       # ავტორი ჩანს
    foreign = notes[TEXTS["other"]]
    r = m.post(f"/notes/{foreign.id}/status", data={"status": "done"}, headers=SAME, follow_redirects=False)
    assert r.status_code == 404
    assert seen(m, f"?author={people['other'].id}") == set()                     # ფილტრი უფლებას ვერ აფართოებს
    assert seen(m, f"?team={people['mgr2'].id}") == {"mgr", "sv", "sv2"}          # team ფილტრი მენეჯერზე არ მოქმედებს
    sv = login(people["sv"], D.SURVEYOR)
    assert seen(sv, f"?author={people['sv2'].id}") == set()


def test_admin_filters_team_and_author(db, people, notes):
    a = login(people["admin"], D.ADMIN)
    page = a.get("/notes").text
    assert 'name="team"' in page and 'name="author"' in page
    assert seen(a, f"?team={people['mgr'].id}") == {"mgr", "sv", "sv2"}
    assert seen(a, f"?team={people['mgr2'].id}") == {"mgr2", "other"}
    assert seen(a, f"?author={people['op'].id}") == {"op"}


def test_view_as_shows_target_scope_not_admin(db, people, notes):
    a = login(people["admin"], D.ADMIN)
    r = a.post("/view-as/start", data={"user_id": str(people["sv"].id), "role": D.SURVEYOR}, headers=SAME,
               follow_redirects=False)
    assert r.status_code == 303
    assert seen(a) == {"sv"}
    r = a.post("/notes", headers=SAME, follow_redirects=False, data={"section": "other", "kind": "idea", "text": "x"})
    assert r.status_code == 403                                                   # View As — მხოლოდ ნახვა
