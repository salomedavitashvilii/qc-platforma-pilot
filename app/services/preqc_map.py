"""Pre-QC map receiver (`preqc.pilot.map.v1`): one append-only map snapshot per received validation.

Phase 1 roles only: parcel, overlap, pin (the Sender computes everything; nothing is derived here).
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
from sqlalchemy.exc import IntegrityError

from .. import config
from ..models import PreqcMap, PreqcValidation

SCHEMA = json.loads((Path(__file__).parents[1] / "schemas/preqc_pilot_map_v1.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
PATH_RE = re.compile(r"^/api/v1/preqc/validations/(pqv1-[0-9a-f]{40})/map$")
BODY_MAX = 300 * 1024           # raw request body
CANONICAL_MAX = 256 * 1024      # canonical JSON (the same ceiling as the old Hosted ingest)
POSITIONS_MAX = 20000
ROLE_MAX = {"parcel": 1, "overlap": 200, "pin": 50}
LINK_ROLE = {("GIS_OVERLAP", "overlap"): None, ("GIS_OVERLAP", "pin"): "overlap", ("GIS_GAP", "pin"): "gap"}


def canonical(doc) -> str:
    return json.dumps(doc, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _positions(geometry):
    c = geometry["coordinates"]
    if geometry["type"] == "Point":
        return [c]
    polygons = c if geometry["type"] == "MultiPolygon" else [c]
    return [p for poly in polygons for ring in poly for p in ring]


def _rings(geometry):
    c = geometry["coordinates"]
    if geometry["type"] == "Point":
        return []
    return [ring for poly in (c if geometry["type"] == "MultiPolygon" else [c]) for ring in poly]


def check(doc):
    """Schema + rules the schema cannot express. Error messages never contain supplied values."""
    if not VALIDATOR.is_valid(doc):
        raise HTTPException(422, "Body does not match preqc.pilot.map.v1")
    feats, status = doc["features"], doc["status"]
    by_role = {r: [f for f in feats if f["properties"]["role"] == r] for r in ROLE_MAX}
    if any(len(by_role[r]) > n for r, n in ROLE_MAX.items()):
        raise HTTPException(422, "Too many features for a layer")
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
        try:
            t = dt.datetime.fromisoformat(doc["captured_at"].upper().replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, "captured_at is not an ISO timestamp")
        if t.tzinfo is None:
            raise HTTPException(422, "captured_at needs a timezone offset")
    for role in ("overlap", "pin"):                       # the layer summary must match what is sent
        if doc["layers"][role]["count"] != len(by_role[role]):
            raise HTTPException(422, "Layer count does not match the features")
    if sum(len(_positions(f["geometry"])) for f in feats) > POSITIONS_MAX:
        raise HTTPException(422, "Too many coordinates")
    if any(r[0] != r[-1] for f in feats for r in _rings(f["geometry"])):
        raise HTTPException(422, "Polygon rings must be closed")
    refs = {(f["properties"]["role"], f["properties"].get("kind"), f["properties"]["cadcode"]) for f in feats}
    for link in doc["links"]:
        key = (link["code"], link["role"])
        if key not in LINK_ROLE or (link["role"], LINK_ROLE[key], link["ref"]) not in refs:
            raise HTTPException(422, "A link does not point to a sent feature")
    size = len(canonical(doc))
    if size > CANONICAL_MAX:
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
    captured = None
    if doc["captured_at"]:
        captured = dt.datetime.fromisoformat(doc["captured_at"].upper().replace("Z", "+00:00")) \
            .astimezone(dt.timezone.utc).replace(tzinfo=None)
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


def read(db, validation_id):
    """Admin view of a stored map, rebuilt through the same allowlist (defence in depth)."""
    row = db.get(PreqcMap, validation_id)
    if row is None:
        return None
    body = row.body
    if not VALIDATOR.is_valid(body):                     # stored rows were checked on receipt; never echo a bad one
        raise HTTPException(500, "Stored map is not readable")
    allowed = {"parcel": ("role", "cadcode"), "overlap": ("role", "cadcode", "area"),
               "pin": ("role", "kind", "cadcode", "value")}
    features = [{"type": "Feature",
                 "properties": {k: f["properties"][k] for k in allowed[f["properties"]["role"]]},
                 "geometry": {"type": f["geometry"]["type"], "coordinates": f["geometry"]["coordinates"]}}
                for f in body["features"]]
    return {"schema_version": body["schema_version"], "validation_id": row.validation_id,
            "status": row.status, "reason": row.reason, "captured_at": body["captured_at"],
            "received_at": row.received_at.isoformat() + "Z", "radius_m": body["radius_m"],
            "bounds": body["bounds"], "layers": body["layers"], "features": features,
            "links": [{k: link[k] for k in ("code", "role", "ref")} for link in body["links"]]}
