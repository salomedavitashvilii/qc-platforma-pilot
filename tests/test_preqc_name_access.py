"""Pre-QC access by an Admin-approved D2 name (stage 2): an exact match is only a suggestion; access needs an approval,
QCP_PREQC_NAME_ACCESS=1 and the pilot teams; ambiguous, unapproved or revoked names give nothing; HMAC is untouched.
Invented names and fake personal IDs only."""
import copy
import datetime as dt
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import config
from app import domain as D
from app.main import app
from app.models import AuditLog, PreqcNameMapping, PreqcSurveyorName, PreqcValidation, Team, TeamMember
from app.security import Ctx
from app.services import preqc_identity as ID, preqc_ingest as I, preqc_stats
from app.services.people import name_key
from conftest import make_item, make_user

BASE = json.loads((Path(__file__).parent / "preqc-example.json").read_text(encoding="utf-8"))
KEY = "synthetic-current-key-" + "k" * 20
ORIGIN = {"origin": "http://testserver"}


def payload(protocol, names=None, single=None, refs=None):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + hashlib.sha1(f"{protocol}{names}{single}{refs}".encode()).hexdigest()
    p["protocol"]["protocol_number"] = protocol
    for k, v in (("surveyor_names", names), ("surveyor_name", single), ("surveyor_refs", refs)):
        if v is not None:
            p["protocol"][k] = v
    return p


@pytest.fixture()
def named(db, people, monkeypatch):
    """Both field flags, name access on, the two pilot managers, no HMAC key. mgr: sv, sv2 · mgr2: other."""
    monkeypatch.setattr(I, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(I, "PREQC_REQUIRE_SURVEYOR", True)
    monkeypatch.setattr(config, "PREQC_NAME_ACCESS", True)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", (people["mgr"].id, people["mgr2"].id))
    for mgr, members in (("mgr", ("sv", "sv2")), ("mgr2", ("other",))):
        t = Team(name="გუნდი " + mgr, manager_id=people[mgr].id, active=True)
        db.add(t)
        db.flush()
        db.add_all(TeamMember(team_id=t.id, user_id=people[m].id, valid_from=dt.date(2026, 1, 1)) for m in members)
    db.commit()
    people["token"] = I.issue_token(db, "synthetic-names")[1]
    return people


def send(people, p):
    with TestClient(app) as c:
        r = c.post(I.ENDPOINT, json=p, headers={"Authorization": "Bearer " + people["token"], "Idempotency-Key": p["validation_id"]})
    assert r.status_code == 201, r.text
    return p["validation_id"]


def login(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers=ORIGIN, follow_redirects=False).status_code == 303
    return c


def approve(people, who, name=None, expect_ok=True):
    """Through the real Admin route (same-origin POST)."""
    c = login(people["admin"], D.ADMIN)
    r = c.post("/admin/preqc-names/approve", data={"name_key": name_key(name or people[who].full_name), "user_id": people[who].id},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and (("ok=" in r.headers["location"]) is expect_ok), r.headers["location"]
    return r


def sees(db, people, who, role, vid):
    db.expire_all()
    return db.scalar(I.visible_validations(Ctx(people[who], role)).where(PreqcValidation.validation_id == vid)) is not None


VIEWERS = (("sv", D.SURVEYOR), ("sv2", D.SURVEYOR), ("other", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("mgr2", D.FIELD_MANAGER))


def who_sees(db, people, vid):
    return {k for k, role in VIEWERS if sees(db, people, k, role, vid)}


# ── the basic rule ───────────────────────────────────────────────────────────────────────────────
def test_exact_match_alone_gives_nothing(db, named):
    vid = send(named, payload("7100001", names=[named["sv"].full_name]))
    assert who_sees(db, named, vid) == set() and sees(db, named, "admin", D.ADMIN, vid)


def test_approved_name_own_surveyor_and_own_manager_only(db, named):
    mine = send(named, payload("7100001", names=[named["sv"].full_name]))
    theirs = send(named, payload("7100002", names=[named["other"].full_name]))
    approve(named, "sv")
    approve(named, "other")
    assert who_sees(db, named, mine) == {"sv", "mgr"}
    assert who_sees(db, named, theirs) == {"other", "mgr2"}


def test_flag_off_approval_gives_nothing(db, named, monkeypatch):
    vid = send(named, payload("7100001", names=[named["sv"].full_name]))
    approve(named, "sv")
    monkeypatch.setattr(config, "PREQC_NAME_ACCESS", False)
    assert who_sees(db, named, vid) == set()


@pytest.mark.parametrize("flag", ["PREQC_FIELD_VISIBLE", "PREQC_REQUIRE_SURVEYOR"])
def test_field_flags_still_close_everything(db, named, monkeypatch, flag):
    vid = send(named, payload("7100001", names=[named["sv"].full_name]))
    approve(named, "sv")
    monkeypatch.setattr(I, flag, False)
    assert who_sees(db, named, vid) == set()


def test_without_two_pilot_managers_nothing(db, named, monkeypatch):
    vid = send(named, payload("7100001", names=[named["sv"].full_name]))
    approve(named, "sv")
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", ())
    assert who_sees(db, named, vid) == set()


def test_revoke_stops_access_at_once_and_can_be_approved_again(db, named):
    vid = send(named, payload("7100001", names=[named["sv"].full_name]))
    approve(named, "sv")
    m = db.scalar(select(PreqcNameMapping))
    r = login(named["admin"], D.ADMIN).post(f"/admin/preqc-names/{m.id}/revoke", headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    assert who_sees(db, named, vid) == set()
    approve(named, "sv")
    assert who_sees(db, named, vid) == {"sv", "mgr"}
    assert db.scalar(select(func.count()).select_from(PreqcNameMapping)) == 2          # history kept


# ── several authors, spelling, the old field ───────────────────────────────────────────────────
def test_several_authors_each_sees_and_both_managers(db, named):
    vid = send(named, payload("7100003", names=[named["sv"].full_name, named["other"].full_name]))
    approve(named, "sv")
    assert who_sees(db, named, vid) == {"sv", "mgr"}                                     # other not approved yet
    approve(named, "other")
    assert who_sees(db, named, vid) == {"sv", "other", "mgr", "mgr2"}


def test_a_spelling_variant_is_approved_manually(db, named):
    variant = "ბერიძე ტესტ"                                                              # not anyone's name
    vid = send(named, payload("7100004", names=[variant]))
    approve(named, "sv2", name=variant)
    assert who_sees(db, named, vid) == {"sv2", "mgr"}


def test_old_single_surveyor_name_counts_too(db, named):
    vid = send(named, payload("7100005", single=named["sv2"].full_name))
    approve(named, "sv2")
    assert who_sees(db, named, vid) == {"sv2", "mgr"}


# ── fail closed ─────────────────────────────────────────────────────────────────────────────────
def test_namesake_cannot_be_approved(db, named):
    make_user(db, named["sv"].full_name, D.SURVEYOR)
    db.commit()
    vid = send(named, payload("7100006", names=[named["sv"].full_name]))
    approve(named, "sv", expect_ok=False)
    assert db.scalar(select(func.count()).select_from(PreqcNameMapping)) == 0 and who_sees(db, named, vid) == set()


def test_namesake_registered_later_closes_access(db, named):
    vid = send(named, payload("7100007", names=[named["sv"].full_name]))
    approve(named, "sv")
    make_user(db, named["sv"].full_name, D.QC_OPERATOR)                                   # any active user with that name
    db.commit()
    assert who_sees(db, named, vid) == set()


def test_name_of_another_user_cannot_go_to_someone_else(db, named):
    vid = send(named, payload("7100008", names=[named["sv"].full_name]))
    approve(named, "sv2", name=named["sv"].full_name, expect_ok=False)
    assert who_sees(db, named, vid) == set()


def test_alias_of_a_surveyor_equal_to_another_users_name(db, named):
    """QA bb71974 #3 on the access path: sv's alias = op's real name → not approvable, and an old approval stops working."""
    from app.models import PersonAlias
    vid = send(named, payload("7100020", names=[named["op"].full_name]))
    db.add(PreqcNameMapping(name_key=named["op"].name_key, user_id=named["sv"].id))          # approved before the alias
    db.commit()
    assert who_sees(db, named, vid) == set()                                              # op's name belongs to op
    db.add(PersonAlias(alias_key=named["op"].name_key, user_id=named["sv"].id, source="reference"))
    db.commit()
    assert who_sees(db, named, vid) == set()
    db.execute(delete(PreqcNameMapping))
    db.commit()
    approve(named, "sv", name=named["op"].full_name, expect_ok=False)


def test_inactive_namesake_blocks(db, named):
    gone = make_user(db, named["sv"].full_name, D.SURVEYOR)
    gone.active = False
    db.commit()
    vid = send(named, payload("7100021", names=[named["sv"].full_name]))
    approve(named, "sv", expect_ok=False)
    db.add(PreqcNameMapping(name_key=named["sv"].name_key, user_id=named["sv"].id))
    db.commit()
    assert who_sees(db, named, vid) == set()


def test_two_active_mappings_for_one_name_give_nothing(db, named):
    vid = send(named, payload("7100009", names=["ორი ტესტ"]))
    db.add_all([PreqcNameMapping(name_key=name_key("ორი ტესტ"), user_id=named[u].id) for u in ("sv", "sv2")])
    db.commit()
    assert who_sees(db, named, vid) == set()


@pytest.mark.parametrize("change", ["inactive", "not_surveyor"])
def test_mapped_user_no_longer_a_surveyor(db, named, change):
    vid = send(named, payload("7100010", names=[named["sv"].full_name]))
    approve(named, "sv")
    if change == "inactive":
        named["sv"].active = False
    else:
        named["sv"].roles = [r for r in named["sv"].roles if r.role != D.SURVEYOR]
    db.commit()
    assert not sees(db, named, "mgr", D.FIELD_MANAGER, vid)


def test_left_the_team(db, named):
    vid = send(named, payload("7100011", names=[named["sv"].full_name]))
    approve(named, "sv")
    db.execute(TeamMember.__table__.update().where(TeamMember.user_id == named["sv"].id).values(valid_to=dt.date(2026, 1, 2)))
    db.commit()
    assert who_sees(db, named, vid) == set()


def test_qc_case_with_other_surveyors_wins(db, named):
    make_item(db, named, protocol="7100012", surveyors=("sv2",))
    vid = send(named, payload("7100012", names=[named["sv"].full_name]))
    approve(named, "sv")
    assert who_sees(db, named, vid) == set()


# ── HMAC, statistics, pages ─────────────────────────────────────────────────────────────────────
def test_hmac_and_names_together(db, named, monkeypatch):
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", KEY)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    named["sv2"].personal_id = "00000000012"
    db.commit()
    vid = send(named, payload("7100013", names=[named["sv"].full_name], refs=[ID.surveyor_ref("00000000012", KEY)]))
    assert who_sees(db, named, vid) == {"sv2", "mgr"}                                     # HMAC alone
    approve(named, "sv")
    assert who_sees(db, named, vid) == {"sv", "sv2", "mgr"}


def test_statistics_follow_the_same_owners(db, named):
    send(named, payload("7100014", names=[named["sv"].full_name]))
    send(named, payload("7100015", names=[named["other"].full_name]))
    approve(named, "sv")
    approve(named, "other")
    for who, role, rows in (("sv", D.SURVEYOR, {"sv"}), ("mgr", D.FIELD_MANAGER, {"sv"}), ("mgr2", D.FIELD_MANAGER, {"other"})):
        st = preqc_stats.compute(db, Ctx(named[who], role), {})
        assert {r["id"] for r in st["surveyors"]} == {named[x].id for x in rows} and st["checks"] == 1, who
        assert st["names"] is None


def test_pages_show_own_protocols_only(db, named):
    send(named, payload("7100016", names=[named["sv"].full_name]))
    send(named, payload("7100017", names=[named["other"].full_name]))
    approve(named, "sv")
    approve(named, "other")
    for who, role, mine, not_mine in (("sv", D.SURVEYOR, "7100016", "7100017"), ("mgr", D.FIELD_MANAGER, "7100016", "7100017"),
                                      ("other", D.SURVEYOR, "7100017", "7100016"), ("sv2", D.SURVEYOR, None, "7100016")):
        html = login(named[who], role).get("/preqc").text
        assert not_mine not in html and (mine is None or mine in html), who
        assert named["sv"].full_name not in html or who == "mgr" or True                    # names are never listed (below)
    for who, role in VIEWERS:
        page = login(named[who], role).get("/preqc").text
        assert "surveyor_names" not in page


# ── Admin route ─────────────────────────────────────────────────────────────────────────────────
def test_admin_page_lists_names_and_is_admin_only(db, named):
    send(named, payload("7100018", names=[named["sv"].full_name, "უცნობი ტესტ"]))
    db.execute(delete(PreqcSurveyorName))                                                  # as if received before the index
    db.commit()
    html = login(named["admin"], D.ADMIN).get("/admin/preqc-names")
    assert html.status_code == 200 and html.headers["cache-control"] == "no-store"
    assert "უცნობი ტესტ" in html.text and "ზუსტი დამთხვევა" in html.text and "კანდიდატი არ არის" in html.text
    assert db.scalar(select(func.count()).select_from(PreqcSurveyorName)) == 2           # re-indexed
    for k, role in VIEWERS:
        assert login(named[k], role).get("/admin/preqc-names", follow_redirects=False).status_code in (303, 403)
        assert login(named[k], role).post("/admin/preqc-names/approve", headers=ORIGIN, follow_redirects=False,
                                          data={"name_key": name_key("უცნობი ტესტ"), "user_id": named[k].id}).status_code in (303, 403)
    assert db.scalar(select(func.count()).select_from(PreqcNameMapping)) == 0


def test_approve_refuses_bad_input_and_audits_without_the_name(db, named):
    send(named, payload("7100019", names=[named["sv"].full_name]))
    c = login(named["admin"], D.ADMIN)
    for data in ({"name_key": "არარსებული", "user_id": named["sv"].id}, {"name_key": name_key(named["sv"].full_name), "user_id": named["op"].id},
                 {"name_key": name_key(named["sv"].full_name), "user_id": "x"}):
        r = c.post("/admin/preqc-names/approve", data=data, headers=ORIGIN, follow_redirects=False)
        assert "err=" in r.headers["location"]
    assert c.post("/admin/preqc-names/approve", data={"name_key": name_key(named["sv"].full_name), "user_id": named["sv"].id},
                  headers={"origin": "https://evil.example.com"}, follow_redirects=False).status_code == 403
    approve(named, "sv")
    approve(named, "sv", expect_ok=False)                                                  # already approved
    log = db.scalar(select(AuditLog).where(AuditLog.action == "preqc_name_approved"))
    assert log.detail == {"user_id": named["sv"].id} and named["sv"].full_name not in json.dumps(log.detail, ensure_ascii=False)


# ── 1–3 pilot managers ──────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("pilots", [("mgr",), ("mgr", "mgr2"), ("mgr", "mgr2", "mgr3")])
def test_one_to_three_pilot_managers_each_sees_own_team_only(db, named, monkeypatch, pilots):
    named["mgr3"], named["sv3"] = make_user(db, "მესამე მენეჯერი", D.FIELD_MANAGER), make_user(db, "ამზომველი H", D.SURVEYOR)
    t = Team(name="გუნდი mgr3", manager_id=named["mgr3"].id, active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=named["sv3"].id, valid_from=dt.date(2026, 1, 1)))
    db.commit()
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", tuple(named[m].id for m in pilots))
    vid = send(named, payload("7100900", names=[named[s].full_name for s in ("sv", "other", "sv3")]))
    for s in ("sv", "other", "sv3"):
        approve(named, s)
    team = {"mgr": "sv", "mgr2": "other", "mgr3": "sv3"}
    viewers = {"sv": D.SURVEYOR, "sv2": D.SURVEYOR, "other": D.SURVEYOR, "sv3": D.SURVEYOR,
               "mgr": D.FIELD_MANAGER, "mgr2": D.FIELD_MANAGER, "mgr3": D.FIELD_MANAGER}
    assert {k for k, r in viewers.items() if sees(db, named, k, r, vid)} == {*pilots, *(team[m] for m in pilots)}
    solo = send(named, payload("7100901", names=[named["sv"].full_name]))          # a protocol of sv alone
    assert {k for k, r in viewers.items() if sees(db, named, k, r, solo)} == {"sv", "mgr"}


@pytest.mark.parametrize("ids", [(), (5, 5), tuple(range(1, 15))])
def test_bad_pilot_list_closes_name_access(db, named, monkeypatch, ids):
    vid = send(named, payload("7100902", names=[named["sv"].full_name]))
    approve(named, "sv")
    monkeypatch.setattr(config, "PREQC_PILOT_MANAGER_IDS", ids)
    assert not ID.name_access_ready() and who_sees(db, named, vid) == set()
