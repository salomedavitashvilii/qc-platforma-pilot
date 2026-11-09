# -*- coding: utf-8 -*-
"""„შენიშვნები და იდეები“ — წვდომა (სერვერზე), ოქმთან კავშირი, ოქმის უცვლელობა. მხოლოდ სინთეტიკური მონაცემი."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import FeedbackNote, QcEvent, Team, TeamMember
from conftest import make_item

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return c


def post_note(c, **kw):
    data = {"section": "preqc", "kind": "wrong_check", "text": "ტესტის შენიშვნა", **kw}
    return c.post("/notes", data=data, headers=SAME, follow_redirects=False)


@pytest.fixture
def team(db, people):
    t = Team(name="ტესტის გუნდი", kind="field", manager_id=people["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["sv"].id, valid_from=dt.date(2026, 1, 1)))
    db.commit()
    return t


def test_create_with_linked_item_does_not_change_item(db, people, team):
    it = make_item(db, people)                       # ამზომველი sv, ოპერატორი op
    it.first_sent_at, it.state = dt.datetime.now(), D.AWAITING_FIELD
    db.commit()
    before = (it.state, it.version, it.verdict, len(db.scalars(select(QcEvent).where(QcEvent.item_id == it.id)).all()))
    sv = login(people["sv"], D.SURVEYOR)
    assert "№" + it.protocol_number in sv.get(f"/notes?item={it.id}").text               # ოქმის გვერდიდან — მონიშნული
    found = sv.get("/notes/items?q=" + it.protocol_number[:5]).json()["items"]
    assert [x["id"] for x in found] == [it.id]
    r = post_note(sv, item_id=str(it.id))
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    note = db.scalar(select(FeedbackNote))
    assert note.item_id == it.id and note.author_id == people["sv"].id and note.status == "new"
    db.refresh(it)
    after = (it.state, it.version, it.verdict, len(db.scalars(select(QcEvent).where(QcEvent.item_id == it.id)).all()))
    assert before == after
    assert "ტესტის შენიშვნა" in sv.get("/notes").text


def test_cannot_link_or_find_foreign_item(db, people):
    it = make_item(db, people, surveyors=("other",))
    it.first_sent_at, it.state = dt.datetime.now(), D.AWAITING_FIELD
    db.commit()
    sv = login(people["sv"], D.SURVEYOR)
    assert sv.get("/notes/items?q=" + it.protocol_number).json()["items"] == []
    r = post_note(sv, item_id=str(it.id))
    assert "err=" in r.headers["location"] and db.scalar(select(FeedbackNote)) is None


def test_visibility_and_status_rights(db, people, team):
    post_note(login(people["sv"], D.SURVEYOR), text="ამზომველი F — გუნდში")
    post_note(login(people["other"], D.SURVEYOR), text="სხვა ამზომველი — გუნდის გარეთ")
    post_note(login(people["op"], D.QC_OPERATOR), text="ოპერატორის იდეა", section="qc", kind="idea")
    notes = {n.text: n for n in db.scalars(select(FeedbackNote))}
    assert len(notes) == 3

    def sees(user, role):
        page = login(user, role).get("/notes").text
        return {t for t in notes if t in page}
    assert sees(people["sv"], D.SURVEYOR) == {"ამზომველი F — გუნდში"}
    assert sees(people["op"], D.QC_OPERATOR) == {"ოპერატორის იდეა"}
    assert sees(people["mgr"], D.FIELD_MANAGER) == {"ამზომველი F — გუნდში"}
    assert sees(people["qcm"], D.QC_MANAGER) == set(notes)
    assert sees(people["admin"], D.ADMIN) == set(notes)
    assert sees(people["coord"], D.COORDINATOR) == set()                 # გვერდი ღიაა, სხვისი შენიშვნა — არა

    team_note, foreign = notes["ამზომველი F — გუნდში"], notes["სხვა ამზომველი — გუნდის გარეთ"]
    st = lambda c, n, s="in_review": c.post(f"/notes/{n.id}/status", data={"status": s}, headers=SAME,
                                             follow_redirects=False)
    assert st(login(people["sv"], D.SURVEYOR), team_note).status_code == 403          # ავტორი — არა
    assert st(login(people["other"], D.SURVEYOR), team_note).status_code == 404       # სხვისი — არც ჩანს
    assert st(login(people["mgr"], D.FIELD_MANAGER), foreign).status_code == 404      # გუნდის გარეთ
    assert st(login(people["mgr"], D.FIELD_MANAGER), team_note).status_code == 303
    assert st(login(people["admin"], D.ADMIN), foreign, "done").status_code == 303
    db.expire_all()
    assert db.get(FeedbackNote, team_note.id).status == "in_review"
    assert db.get(FeedbackNote, team_note.id).text == "ამზომველი F — გუნდში"          # ტექსტი უცვლელი
    assert db.get(FeedbackNote, foreign.id).status == "done"


def test_linked_item_hidden_from_viewer_without_item_access(db, people, team):
    it = make_item(db, people)
    it.first_sent_at, it.state = dt.datetime.now(), D.AWAITING_FIELD
    db.commit()
    post_note(login(people["sv"], D.SURVEYOR), item_id=str(it.id))
    mgr2 = login(people["mgr2"], D.FIELD_MANAGER)                                       # სხვა გუნდი
    assert "ტესტის შენიშვნა" not in mgr2.get("/notes").text
    admin = login(people["admin"], D.ADMIN).get("/notes").text
    assert f"/items/{it.id}" in admin


def test_validation(db, people):
    sv = login(people["sv"], D.SURVEYOR)
    for bad in ({"section": "x"}, {"kind": "x"}, {"text": "  "}, {"text": "ა" * 4001}):
        assert "err=" in post_note(sv, **bad).headers["location"]
    assert db.scalar(select(FeedbackNote)) is None
