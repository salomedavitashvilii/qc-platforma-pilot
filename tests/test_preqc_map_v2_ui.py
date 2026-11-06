"""Map v2 on the page: the script draws exactly the Receiver's allow-listed fields, v1 stays v1, Admin only.
Browser behaviour stays in QA's Playwright run (handoff/map-v2/ui-tools). Synthetic data only."""
import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
JS = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
BRIDGE = (ROOT / "app/static/js/preqc-bridge.js").read_text(encoding="utf-8")
SCHEMA = (ROOT / "app/schemas/preqc_pilot_map_v2.schema.json").read_text(encoding="utf-8")


def test_only_fields_the_contract_sends_are_read():
    """A feature's properties are read as p.<field>: any other name would be a field the Receiver never allows."""
    fields = set(re.findall(r"\bp\.([a-z_0-9]+)\b", JS))
    assert fields <= {"role", "cadcode", "area", "kind", "value", "id", "number", "type", "object_id", "alt_code", "overlap_m2",
                      "condition", "adjacent"}, fields                                       # `function` is read as p['function']


def test_no_private_field_is_named():
    lowered = JS.lower()
    for private in ("owner", "personal", "phone", "p.tag", "properties.tag", "['tag']"):
        assert private not in lowered


def test_every_context_layer_has_its_role_style_and_name():
    for role in ("neighbour", "building", "boundary", "windbreak"):
        assert f'"{role}"' in SCHEMA or role in SCHEMA
        assert re.search(rf"\b{role}: '[^']+'", JS), role                         # its name in the layer panel
        assert f"o.role === '{role}'" in JS, role                                 # its own style


def test_version_decides_which_roles_are_drawn():
    assert "var allowed = isV2 ? ROLES.concat(CONTEXT) : ROLES;" in JS            # a v1 document never draws them
    assert "'preqc.pilot.map.v1'" in JS and "'preqc.pilot.map.v2'" in JS


def test_qc_link_understands_both_versions():
    assert "preqc\\.pilot\\.map\\.v[12]" in BRIDGE


def test_windbreak_card_targets_the_parcel_without_inventing_a_link():
    body = JS.split("function pickWindbreak(card)", 1)[1].split("\n    }\n", 1)[0]
    assert "objects: [parcel]" in body and "filter.type.windbreak = true" in body


def test_qml_class_lookup_uses_own_keys_only():
    """QA P2 (b2d7d02): "constructor" / "toString" as FUNCTION or CONDITION must fall back to the empty QML class."""
    assert "Object.prototype.hasOwnProperty.call(table, t)" in JS and "table[t])" not in JS


def test_boundary_type_maps_exactly_to_the_three_qml_categories():
    """sazRvari.qml TYPE: 1 ფიქსირებული, 2 არაფიქსირებული, 3 დამხმარე ხაზი — code or Georgian value, exact match only."""
    table = re.search(r"var BOUNDARY_TYPES = \{(.*?)\};", JS, re.S).group(1)
    pairs = dict(re.findall(r"'([^']+)': '([123])'", table))
    assert pairs["1"] == pairs["ფიქსირებული"] == "1"
    assert pairs["2"] == pairs["არაფიქსირებული"] == "2"                # contains "ფიქსირებული" — must not become 1
    assert pairs["3"] == pairs["დამხმარე ხაზი"] == "3"
    assert "indexOf(" not in table and "Object.prototype.hasOwnProperty.call(BOUNDARY_TYPES, t)" in JS
