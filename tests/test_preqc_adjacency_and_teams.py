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
    ("0.1 m gap (digitising)", box(40.1, 0, 70, 30), True),              # within 0.15 m
    ("0.5 m gap", box(40.5, 0, 70, 30), False),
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
    assert 30 <= adj.shared_length(segs, parcel) <= 30 + 4 * adj.TOLERANCE_M      # corners add at most the tolerance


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
