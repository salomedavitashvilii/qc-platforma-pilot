"""Pre-QC map receiver (`preqc.pilot.map.v1`, M1): flag, auth, allowlist, limits, idempotency, Admin-only read.
Synthetic data only (scripts/preqc_map_fixture.py): invented rectangles and 000.00.00.00.000.00N codes."""
import copy
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import config, domain as D
from app.main import app
from app.models import PreqcApiToken, PreqcMap, PreqcValidation
from app.services import preqc_map
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

_spec = importlib.util.spec_from_file_location("preqc_map_fixture", Path(__file__).parents[1] / "scripts/preqc_map_fixture.py")
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)

VID = fixture.VALIDATION_ID
MAP_URL = f"{ENDPOINT}/{VID}/map"
READ_URL = f"/preqc/received/{VID}/map.json"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP", True)
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", dt.datetime(2026, 11, 1))


@pytest.fixture
def validation(db):
    _, token = issue_token(db, "synthetic-map-machine")
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    with TestClient(app) as c:
        assert c.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token,
                      "Idempotency-Key": p["validation_id"]}).status_code == 201
    return token


def put(doc, token, url=MAP_URL, key=VID, client=None, **kw):
    h = {"Authorization": "Bearer " + token, "Idempotency-Key": key, "Content-Type": "application/json"}
    h.update(kw.pop("headers", {}))
    data = kw.pop("content", None)
    if data is None:
        data = json.dumps(doc)
    c = client or TestClient(app)
    return c.put(url, content=data, headers=h, **kw)


def maps(db):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(PreqcMap))


# ── flag ──────────────────────────────────────────────────────────────────────
def test_switched_off_by_default_both_endpoints_are_404(db, people, validation):
    assert config.PREQC_MAP is False
    assert put(fixture.build(), validation).status_code == 404
    assert put(fixture.build(), "no-token").status_code == 404                  # 404 before any auth hint
    with login(people["admin"], D.ADMIN) as c:
        assert c.get(READ_URL).status_code == 404
    assert maps(db) == 0


# ── happy path and idempotency ────────────────────────────────────────────────
def test_store_replay_and_first_write_wins(db, enabled, validation):
    doc = fixture.build()
    r = put(doc, validation)
    assert r.status_code == 201 and r.json() == {"validation_id": VID, "duplicate": False}
    reordered = dict(reversed(list(copy.deepcopy(doc).items())))
    assert put(reordered, validation).json()["duplicate"] is True                # same canonical body → 200
    changed = copy.deepcopy(doc)
    changed["features"][1]["properties"]["area"] = 99.0
    assert put(changed, validation).status_code == 409
    row = db.get(PreqcMap, VID)
    assert maps(db) == 1 and row.body == doc and row.status == "complete" and row.feature_count == 4
    assert row.captured_at == dt.datetime(2026, 11, 3, 6, 20)                    # stored in UTC


def test_unavailable_map_is_stored_with_reason(db, enabled, validation):
    assert put(fixture.build(status="unavailable", reason="no_tag"), validation).status_code == 201
    row = db.get(PreqcMap, VID)
    assert (row.status, row.reason, row.feature_count) == ("unavailable", "no_tag", 0)


# ── authentication and ownership ──────────────────────────────────────────────
def test_machine_auth_rules(db, people, enabled, validation):
    doc = fixture.build()
    assert put(doc, "wrong-token").status_code == 401
    with TestClient(app) as c:
        assert c.put(MAP_URL, json=doc, headers={"Idempotency-Key": VID}).status_code == 401
    _, other = issue_token(db, "synthetic-other-machine")
    assert put(doc, other).status_code == 403                                  # not the sender of the validation
    with login(people["admin"], D.ADMIN) as browser:                           # a session cookie is never a credential
        assert put(doc, validation, client=browser, headers={"origin": "http://testserver"}).status_code == 403
    db.scalars(select(PreqcApiToken)).first().revoked = True
    db.commit()
    assert put(doc, validation).status_code == 401
    assert maps(db) == 0


def test_unknown_validation_and_mismatched_ids(db, enabled, validation):
    other = "pqv1-" + "f" * 40
    assert put(fixture.build(other), validation, url=f"{ENDPOINT}/{other}/map", key=other).status_code == 404
    assert put(fixture.build(), validation, key=other).status_code == 422       # key ≠ path
    assert put(fixture.build(other), validation).status_code == 422             # body ≠ path
    assert put(fixture.build(), validation, url=f"{ENDPOINT}/not-an-id/map").status_code in (403, 404)
    assert maps(db) == 0


# ── no backfill ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("since", [None, dt.datetime(2026, 11, 3, 6, 15, 1)])
def test_no_map_for_validations_before_the_cutover(db, enabled, validation, monkeypatch, since):
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", since)
    assert put(fixture.build(), validation).status_code == 422
    assert maps(db) == 0


def test_cutover_boundary_is_inclusive(db, enabled, validation, monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", dt.datetime(2026, 11, 3, 6, 15))
    assert put(fixture.build(), validation).status_code == 201


@pytest.mark.parametrize("raw,expected", [("2026-11-01T00:00:00+04:00", dt.datetime(2026, 10, 31, 20)),
                                          ("2026-11-01T00:00:00Z", dt.datetime(2026, 11, 1)),
                                          ("2026-11-01T00:00:00", None), ("", None), ("tomorrow", None)])
def test_since_setting_needs_a_timezone(raw, expected):
    assert config._utc_naive(raw) == expected


# ── transport limits ──────────────────────────────────────────────────────────
def test_body_content_type_size_nan_and_duplicate_keys(db, enabled, validation):
    doc = fixture.build()
    assert put(doc, validation, headers={"Content-Type": "text/plain"}).status_code == 415
    assert put(doc, validation, content=b" " * (preqc_map.BODY_MAX + 1)).status_code == 413
    nan = json.dumps(doc).replace('"area": 14.2', '"area": NaN')
    assert "NaN" in nan and put(doc, validation, content=nan).status_code == 422
    dup = json.dumps(doc).replace('"radius_m": 50', '"radius_m": 50, "radius_m": 50')
    assert put(doc, validation, content=dup).status_code == 422
    assert maps(db) == 0


# ── allowlist and geometry rules ──────────────────────────────────────────────
def _mut(fn):
    doc = fixture.build()
    fn(doc)
    return doc


def _extra_neighbour(d):
    d["features"].append({"type": "Feature", "properties": {"role": "neighbour", "cadcode": "000.00.00.00.000.009"},
                          "geometry": copy.deepcopy(d["features"][0]["geometry"])})


def _big_layer(d):
    d["features"] += [copy.deepcopy(d["features"][2]) for _ in range(50)]
    d["layers"]["pin"]["count"] = 52


REJECTED = {
    "phase-2 role (neighbour)": _extra_neighbour,
    "extra property (tag)": lambda d: d["features"][1]["properties"].update(tag="9TST001"),
    "personal field (owner)": lambda d: d["features"][0]["properties"].update(owner="x"),
    "unknown top-level field": lambda d: d.update(note="F2"),
    "lon outside Georgia": lambda d: d["features"][2]["geometry"].update(coordinates=[10.0, 41.7]),
    "lat outside Georgia": lambda d: d["features"][2]["geometry"].update(coordinates=[44.8, 60.0]),
    "string coordinate": lambda d: d["features"][2]["geometry"].update(coordinates=["44.8", 41.7]),
    "boolean coordinate": lambda d: d["features"][2]["geometry"].update(coordinates=[True, 41.7]),
    "3-D coordinate": lambda d: d["features"][2]["geometry"].update(coordinates=[44.8, 41.7, 500.0]),
    "unclosed ring": lambda d: d["features"][0]["geometry"]["coordinates"][0].__setitem__(-1, [44.8001, 41.7001]),
    "short ring": lambda d: d["features"][0]["geometry"].update(coordinates=[[[44.8, 41.7], [44.81, 41.7], [44.8, 41.7]]]),
    "point as parcel": lambda d: d["features"][0].update(geometry={"type": "Point", "coordinates": [44.8, 41.7]}),
    "polygon as pin": lambda d: d["features"][2].update(geometry=copy.deepcopy(d["features"][0]["geometry"])),
    "extra geometry key": lambda d: d["features"][0]["geometry"].update(crs="EPSG:4326"),
    "bad pin kind": lambda d: d["features"][2]["properties"].update(kind="hole"),
    "negative pin value": lambda d: d["features"][2]["properties"].update(value=-1),
    "malformed cadcode": lambda d: d["features"][0]["properties"].update(cadcode="<b>1</b>"),
    "two parcels": lambda d: d["features"].append(copy.deepcopy(d["features"][0])),
    "no parcel": lambda d: d["features"].pop(0),
    "count mismatch": lambda d: d["layers"]["pin"].update(count=5),
    "too many pins": _big_layer,
    "phase-2 layer status": lambda d: d["layers"]["building"].update(status="ok"),
    "link to missing feature": lambda d: d["links"].append({"code": "GIS_GAP", "role": "pin", "ref": "000.00.00.00.000.777"}),
    "link with wrong pin kind": lambda d: d["links"].append({"code": "GIS_GAP", "role": "pin", "ref": "000.00.00.00.000.002"}),
    "link to unsupported code": lambda d: d["links"].append({"code": "GIS_WINDBREAK", "role": "pin", "ref": "000.00.00.00.000.002"}),
    "missing captured_at": lambda d: d.update(captured_at=None),
    "captured_at without offset": lambda d: d.update(captured_at="2026-11-03T10:20:00"),
    "reason on a complete map": lambda d: d.update(reason="timeout"),
    "inverted bounds": lambda d: d.update(bounds=[d["bounds"][1], d["bounds"][0]]),
    "wrong schema version": lambda d: d.update(schema_version="preqc.pilot.map.v2"),
}


@pytest.mark.parametrize("name", sorted(REJECTED))
def test_rejected_documents(db, enabled, validation, name):
    r = put(_mut(REJECTED[name]), validation)
    assert r.status_code == 422, name
    assert "000.00" not in r.text and "9TST" not in r.text                        # no supplied values echoed
    assert maps(db) == 0


def test_unavailable_map_must_not_carry_geometry(db, enabled, validation):
    doc = fixture.build(status="unavailable")
    doc["features"] = copy.deepcopy(fixture.build()["features"][:1])
    assert put(doc, validation).status_code == 422
    doc = fixture.build(status="unavailable")
    doc["reason"] = None
    assert put(doc, validation).status_code == 422


def test_coordinate_budget(enabled):
    doc = fixture.build()
    ring = [[44.8 + i * 1e-6, 41.7] for i in range(preqc_map.POSITIONS_MAX)] + [[44.8, 41.7]]
    doc["features"][0]["geometry"]["coordinates"] = [ring]
    with pytest.raises(HTTPException) as exc:
        preqc_map.check(doc)
    assert (exc.value.status_code, exc.value.detail) == (422, "Too many coordinates")


@pytest.mark.parametrize("status", ["complete", "core", "unavailable"])
def test_fixture_matches_the_schema(status):
    assert preqc_map.VALIDATOR.is_valid(fixture.build(status=status))


# ── Admin-only read ───────────────────────────────────────────────────────────
def test_admin_reads_the_map_and_reading_writes_nothing(db, people, enabled, validation):
    assert put(fixture.build(), validation).status_code == 201
    before = maps(db), db.scalar(select(func.count()).select_from(PreqcValidation))
    with login(people["admin"], D.ADMIN) as c:
        r = c.get(READ_URL)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["status"] == "complete" and len(body["features"]) == 4 and len(body["links"]) == 3
    assert {k for f in body["features"] for k in f["properties"]} <= {"role", "cadcode", "area", "kind", "value"}
    assert body["received_at"].endswith("Z")
    assert (maps(db), db.scalar(select(func.count()).select_from(PreqcValidation))) == before


@pytest.mark.parametrize("key,role,status", [("op", D.QC_OPERATOR, 403), ("qcm", D.QC_MANAGER, 403),
                                             ("coord", D.COORDINATOR, 403), ("head", D.HEAD_OF_SERVICE, 403),
                                             ("sv", D.SURVEYOR, 404), ("mgr", D.FIELD_MANAGER, 404)])
def test_non_admin_roles_cannot_read_a_map_outside_their_scope(db, people, enabled, validation, monkeypatch, key, role, status):
    """QC roles have no Pre-QC at all (403); a field role reads only a map of its own sent case - here none (404)."""
    monkeypatch.setattr(config, "PREQC_FIELD_VISIBLE", True)
    assert put(fixture.build(), validation).status_code == 201
    with login(people[key], role) as c:
        r = c.get(READ_URL)
    assert r.status_code == status and "000.00" not in r.text


def test_missing_map_and_anonymous_read(db, people, enabled, validation):
    with login(people["admin"], D.ADMIN) as c:
        assert c.get(READ_URL).status_code == 404                                  # validation without a map
    with TestClient(app) as anon:
        assert anon.get(READ_URL, follow_redirects=False).status_code in (303, 401)
