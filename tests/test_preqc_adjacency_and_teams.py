"""Map v2 neighbours = a real common boundary (7 m candidates, 0.15 m tolerance, >= 1 m shared); Pre-QC team scope:
surveyor own, field manager own + team, Admin all; F2 text stays Admin-only. Synthetic data only."""
import datetime as dt
import math

import pytest

from app import domain as D
from app import scope
from app.models import QcItem, Team, TeamMember
from app.services import preqc_adjacency as adj
from app.services import preqc_map
from conftest import make_item
from test_preqc_access import Ctx
from test_preqc_ingest import field_client, sent_case  # noqa: F401
from test_preqc_map_summary import VID, enabled, fixture, put_map, token  # noqa: F401 — fixtures
from test_preqc_map_v2 import feat, get_map

LON, LAT = 44.8, 41.7
KX = 1 / (adj._M_PER_DEG * math.cos(math.radians(LAT)))       # degrees of longitude per metre
KY = 1 / adj._M_PER_DEG


def box(x0, y0, x1, y1):
    """A rectangle given in metres east / north of (LON, LAT)."""
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return {"type": "Polygon", "coordinates": [[[round(LON + x * KX, 6), round(LAT + y * KY, 6)] for x, y in pts]]}


PARCEL = box(0, 0, 40, 30)


def kept(neighbour, links=()):
    features = [feat({"role": "parcel", "cadcode": "000.00.00.00.000.001"}, PARCEL),
                feat({"role": "neighbour", "cadcode": "000.00.00.00.000.090"}, neighbour)]
    out, removed = adj.neighbours(features, list(links))
    return removed == 0


@pytest.mark.parametrize("name,geometry,adjacent", [
    ("common east edge", box(40, 0, 70, 30), True),
    ("common edge 1.5 m long", box(40, 28.5, 60, 50), True),
    ("common edge 0.5 m long", box(40, 29.5, 60, 50), False),            # < 1 m shared
    ("only a corner", box(40, 30, 60, 50), False),
    ("corner, 0.4 m apart", box(40.4, 30.4, 60, 50), False),            # no round caps: a corner is not a boundary
    ("diagonal corner overlap 0.3 m", box(39.7, 29.7, 60, 50), False),
    ("0.1 m gap (digitising)", box(40.1, 0, 70, 30), True),              # within Luka's 0.15 m (a975cbb)
    ("0.14 m gap", box(40.14, 0, 70, 30), True),
    ("0.2 m gap", box(40.2, 0, 70, 30), False),
    ("0.3 m gap", box(40.3, 0, 70, 30), False),
    ("0.4 m gap", box(40.4, 0, 70, 30), False),
    ("0.5 m gap", box(40.5, 0, 70, 30), False),
    ("0.1 m gap, 1.5 m common", box(40.1, 28.5, 60, 50), True),
    ("0.1 m gap, 0.8 m common", box(40.1, 29.2, 60, 50), False),      # < 1 m shared
    ("5 m away (candidate, not adjacent)", box(45, 0, 70, 30), False),
    ("30 m away", box(70, 0, 90, 30), False),
])
def test_common_boundary(name, geometry, adjacent):
    assert kept(geometry) is adjacent, name


def test_a_linked_neighbour_is_kept_even_without_a_common_boundary():
    link = {"code": "GIS_ADJ_SAME_PERSON", "role": "neighbour", "ref": "000.00.00.00.000.090"}
    assert kept(box(70, 0, 90, 30), [link])


def test_without_the_parcel_only_linked_neighbours_stay():
    features = [feat({"role": "neighbour", "cadcode": "000.00.00.00.000.090"}, box(40, 0, 70, 30))]
    assert adj.neighbours(features, []) == ([], 1)


def test_shared_length_is_measured_in_metres():
    project = lambda p: ((p[0] - LON) / KX, (p[1] - LAT) / KY)     # noqa: E731
    segs, parcel = adj._segments(box(40, 0, 70, 30), project), adj._segments(PARCEL, project)
    assert abs(adj.shared_length(segs, parcel) - 30) < 0.1             # the common edge only (6-decimal rounding ≈ 2 cm)


# ── through the Receiver: read and summary agree, the stored row is unchanged ─────────────────
def far_map():
    doc = fixture.build()
    doc["schema_version"] = preqc_map.V2
    parcel = doc["features"][0]["geometry"]["coordinates"][0]
    lon, lat = parcel[0]
    near = [[lon - 0.0003, lat], [lon, lat], [lon, lat + 0.0002], [lon - 0.0003, lat + 0.0002], [lon - 0.0003, lat]]
    far = [[x - 0.001, y] for x, y in near]
    doc["features"] += [feat({"role": "neighbour", "cadcode": "000.00.00.00.000.081"}, {"type": "Polygon", "coordinates": [near]}),
                        feat({"role": "neighbour", "cadcode": "000.00.00.00.000.082"}, {"type": "Polygon", "coordinates": [far]})]
    for role in preqc_map.CONTEXT_ROLES:
        doc["layers"][role] = {"status": "ok", "count": sum(f["properties"]["role"] == role for f in doc["features"])}
    doc["layers"]["neighbour"] = {"status": "limited", "count": 2, "total": 5}
    return doc


def test_read_and_summary_drop_the_far_neighbour(db, people, item, token, enabled):
    assert put_map(far_map(), token).status_code == 201
    body = get_map(people).json()
    assert [f["properties"]["cadcode"] for f in body["features"] if f["properties"]["role"] == "neighbour"] == \
           ["000.00.00.00.000.081"]
    assert body["layers"]["neighbour"] == {"status": "limited", "count": 1, "total": 4}
    s = preqc_map.summaries(db, [db.get(preqc_map.PreqcValidation, VID)])[VID]
    assert s["counts"]["neighbour"] == 1
    assert len([f for f in db.get(preqc_map.PreqcMap, VID).body["features"] if f["properties"]["role"] == "neighbour"]) == 2


# ── team scope ─────────────────────────────────────────────────────────────────
def team(db, manager, *members, active=True, valid_to=None):
    t = Team(name="გუნდი", manager_id=manager.id, active=active)
    db.add(t)
    db.flush()
    for m in members:
        db.add(TeamMember(team_id=t.id, user_id=m.id, valid_to=valid_to))
    db.commit()
    return t


@pytest.fixture()
def team_case(db, people):
    """A case of surveyor `other`, whose responsible manager is `mgr` — not `mgr2`."""
    case = make_item(db, people, protocol="6100777", surveyors=("other",))
    sent_case(db, case)
    return case


def sees(db, people, key, role, case):
    return bool(db.scalars(scope.preqc_items_query(Ctx(people[key], role)).where(QcItem.id == case.id)).all())


@pytest.mark.parametrize("setup,visible", [
    (lambda db, p: team(db, p["mgr2"], p["other"]), True),                                 # mgr2's team member
    (lambda db, p: team(db, p["mgr2"], p["sv"]), False),                                   # another member
    (lambda db, p: team(db, p["mgr2"], p["other"], active=False), False),                  # inactive team
    (lambda db, p: team(db, p["mgr2"], p["other"], valid_to=dt.date(2020, 1, 1)), False),  # membership ended
    (lambda db, p: team(db, p["mgr"], p["other"]), False),                                 # someone else's team
    (lambda db, p: None, False),
])
def test_field_manager_sees_the_cases_of_its_team(db, people, team_case, setup, visible):
    setup(db, people)
    assert sees(db, people, "mgr2", D.FIELD_MANAGER, team_case) is visible


def test_surveyor_sees_only_its_own_and_admin_all(db, people, team_case):
    assert sees(db, people, "other", D.SURVEYOR, team_case) and not sees(db, people, "sv", D.SURVEYOR, team_case)
    assert sees(db, people, "mgr", D.FIELD_MANAGER, team_case) and sees(db, people, "admin", D.ADMIN, team_case)
    assert not sees(db, people, "qcm", D.QC_MANAGER, team_case) and not sees(db, people, "op", D.QC_OPERATOR, team_case)


def test_unsent_team_case_stays_hidden(db, people, team_case):
    team(db, people["mgr2"], people["other"])
    team_case.first_sent_at = None
    db.commit()
    assert not sees(db, people, "mgr2", D.FIELD_MANAGER, team_case)


# ── before QC: a validation is visible through its token's owner (surveyor) and the owner's team ─────────────
from app.models import PreqcTokenOwner, PreqcValidation  # noqa: E402
from app.services import preqc_ingest  # noqa: E402
from test_preqc_ingest import send  # noqa: E402


def payload(protocol):
    import json
    from pathlib import Path
    body = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    body["protocol"]["protocol_number"] = protocol
    return body


@pytest.fixture()
def pre_qc(db, people, monkeypatch):
    """A validation of a protocol that QC does not know yet, sent with a token whose owner is surveyor `other`."""
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    ident, raw = preqc_ingest.issue_token(db, "workpc-other")
    db.add(PreqcTokenOwner(token_id=ident, user_id=people["other"].id))
    db.commit()
    body = payload(protocol="7700001")
    assert send(body, raw).status_code == 201
    assert db.scalar(scope.select(QcItem).where(QcItem.protocol_number == "7700001")) is None
    return body["validation_id"]


@pytest.mark.parametrize("key,role,setup,visible", [
    ("other", D.SURVEYOR, None, True),                                      # the owner
    ("sv", D.SURVEYOR, None, False),                                        # another surveyor
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"]), True),       # owner's manager
    ("mgr", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"]), False),       # another team
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"], active=False), False),
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"], valid_to=dt.date(2020, 1, 1)), False),
    ("qcm", D.QC_MANAGER, None, False), ("op", D.QC_OPERATOR, None, False),
    ("admin", D.ADMIN, None, True),
])
def test_pre_qc_visibility_by_token_owner(db, people, pre_qc, key, role, setup, visible):
    if setup:
        setup(db, people)
    ctx = Ctx(people[key], role)
    assert bool(db.scalars(preqc_ingest.visible_validations(ctx).where(PreqcValidation.validation_id == pre_qc)).all())         is visible


def test_pre_qc_pages_for_the_owner_and_the_team_only(db, people, pre_qc):
    team(db, people["mgr2"], people["other"])
    for key, ok in (("other", True), ("mgr2", True), ("sv", False), ("mgr", False)):
        with field_client(people, key) as c:
            page = c.get("/preqc")
            detail = c.get(f"/preqc/received/{pre_qc}")
            f2 = c.post(f"/preqc/received/{pre_qc}/f2", headers={"origin": "http://testserver"})
        assert (f"/preqc/received/{pre_qc}" in page.text) is ok, key
        assert detail.status_code == (200 if ok else 404), key
        assert f2.status_code in (403, 404)                                 # F2 text: never a field role


def test_pre_qc_without_owner_is_admin_only(db, people, monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    ident, raw = preqc_ingest.issue_token(db, "workpc-shared")
    body = payload(protocol="7700002")
    assert send(body, raw).status_code == 201
    for key, role in (("other", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert not db.scalars(preqc_ingest.visible_validations(Ctx(people[key], role))
                              .where(PreqcValidation.validation_id == body["validation_id"])).all()


def test_pre_qc_hidden_when_field_visibility_is_off(db, people, pre_qc, monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", False)
    assert not db.scalars(preqc_ingest.visible_validations(Ctx(people["other"], D.SURVEYOR))).all()


def test_admin_assigns_and_removes_the_owner(db, people):
    from test_preqc_access import login
    ident, _ = preqc_ingest.issue_token(db, "workpc-x")
    origin = {"origin": "http://testserver"}
    with login(people["admin"], D.ADMIN) as c:
        assert people["other"].full_name in c.get("/admin/preqc-tokens").text
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": people["other"].id}, headers=origin,
                      follow_redirects=False).status_code == 303
        db.expire_all()
        assert db.get(PreqcTokenOwner, ident).user_id == people["other"].id
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": people["mgr"].id}, headers=origin,
                      follow_redirects=False).status_code == 422                  # not a surveyor
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": ""}, headers=origin,
                      follow_redirects=False).status_code == 303
        db.expire_all()
        assert db.get(PreqcTokenOwner, ident) is None
    with login(people["mgr"], D.FIELD_MANAGER) as c:
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": people["other"].id}, headers=origin,
                      follow_redirects=False).status_code in (303, 403)
    db.expire_all()
    assert db.get(PreqcTokenOwner, ident) is None
