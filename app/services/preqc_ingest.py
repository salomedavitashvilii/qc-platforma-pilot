"""Pre-QC receiver: strict schema, write-only tokens and append-only snapshots."""
import datetime as dt
import hashlib
import json
import secrets
from pathlib import Path

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import and_, exists, false, func, or_, select
from sqlalchemy.exc import IntegrityError
from .. import scope
from . import preqc_identity
from .. import domain as D
from ..config import PREQC_FIELD_VISIBLE, PREQC_REQUIRE_SURVEYOR, SESSION_COOKIE
from ..db import SessionLocal
from ..models import PreqcApiToken, PreqcSurveyorLink, PreqcValidation, QcEvent, QcItem

SCHEMA = json.loads((Path(__file__).parents[1] / "schemas/preqc_pilot_validation_v1.schema.json").read_text(encoding="utf-8"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
ENDPOINT = "/api/v1/preqc/validations"


def issue_token(db, label, commit=True):
    """Only the SHA-256 digest is stored; the raw secret is returned once and never persisted.
    commit=False lets the caller add its audit record to the same transaction."""
    if not label or len(label) > 64:
        raise ValueError("Machine label must contain 1-64 characters")
    raw = secrets.token_urlsafe(32)
    row = PreqcApiToken(label=label, digest=hashlib.sha256(raw.encode()).hexdigest())
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    return row.id, raw


def authenticate(request):
    # Machine-only route: session cookies are never an alternative credential.
    if SESSION_COOKIE in request.cookies:
        raise HTTPException(403, "Machine requests must not use session cookies")
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise HTTPException(401, "Bearer token required")
    parts = headers[0].split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 512:
        raise HTTPException(401, "Bearer token required")
    digest = hashlib.sha256(parts[1].encode()).hexdigest()
    with SessionLocal() as db:
        token = db.scalar(select(PreqcApiToken).where(PreqcApiToken.digest == digest, PreqcApiToken.revoked.is_(False)))
        if token is None:
            raise HTTPException(401, "Invalid or revoked token")
        return token.id


def receive(db, payload, key, token_id):
    # Error messages intentionally contain neither supplied values nor full payloads.
    if not VALIDATOR.is_valid(payload):
        raise HTTPException(422, "Payload does not match preqc.pilot.validation.v1")
    if key != payload["validation_id"]:
        raise HTTPException(422, "Idempotency-Key must equal validation_id")
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    previous = db.get(PreqcValidation, key)
    if previous:
        if previous.payload_digest != digest:
            raise HTTPException(409, "validation_id already contains different data")
        return True
    matches = db.scalars(select(QcItem.id).where(QcItem.protocol_number == payload["protocol"]["protocol_number"]).limit(2)).all()
    try:
        checked = dt.datetime.fromisoformat(payload["checked_at"].upper().replace("Z", "+00:00")).astimezone(dt.timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise HTTPException(422, "checked_at is outside the supported timestamp range")
    item_id = matches[0] if len(matches) == 1 else None
    db.add(PreqcValidation(validation_id=key, item_id=item_id,
                           token_id=token_id, checked_at=checked, payload=payload, payload_digest=digest))
    name = payload["protocol"].get("surveyor_name")
    if name:                                   # D2 → ამზომველი, იმავე ტრანზაქციაში (ერთხელ; დუბლიკატი აქ არ მოდის)
        db.flush()
        status, uid = preqc_identity.resolve_name(db, name, item_id)
        db.add(PreqcSurveyorLink(validation_id=key, status=status, surveyor_id=uid))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        previous = db.get(PreqcValidation, key)
        if previous is None:
            raise
        if previous.payload_digest != digest:
            raise HTTPException(409, "validation_id already contains different data")
        return True
    return False


def payload_protocol():
    return PreqcValidation.payload["protocol"]["protocol_number"].as_string()


def visible_validations(ctx):
    """No role or case-ownership bypass through internal read helpers.

    Field roles: the case is matched at read time by exact protocol number; the stored item_id is
    not trusted. preqc_items_query already drops protocols shared by several cases, so an
    ambiguous number stays hidden even if it was unique when the snapshot arrived.
    ⚠️ A unique number is not proof of the real owner (payload has no cadcode) — synthetic Pilot only.
    🔐 Real data: field roles see nothing unless QCP_PREQC_FIELD_VISIBLE=1 (default off, Admin-only)."""
    if ctx.role == D.ADMIN:
        return select(PreqcValidation)
    if not PREQC_FIELD_VISIBLE or not scope.can_see_preqc(ctx):
        return select(PreqcValidation).where(false())
    # 1) QC-ის შემთხვევით (ოქმის ზუსტი ნომრით; შემთხვევის ამზომველი / გუნდი განაწილებიდან მოდის).
    # 🔐 ტოკენის მფლობელით — არა: ერთი Desktop რამდენიმე ამზომველის ოქმს აგზავნის.
    by_case = select(PreqcValidation.validation_id).join(QcItem, QcItem.protocol_number == payload_protocol()) \
        .where(QcItem.id.in_(scope.preqc_items_query(ctx).with_only_columns(QcItem.id)))
    # 2) QC-მდე — მხოლოდ სანდო ამზომველის ანაბეჭდით (payload `protocol.surveyor_ref`) და მხოლოდ სანამ ამ ნომრით QC-ის
    #    შემთხვევა არ არსებობს (შემდეგ 1-ლი წესი წყვეტს, ორი წყარო ერთმანეთს ვერ ეწინააღმდეგება).
    #    ანაბეჭდის გარეშე, უცნობზე ან გასაღების გარეშე → მხოლოდ Admin.
    # 0) D2-ის სახელით დაკავშირებული (matched) — საკუთარი / გუნდის წევრის. სახელიანი შედეგი სხვა წესით არასოდეს
    #    ჩანს: unresolved / ambiguous / conflict → მხოლოდ Admin.
    if ctx.role == D.SURVEYOR:
        mine = PreqcSurveyorLink.surveyor_id == ctx.user.id
    else:
        mine = or_(PreqcSurveyorLink.surveyor_id == ctx.user.id,
                   PreqcSurveyorLink.surveyor_id.in_(scope._team_members(ctx.user.id)))
    by_name = select(PreqcSurveyorLink.validation_id).where(PreqcSurveyorLink.status == "matched", mine)
    if PREQC_REQUIRE_SURVEYOR:                 # ოქმის ნომრით / ანაბეჭდით დამთხვევა გამორთულია
        return select(PreqcValidation).where(PreqcValidation.validation_id.in_(by_name))
    legacy = PreqcValidation.validation_id.not_in(select(PreqcSurveyorLink.validation_id))   # სახელის გარეშე მოსული
    refs = preqc_identity.visible_refs(ctx)
    if not refs:
        return select(PreqcValidation).where(or_(PreqcValidation.validation_id.in_(by_name),
                                                 and_(legacy, PreqcValidation.validation_id.in_(by_case))))
    in_qc = exists().where(QcItem.protocol_number == payload_protocol())
    return select(PreqcValidation).where(or_(PreqcValidation.validation_id.in_(by_name),
                                             and_(legacy, or_(PreqcValidation.validation_id.in_(by_case),
                                                              and_(payload_surveyor_ref().in_(refs), ~in_qc)))))


def payload_surveyor_ref():
    return PreqcValidation.payload["protocol"]["surveyor_ref"].as_string()


LINK_NONE, LINK_UNIQUE, LINK_AMBIGUOUS = "none", "unique", "ambiguous"


def link_statuses(db, numbers) -> dict:
    """Admin, read-time only (nothing is written): protocol number → {kind, count, item_id}.
    none = no QC case has this number; unique = exactly one (a number match, not proof of owner);
    ambiguous = several cases share it — never linked automatically."""
    numbers = sorted({str(n) for n in numbers if n})
    out = {n: {"kind": LINK_NONE, "count": 0, "item_id": None} for n in numbers}
    for start in range(0, len(numbers), 500):
        for number, n, first in db.execute(
                select(QcItem.protocol_number, func.count(QcItem.id), func.min(QcItem.id))
                .where(QcItem.protocol_number.in_(numbers[start:start + 500]))
                .group_by(QcItem.protocol_number)):
            out[number] = {"kind": LINK_UNIQUE if n == 1 else LINK_AMBIGUOUS, "count": n,
                           "item_id": first if n == 1 else None}
    return out


# Excel-ის ერთ ხაზზე ოქმების მაქსიმალური რაოდენობა, რომელსაც მინიშნება ითვალისწინებს; უფრო გრძელი ხაზი
# მინიშნებაში აღარ ჩანს (კავშირზე გავლენა არ აქვს — მინიშნება ავტომატურად არაფერს აკავშირებს).
RANGE_HINT_SPAN = 1000
RANGE_HINT_LIMIT = 20


def link_status(db, number) -> dict:
    """link_statuses() for one number, plus — when no case has it — QC cases whose Excel row
    ("პირველი ოქმის N" + "ოქმების რაოდენობა") covers it. Only a hint: never linked automatically.

    Bounded: only cases whose first number is N-1 … N-RANGE_HINT_SPAN are read (protocol_number index),
    so the cost no longer grows with the total number of assigned events."""
    st = dict(link_statuses(db, [number]).get(str(number)) or {"kind": LINK_NONE, "count": 0, "item_id": None})
    st["range_items"] = []
    if st["kind"] == LINK_NONE and str(number).isdigit():
        n = int(number)
        firsts = [str(n - k) for k in range(1, RANGE_HINT_SPAN) if n - k > 0]
        for start in range(0, len(firsts), 500):
            for item_id, first, data in db.execute(
                    select(QcEvent.item_id, QcItem.protocol_number, QcEvent.data).join(QcItem)
                    .where(QcEvent.action == "assigned", QcItem.protocol_number.in_(firsts[start:start + 500]))
                    .order_by(QcEvent.item_id)):
                count = (data or {}).get("protocol_count")
                if isinstance(count, int) and count > 1 and int(first) < n < int(first) + count \
                        and item_id not in st["range_items"]:
                    st["range_items"].append(item_id)
        st["range_items"] = sorted(st["range_items"])[:RANGE_HINT_LIMIT]
    return st


def history(db, item_id, ctx):
    number = select(QcItem.protocol_number).where(QcItem.id == item_id).scalar_subquery()
    match = payload_protocol() == number
    if ctx.role == D.ADMIN:                                 # Admin also keeps the link stored at receipt
        match = or_(match, PreqcValidation.item_id == item_id)
    return db.scalars(visible_validations(ctx).where(match)
                      .order_by(PreqcValidation.checked_at.desc(), PreqcValidation.validation_id.desc())).all()
