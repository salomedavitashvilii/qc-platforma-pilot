"""Pre-QC HMAC identity and the two-team pilot: multi-surveyor links, fail-closed configuration, every read path.
Only invented data: fake personal IDs and example.com addresses."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.main import app
from app.models import PreqcSurveyorLink, PreqcSurveyorRef, Team, TeamMember
from app.security import Ctx
from app.services import preqc_identity as ID, preqc_ingest as I, preqc_stats
from conftest import make_user, make_item

BASE = json.loads((Path(__file__).parent / "preqc-example.json").read_text(encoding="utf-8"))
KEY, OLD_KEY = "synthetic-current-key-" + "k" * 20, "synthetic-previous-key-" + "o" * 20
PIDS = {"sv": "00000000011", "sv2": "00000000012", "other": "00000000013"}


def team(db, manager, *members, active=True, valid_to=None):
    t = Team(name="გუნდი " + manager.full_name, manager_id=manager.id, active=active)
    db.add(t)
    db.flush()
    db.add_all(TeamMember(team_id=t.id, user_id=m.id, valid_from=dt.date(2026, 1, 1), valid_to=valid_to) for m in members)
    db.commit()


@pytest.fixture()
def pilot(db, people, monkeypatch):
    """Both flags, a real key, the pilot of mgr and mgr2; sv and sv2 in mgr's team, `other` in the non-pilot qcm-less team."""
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", KEY)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (people["mgr"].id, people["mgr2"].id))
    for k, pid in PIDS.items():
        people[k].personal_id = pid
    db.commit()
    team(db, people["mgr"], people["sv"], people["sv2"])
    return people


def ref(who, key=KEY):
    return ID.surveyor_ref(PIDS[who], key)


def send(db, protocol, refs=None, single=None, name=None, seed="a"):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + hashlib.sha1(f"{protocol}{refs}{single}{seed}".encode()).hexdigest()
    p["protocol"]["protocol_number"] = protocol
    if refs is not None:
        p["protocol"]["surveyor_refs"] = refs
    if single is not None:
        p["protocol"]["surveyor_ref"] = single
    if name is not None:
        p["protocol"]["surveyor_name"] = name
    tid, _ = I.issue_token(db, "synthetic-" + seed)
    I.receive(db, p, p["validation_id"], tid)
    return p["validation_id"]


def sees(db, user, role, vid):
    return db.scalar(I.visible_validations(Ctx(user, role)).where(I.PreqcValidation.validation_id == vid)) is not None


# ── who sees what ──────────────────────────────────────────────────────────────────────────────
def test_two_surveyors_on_one_protocol(db, pilot):
    vid = send(db, "6100001", [ref("sv"), ref("sv2")])
    assert sees(db, pilot["sv"], D.SURVEYOR, vid) and sees(db, pilot["sv2"], D.SURVEYOR, vid)


def test_same_team_different_validations(db, pilot):
    a, b = send(db, "6100001", [ref("sv")]), send(db, "6100002", [ref("sv2")])
    assert sees(db, pilot["sv"], D.SURVEYOR, a) and not sees(db, pilot["sv"], D.SURVEYOR, b)
    assert sees(db, pilot["sv2"], D.SURVEYOR, b) and not sees(db, pilot["sv2"], D.SURVEYOR, a)
    assert sees(db, pilot["mgr"], D.FIELD_MANAGER, a) and sees(db, pilot["mgr"], D.FIELD_MANAGER, b)


def test_surveyors_of_two_pilot_teams_share_one_validation(db, pilot):
    team(db, pilot["mgr2"], pilot["other"])
    vid = send(db, "6100001", [ref("sv"), ref("other")])
    for user, role in ((pilot["sv"], D.SURVEYOR), (pilot["other"], D.SURVEYOR), (pilot["mgr"], D.FIELD_MANAGER), (pilot["mgr2"], D.FIELD_MANAGER)):
        assert sees(db, user, role, vid)


def test_own_manager_yes_other_manager_no(db, pilot):
    team(db, pilot["mgr2"], pilot["other"])
    vid = send(db, "6100001", [ref("sv")])
    assert sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)
    assert not sees(db, pilot["mgr2"], D.FIELD_MANAGER, vid)


def test_team_outside_the_pilot_sees_nothing(db, pilot, monkeypatch):
    team(db, pilot["mgr2"], pilot["other"])
    vid = send(db, "6100001", [ref("other")])
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (pilot["mgr"].id, pilot["admin"].id))
    assert not sees(db, pilot["other"], D.SURVEYOR, vid)
    assert not sees(db, pilot["mgr2"], D.FIELD_MANAGER, vid)


def test_surveyor_outside_any_team_sees_nothing(db, pilot):
    assert not sees(db, pilot["other"], D.SURVEYOR, send(db, "6100001", [ref("other")]))


@pytest.mark.parametrize("kw", [dict(active=False), dict(valid_to=dt.date(2020, 1, 1))])
def test_inactive_team_or_ended_membership(db, pilot, kw):
    team(db, pilot["mgr2"], pilot["other"], **kw)
    vid = send(db, "6100001", [ref("other")])
    assert not sees(db, pilot["mgr2"], D.FIELD_MANAGER, vid) and not sees(db, pilot["other"], D.SURVEYOR, vid)


def test_admin_sees_all_qc_roles_nothing(db, pilot):
    vid = send(db, "6100001", [ref("sv")])
    assert sees(db, pilot["admin"], D.ADMIN, vid)
    for key, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)):
        assert not sees(db, pilot[key], role, vid)


# ── name, protocol number and the QC case never grant access ──────────────────────────────────
def test_old_record_without_identity_stays_admin_only(db, pilot):
    make_item(db, pilot, protocol="6100009", surveyors=("sv",))
    vid = send(db, "6100009", name=pilot["sv"].full_name)
    assert db.get(PreqcSurveyorLink, vid).status == "matched"       # the name link is still recorded, for Admin only
    assert sees(db, pilot["admin"], D.ADMIN, vid)
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid) and not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)


# ── wrong, missing and ambiguous identity ─────────────────────────────────────────────────────
def test_wrong_hmac_is_stored_but_opens_nothing(db, pilot):
    vid = send(db, "6100001", [ID.surveyor_ref(PIDS["sv"], "another-key-of-sufficient-length-000")])
    assert sees(db, pilot["admin"], D.ADMIN, vid)
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid) and not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)


@pytest.mark.parametrize("bad", ["00000000011", "hs1-xyz", "hs1-" + "A" * 64, "hs2-" + "a" * 64])
def test_malformed_ref_is_rejected_without_echo(db, pilot, bad):
    p = copy.deepcopy(BASE)
    p["protocol"]["surveyor_refs"] = [bad]
    tid, _ = I.issue_token(db, "synthetic")
    with pytest.raises(I.HTTPException) as e:
        I.receive(db, p, p["validation_id"], tid)
    assert e.value.status_code == 422 and bad not in str(e.value.detail)


def test_duplicate_ref_in_array_is_rejected(db, pilot):
    with pytest.raises(I.HTTPException) as e:
        send(db, "6100001", [ref("sv"), ref("sv")])
    assert e.value.status_code == 422


def test_shared_personal_id_is_ambiguous(db, pilot):
    vid = send(db, "6100001", [ref("sv")])
    pilot["other"].personal_id = PIDS["sv"]
    db.commit()
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid) and not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)
    matched, ambiguous = ID.resolve_refs(db)
    assert ref("sv") in ambiguous and ref("sv") not in matched


@pytest.mark.parametrize("pid", [None, "123", "0000000001X"])
def test_missing_or_invalid_personal_id(db, pilot, pid):
    vid = send(db, "6100001", [ref("sv")])
    pilot["sv"].personal_id = pid
    db.commit()
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid)


def test_corrected_personal_id_takes_effect_at_once(db, pilot):
    vid = send(db, "6100001", [ref("sv")])
    assert sees(db, pilot["sv"], D.SURVEYOR, vid)
    pilot["sv"].personal_id = "00000000099"
    db.commit()
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid)


def test_user_registered_later_needs_no_backfill(db, pilot):
    pilot["sv"].personal_id = None
    db.commit()
    vid = send(db, "6100001", [ref("sv")])
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid)
    pilot["sv"].personal_id = PIDS["sv"]
    db.commit()
    assert sees(db, pilot["sv"], D.SURVEYOR, vid)


def test_deactivated_member_opens_nothing_for_the_manager(db, pilot):
    vid = send(db, "6100001", [ref("sv")])
    pilot["sv"].active = False
    db.commit()
    assert not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)


# ── ingest ────────────────────────────────────────────────────────────────────────────────────
def test_repeated_upload_adds_nothing(db, pilot):
    p = copy.deepcopy(BASE)
    p["protocol"]["surveyor_refs"] = [ref("sv"), ref("sv2")]
    tid, _ = I.issue_token(db, "synthetic")
    assert I.receive(db, p, p["validation_id"], tid) is False
    assert I.receive(db, p, p["validation_id"], tid) is True
    assert db.scalar(select(func.count()).select_from(PreqcSurveyorRef)) == 2


def test_single_and_array_merge_without_duplicates(db, pilot):
    vid = send(db, "6100001", [ref("sv"), ref("sv2")], single=ref("sv"))
    assert sorted(db.scalars(select(PreqcSurveyorRef.surveyor_ref).where(PreqcSurveyorRef.validation_id == vid))) == sorted([ref("sv"), ref("sv2")])


def test_older_single_ref_still_works(db, pilot):
    assert sees(db, pilot["sv"], D.SURVEYOR, send(db, "6100001", single=ref("sv")))


def test_too_many_refs_rejected(db, pilot):
    many = [ID.surveyor_ref(f"{n:011d}", KEY) for n in range(21)]
    with pytest.raises(I.HTTPException):
        send(db, "6100001", many)


# ── key rotation ──────────────────────────────────────────────────────────────────────────────
def test_previous_key_keeps_old_links_until_removed(db, pilot, monkeypatch):
    old = send(db, "6100001", [ref("sv", OLD_KEY)])
    assert not sees(db, pilot["sv"], D.SURVEYOR, old)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", (OLD_KEY,))
    new = send(db, "6100002", [ref("sv")])
    assert sees(db, pilot["sv"], D.SURVEYOR, old) and sees(db, pilot["sv"], D.SURVEYOR, new)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    assert not sees(db, pilot["sv"], D.SURVEYOR, old) and sees(db, pilot["sv"], D.SURVEYOR, new)


def test_short_previous_key_is_ignored(db, pilot, monkeypatch):
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ("short",))
    assert ID.keys() == (KEY,)


# ── configuration fails closed ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("field,require", [(False, False), (True, False), (False, True)])
def test_both_flags_are_required(db, pilot, monkeypatch, field, require):
    vid = send(db, "6100001", [ref("sv")])
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", field)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", require)
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid) and not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)
    assert sees(db, pilot["admin"], D.ADMIN, vid)


def test_both_flags_and_full_configuration_open_access(db, pilot):
    assert sees(db, pilot["sv"], D.SURVEYOR, send(db, "6100001", [ref("sv")]))


@pytest.mark.parametrize("key", ["", "too-short"])
def test_missing_or_weak_key_stays_closed(db, pilot, monkeypatch, key):
    vid = send(db, "6100001", [ref("sv")])
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", key)
    assert not sees(db, pilot["sv"], D.SURVEYOR, vid) and not sees(db, pilot["mgr"], D.FIELD_MANAGER, vid)
    assert sees(db, pilot["admin"], D.ADMIN, vid)


@pytest.mark.parametrize("ids", [(), (1, 1), tuple(range(1, 15))])
def test_incomplete_pilot_list_stays_closed(db, pilot, monkeypatch, ids):
    vid = send(db, "6100001", [ref("sv")])
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", ids)
    assert not ID.ready() and not sees(db, pilot["sv"], D.SURVEYOR, vid)


@pytest.mark.parametrize("raw,expected", [
    ("", ()), (" ", ()), ("5,5", ()), ("5,6,5", ()), ("5,x", ()), ("-5,6", ()), ("5,,6", ()), ("5,6,", ()), ("0,6", ()),
    ("5,6,7,8", (5, 6, 7, 8)), (",".join(map(str, range(1, 14))), tuple(range(1, 14))), (",".join(map(str, range(1, 15))), ()), ("٥,6", ()), ("5.0", ()), ("5", (5,)), ("5, 6", (5, 6)), ("25,31,42", (25, 31, 42))])
def test_pilot_list_parsing(raw, expected):
    assert config._pilot_manager_ids(raw) == expected


# ── the pages ─────────────────────────────────────────────────────────────────────────────────
def login(c, user, role):
    assert c.post("/login/demo", data={"user_id": user.id, "role": role, "next": "/"}, headers={"Origin": "http://testserver"},
                  follow_redirects=False).status_code == 303


@pytest.fixture()
def pages(db, pilot, monkeypatch):
    team(db, pilot["mgr2"], pilot["other"])
    mine, theirs = send(db, "6100001", [ref("sv")]), send(db, "6100002", [ref("other")])
    return pilot, mine, theirs


def test_foreign_validation_is_404_like_a_missing_one(db, pages):
    p, mine, theirs = pages
    with TestClient(app) as c:
        login(c, p["sv"], D.SURVEYOR)
        assert c.get(f"/preqc/received/{mine}").status_code == 200
        foreign, missing = c.get(f"/preqc/received/{theirs}"), c.get("/preqc/received/pqv1-" + "0" * 40)
        assert foreign.status_code == missing.status_code == 404 and foreign.text == missing.text


def test_list_shows_only_own_results(db, pages):
    p, mine, theirs = pages
    with TestClient(app) as c:
        login(c, p["sv"], D.SURVEYOR)
        html = c.get("/preqc").text
    assert "6100001" in html and "6100002" not in html and theirs not in html


def test_manager_list_is_the_team(db, pages):
    p, mine, theirs = pages
    with TestClient(app) as c:
        login(c, p["mgr2"], D.FIELD_MANAGER)
        html = c.get("/preqc").text
        assert c.get(f"/preqc/received/{mine}").status_code == 404
    assert "6100002" in html and "6100001" not in html


def test_map_json_of_a_foreign_validation_is_hidden(db, pages, monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP", True)
    p, mine, theirs = pages
    with TestClient(app) as c:
        login(c, p["sv"], D.SURVEYOR)
        assert c.get(f"/preqc/received/{theirs}/map.json").status_code in (403, 404)


def test_qc_operator_gets_403_everywhere(db, pages):
    p, mine, _ = pages
    with TestClient(app) as c:
        login(c, p["op"], D.QC_OPERATOR)
        for url in ("/preqc", "/preqc/stats", f"/preqc/received/{mine}"):
            assert c.get(url).status_code == 403


def test_item_page_of_own_case_does_not_open_unlinked_result(db, pilot):
    item = make_item(db, pilot, protocol="6100007", surveyors=("sv",))
    send(db, "6100007")
    with TestClient(app) as c:
        login(c, pilot["sv"], D.SURVEYOR)
        assert c.get(f"/preqc/validator/{item.id}").status_code == 404


def test_no_secret_in_any_page(db, pages, monkeypatch):
    p, mine, _ = pages
    with TestClient(app) as c:
        login(c, p["admin"], D.ADMIN)
        for url in ("/preqc", "/preqc/stats", f"/preqc/received/{mine}"):
            html = c.get(url).text
            assert KEY not in html and PIDS["sv"] not in html and ref("sv") not in html


# ── statistics ────────────────────────────────────────────────────────────────────────────────
def test_stats_count_every_surveyor_once_and_only_in_scope(db, pilot):
    team(db, pilot["mgr2"], pilot["other"])
    send(db, "6100001", [ref("sv"), ref("sv2")])
    send(db, "6100002", [ref("sv"), ref("other")])
    admin = preqc_stats.compute(db, Ctx(pilot["admin"], D.ADMIN), {})
    assert admin["checks"] == 2 and {r["name"]: r["checks"] for r in admin["surveyors"]} == {
        pilot["sv"].full_name: 2, pilot["sv2"].full_name: 1, pilot["other"].full_name: 1}
    mgr = preqc_stats.compute(db, Ctx(pilot["mgr"], D.FIELD_MANAGER), {})
    assert {r["name"] for r in mgr["surveyors"]} == {pilot["sv"].full_name, pilot["sv2"].full_name}     # no colleague of another team
    own = preqc_stats.compute(db, Ctx(pilot["sv2"], D.SURVEYOR), {})
    assert own["checks"] == 1 and [r["name"] for r in own["surveyors"]] == [pilot["sv2"].full_name]


def test_stats_filter_cannot_reach_a_foreign_surveyor(db, pilot):
    team(db, pilot["mgr2"], pilot["other"])
    send(db, "6100001", [ref("sv")])
    send(db, "6100002", [ref("other")])
    st = preqc_stats.compute(db, Ctx(pilot["mgr"], D.FIELD_MANAGER), {"surveyor": str(pilot["other"].id)})
    assert st["filters"]["surveyor"] is None and st["checks"] == 1


def test_stats_unknown_refs_are_counted_as_unlinked_for_admin(db, pilot):
    send(db, "6100001", [ID.surveyor_ref("00000000077", KEY)])
    st = preqc_stats.compute(db, Ctx(pilot["admin"], D.ADMIN), {})
    assert st["unlinked"] == {"unresolved": 1}


def test_stats_closed_without_configuration(db, pilot, monkeypatch):
    send(db, "6100001", [ref("sv")])
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    assert preqc_stats.compute(db, Ctx(pilot["sv"], D.SURVEYOR), {})["checks"] == 0


def test_f2_stays_admin_only_for_a_linked_surveyor(db, pages, monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2", True)
    p, mine, _ = pages
    with TestClient(app) as c:
        login(c, p["sv"], D.SURVEYOR)
        assert c.post(f"/preqc/received/{mine}/f2", headers={"Origin": "http://testserver"}).status_code in (403, 404)


def test_preqc_checks_table_is_no_bypass_for_field_roles(db, pilot):
    """A non-demo row in the legacy `preqc_checks` table never reaches field roles (list, detail, home, about)."""
    from app.models import PreqcCheck
    real = PreqcCheck(protocol_number="6177777", cadcode="202.51.00.00.000", surveyor_id=pilot["sv"].id,
                      field_manager_id=pilot["mgr"].id, score=10, status="fail", is_demo=False)
    db.add(real)
    db.commit()
    for user, role in ((pilot["sv"], D.SURVEYOR), (pilot["mgr"], D.FIELD_MANAGER)):
        c = TestClient(app)
        c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers={"origin": "http://testserver"})
        assert "6177777" not in c.get("/preqc").text
        assert c.get(f"/preqc/{real.id}").status_code == 404
        assert c.get("/").status_code == 200 and c.get("/about").status_code == 200


# ── ყველა (13) მენეჯერი: თითო — მხოლოდ საკუთარი აქტიური გუნდი (2026-12-21) ──────────────────────────────
@pytest.fixture()
def thirteen(db, people, pilot, monkeypatch):
    """13 მენეჯერი, თითოს თავისი ამზომველი და ერთი შედეგი: ლუწი — ანაბეჭდით (HMAC), კენტი — დადასტურებული სახელით."""
    from app.models import PreqcNameMapping as Map
    monkeypatch.setattr(config, "PREQC_NAME_ACCESS", True)
    rows = []
    for n, x in enumerate("აბგდევზთიკლმნ"):                       # სახელში ციფრი დაუშვებელია (safe_name)
        m, s = make_user(db, "მენეჯერი ც" + x, D.FIELD_MANAGER), make_user(db, "ამზომველი ც" + x, D.SURVEYOR)
        s.personal_id = f"{70000000000 + n}"
        db.commit()
        team(db, m, s)
        if n % 2:
            db.add(Map(name_key=s.name_key, user_id=s.id))
            db.commit()
            vid = send(db, str(6200000 + n), name=s.full_name)
        else:
            vid = send(db, str(6200000 + n), [ID.surveyor_ref(s.personal_id, KEY)])
        rows.append((m, s, vid))
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", tuple(m.id for m, _, _ in rows))
    return rows


def visible(db, user, role):
    return set(db.scalars(I.visible_validations(Ctx(user, role)).with_only_columns(I.PreqcValidation.validation_id)))


def test_thirteen_managers_each_see_only_their_own_active_team(db, thirteen):
    assert len({v for _, _, v in thirteen}) == 13
    for m, s, vid in thirteen:
        assert visible(db, m, D.FIELD_MANAGER) == visible(db, s, D.SURVEYOR) == {vid}
    (m0, s0, v0), (m1, s1, v1) = thirteen[:2]                       # ამზომველი გადავიდა: ძველი გუნდი დაიხურა, ახალი გაიხსნა
    db.query(TeamMember).filter_by(user_id=s0.id).update({"valid_to": dt.date(2026, 1, 2)})
    team(db, m1, s0)
    assert visible(db, m0, D.FIELD_MANAGER) == set() and visible(db, m1, D.FIELD_MANAGER) == {v0, v1}
    db.query(Team).filter_by(manager_id=m1.id).update({"active": False})      # გაუქმებული გუნდი აღარაფერს ხსნის
    db.commit()
    assert visible(db, m1, D.FIELD_MANAGER) == set()


def test_field_visible_off_closes_all_thirteen_managers_and_surveyors(db, thirteen, monkeypatch):
    m, _, vid = thirteen[0]
    with TestClient(app) as c:                                      # ჩართულზე გვერდი მუშაობს — შემდეგი უარი დროშისაა
        login(c, m, D.FIELD_MANAGER)
        assert c.get(f"/preqc/received/{vid}").status_code == 200 and c.get(f"/preqc/received/{thirteen[1][2]}").status_code == 404
        monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", False)
        assert c.get(f"/preqc/received/{vid}").status_code == 404 and "6200000" not in c.get("/preqc").text
    for m, s, _ in thirteen:
        assert visible(db, m, D.FIELD_MANAGER) == visible(db, s, D.SURVEYOR) == set()
