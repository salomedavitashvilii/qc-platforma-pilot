# -*- coding: utf-8 -*-
"""/admin/view-as — მენეჯერის ფილტრი (2026-11-17): manager=<id>|none; მენეჯერი — მხოლოდ გუნდის აქტიური წევრობით
(valid_to IS NULL), არა ოქმებით; managers / manager / manager_ids context-ში. გამოგონილი მონაცემი."""
import datetime as dt

import pytest
from fastapi.responses import JSONResponse

from app import domain as D
from app.models import Team, TeamMember
from app.routes import admin as R
from tests.conftest import make_item, make_user
from tests.test_workflow_2026_11 import login


@pytest.fixture
def seen(monkeypatch):
    out = {}

    def fake(request, ctx, name, **kw):
        out.update(kw)
        return JSONResponse({"ok": True})
    monkeypatch.setattr(R, "render", fake)
    return out


def _sv(out):
    return {u.id for r, users in out["groups"] if r == D.SURVEYOR for u in users}


def test_view_as_manager_filter_by_active_membership(db, people, seen):
    t1 = Team(name="t1", kind="field", manager_id=people["mgr"].id, active=True)
    t2 = Team(name="t2", kind="field", manager_id=people["mgr2"].id, active=True)
    db.add_all([t1, t2])
    db.flush()
    lone = make_user(db, "გუნდის გარეშე ამზომველი", D.SURVEYOR)
    db.add_all([TeamMember(team_id=t1.id, user_id=people["sv"].id),
                TeamMember(team_id=t2.id, user_id=people["sv"].id),                       # ორ გუნდში
                TeamMember(team_id=t2.id, user_id=people["sv2"].id),
                TeamMember(team_id=t1.id, user_id=people["other"].id, valid_to=dt.date(2026, 1, 1))])   # წასული
    db.commit()
    make_item(db, people, "8200001", "c1", managers=("mgr",), surveyors=("other",))   # ოქმი — კავშირს არ ქმნის
    c = login(people["admin"], D.ADMIN)
    c.get("/admin/view-as")
    assert {i for i, _ in seen["managers"]} == {people["mgr"].id, people["mgr2"].id} and seen["manager"] == ""
    assert seen["manager_ids"][people["sv"].id] == sorted([people["mgr"].id, people["mgr2"].id])
    assert people["other"].id not in seen["manager_ids"] and lone.id not in seen["manager_ids"]
    all_sv = _sv(seen)
    c.get(f"/admin/view-as?manager={people['mgr'].id}")
    assert _sv(seen) == {people["sv"].id} and seen["manager"] == str(people["mgr"].id)
    c.get(f"/admin/view-as?manager={people['mgr2'].id}")
    assert _sv(seen) == {people["sv"].id, people["sv2"].id}
    c.get("/admin/view-as?manager=none")
    assert _sv(seen) == {people["other"].id, lone.id}                               # გუნდის გარეშე (წასულიც)
    assert {u.id for r, users in seen["groups"] if r == D.FIELD_MANAGER for u in users}    # სხვა როლები — უცვლელად
    c.get("/admin/view-as?manager=bogus")
    assert seen["manager"] == "" and _sv(seen) == all_sv


def test_closed_team_membership_is_not_active(db, people, seen):
    closed = Team(name="დახურული", kind="field", manager_id=people["mgr"].id, active=False)
    live = Team(name="მოქმედი", kind="field", manager_id=people["mgr2"].id, active=True)
    db.add_all([closed, live])
    db.flush()
    db.add_all([TeamMember(team_id=closed.id, user_id=people["sv"].id),          # მხოლოდ დახურულ გუნდში
                TeamMember(team_id=closed.id, user_id=people["sv2"].id),
                TeamMember(team_id=live.id, user_id=people["sv2"].id)])            # + მოქმედი გუნდი
    db.commit()
    c = login(people["admin"], D.ADMIN)
    c.get(f"/admin/view-as?manager={people['mgr'].id}")
    assert _sv(seen) == set()                                                      # ძველ (დახურულ) მენეჯერთან — არა
    assert people["sv"].id not in seen["manager_ids"] and seen["manager_ids"][people["sv2"].id] == [people["mgr2"].id]
    c.get("/admin/view-as?manager=none")
    assert people["sv"].id in _sv(seen) and people["sv2"].id not in _sv(seen)      # სხვა მოქმედი გუნდის გარეშე → „none“
