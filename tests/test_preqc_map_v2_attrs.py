"""Map v2, optional QML attributes: parcel / neighbour `function`, building `condition` / `type`.
Backward compatible: a v2 map without them is accepted and read back unchanged. Synthetic data only."""
import pytest

from app.services import preqc_map
from test_preqc_map_summary import VID, enabled, fixture, put_map, token  # noqa: F401 — fixtures
from test_preqc_map_v2 import _idx, get_map, v2


def with_attrs():
    doc = v2()
    doc["features"][_idx(doc, "parcel")]["properties"]["function"] = "1"
    doc["features"][_idx(doc, "neighbour")]["properties"]["function"] = None
    b = doc["features"][_idx(doc, "building")]["properties"]
    b["condition"], b["type"] = "წასაშლელი", "საცხოვრებელი"
    return doc


def test_attributes_are_stored_and_read_back(db, people, token, enabled):
    assert put_map(with_attrs(), token).status_code == 201
    got = {}
    for f in get_map(people).json()["features"]:
        got.setdefault(f["properties"]["role"], f["properties"])       # the first of each role
    assert got["parcel"]["function"] == "1" and got["neighbour"]["function"] is None
    assert got["building"] == {"role": "building", "id": "B1", "number": "1",
                               "condition": "წასაშლელი", "type": "საცხოვრებელი"}


def test_a_v2_map_without_them_is_unchanged(db, people, token, enabled):
    assert put_map(v2(), token).status_code == 201
    for f in get_map(people).json()["features"]:
        assert tuple(f["properties"]) == preqc_map.PROPS[f["properties"]["role"]]


@pytest.mark.parametrize("role,key,value", [
    ("parcel", "function", "1234567"),          # 7+ digits: never an ID or phone number
    ("building", "condition", "x" * 65),
    ("building", "type", "<b>"),
    ("neighbour", "function", 1),
    ("boundary", "function", "1"),              # not an attribute of this role
    ("windbreak", "condition", "a"),
])
def test_rejected(db, token, enabled, role, key, value):
    doc = with_attrs()
    doc["features"][_idx(doc, role)]["properties"][key] = value
    assert put_map(doc, token).status_code == 422
