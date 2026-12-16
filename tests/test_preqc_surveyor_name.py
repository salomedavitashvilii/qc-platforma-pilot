# -*- coding: utf-8 -*-
"""Pre-QC: D2-ის სახელი (`protocol.surveyor_name`) → ერთი რეგისტრირებული ამზომველი. გაურკვეველი → მხოლოდ Admin.
მხოლოდ სინთეტიკური მონაცემი."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import PreqcSurveyorLink, Team, TeamMember
from app.security import Ctx
from app.services import preqc_ingest as I
from conftest import make_item, make_user

BASE = json.loads((Path(__file__).parent / "preqc-example.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def visible(monkeypatch):
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", False)


@pytest.fixture
def token(db):
    tid, _ = I.issue_token(db, "synthetic-test")
    return tid


@pytest.fixture
def team(db, people):
    t = Team(name="ტესტის გუნდი", manager_id=people["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["sv"].id, valid_from=dt.date(2026, 1, 1)))
    db.commit()


def send(db, token, protocol, name=None, seed="a"):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + hashlib.sha1(f"{protocol}{name}{seed}".encode()).hexdigest()
    p["protocol"]["protocol_number"] = protocol
    if name is not None:
        p["protocol"]["surveyor_name"] = name
    dup = I.receive(db, p, p["validation_id"], token)
    return p["validation_id"], dup


def who_sees(db, people, vid):
    out = set()
    for key, role in (("sv", D.SURVEYOR), ("sv2", D.SURVEYOR), ("other", D.SURVEYOR), ("mgr", D.FIELD_MANAGER),
                      ("mgr2", D.FIELD_MANAGER), ("admin", D.ADMIN), ("op", D.QC_OPERATOR)):
        ids = set(db.scalars(I.visible_validations(Ctx(people[key], role)).with_only_columns(
            I.PreqcValidation.validation_id)))
        if vid in ids:
            out.add(key)
    return out


def case(db, people, protocol="6100001"):
    it = make_item(db, people, protocol=protocol)          # ამზომველები: sv, sv2
    it.first_sent_at = dt.datetime.now()
    db.commit()
    return it


def test_unique_name_on_case_goes_to_that_surveyor_and_team_only(db, people, token, team):
    case(db, people)
    vid, _ = send(db, token, "6100001", people["sv"].full_name)
    assert db.get(PreqcSurveyorLink, vid).status == "matched"
    assert who_sees(db, people, vid) == {"admin"}          # the name link is recorded, but a name never grants access


def test_name_not_on_case_is_conflict_admin_only(db, people, token, team):
    case(db, people)
    vid, _ = send(db, token, "6100001", people["other"].full_name)
    assert db.get(PreqcSurveyorLink, vid).status == "conflict"
    assert who_sees(db, people, vid) == {"admin"}


@pytest.mark.usefixtures("preqc_kept_history")
def test_unknown_and_ambiguous_names_admin_only(db, people, token, team):
    case(db, people)
    make_user(db, people["sv2"].full_name, D.SURVEYOR)                 # ორი ერთნაირი სახელი
    db.commit()
    v1, _ = send(db, token, "6100001", "უცნობი ამზომველი")
    v2, _ = send(db, token, "6100001", people["sv2"].full_name)
    assert db.get(PreqcSurveyorLink, v1).status == "unresolved"
    assert db.get(PreqcSurveyorLink, v2).status == "ambiguous"
    assert who_sees(db, people, v1) == {"admin"} and who_sees(db, people, v2) == {"admin"}


def test_before_qc_unique_name_visible_to_surveyor(db, people, token, team):
    vid, _ = send(db, token, "6199999", people["sv"].full_name)       # QC შემთხვევა ჯერ არ არის
    assert who_sees(db, people, vid) == {"admin"}


def test_without_name_old_rule_and_strict_mode(db, people, token, team, monkeypatch):
    case(db, people)
    vid, _ = send(db, token, "6100001")
    assert db.get(PreqcSurveyorLink, vid) is None
    assert who_sees(db, people, vid) == {"admin"}                    # a protocol number never grants access
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    assert who_sees(db, people, vid) == {"admin"}                    # მკაცრი რეჟიმი — სახელის გარეშე არავის


def test_resend_is_duplicate_without_second_link(db, people, token, team):
    case(db, people)
    vid, dup = send(db, token, "6100001", people["sv"].full_name)
    vid2, dup2 = send(db, token, "6100001", people["sv"].full_name)
    assert (dup, dup2, vid) == (False, True, vid2)
    assert len(db.scalars(select(PreqcSurveyorLink)).all()) == 1


def test_field_visibility_off_hides_everything(db, people, token, team, monkeypatch):
    case(db, people)
    vid, _ = send(db, token, "6100001", people["sv"].full_name)
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", False)
    assert who_sees(db, people, vid) == {"admin"}
