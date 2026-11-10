"""Admin creates a field team for an existing field manager; the team then appears in the user edit dropdown. Synthetic data."""
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import AuditLog, Team, TeamMember

ORIGIN = {"origin": "http://testserver"}


def admin(people):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people["admin"].id, "role": D.ADMIN}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303
    return c


def test_empty_page_offers_managers_and_team_reaches_user_edit(db, people):
    c = admin(people)
    html = c.get("/admin/teams").text
    assert "გუნდი ჯერ არ არის შექმნილი" in html and f'<option value="{people["mgr"].id}">' in html
    assert f'<option value="{people["sv"].id}">' not in html                       # only field managers
    r = c.post("/admin/teams", data={"manager_id": people["mgr"].id}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    t = db.scalar(select(Team).where(Team.manager_id == people["mgr"].id))
    assert (t.name, t.kind, t.active) == (people["mgr"].full_name, "field", True)
    assert db.scalar(select(AuditLog).where(AuditLog.action == "team_created", AuditLog.entity_id == str(t.id))) is not None
    assert f'<option value="{t.id}"' in c.get(f"/admin/users/{people['sv'].id}").text
    r = c.post(f"/admin/users/{people['sv'].id}", headers=ORIGIN, follow_redirects=False,
               data={"full_name": people["sv"].full_name, "roles": [D.SURVEYOR], "active": "on", "team_id": str(t.id)})
    assert r.status_code == 303
    db.expire_all()
    assert db.scalar(select(TeamMember).where(TeamMember.user_id == people["sv"].id, TeamMember.valid_to.is_(None))).team_id == t.id


def test_refuses_duplicate_non_manager_and_cross_origin(db, people):
    c = admin(people)
    assert "ok=" in c.post("/admin/teams", data={"manager_id": people["mgr"].id}, headers=ORIGIN, follow_redirects=False).headers["location"]
    for uid in (people["mgr"].id, people["sv"].id, 999999, "x"):                    # duplicate, not a manager, missing, junk
        assert "err=" in c.post("/admin/teams", data={"manager_id": uid}, headers=ORIGIN, follow_redirects=False).headers["location"]
    assert c.post("/admin/teams", data={"manager_id": people["mgr2"].id}, headers={"origin": "http://evil.example"},
                  follow_redirects=False).status_code in (400, 403)
    db.expire_all()
    assert db.scalars(select(Team.manager_id)).all() == [people["mgr"].id]
