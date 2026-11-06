"""Map v2 neighbours = a real common boundary (7 m candidates, 0.15 m tolerance, >= 1 m shared); Pre-QC team scope:
surveyor own, field manager own + team (by QC case only), Admin all; F2 text stays Admin-only. Synthetic data only."""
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
    ("0.45 m gap", box(40.45, 0, 70, 30), False),
    ("0.6 m gap", box(40.6, 0, 70, 30), False),
    ("5 m away (candidate, not adjacent)", box(45, 0, 70, 30), False),
    ("30 m away", box(70, 0, 90, 30), False),
])
def test_common_boundary(name, geometry, adjacent):
    assert kept(geometry) is adjacent, name


def test_a_link_never_makes_a_far_parcel_a_neighbour():
    """QA P2 (1fe1466): 30 m away + a finding link -> not adjacent; kept apart (`adjacent: false`) so the link stays."""
    link = {"code": "GIS_ADJ_SAME_PERSON", "role": "neighbour", "ref": "000.00.00.00.000.090"}
    assert not kept(box(70, 0, 90, 30), [link])
    features = [feat({"role": "parcel", "cadcode": "000.00.00.00.000.001"}, PARCEL),
                feat({"role": "neighbour", "cadcode": "000.00.00.00.000.090"}, box(70, 0, 90, 30))]
    out, apart = adj.neighbours(features, [link])
    assert apart == 1 and out[1]["properties"] == {"role": "neighbour", "cadcode": "000.00.00.00.000.090", "adjacent": False}
    assert "adjacent" not in features[1]["properties"]                           # the stored feature is not touched


def test_a_linked_adjacent_neighbour_is_a_plain_neighbour():
    link = {"code": "GIS_BOUNDARY_TYPE", "role": "neighbour", "ref": "000.00.00.00.000.090"}
    features = [feat({"role": "parcel", "cadcode": "000.00.00.00.000.001"}, PARCEL),
                feat({"role": "neighbour", "cadcode": "000.00.00.00.000.090"}, box(40, 0, 70, 30))]
    out, apart = adj.neighbours(features, [link])
    assert apart == 0 and "adjacent" not in out[1]["properties"]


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


# ── before QC: a token's owner never opens a validation (one Desktop sends several surveyors' protocols) ─────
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
    """A validation of a protocol that QC does not know yet, sent with a token that still has an (old) owner row."""
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    ident, raw = preqc_ingest.issue_token(db, "workpc-other")
    db.add(PreqcTokenOwner(token_id=ident, user_id=people["other"].id))
    db.commit()
    body = payload(protocol="7700001")
    assert send(body, raw).status_code == 201
    assert db.scalar(scope.select(QcItem).where(QcItem.protocol_number == "7700001")) is None
    return body["validation_id"]


def visible(db, ctx, vid):
    return bool(db.scalars(preqc_ingest.visible_validations(ctx).where(PreqcValidation.validation_id == vid)).all())


@pytest.mark.parametrize("key,role", [("other", D.SURVEYOR), ("sv", D.SURVEYOR), ("mgr2", D.FIELD_MANAGER),
                                      ("mgr", D.FIELD_MANAGER), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)])
def test_pre_qc_is_admin_only_even_with_a_token_owner(db, people, pre_qc, key, role):
    team(db, people["mgr2"], people["other"])
    assert not visible(db, Ctx(people[key], role), pre_qc)
    assert visible(db, Ctx(people["admin"], D.ADMIN), pre_qc)


def test_pre_qc_pages_and_api_for_field_roles_are_404(db, people, pre_qc):
    team(db, people["mgr2"], people["other"])
    for key in ("other", "mgr2", "sv", "mgr"):
        with field_client(people, key) as c:
            assert f"/preqc/received/{pre_qc}" not in c.get("/preqc").text, key
            assert c.get(f"/preqc/received/{pre_qc}").status_code == 404, key
            assert c.get(f"/preqc/received/{pre_qc}/map.json").status_code in (403, 404), key
            assert c.post(f"/preqc/received/{pre_qc}/f2", headers={"origin": "http://testserver"}).status_code in (403, 404)


def test_once_in_qc_the_case_decides_not_the_token(db, people, pre_qc):
    """The same validation becomes visible through the QC case of surveyor `sv` — the token's owner `other` does not
    see it, and only the case's manager does."""
    case = make_item(db, people, protocol="7700001", surveyors=("sv",))
    sent_case(db, case)
    assert visible(db, Ctx(people["sv"], D.SURVEYOR), pre_qc)
    assert not visible(db, Ctx(people["other"], D.SURVEYOR), pre_qc)


def test_pre_qc_hidden_when_field_visibility_is_off(db, people, pre_qc, monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", False)
    assert not db.scalars(preqc_ingest.visible_validations(Ctx(people["other"], D.SURVEYOR))).all()


def test_admin_can_no_longer_assign_an_owner_but_can_remove_an_old_one(db, people):
    from test_preqc_access import login
    ident, _ = preqc_ingest.issue_token(db, "workpc-x")
    db.add(PreqcTokenOwner(token_id=ident, user_id=people["other"].id))
    db.commit()
    origin = {"origin": "http://testserver"}
    with login(people["admin"], D.ADMIN) as c:
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": people["sv"].id}, headers=origin,
                      follow_redirects=False).status_code == 409
        db.expire_all()
        assert db.get(PreqcTokenOwner, ident).user_id == people["other"].id
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": ""}, headers=origin,
                      follow_redirects=False).status_code == 303
        db.expire_all()
        assert db.get(PreqcTokenOwner, ident) is None
    with login(people["mgr"], D.FIELD_MANAGER) as c:
        assert c.post(f"/admin/preqc-tokens/{ident}/owner", data={"user_id": people["other"].id}, headers=origin,
                      follow_redirects=False).status_code in (303, 403)
    db.expire_all()
    assert db.get(PreqcTokenOwner, ident) is None


def test_read_keeps_a_linked_far_parcel_apart_and_out_of_the_neighbour_count(db, people, item, token, enabled):
    """QA P2 (1fe1466) through the Receiver: listed apart (`adjacent: false`), not a neighbour, link kept."""
    doc = far_map()
    doc["links"].append({"code": "GIS_BOUNDARY_TYPE", "role": "neighbour", "ref": "000.00.00.00.000.082"})
    assert put_map(doc, token).status_code == 201
    body = get_map(people).json()
    nb = {f["properties"]["cadcode"]: f["properties"] for f in body["features"] if f["properties"]["role"] == "neighbour"}
    assert nb["000.00.00.00.000.081"] == {"role": "neighbour", "cadcode": "000.00.00.00.000.081"}
    assert nb["000.00.00.00.000.082"] == {"role": "neighbour", "cadcode": "000.00.00.00.000.082", "adjacent": False}
    assert body["layers"]["neighbour"] == {"status": "limited", "count": 1, "total": 4}
    assert {"code": "GIS_BOUNDARY_TYPE", "role": "neighbour", "ref": "000.00.00.00.000.082"} in body["links"]
    assert preqc_map.summaries(db, [db.get(preqc_map.PreqcValidation, VID)])[VID]["counts"]["neighbour"] == 1


# ── before QC: trusted surveyor reference (protocol.surveyor_ref), never the token ─────────────────────────────
from app import config  # noqa: E402
from app.services import preqc_identity  # noqa: E402

KEY = "synthetic-test-key-" + "k" * 24
PIDS = {"other": "00000000011", "sv": "00000000012", "sv2": "00000000013", "mgr2": "00000000014"}


@pytest.fixture()
def refs_on(db, people, monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", KEY)
    for key, pid in PIDS.items():
        people[key].personal_id = pid
    db.commit()


def send_ref(db, protocol, surveyor_key, token_label="shared-desktop"):
    """One shared Desktop token sends protocols of several surveyors, each with its own surveyor_ref."""
    _, raw = preqc_ingest.issue_token(db, token_label)
    body = payload(protocol)
    body["validation_id"] = "pqv1-" + format(int(protocol), "040x")
    body["protocol"]["surveyor_ref"] = preqc_identity.surveyor_ref(PIDS[surveyor_key], KEY) if surveyor_key else None
    assert send(body, raw).status_code == 201
    return body["validation_id"]


@pytest.mark.parametrize("key,role,setup,expected", [
    ("other", D.SURVEYOR, None, True),                                                          # the surveyor
    ("sv", D.SURVEYOR, None, False),                                                            # another surveyor
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"]), True),             # his manager
    ("mgr", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"]), False),             # another team
    ("mgr", D.FIELD_MANAGER, lambda db, p: (team(db, p["mgr2"], p["other"]), team(db, p["mgr"], p["sv"])), False),
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"], active=False), False),
    ("mgr2", D.FIELD_MANAGER, lambda db, p: team(db, p["mgr2"], p["other"], valid_to=dt.date(2020, 1, 1)), False),
    ("qcm", D.QC_MANAGER, None, False), ("op", D.QC_OPERATOR, None, False), ("admin", D.ADMIN, None, True),
])
def test_pre_qc_by_surveyor_ref(db, people, refs_on, key, role, setup, expected):
    vid = send_ref(db, "7700101", "other")
    if setup:
        setup(db, people)
    assert visible(db, Ctx(people[key], role), vid) is expected


def test_shared_token_never_decides(db, people, refs_on):
    """P1 (1fe1466) shape: one Desktop token, protocols of two teams — each reaches only its own team."""
    team(db, people["mgr2"], people["other"])
    team(db, people["mgr"], people["sv"])
    a, b = send_ref(db, "7700201", "other"), send_ref(db, "7700202", "sv")
    assert visible(db, Ctx(people["mgr2"], D.FIELD_MANAGER), a) and not visible(db, Ctx(people["mgr2"], D.FIELD_MANAGER), b)
    assert visible(db, Ctx(people["mgr"], D.FIELD_MANAGER), b) and not visible(db, Ctx(people["mgr"], D.FIELD_MANAGER), a)
    assert not visible(db, Ctx(people["other"], D.SURVEYOR), b) and not visible(db, Ctx(people["sv"], D.SURVEYOR), a)


@pytest.mark.parametrize("case", ["no ref", "unknown ref", "no key", "shared personal id", "no personal id"])
def test_pre_qc_fails_closed(db, people, refs_on, monkeypatch, case):
    vid = send_ref(db, "7700301", None if case == "no ref" else "other")
    if case == "unknown ref":
        people["other"].personal_id = "00000000099"
    elif case == "shared personal id":
        people["sv"].personal_id = PIDS["other"]
    elif case == "no personal id":
        people["other"].personal_id = None
    db.commit()
    if case == "no key":
        monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    assert not visible(db, Ctx(people["other"], D.SURVEYOR), vid)


def test_once_in_qc_the_case_decides_not_the_ref(db, people, refs_on):
    """A ref that claims `other` for a protocol QC gives to sv/mgr: only the case's people see it."""
    vid = send_ref(db, "7700401", "other")
    case = make_item(db, people, protocol="7700401", surveyors=("sv",))
    sent_case(db, case)
    assert not visible(db, Ctx(people["other"], D.SURVEYOR), vid)
    assert visible(db, Ctx(people["sv"], D.SURVEYOR), vid) and visible(db, Ctx(people["mgr"], D.FIELD_MANAGER), vid)


def test_pre_qc_pages_by_ref_and_f2_stays_admin_only(db, people, refs_on):
    team(db, people["mgr2"], people["other"])
    vid = send_ref(db, "7700501", "other")
    for key, ok in (("other", True), ("mgr2", True), ("sv", False), ("mgr", False)):
        with field_client(people, key) as c:
            listing = c.get("/preqc").text
            detail = c.get(f"/preqc/received/{vid}")
            f2 = c.post(f"/preqc/received/{vid}/f2", headers={"origin": "http://testserver"})
        assert (f"/preqc/received/{vid}" in listing) is ok, key
        assert detail.status_code == (200 if ok else 404), key
        assert f2.status_code in (403, 404), key


def test_ref_matches_the_documented_formula():
    import hashlib
    import hmac
    want = "hs1-" + hmac.new(b"k", b"qcp-surveyor-v1:00000000011", hashlib.sha256).hexdigest()
    assert preqc_identity.surveyor_ref("000 000 000 11", "k") == want
    assert preqc_identity.surveyor_ref("123", "k") is None and preqc_identity.surveyor_ref("00000000011", "") is None


# ── hotfix (Production 500 on /preqc/received/{id}): a neighbour whose box reaches our parcel but no edge does ─────
def split_neighbour_map():
    doc = fixture.build()
    doc["schema_version"] = preqc_map.V2
    lon, lat = doc["features"][0]["geometry"]["coordinates"][0][0]
    sq = lambda x, y: [[[lon + x, lat + y], [lon + x + 0.0001, lat + y], [lon + x + 0.0001, lat + y + 0.0001],  # noqa: E731
                        [lon + x, lat + y + 0.0001], [lon + x, lat + y]]]
    doc["features"].append(feat({"role": "neighbour", "cadcode": "000.00.00.00.000.083", "function": "1"},
                                {"type": "MultiPolygon", "coordinates": [sq(0.0012, 0.0006), sq(-0.0008, -0.0006)]}))
    for role in preqc_map.CONTEXT_ROLES:
        doc["layers"][role] = {"status": "ok", "count": sum(f["properties"]["role"] == role for f in doc["features"])}
    return doc


def test_split_multipolygon_neighbour_is_not_adjacent_and_never_raises():
    doc = split_neighbour_map()
    out, apart = adj.neighbours(doc["features"], doc["links"])
    assert apart == 1 and all(f["properties"]["role"] != "neighbour" for f in out)


def test_received_page_map_and_f2_open_for_admin_with_such_a_map(db, people, item, token, enabled, monkeypatch):
    import importlib.util
    import json
    from pathlib import Path
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services.preqc_ingest import ENDPOINT
    from test_preqc_access import login
    monkeypatch.setattr(config, "PREQC_F2", True)
    monkeypatch.setattr(config, "PREQC_F2_SINCE", dt.datetime(2026, 11, 1))
    spec = importlib.util.spec_from_file_location("f2fx", Path(__file__).parents[1] / "scripts/preqc_f2_fixture.py")
    f2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(f2)
    assert put_map(split_neighbour_map(), token).status_code == 201
    with TestClient(app) as c:
        assert c.put(f"{ENDPOINT}/{VID}/f2", content=json.dumps(f2.build(VID), ensure_ascii=True),
                     headers={"Authorization": "Bearer " + token, "Idempotency-Key": VID,
                              "Content-Type": "application/json"}).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        page = c.get(f"/preqc/received/{VID}")
        assert page.status_code == 200 and f"/preqc/received/{VID}/map.json" in page.text
        m = c.get(f"/preqc/received/{VID}/map.json")
        assert m.status_code == 200 and m.json()["layers"]["neighbour"]["count"] == 0
        f = c.post(f"/preqc/received/{VID}/f2", headers={"origin": "http://testserver"})
        assert f.status_code == 200 and f.json()
