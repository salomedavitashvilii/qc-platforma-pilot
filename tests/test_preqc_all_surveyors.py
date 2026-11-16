# -*- coding: utf-8 -*-
"""QCP_PREQC_ALL_SURVEYORS=1: an active surveyor sees **only his own** approved-name results without the pilot team.
Everything else still holds: approval, namesake, case surveyors, other people's results, field manager scope.
Invented names only."""
from app import config
from app import domain as D
from conftest import make_user
from test_preqc_name_access import approve, named, payload, send, sees  # noqa: F401  (fixture)


def outsider(db, named, name="გარე ამზომველი"):
    named["out"] = make_user(db, name, D.SURVEYOR)
    named["out_mgr"] = make_user(db, "გარე მენეჯერი", D.FIELD_MANAGER)
    db.commit()
    return named


def test_switch_off_keeps_the_pilot_team_rule(db, named):
    p = outsider(db, named)
    vid = send(p, payload("7200001", names=[p["out"].full_name]))
    approve(p, "out")
    assert not sees(db, p, "out", D.SURVEYOR, vid)                             # not in a pilot team → nothing


def test_switch_on_own_results_only(db, named, monkeypatch):
    p = outsider(db, named)
    monkeypatch.setattr(config, "PREQC_ALL_SURVEYORS", True)
    mine = send(p, payload("7200002", names=[p["out"].full_name]))
    other = send(p, payload("7200003", names=[p["sv"].full_name]))
    unapproved = send(p, payload("7200004", names=["სხვა გარე ამზომველი"]))
    approve(p, "out")
    approve(p, "sv")
    assert sees(db, p, "out", D.SURVEYOR, mine)
    assert not sees(db, p, "out", D.SURVEYOR, other)                             # never someone else's
    assert not sees(db, p, "out", D.SURVEYOR, unapproved)
    assert sees(db, p, "sv", D.SURVEYOR, other) and sees(db, p, "mgr", D.FIELD_MANAGER, other)   # pilot path unchanged
    assert not sees(db, p, "mgr", D.FIELD_MANAGER, mine)                         # pilot manager: only his team
    assert not sees(db, p, "out_mgr", D.FIELD_MANAGER, mine)                     # non-pilot manager: nothing


def test_switch_on_still_needs_an_approval_and_no_namesake(db, named, monkeypatch):
    p = outsider(db, named)
    monkeypatch.setattr(config, "PREQC_ALL_SURVEYORS", True)
    vid = send(p, payload("7200005", names=[p["out"].full_name]))
    assert not sees(db, p, "out", D.SURVEYOR, vid)                               # name match alone → nothing
    approve(p, "out")
    assert sees(db, p, "out", D.SURVEYOR, vid)
    make_user(db, p["out"].full_name, D.SURVEYOR)                                # a namesake appears later
    db.commit()
    assert not sees(db, p, "out", D.SURVEYOR, vid)


def test_switch_on_needs_name_access_and_field_flags(db, named, monkeypatch):
    p = outsider(db, named)
    monkeypatch.setattr(config, "PREQC_ALL_SURVEYORS", True)
    vid = send(p, payload("7200006", names=[p["out"].full_name]))
    approve(p, "out")
    monkeypatch.setattr(config, "PREQC_NAME_ACCESS", False)
    assert not sees(db, p, "out", D.SURVEYOR, vid)
