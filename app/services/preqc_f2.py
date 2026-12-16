"""🔐 Pre-QC F2 receiver (`preqc.pilot.f2.v1`): the full, unmodified F2 note of one validation.

The text is PERSONAL DATA (names, personal numbers, phones may appear) and is kept exactly as sent:
  • stored losslessly as an ASCII JSON string literal (`text_json`), so NUL and unpaired surrogates survive
    PostgreSQL and SQLite alike; integrity is proven by `char_count` + SHA-256 (utf-8, surrogatepass);
  • never written to logs, URLs or error texts — validation uses `is_valid` only and DB errors are re-raised
    without their parameters;
  • readable only by Admin, on an explicit request (POST), and views are audited without the text.
    ⚠️ The audit records THAT an Admin viewed a note, not EVERY view: one row per Admin and validation within
    AUDIT_WINDOW (10 min) — repeated views inside the window add no row. It is not a per-view access log.
One-time exception to „kept exactly as sent“: scripts/mask_f2_notes.py masks the notes received before the Desktop
masked them itself (same preqc_text.mask, so the stored hash equals the Desktop's masked resend).
No backfill: only validations checked after QCP_PREQC_F2_SINCE accept a note."""
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .. import config
from ..models import AuditLog, PreqcF2Note, PreqcValidation
from ..security import audit

SCHEMA = json.loads((Path(__file__).parents[1] / "schemas/preqc_pilot_f2_v1.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA)
PATH_RE = re.compile(r"^/api/v1/preqc/validations/(pqv1-[0-9a-f]{40})/f2$")
# Whole-string checks (always with fullmatch): the schema's `$` also matches before a final "\n" in Python's re.
VIEW_PATH_RE = re.compile(r"/preqc/received/pqv1-[0-9a-f]{40}/f2")
VALIDATION_ID_RE = re.compile(r"pqv1-[0-9a-f]{40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
TEXT_MAX = SCHEMA["properties"]["text"]["maxLength"]
BODY_MAX = TEXT_MAX * 6 + 64 * 1024          # worst case: every code point as a \uXXXX escape
AUDIT_ACTION = "preqc_f2_view"
AUDIT_WINDOW = dt.timedelta(minutes=10)
PENDING_WINDOW = dt.timedelta(hours=24)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _surrogates(text: str) -> int:
    return sum(1 for ch in text if 0xD800 <= ord(ch) <= 0xDFFF)


def check(doc):
    """Schema + integrity. Error messages never contain the text or any supplied value."""
    if not VALIDATOR.is_valid(doc):
        raise HTTPException(422, "Body does not match preqc.pilot.f2.v1")
    if not VALIDATION_ID_RE.fullmatch(doc["validation_id"]) or \
            (doc["text_sha256"] is not None and not SHA256_RE.fullmatch(doc["text_sha256"])):
        raise HTTPException(422, "Malformed identifier")
    state, text = doc["state"], doc["text"]
    if state == "absent":
        if text is not None or doc["char_count"] != 0 or doc["text_sha256"] is not None:
            raise HTTPException(422, "An absent note carries no text")
        return
    if text is None or doc["text_sha256"] is None:
        raise HTTPException(422, "A present or empty note carries its text")
    if (state == "present") != bool(text.strip()):
        raise HTTPException(422, "State does not match the text")
    if doc["char_count"] != len(text) or doc["text_sha256"] != digest(text):
        raise HTTPException(422, "Text integrity check failed")


def accepts_notes(validation) -> bool:
    since = config.PREQC_F2_SINCE
    return since is not None and validation.checked_at >= since


def receive(db, doc, path_id, key, token_id):
    """True = the identical note was already stored (idempotent replay)."""
    if not isinstance(doc, dict) or key != path_id or doc.get("validation_id") != path_id:
        raise HTTPException(422, "Path, Idempotency-Key and validation_id must be equal")
    check(doc)
    validation = db.get(PreqcValidation, path_id)
    if validation is None:
        raise HTTPException(404, "Validation not found")
    if validation.token_id != token_id:
        raise HTTPException(403, "The note must come from the machine that sent the validation")
    if not accepts_notes(validation):
        raise HTTPException(422, "Notes are not accepted for this validation")
    if (doc["state"] == "present") != bool(validation.payload["f2"]["present"]):
        raise HTTPException(422, "The note contradicts the validation (f2.present)")

    def replay():
        previous = db.get(PreqcF2Note, path_id)
        if previous is None:
            return None
        if (previous.state, previous.text_sha256, previous.char_count) != \
                (doc["state"], doc["text_sha256"], doc["char_count"]):
            raise HTTPException(409, "This validation already has a different note")
        return True

    if replay():
        return True
    text = doc["text"]
    db.add(PreqcF2Note(validation_id=path_id, token_id=token_id, state=doc["state"],
                       text_json=None if text is None else json.dumps(text, ensure_ascii=True),
                       char_count=doc["char_count"], nul_count=0 if text is None else text.count("\x00"),
                       surrogate_count=0 if text is None else _surrogates(text), text_sha256=doc["text_sha256"],
                       received_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)))
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        if replay():                                       # a parallel request stored the same note
            return True
        # 🔐 `from None`: the original error carries the bound parameters (the text) — never let it reach a log
        raise HTTPException(500, "The note could not be stored") from None
    return False


def summaries(db, validations):
    """{validation_id: summary} for the page — no text. `none` = nothing stored (old validation or the
    feature was off); `pending` = recent validation whose note may still arrive."""
    ids = [v.validation_id for v in validations]
    rows = {r.validation_id: r for r in db.scalars(select(PreqcF2Note).where(PreqcF2Note.validation_id.in_(ids)))} \
        if ids else {}
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    out = {}
    for v in validations:
        r = rows.get(v.validation_id)
        if r is not None:
            out[v.validation_id] = {"state": r.state, "char_count": r.char_count, "nul_count": r.nul_count,
                                    "surrogate_count": r.surrogate_count,
                                    "received_at": r.received_at.isoformat() + "Z"}
        elif accepts_notes(v) and now - v.checked_at < PENDING_WINDOW:
            out[v.validation_id] = {"state": "pending"}
        else:
            out[v.validation_id] = {"state": "none"}
    return out


def reveal(db, user, validation_id, request):
    """Admin's explicit view of the full text. The audit row is committed before the text is returned
    (fail closed); repeated views within AUDIT_WINDOW reuse the existing row."""
    row = db.get(PreqcF2Note, validation_id)
    if row is None:
        raise HTTPException(404, "Note not found")
    entity = "preqc_f2:" + validation_id
    recent = db.scalar(select(AuditLog.id).where(
        AuditLog.actor_id == user.id, AuditLog.action == AUDIT_ACTION, AuditLog.entity == entity,
        AuditLog.at >= dt.datetime.now() - AUDIT_WINDOW).limit(1))
    if recent is None:
        audit(db, user, AUDIT_ACTION, entity=entity, detail={"validation_id": validation_id}, request=request)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise HTTPException(503, "The view could not be audited") from None
    return {"validation_id": validation_id, "state": row.state,
            "text": None if row.text_json is None else json.loads(row.text_json),
            "char_count": row.char_count, "nul_count": row.nul_count, "surrogate_count": row.surrogate_count,
            "received_at": row.received_at.isoformat() + "Z"}
