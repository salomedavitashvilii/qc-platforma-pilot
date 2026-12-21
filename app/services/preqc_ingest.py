"""Pre-QC receiver: strict schema, write-only tokens, one stored result per protocol (a newer check replaces the older)."""
import datetime as dt
import hashlib
import json
import secrets
from pathlib import Path

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from sqlalchemy import false, func, or_, select
from sqlalchemy.exc import IntegrityError
from .. import scope
from . import preqc_delete
from . import preqc_identity
from . import preqc_text
from .. import domain as D
from ..config import PREQC_FIELD_VISIBLE, PREQC_REQUIRE_SURVEYOR, SESSION_COOKIE
from ..db import SessionLocal
from ..models import PreqcApiToken, PreqcSurveyorLink, PreqcSurveyorRef, PreqcValidation, QcEvent, QcItem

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
    if not preqc_identity.names_acceptable(payload["protocol"]):
        raise HTTPException(422, "Surveyor names do not match the contract")
    if key != payload["validation_id"]:
        raise HTTPException(422, "Idempotency-Key must equal validation_id")
    preqc_text.scrub_payload(payload)          # ხარვეზის ტექსტი — მეორე ფილტრი შენახვამდე და digest-მდე
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    number = payload["protocol"]["protocol_number"]
    refs = preqc_identity.payload_refs(payload["protocol"])
    preqc_delete.write_lock(db)                # მიღება და წაშლა — რიგრიგობით, ტრანზაქციის ბოლომდე
    previous = db.get(PreqcValidation, key)
    if previous:
        if previous.payload_digest != digest:
            raise HTTPException(409, "validation_id already contains different data")
        return True
    if preqc_delete.is_deleted(db, key):       # თარიღამდე: წაშლილი ID არც მაშინ ბრუნდება, როცა მისი „მომავალი“ დადგება
        raise HTTPException(409, preqc_delete.DELETED)
    matches = db.scalars(select(QcItem.id).where(QcItem.protocol_number == number).limit(2)).all()
    try:
        checked = dt.datetime.fromisoformat(payload["checked_at"].upper().replace("Z", "+00:00")).astimezone(dt.timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise HTTPException(422, "checked_at is outside the supported timestamp range")
    if checked > preqc_delete.now_utc() + preqc_delete.FUTURE_MAX:
        # ახალი შედეგი ძველს შლის: მცდარი საათით მომავლის თარიღი ყველა შემდეგ შემოწმებას დაბლოკავდა
        raise HTTPException(422, "checked_at is in the future — check the computer clock")
    # 🔁 ერთ ოქმზე ერთი შედეგი: ძველი (ან Admin-ის წაშლილი) აღარ ინახება — 409, Desktop მას აღარ იმეორებს;
    #    ახალი ძველს სრულად ანაცვლებს ამავე ტრანზაქციაში (რუკა, F2 და კავშირებიც). QC-ის ცხრილები არ იცვლება.
    replaced, refused = preqc_delete.older_results(db, number, key, checked)
    if refused:
        raise HTTPException(409, refused)
    item_id = matches[0] if len(matches) == 1 else None
    db.add(PreqcValidation(validation_id=key, item_id=item_id,
                           token_id=token_id, checked_at=checked, payload=payload, payload_digest=digest))
    try:
        db.flush()                             # ერთდროული დუბლიკატი აქ ვარდება და ქვემოთ მუშავდება
        preqc_delete.remove(db, replaced)
        name = payload["protocol"].get("surveyor_name")
        if name:                               # D2 → ამზომველი (მხოლოდ Admin-ის ინფორმაცია; წვდომას არ იძლევა)
            status, uid = preqc_identity.resolve_name(db, name, item_id)
            db.add(PreqcSurveyorLink(validation_id=key, status=status, surveyor_id=uid))
        db.add_all(PreqcSurveyorRef(validation_id=key, surveyor_ref=r) for r in refs)
        preqc_identity.index_names(db, key, payload["protocol"])   # წვდომას თავისთავად არ იძლევა (Admin-ის დადასტურება)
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


# 🕒 მიმდინარე შედეგი — თითო ოქმზე ერთი: უახლესი **შემოწმების დრო** (`checked_at`, Validator-ის დრო; არა მიღების დრო),
#    ტოლობისას — უდიდესი validation_id (სტაბილური, დეტერმინისტული). ითვლება **ყველა** მიღებულ ვალიდაციაზე და არა როლის
#    ხილულ ნაწილზე: უფრო ახალი, მაგრამ ამ როლისთვის დახურული შედეგი ძველს „მიმდინარედ“ არ აქცევს. 2026-12-16-დან ახალი
#    შედეგი ძველს შლის (receive), ამიტომ რამდენიმე სტრიქონი მხოლოდ მანამდე მიღებულ ოქმებს აქვს. წვდომას არ ცვლის — visible_validations-თან ერთად.
CURRENT_ORDER = (PreqcValidation.checked_at.desc(), PreqcValidation.validation_id.desc())


def current_only():
    ranked = select(PreqcValidation.validation_id,
                    func.row_number().over(partition_by=payload_protocol(), order_by=CURRENT_ORDER).label("pos")).subquery()
    return PreqcValidation.validation_id.in_(select(ranked.c.validation_id).where(ranked.c.pos == 1))


def visible_validations(ctx):
    """The one gate for every Pre-QC read (list, detail, history, map, statistics, notes).

    Admin: everything. Pilot surveyor / pilot field manager: only validations with a proven owner (preqc_identity):
      • a trusted HMAC ref (both flags, a real key, the pilot managers (1–13)), or
      • QCP_PREQC_NAME_ACCESS=1 and a D2 name that an Admin approved for that surveyor (never a name match alone).
    🔐 Each path closes on its own; anything else leaves field roles with nothing. A protocol number or a QC case never
    grants access, so older results without a ref or an approved name stay Admin-only."""
    if ctx.role == D.ADMIN:
        return select(PreqcValidation)
    if not (PREQC_FIELD_VISIBLE and PREQC_REQUIRE_SURVEYOR and scope.can_see_preqc(ctx)):
        return select(PreqcValidation).where(false())
    refs = preqc_identity.visible_refs(ctx)
    named = preqc_identity.name_visible_ids(ctx)
    if not refs and not named:
        return select(PreqcValidation).where(false())
    ways = []
    if refs:
        ways.append(PreqcValidation.validation_id.in_(
            select(PreqcSurveyorRef.validation_id).where(PreqcSurveyorRef.surveyor_ref.in_(refs))))
    if named:
        ways.append(PreqcValidation.validation_id.in_(named))
    return select(PreqcValidation).where(or_(*ways))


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
                    .order_by(QcEvent.item_id).execution_options(include_hidden=True)):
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
    rows = db.scalars(visible_validations(ctx).where(match).order_by(*CURRENT_ORDER)).all()
    # 🕒 გვერდი rows[0]-ს მიმდინარედ აჩვენებს: საველე როლს ის ოქმის ნამდვილად უახლესი უნდა იყოს. თუ უფრო ახალი
    #    შედეგი ამ როლისთვის დახურულია, ძველი „მიმდინარედ“ არ ჩანს — შედეგი არ არის (404). წინა შემოწმებები — ისტორია.
    if rows and ctx.role != D.ADMIN and db.scalar(select(func.count()).where(
            PreqcValidation.validation_id == rows[0].validation_id, current_only())) == 0:
        return []
    return rows
