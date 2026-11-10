"""Pre-QC D2 names, shadow mode (stage 1): `protocol.surveyor_names` is accepted and stored with the payload, Admin sees
counts only, and a name never grants access or changes attribution. Invented names and fake personal IDs only."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.main import app
from app.models import PersonAlias, PreqcSurveyorLink, PreqcValidation, Team, TeamMember
from app.security import Ctx
from app.services import preqc_identity as ID, preqc_ingest as I, preqc_stats
from conftest import make_item, make_user

BASE = json.loads((Path(__file__).parent / "preqc-example.json").read_text(encoding="utf-8"))
KEY = "synthetic-current-key-" + "k" * 20
MARKER = "ტესტიშვილი"                                       # appears only inside the synthetic D2 names


def payload(protocol="9990001", names=None, single=None, refs=None, seed="a"):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + hashlib.sha1(f"{protocol}{names}{single}{refs}{seed}".encode()).hexdigest()
    p["protocol"]["protocol_number"] = protocol
    for k, v in (("surveyor_names", names), ("surveyor_name", single), ("surveyor_refs", refs)):
        if v is not None:
            p["protocol"][k] = v
    return p


@pytest.fixture()
def token(db):
    return I.issue_token(db, "synthetic-names")[1]


def post(token, p):
    with TestClient(app) as c:
        return c.post(I.ENDPOINT, json=p, headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})


@pytest.fixture()
def pilot(db, people, monkeypatch):
    """Everything the HMAC pilot needs, so a missing name gate would show up as access."""
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", KEY)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (people["mgr"].id, people["mgr2"].id))
    people["sv"].personal_id, people["sv2"].personal_id = "00000000011", "00000000012"
    t = Team(name="გუნდი", manager_id=people["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add_all(TeamMember(team_id=t.id, user_id=u.id) for u in (people["sv"], people["sv2"]))
    db.commit()
    return people


def sees(db, user, role, vid):
    db.expire_all()
    return db.scalar(I.visible_validations(Ctx(user, role)).where(PreqcValidation.validation_id == vid)) is not None


# ── contract ───────────────────────────────────────────────────────────────────────────────────
def test_names_are_accepted_and_stored_with_the_payload(db, token):
    names = ["ნინო " + MARKER, "გიორგი " + MARKER]
    p = payload(names=names)
    assert post(token, p).status_code == 201
    assert db.get(PreqcValidation, p["validation_id"]).payload["protocol"]["surveyor_names"] == names
    assert db.scalar(select(func.count()).select_from(PreqcSurveyorLink)) == 0     # no link row: no attribution by itself


@pytest.mark.parametrize("names", [[], ["ა"] * 2, ["ნინო 0000000001"], ["ნინო\nტესტი"], [""], ["x" * 201],
                                   [f"სახელი {chr(4304 + i)}" for i in range(21)], [5]])
def test_bad_names_are_refused(db, token, names):
    r = post(token, payload(names=names))
    assert r.status_code == 422 and MARKER not in r.text


@pytest.mark.parametrize("bad", ["ნინო ტესტი\n", "ნინო ტესტი\r", "ნინო ١٢٣", "ნინო ²", "ნინო Ⅷ",
                                 "ნინო​ტესტი", "ნინო ०"])
def test_trailing_control_and_unicode_digits_are_refused(db, token, bad):
    """QA bb71974 #1, #2: schema `$` lets a final newline through and only knows ASCII digits — the code check closes both."""
    assert post(token, payload(names=["სხვა ტესტი", bad])).status_code == 422


def test_twenty_authors_is_the_limit_for_both_fields_together(db, token):
    """QA bb71974 #5: at most 20 distinct authors across surveyor_names + surveyor_name; never silently cut."""
    twenty = [f"სახელი {chr(0x10D0 + i)}" for i in range(20)]
    assert post(token, payload("9990101", names=twenty, single="სხვა ლეგასი")).status_code == 422
    assert post(token, payload("9990102", names=twenty, single=twenty[3])).status_code == 201          # same author
    assert post(token, payload("9990103", names=twenty[:19], single="სხვა ლეგასი")).status_code == 201
    assert ID.name_shadow(db)["names"] == 40


def test_alias_equal_to_another_users_real_name_is_ambiguous(db, people, token):
    """QA bb71974 #3: a surveyor's alias = a QC operator's real name → two people, never `matched`."""
    db.add(PersonAlias(alias_key=people["op"].name_key, user_id=people["sv"].id, source="reference"))
    db.commit()
    assert ID.resolve_name(db, people["op"].full_name)[0] == "ambiguous"
    assert post(token, payload(names=[people["op"].full_name])).status_code == 201
    assert ID.name_shadow(db)["pairs"] == {"matched": 0, "unresolved": 0, "ambiguous": 1, "conflict": 0}


def test_old_single_name_is_unchanged(db, people, token):
    p = payload(single=people["sv"].full_name)
    assert post(token, p).status_code == 201
    link = db.get(PreqcSurveyorLink, p["validation_id"])
    assert (link.status, link.surveyor_id) == ("matched", people["sv"].id)


def test_payload_names_dedupe_and_merge_the_old_field():
    got = ID.payload_names({"surveyor_names": ["ნინო  " + MARKER, "ნინო " + MARKER, "გიორგი " + MARKER],
                            "surveyor_name": "გიორგი" + " " + MARKER})
    assert got == ["ნინო " + MARKER, "გიორგი " + MARKER]
    assert ID.payload_names({}) == [] and ID.payload_names({"surveyor_name": None}) == []


# ── no access, no attribution ───────────────────────────────────────────────────────────────────
def test_a_matching_name_grants_no_access(db, pilot, token):
    p = payload(names=[pilot["sv"].full_name, pilot["sv2"].full_name])
    assert post(token, p).status_code == 201
    vid = p["validation_id"]
    for k, role in (("sv", D.SURVEYOR), ("sv2", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("mgr2", D.FIELD_MANAGER)):
        assert not sees(db, pilot[k], role, vid), k
    assert sees(db, pilot["admin"], D.ADMIN, vid)


def test_hmac_access_is_unchanged_and_names_do_not_widen_it(db, pilot, token):
    p = payload(names=[pilot["sv2"].full_name], refs=[ID.surveyor_ref("00000000011", KEY)])
    assert post(token, p).status_code == 201
    vid = p["validation_id"]
    assert sees(db, pilot["sv"], D.SURVEYOR, vid) and sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)
    assert not sees(db, pilot["sv2"], D.SURVEYOR, vid)                     # named only → nothing


def test_names_do_not_change_statistics_attribution(db, pilot, token):
    assert post(token, payload(names=[pilot["sv"].full_name])).status_code == 201
    st = preqc_stats.compute(db, Ctx(pilot["admin"], D.ADMIN), {})
    assert st["surveyors"] == [] and st["unlinked"] == {"no_name": 1}


# ── Admin diagnostics ───────────────────────────────────────────────────────────────────────────
def test_shadow_counts_each_status(db, people, token):
    make_user(db, "ორი " + MARKER, D.SURVEYOR)
    make_user(db, "ორი " + MARKER, D.SURVEYOR)                  # namesakes → ambiguous
    db.commit()
    make_item(db, people, protocol="6100001", surveyors=("sv",))   # case says sv → sv2 here is a conflict
    for p in (payload("6100001", names=[people["sv"].full_name, people["sv2"].full_name]),
              payload("9990002", names=[people["sv"].full_name, "უცნობი " + MARKER, "ორი " + MARKER]),
              payload("9990003", single="უცნობი " + MARKER),
              payload("9990004")):
        assert post(token, p).status_code == 201
    n = ID.name_shadow(db)
    assert (n["validations"], n["with_names"], n["several"], n["names"], n["distinct"]) == (4, 3, 2, 6, 4)
    assert n["pairs"] == {"matched": 2, "unresolved": 2, "ambiguous": 1, "conflict": 1}
    assert n["distinct_by_status"] == {"matched": 1, "unresolved": 1, "ambiguous": 1, "conflict": 1}


def test_shadow_writes_nothing(db, people, token):
    assert post(token, payload(names=[people["sv"].full_name])).status_code == 201
    before = db.scalar(select(func.count()).select_from(PreqcSurveyorLink))
    ID.name_shadow(db)
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(PreqcSurveyorLink)) == before == 0


def login(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers={"origin": "http://testserver"},
                  follow_redirects=False).status_code == 303
    return c


def test_admin_page_shows_counts_but_never_the_names(db, pilot, token):
    assert post(token, payload(names=["უცნობი " + MARKER], refs=[ID.surveyor_ref("00000000011", KEY)])).status_code == 201
    html = login(pilot["admin"], D.ADMIN).get("/preqc/stats").text
    assert 'id="preqc-names-shadow"' in html and "შესაძლო უნიკალური დამთხვევა" in html and MARKER not in html
    for k, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):     # they see the result (ref), not the names
        c = login(pilot[k], role)
        for url in ("/preqc/stats", "/preqc"):
            page = c.get(url).text
            assert 'id="preqc-names-shadow"' not in page and MARKER not in page, (k, url)
