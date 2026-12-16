"""Pre-QC map summary (M1.1): `preqc_map` on both detail pages — Admin only, flag-gated, five states, no geometry;
D11 parcel-status agreement; D1 fixture (overlap = whole neighbour, area = intersection). Synthetic data only."""
import copy
import datetime as dt
import importlib.util
import json
import math
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.routes import preqc as preqc_routes
from app.services import preqc_map
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

_spec = importlib.util.spec_from_file_location("preqc_map_fixture", Path(__file__).parents[1] / "scripts/preqc_map_fixture.py")
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)

VID = fixture.VALIDATION_ID
OLDER = "pqv1-" + "0" * 39 + "1"
KEYS = {"status", "reason", "captured_at", "received_at", "counts", "json_url"}


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP", True)
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", dt.datetime(2026, 11, 1))


@pytest.fixture
def captured(monkeypatch):
    seen = []
    original = preqc_routes.render

    def spy(request, ctx, template, **kw):
        seen.append(kw)
        return original(request, ctx, template, **kw)
    monkeypatch.setattr(preqc_routes, "render", spy)
    return seen


@pytest.fixture
def token(db, item, preqc_kept_history):
    """Two validations of the case's protocol: the example (newest) and an older one, both sent by one machine."""
    _, t = issue_token(db, "synthetic-map-summary")
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    p["protocol"]["protocol_number"] = item.protocol_number
    q = copy.deepcopy(p)
    q["validation_id"], q["checked_at"] = OLDER, "2026-11-02T10:15:00+04:00"
    with TestClient(app) as c:
        for doc in (p, q):
            assert c.post(ENDPOINT, json=doc, headers={"Authorization": "Bearer " + t,
                          "Idempotency-Key": doc["validation_id"]}).status_code == 201
    return t


def put_map(doc, t, vid=VID):
    with TestClient(app) as c:
        return c.put(f"{ENDPOINT}/{vid}/map", content=json.dumps(doc),
                     headers={"Authorization": "Bearer " + t, "Idempotency-Key": vid, "Content-Type": "application/json"})


def admin_pages(people, item, captured):
    """preqc_map passed to the template by /preqc/received/{VID} and /preqc/validator/{item.id}."""
    captured.clear()
    with login(people["admin"], D.ADMIN) as c:
        assert c.get(f"/preqc/received/{VID}").status_code == 200
        assert c.get(f"/preqc/validator/{item.id}").status_code == 200
    assert len(captured) == 2
    return [kw["preqc_map"] for kw in captured]


# ── flag and roles ────────────────────────────────────────────────────────────
def test_switched_off_gives_none_on_both_pages(db, people, item, token, captured):
    assert config.PREQC_MAP is False
    assert admin_pages(people, item, captured) == [None, None]


def test_field_role_gets_the_summary_of_its_own_case(db, people, item, token, enabled, captured):
    assert put_map(fixture.build(), token).status_code == 201
    sent_case(db, item)
    captured.clear()
    with field_client(people) as c:
        r = c.get(f"/preqc/validator/{item.id}")
    assert r.status_code == 200 and captured and captured[0]["preqc_map"][VID]["status"] == "complete"
    assert "map.json" in r.text and "000.00.00.00.000.00" not in r.text          # geometry only through map.json


def test_field_role_of_another_team_gets_no_summary(db, people, item, token, enabled, captured):
    assert put_map(fixture.build(), token).status_code == 201
    sent_case(db, item)
    with field_client(people, "mgr2") as c:
        assert c.get(f"/preqc/validator/{item.id}").status_code == 404
        assert c.get(f"/preqc/received/{VID}/map.json").status_code == 404


@pytest.mark.parametrize("key,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER)])
def test_qc_roles_get_no_page_at_all(db, people, item, token, enabled, captured, key, role):
    with login(people[key], role) as c:
        assert c.get(f"/preqc/received/{VID}").status_code == 403
        assert c.get(f"/preqc/validator/{item.id}").status_code == 403
    assert captured == []


# ── the five states ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("status,counts", [("complete", {"overlap": 1, "pin": 2}), ("core", {"overlap": 1, "pin": 0}),
                                           ("unavailable", {"overlap": 0, "pin": 0})])
def test_stored_states(db, people, item, token, enabled, captured, status, counts):
    assert put_map(fixture.build(status=status), token).status_code == 201
    for page in admin_pages(people, item, captured):
        s = page[VID]
        assert set(s) == KEYS and s["status"] == status and s["counts"] == counts
        assert s["json_url"] == f"/preqc/received/{VID}/map.json"
        assert s["captured_at"] == "2026-11-03T10:20:00+04:00" and s["received_at"].endswith("Z")
        assert s["reason"] == ("not_found" if status == "unavailable" else None)
        assert "coordinates" not in json.dumps(page) and "features" not in json.dumps(page)


def test_pending_then_absent(db, people, item, token, enabled, captured, monkeypatch):
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(days=36500))
    for page in admin_pages(people, item, captured):
        assert page[VID] == {"status": "pending", "reason": None, "captured_at": None, "received_at": None,
                             "counts": None, "json_url": None}
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(0))
    for page in admin_pages(people, item, captured):
        assert page[VID]["status"] == "absent" and page[VID]["json_url"] is None


@pytest.mark.parametrize("since", [None, dt.datetime(2026, 11, 3, 6, 15, 1)])
def test_absent_before_the_cutover_even_when_recent(db, people, item, token, enabled, captured, monkeypatch, since):
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", since)
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(days=36500))
    for page in admin_pages(people, item, captured):
        assert page[VID]["status"] == "absent"


def test_every_snapshot_on_the_page_has_a_summary(db, people, item, token, enabled, captured, monkeypatch):
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(days=36500))
    assert put_map(fixture.build(), token).status_code == 201
    for page in admin_pages(people, item, captured):
        assert set(page) == {VID, OLDER}
        assert (page[VID]["status"], page[OLDER]["status"]) == ("complete", "pending")


def test_summary_examples_follow_the_service_shape():
    examples = fixture.summary_examples()
    assert sorted(s["status"] for s in examples.values()) == sorted(["complete", "core", "unavailable", "pending", "absent"])
    for vid, s in examples.items():
        assert set(s) == KEYS and vid.startswith("pqv1-") and len(vid) == 45
        assert (s["json_url"] is None) == (s["status"] in ("pending", "absent"))


# ── D11: parcel layer status agrees with the map status ───────────────────────
@pytest.mark.parametrize("status,parcel", [("complete", "timeout"), ("complete", "unavailable"), ("complete", "not_found"),
                                           ("core", "timeout"), ("unavailable", "ok")])
def test_parcel_status_must_agree(status, parcel):
    doc = fixture.build(status=status)
    doc["layers"]["parcel"]["status"] = parcel
    with pytest.raises(HTTPException) as exc:
        preqc_map.check(doc)
    assert (exc.value.status_code, exc.value.detail) == (422, "Parcel layer status does not match the map status")


def test_parcel_status_rule_through_the_endpoint(db, item, token, enabled):
    doc = fixture.build()
    doc["layers"]["parcel"]["status"] = "timeout"
    assert put_map(doc, token).status_code == 422


# ── D1 / D10 fixture semantics ────────────────────────────────────────────────
def _box(feature):
    xs, ys = zip(*feature["geometry"]["coordinates"][0])
    return min(xs), min(ys), max(xs), max(ys)


def test_overlap_is_the_whole_neighbour_and_area_is_the_intersection():
    doc = fixture.build()
    parcel, overlap, pin_overlap = doc["features"][0], doc["features"][1], doc["features"][2]
    px0, py0, px1, py1 = _box(parcel)
    ox0, oy0, ox1, oy1 = _box(overlap)
    assert ox1 > px1 and oy1 > py1                                    # the neighbour reaches far beyond our parcel
    assert (ox1 - ox0) > 10 * (min(px1, ox1) - max(px0, ox0))           # …it is a parcel, not a sliver
    lat = math.radians((py0 + py1) / 2)
    w = (min(px1, ox1) - max(px0, ox0)) * 111320 * math.cos(lat)
    h = (min(py1, oy1) - max(py0, oy0)) * 110950
    assert overlap["properties"]["area"] == pytest.approx(w * h, rel=0.05)   # area = intersection only
    x, y = pin_overlap["geometry"]["coordinates"]
    assert max(px0, ox0) <= x <= min(px1, ox1) and max(py0, oy0) <= y <= min(py1, oy1)   # pin inside the strip


def test_core_fixture_keeps_parcel_and_overlap_but_no_pins():
    doc = fixture.build(status="core")
    preqc_map.check(doc)
    assert [f["properties"]["role"] for f in doc["features"]] == ["parcel", "overlap"]
    assert doc["layers"]["pin"] == {"status": "unavailable", "count": 0}
    assert all(layer == {"status": "not_sent"} for k, layer in doc["layers"].items()
               if k in ("neighbour", "building", "boundary", "windbreak"))
