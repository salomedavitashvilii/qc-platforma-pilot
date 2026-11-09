"""Pre-QC map v2 receiver (`preqc.pilot.map.v2`): v1 still accepted; four context layers with a strict allowlist,
geometry types, layer counts, caps and links; Admin-only; X/Y isolation; F2 unaffected. Synthetic data only."""
import copy
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.services import preqc_map
from app.services.preqc_ingest import ENDPOINT
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import OLDER, VID, enabled, fixture, put_map, token  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

SENDER = Path(__file__).resolve().parents[3] / "PreQC-pilot-sync"


def rect(lon, lat, d=0.0002):
    return {"type": "Polygon", "coordinates": [[[lon, lat], [lon + d, lat], [lon + d, lat + d], [lon, lat + d], [lon, lat]]]}


def feat(props, geom):
    return {"type": "Feature", "properties": props, "geometry": geom}


def v2(vid=VID, extra=()):
    """The v1 fixture + one object of every context layer + their links."""
    doc = copy.deepcopy(fixture.build(vid))
    doc["schema_version"] = preqc_map.V2
    lon, lat = doc["bounds"][0][1], doc["bounds"][0][0]
    ctx = [feat({"role": "neighbour", "cadcode": "000.00.00.00.000.091"}, rect(lon, lat)),
           feat({"role": "neighbour", "cadcode": None}, rect(lon + 0.0003, lat)),
           feat({"role": "building", "id": "B1", "number": "1"}, rect(lon, lat, 0.00005)),
           feat({"role": "building", "id": "B2", "number": None}, {"type": "Point", "coordinates": [lon, lat]}),
           feat({"role": "boundary", "type": "ღობე"}, {"type": "LineString", "coordinates": [[lon, lat], [lon + 0.0002, lat]]}),
           feat({"role": "windbreak", "object_id": "WB-7", "alt_code": "Q12", "overlap_m2": 3.2}, rect(lon, lat + 0.0003)),
           *extra]
    doc["features"] += ctx
    for role in preqc_map.CONTEXT_ROLES:
        doc["layers"][role] = {"status": "ok", "count": sum(f["properties"]["role"] == role for f in doc["features"])}
    doc["links"] += [{"code": "GIS_BLD_OUT", "role": "building", "ref": "B1"},
                     {"code": "GIS_BOUNDARY_TYPE", "role": "neighbour", "ref": "000.00.00.00.000.091"}]
    return doc


def get_map(people, vid=VID):
    with login(people["admin"], D.ADMIN) as c:
        return c.get(f"/preqc/received/{vid}/map.json")


def test_v1_is_still_accepted_and_read_as_v1(db, people, token, enabled):
    assert put_map(fixture.build(), token).status_code == 201
    body = get_map(people).json()
    assert body["schema_version"] == "preqc.pilot.map.v1" and {f["properties"]["role"] for f in body["features"]} <= {"parcel", "overlap", "pin"}


def test_v2_with_every_layer_is_stored_and_read_back_through_the_allowlist(db, people, token, enabled):
    doc = v2()
    assert put_map(doc, token).status_code == 201
    body = get_map(people).json()
    assert body["schema_version"] == preqc_map.V2
    got = {f["properties"]["role"]: f for f in body["features"]}
    assert set(got) == {"parcel", "overlap", "pin", "neighbour", "building", "boundary", "windbreak"}
    for f in body["features"]:
        assert tuple(f["properties"]) == preqc_map.PROPS[f["properties"]["role"]]
    assert {f["geometry"]["type"] for f in body["features"] if f["properties"]["role"] == "building"} == {"Polygon", "Point"}
    assert body["layers"]["windbreak"] == {"status": "ok", "count": 1}
    assert {"code": "GIS_BLD_OUT", "role": "building", "ref": "B1"} in body["links"]


def test_summary_counts_the_new_layers(db, people, item, token, enabled):
    assert put_map(v2(), token).status_code == 201
    s = preqc_map.summaries(db, [db.get(preqc_map.PreqcValidation, VID)])[VID]
    assert s["counts"] == {"overlap": 1, "pin": 2, "neighbour": 2, "building": 2, "boundary": 1, "windbreak": 1}


def test_replay_is_idempotent_and_a_different_map_conflicts(db, token, enabled):
    doc = v2()
    assert put_map(doc, token).status_code == 201
    assert put_map(doc, token).status_code == 200
    other = v2()
    other["layers"]["boundary"]["status"] = "limited"
    other["layers"]["boundary"]["total"] = 3
    assert put_map(other, token).status_code == 409


def _mut(fn):
    doc = v2()
    fn(doc)
    return doc


def _idx(doc, role):
    return next(i for i, f in enumerate(doc["features"]) if f["properties"]["role"] == role)


REJECTED = {
    "neighbour TAG": lambda d: d["features"][_idx(d, "neighbour")]["properties"].update(tag="9TST9"),
    "building owner": lambda d: d["features"][_idx(d, "building")]["properties"].update(owner="x"),
    "unknown role": lambda d: d["features"].append(feat({"role": "road"}, rect(44.8, 41.7))),
    "building as a line": lambda d: d["features"][_idx(d, "building")].update(
        geometry={"type": "LineString", "coordinates": [[44.8, 41.7], [44.81, 41.7]]}),
    "neighbour as a point": lambda d: d["features"][_idx(d, "neighbour")].update(
        geometry={"type": "Point", "coordinates": [44.8, 41.7]}),
    "open ring": lambda d: d["features"][_idx(d, "windbreak")]["geometry"]["coordinates"][0].pop(),
    "outside Georgia": lambda d: d["features"][_idx(d, "boundary")]["geometry"]["coordinates"].__setitem__(0, [10.0, 41.7]),
    "count mismatch": lambda d: d["layers"]["building"].update(count=5),
    "total below count": lambda d: d["layers"]["building"].update(total=0),
    "unknown layer status": lambda d: d["layers"]["boundary"].update(status="weird"),
    "missing context layer": lambda d: d["layers"].pop("windbreak"),
    "link to a missing building": lambda d: d["links"].append({"code": "GIS_BLD_OUT", "role": "building", "ref": "B77"}),
    "link with a bad role": lambda d: d["links"].append({"code": "GIS_BLD_OUT", "role": "neighbour", "ref": "B1"}),
    "label with an ID number": lambda d: d["features"][_idx(d, "boundary")]["properties"].update(type="5995123456"),
    "bad building id": lambda d: d["features"][_idx(d, "building")]["properties"].update(id="B 1!"),
    "free text property": lambda d: d["features"][_idx(d, "windbreak")]["properties"].update(note="x"),
}


@pytest.mark.parametrize("name", REJECTED)
def test_allowlist_and_rules_reject(db, token, enabled, name):
    r = put_map(_mut(REJECTED[name]), token)
    assert r.status_code == 422, (name, r.status_code)
    assert "9TST9" not in r.text and "5995123456" not in r.text


def test_layer_caps(db, token, enabled):
    lon, lat = 44.8, 41.7
    many = [feat({"role": "building", "id": f"B{i + 10}", "number": None}, {"type": "Point", "coordinates": [lon, lat]})
            for i in range(199)]
    assert put_map(v2(extra=many[:198]), token).status_code == 201           # 2 + 198 = 200 buildings
    over = v2(vid=VID, extra=many)                                         # 201
    assert preqc_map.ROLE_MAX_V2["building"] == 200
    with pytest.raises(Exception) as e:
        preqc_map.check(over)
    assert getattr(e.value, "status_code", None) == 422


def test_positions_and_size_caps(monkeypatch):
    doc = v2()
    monkeypatch.setattr(preqc_map, "POSITIONS_MAX_V2", 10)
    with pytest.raises(Exception) as e:
        preqc_map.check(doc)
    assert e.value.status_code == 422
    monkeypatch.setattr(preqc_map, "POSITIONS_MAX_V2", 30000)
    monkeypatch.setattr(preqc_map, "CANONICAL_MAX_V2", 1000)
    with pytest.raises(Exception) as e:
        preqc_map.check(doc)
    assert e.value.status_code == 413


def test_unavailable_v2(db, token, enabled):
    doc = {"schema_version": preqc_map.V2, "validation_id": VID, "status": "unavailable", "reason": "no_tag",
           "captured_at": "2026-11-05T10:00:00+04:00", "radius_m": 50, "bounds": None,
           "layers": {"parcel": {"status": "unavailable"}, "overlap": {"status": "unavailable", "count": 0},
                      "pin": {"status": "unavailable", "count": 0},
                      **{k: {"status": "unavailable", "count": 0} for k in preqc_map.CONTEXT_ROLES}},
           "features": [], "links": []}
    assert put_map(doc, token).status_code == 201


def test_field_role_reads_the_map_of_its_own_case_only(db, people, item, token, enabled):
    assert put_map(v2(), token).status_code == 201
    sent_case(db, item)
    with field_client(people) as c:
        r = c.get(f"/preqc/received/{VID}/map.json")
    assert r.status_code == 200 and "WB-7" in r.text
    with field_client(people, "mgr2") as c:
        r = c.get(f"/preqc/received/{VID}/map.json")
    assert r.status_code == 404 and "WB-7" not in r.text


def test_older_x_keeps_its_v2_map_and_newer_y_has_none(db, people, item, token, enabled):
    assert put_map(v2(OLDER), token, OLDER).status_code == 201
    assert get_map(people, OLDER).json()["schema_version"] == preqc_map.V2
    assert get_map(people, VID).status_code == 404


def test_f2_still_works_beside_a_v2_map(db, people, token, enabled, monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2", True)
    monkeypatch.setattr(config, "PREQC_F2_SINCE", dt.datetime(2026, 11, 1))
    spec = importlib.util.spec_from_file_location("f2fx", Path(__file__).parents[1] / "scripts/preqc_f2_fixture.py")
    f2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(f2)
    assert put_map(v2(), token).status_code == 201
    with TestClient(app) as c:
        r = c.put(f"{ENDPOINT}/{VID}/f2", content=json.dumps(f2.build(VID), ensure_ascii=True),
                  headers={"Authorization": "Bearer " + token, "Idempotency-Key": VID, "Content-Type": "application/json"})
    assert r.status_code == 201


@pytest.mark.skipif(not (SENDER / "pilot_sync/map_snapshot.py").exists(), reason="Sender repo is not next to this one")
def test_end_to_end_sender_v2_doc_is_accepted(db, people, token, enabled):
    spec = importlib.util.spec_from_file_location("sender_ms", SENDER / "pilot_sync/map_snapshot.py")
    ms = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ms)
    src = (SENDER / "tests/test_map_v2.py").read_text(encoding="utf-8").split('print("── v1')[0]
    ns = {"__name__": "sender_v2t", "__file__": str(SENDER / "tests/test_map_v2.py")}
    exec(compile(src, "sender_v2t", "exec"), ns)               # the Sender test's synthetic context + record only
    doc = ms.build(ns["record"](), VID, "http://127.0.0.1:8000", "2026-11-05T10:00:00+04:00",
                   fetch=ns["fetch_for"](ns["context"]()), version=2)
    assert not ms.validate(doc)
    assert put_map(doc, token).status_code == 201
    body = get_map(people).json()
    assert {f["properties"]["role"] for f in body["features"]} == set(preqc_map.PROPS)
    assert "SECRETTAG77" not in json.dumps(body, ensure_ascii=False)
