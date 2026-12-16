"""Pre-QC map receiver (`preqc.pilot.map.v1` and `v2`): one append-only map snapshot per received validation.

v1 roles: parcel, overlap, pin. v2 adds the Local Validator's context layers: neighbour (non-overlapping neighbours;
an overlapping one stays `overlap`), building, boundary, windbreak — each with its own allowlist, geometry types,
layer status and cap. Stored rows are never rewritten; the Sender computes everything, except one read-time view:
v2 neighbours without a common boundary with our parcel are left out (preqc_adjacency).
🔐 No neighbour TAG, owner or raw WFS field exists in either schema.
🔐 Strict allowlist per role (schema `additionalProperties: false`) — unknown fields are rejected, never filtered.
🔐 Hosted never calls WFS; geometry arrives from the Local Validator through the Sender.
🔐 No backfill: only validations checked after QCP_PREQC_MAP_SINCE accept a map."""
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import config
from ..models import PreqcMap, PreqcValidation
from . import preqc_adjacency, preqc_delete

_SCHEMAS = Path(__file__).parents[1] / "schemas"
SCHEMA = json.loads((_SCHEMAS / "preqc_pilot_map_v1.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
SCHEMA_V2 = json.loads((_SCHEMAS / "preqc_pilot_map_v2.schema.json").read_text(encoding="utf-8"))
VALIDATOR_V2 = Draft202012Validator(SCHEMA_V2)
V1, V2 = "preqc.pilot.map.v1", "preqc.pilot.map.v2"
PATH_RE = re.compile(r"^/api/v1/preqc/validations/(pqv1-[0-9a-f]{40})/map$")
BODY_MAX = 640 * 1024           # raw request body (v2's canonical ceiling + the Sender's non-canonical spacing)
CANONICAL_MAX = 256 * 1024      # v1 canonical JSON (the same ceiling as the old Hosted ingest)
POSITIONS_MAX = 20000           # v1
ROLE_MAX = {"parcel": 1, "overlap": 200, "pin": 50}
# v2 — measured (Sender tests/test_map_v2.py § 6): every layer at its cap with dense geometry (200 neighbours × 40
# vertices, 200 buildings × 10, 200 boundaries × 8, 100 windbreaks × 30, parcel × 400, 50 pins) = 428 392 bytes
# canonical / 15 551 positions. Above that the Sender trims context layers first (never parcel / overlaps), `limited`.
CANONICAL_MAX_V2 = 512 * 1024
POSITIONS_MAX_V2 = 30000
ROLE_MAX_V2 = dict(ROLE_MAX, neighbour=200, building=200, boundary=200, windbreak=100)
CONTEXT_ROLES = ("neighbour", "building", "boundary", "windbreak")
PENDING_WINDOW = dt.timedelta(hours=24)        # a recent validation whose map may still arrive
LINK_ROLE = {("GIS_OVERLAP", "overlap"): None, ("GIS_OVERLAP", "pin"): "overlap", ("GIS_GAP", "pin"): "gap"}
# v2 (= Local map-view.js resolveTarget): GIS_BLD_OUT → building by id; GIS_BOUNDARY_TYPE / GIS_ADJ_SAME_PERSON →
# the neighbour by cadcode (an overlapping neighbour is sent as `overlap`). TAG-only items get no link (no TAG is sent).
LINK_ROLE_V2 = {**LINK_ROLE, ("GIS_BLD_OUT", "building"): None,
                ("GIS_BOUNDARY_TYPE", "neighbour"): None, ("GIS_BOUNDARY_TYPE", "overlap"): None,
                ("GIS_ADJ_SAME_PERSON", "neighbour"): None, ("GIS_ADJ_SAME_PERSON", "overlap"): None}
PROPS = {"parcel": ("role", "cadcode"), "overlap": ("role", "cadcode", "area"), "pin": ("role", "kind", "cadcode", "value"),
         "neighbour": ("role", "cadcode"), "building": ("role", "id", "number"), "boundary": ("role", "type"),
         "windbreak": ("role", "object_id", "alt_code", "overlap_m2")}
# v2, optional (an older v2 Sender omits them): the GIS attributes the QML symbology styles by —
# GFLD_PARCELS.FUNCTION, GFLD_BUILDINGS.CONDITION / TYPE (a boundary's TYPE is already `type`). Free labels, same rules.
OPTIONAL_PROPS = {"parcel": ("function",), "neighbour": ("function",), "building": ("condition", "type")}


def canonical(doc) -> str:
    return json.dumps(doc, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


# Whole-string checks (always with fullmatch): the schema's `$` also matches before a final "\n" in Python's re.
CADCODE_RE = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){1,7}")         # = schema $defs.cadcode
VALIDATION_ID_RE = re.compile(r"pqv1-[0-9a-f]{40}")


def captured_utc(value):
    """captured_at → naive UTC, in one guarded step: not ISO, no offset, or outside datetime's range in UTC
    (e.g. 0001-01-01T00:00:00+04:00) → 422, never a 500, and always before anything is written."""
    try:
        t = dt.datetime.fromisoformat(value.upper().replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise HTTPException(422, "captured_at needs a timezone offset")
        return t.astimezone(dt.timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise HTTPException(422, "captured_at is not a supported ISO timestamp") from None


def _positions(geometry):
    c, t = geometry["coordinates"], geometry["type"]
    if t == "Point":
        return [c]
    if t == "LineString":
        return list(c)
    if t == "MultiLineString":
        return [p for line in c for p in line]
    polygons = c if t == "MultiPolygon" else [c]
    return [p for poly in polygons for ring in poly for p in ring]


def _rings(geometry):
    c = geometry["coordinates"]
    if geometry["type"] not in ("Polygon", "MultiPolygon"):
        return []
    return [ring for poly in (c if geometry["type"] == "MultiPolygon" else [c]) for ring in poly]


ID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._:-]{0,63}")           # = v2 schema $defs.object_id
LABEL_RE = re.compile(r"[\w .()/-]{1,64}")                        # = v2 schema $defs.label
LONG_DIGITS = re.compile(r"[0-9]{7,}")                            # a free label never carries an ID / phone number


def _ref(f):
    """The id a link points at: a building's `id`, otherwise the cadcode (None for a neighbour without one)."""
    p = f["properties"]
    return p["id"] if p["role"] == "building" else p.get("cadcode")


def check(doc):
    """Schema + rules the schema cannot express. Error messages never contain supplied values."""
    if isinstance(doc, dict) and doc.get("schema_version") == V2:
        return _check_v2(doc)
    if not VALIDATOR.is_valid(doc):
        raise HTTPException(422, "Body does not match preqc.pilot.map.v1")
    feats, status = doc["features"], doc["status"]
    by_role = {r: [f for f in feats if f["properties"]["role"] == r] for r in ROLE_MAX}
    if any(len(by_role[r]) > n for r, n in ROLE_MAX.items()):
        raise HTTPException(422, "Too many features for a layer")
    # D11 (M1.1): the parcel layer status must agree with the map status
    if (status == "unavailable") == (doc["layers"]["parcel"]["status"] == "ok"):
        raise HTTPException(422, "Parcel layer status does not match the map status")
    if status == "unavailable":
        if doc["reason"] is None or feats or doc["links"] or doc["bounds"] is not None:
            raise HTTPException(422, "An unavailable map carries a reason and no geometry")
    else:
        if doc["reason"] is not None or len(by_role["parcel"]) != 1 or doc["bounds"] is None or not doc["captured_at"]:
            raise HTTPException(422, "A map needs exactly one parcel, bounds and captured_at")
        (lat0, lon0), (lat1, lon1) = doc["bounds"]
        if lat0 > lat1 or lon0 > lon1:
            raise HTTPException(422, "Invalid bounds")
    if doc["captured_at"] is not None:
        captured_utc(doc["captured_at"])
    for role in ("overlap", "pin"):                       # the layer summary must match what is sent
        if doc["layers"][role]["count"] != len(by_role[role]):
            raise HTTPException(422, "Layer count does not match the features")
    if sum(len(_positions(f["geometry"])) for f in feats) > POSITIONS_MAX:
        raise HTTPException(422, "Too many coordinates")
    if any(r[0] != r[-1] for f in feats for r in _rings(f["geometry"])):
        raise HTTPException(422, "Polygon rings must be closed")
    # The schema's `$` also matches before a final "\n" in Python's re — every code is checked as a whole string.
    if not all(CADCODE_RE.fullmatch(f["properties"]["cadcode"]) for f in feats) or \
            not all(CADCODE_RE.fullmatch(link["ref"]) for link in doc["links"]) or \
            not VALIDATION_ID_RE.fullmatch(doc["validation_id"]):
        raise HTTPException(422, "Malformed code")
    refs = {(f["properties"]["role"], f["properties"].get("kind"), f["properties"]["cadcode"]) for f in feats}
    for link in doc["links"]:
        key = (link["code"], link["role"])
        if key not in LINK_ROLE or (link["role"], LINK_ROLE[key], link["ref"]) not in refs:
            raise HTTPException(422, "A link does not point to a sent feature")
    size = len(canonical(doc))
    if size > CANONICAL_MAX:
        raise HTTPException(413, "Map exceeds the size limit")
    return size


def _check_v2(doc):
    """v2: the v1 rules, plus the four context layers. Error messages never contain supplied values."""
    if not VALIDATOR_V2.is_valid(doc):
        raise HTTPException(422, "Body does not match preqc.pilot.map.v2")
    feats, status, layers = doc["features"], doc["status"], doc["layers"]
    by_role = {r: [f for f in feats if f["properties"]["role"] == r] for r in ROLE_MAX_V2}
    if any(len(by_role[r]) > n for r, n in ROLE_MAX_V2.items()):
        raise HTTPException(422, "Too many features for a layer")
    if (status == "unavailable") == (layers["parcel"]["status"] == "ok"):
        raise HTTPException(422, "Parcel layer status does not match the map status")
    if status == "unavailable":
        if doc["reason"] is None or feats or doc["links"] or doc["bounds"] is not None:
            raise HTTPException(422, "An unavailable map carries a reason and no geometry")
    else:
        if doc["reason"] is not None or len(by_role["parcel"]) != 1 or doc["bounds"] is None or not doc["captured_at"]:
            raise HTTPException(422, "A map needs exactly one parcel, bounds and captured_at")
        (lat0, lon0), (lat1, lon1) = doc["bounds"]
        if lat0 > lat1 or lon0 > lon1:
            raise HTTPException(422, "Invalid bounds")
    if doc["captured_at"] is not None:
        captured_utc(doc["captured_at"])
    for role in ("overlap", "pin") + CONTEXT_ROLES:       # the layer summary must match what is sent
        lay = layers[role]
        if lay["count"] != len(by_role[role]) or lay.get("total", lay["count"]) < lay["count"]:
            raise HTTPException(422, "Layer count does not match the features")
    if sum(len(_positions(f["geometry"])) for f in feats) > POSITIONS_MAX_V2:
        raise HTTPException(422, "Too many coordinates")
    if any(r[0] != r[-1] for f in feats for r in _rings(f["geometry"])):
        raise HTTPException(422, "Polygon rings must be closed")
    cads = [f["properties"]["cadcode"] for f in feats if f["properties"].get("cadcode") is not None]
    ids = [v for f in feats for k in ("id", "object_id", "alt_code") if (v := f["properties"].get(k)) is not None]
    labels = [v for f in feats for k in ("type", "number", "function", "condition")
              if (v := f["properties"].get(k)) is not None]           # only boundary / building / parcel / neighbour
    if not all(CADCODE_RE.fullmatch(c) for c in cads) or not all(ID_RE.fullmatch(i) for i in ids) or \
            not all(LABEL_RE.fullmatch(v) and not LONG_DIGITS.search(v) for v in labels) or \
            not VALIDATION_ID_RE.fullmatch(doc["validation_id"]):
        raise HTTPException(422, "Malformed code")
    refs = {(f["properties"]["role"], f["properties"].get("kind"), _ref(f)) for f in feats}
    for link in doc["links"]:
        key = (link["code"], link["role"])
        pattern = ID_RE if link["role"] == "building" else CADCODE_RE
        if key not in LINK_ROLE_V2 or not pattern.fullmatch(link["ref"]) or \
                (link["role"], LINK_ROLE_V2[key], link["ref"]) not in refs:
            raise HTTPException(422, "A link does not point to a sent feature")
    size = len(canonical(doc))
    if size > CANONICAL_MAX_V2:
        raise HTTPException(413, "Map exceeds the size limit")
    return size


def accepts_maps(validation) -> bool:
    since = config.PREQC_MAP_SINCE
    return since is not None and validation.checked_at >= since


def receive(db, doc, path_id, key, token_id):
    """True = the identical map was already stored (idempotent replay)."""
    if not isinstance(doc, dict) or key != path_id or doc.get("validation_id") != path_id:
        raise HTTPException(422, "Path, Idempotency-Key and validation_id must be equal")
    size = check(doc)
    preqc_delete.write_lock(db)                # წაშლილ / ჩანაცვლებულ შედეგზე რუკა აღარ ინახება (404)
    validation = db.get(PreqcValidation, path_id)
    if validation is None:
        raise HTTPException(404, "Validation not found")
    if validation.token_id != token_id:
        raise HTTPException(403, "The map must come from the machine that sent the validation")
    if not accepts_maps(validation):
        raise HTTPException(422, "Maps are not accepted for this validation")
    digest = hashlib.sha256(canonical(doc).encode()).hexdigest()

    def replay():
        previous = db.get(PreqcMap, path_id)
        if previous is None:
            return None
        if previous.body_digest != digest:
            raise HTTPException(409, "This validation already has a different map")
        return True

    if replay():
        return True
    captured = captured_utc(doc["captured_at"]) if doc["captured_at"] else None
    db.add(PreqcMap(validation_id=path_id, token_id=token_id, status=doc["status"], reason=doc["reason"],
                    captured_at=captured, received_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None),
                    feature_count=len(doc["features"]), byte_size=size, body=doc, body_digest=digest))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if replay():
            return True
        raise
    return False


def adjacent_view(body):
    """v2: `neighbour` = a parcel sharing a boundary with ours (preqc_adjacency); the layer count follows (adjacent only).
    A non-adjacent one a finding links to stays, marked `adjacent: false`, outside the count.
    Neighbours the Sender did not send (limited) stay in `total` — their adjacency is unknown."""
    if body["schema_version"] != V2:
        return body
    features, removed = preqc_adjacency.neighbours(body["features"], body["links"])
    if not removed:
        return body
    layer = dict(body["layers"]["neighbour"])
    layer["count"] -= removed
    if "total" in layer:
        layer["total"] -= removed
    return {**body, "features": features, "layers": {**body["layers"], "neighbour": layer}}


def read(db, validation_id):
    """Admin view of a stored map, rebuilt through the same allowlist (defence in depth)."""
    row = db.get(PreqcMap, validation_id)
    if row is None:
        return None
    body = row.body
    validator = VALIDATOR_V2 if body.get("schema_version") == V2 else VALIDATOR
    if not validator.is_valid(body):                     # stored rows were checked on receipt; never echo a bad one
        raise HTTPException(500, "Stored map is not readable")
    body = adjacent_view(body)
    features = [{"type": "Feature",
                 "properties": {**{k: f["properties"][k] for k in PROPS[f["properties"]["role"]]},
                                **{k: f["properties"][k] for k in OPTIONAL_PROPS.get(f["properties"]["role"], ())
                                   if k in f["properties"]},
                                **({"adjacent": False} if f["properties"].get("adjacent") is False else {})},
                 "geometry": {"type": f["geometry"]["type"], "coordinates": f["geometry"]["coordinates"]}}
                for f in body["features"]]
    return {"schema_version": body["schema_version"], "validation_id": row.validation_id,
            "status": row.status, "reason": row.reason, "captured_at": body["captured_at"],
            "received_at": row.received_at.isoformat() + "Z", "radius_m": body["radius_m"],
            "bounds": body["bounds"], "layers": body["layers"], "features": features,
            "links": [{k: link[k] for k in ("code", "role", "ref")} for link in body["links"]]}


def summaries(db, validations):
    """`preqc_map` for the page (M1.1): {validation_id: summary}, no geometry.
    complete / core / unavailable = a stored map; pending = none yet, but a recent validation after the cutover
    (its map may still arrive); absent = none and none expected (before the cutover, no cutover, or too old)."""
    ids = [v.validation_id for v in validations]
    rows = {r.validation_id: r for r in db.scalars(select(PreqcMap).where(PreqcMap.validation_id.in_(ids)))} \
        if ids else {}
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    empty = {"reason": None, "captured_at": None, "received_at": None, "counts": None, "json_url": None}
    out = {}
    for v in validations:
        r = rows.get(v.validation_id)
        if r is not None:
            roles = [f["properties"]["role"] for f in adjacent_view(r.body)["features"]
                     if f["properties"].get("adjacent") is not False]
            out[v.validation_id] = {"status": r.status, "reason": r.reason, "captured_at": r.body["captured_at"],
                                    "received_at": r.received_at.isoformat() + "Z",
                                    "counts": {k: roles.count(k) for k in ("overlap", "pin")
                                               + (CONTEXT_ROLES if r.body["schema_version"] == V2 else ())},
                                    "json_url": f"/preqc/received/{v.validation_id}/map.json"}
        elif accepts_maps(v) and now - v.checked_at < PENDING_WINDOW:
            out[v.validation_id] = dict(empty, status="pending")
        else:
            out[v.validation_id] = dict(empty, status="absent")
    return out
