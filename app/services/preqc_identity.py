"""Pre-QC: who may see a validation. The only field-role proof is the surveyor's keyed fingerprint.

The Sender sends `protocol.surveyor_refs` (and the older single `surveyor_ref`): 'hs1-' + HMAC-SHA256(key, 'qcp-surveyor-v1:' + personal ID)
for every field worker of the protocol. Hosted computes the same values from users.personal_id on every read, so a corrected
or newly shared personal ID takes effect at once and a user registered later needs no backfill.
Only the two pilot field managers' teams take part: a surveyor sees his own refs, a pilot manager those of his active team.
🔐 Fail closed: incomplete key or pilot configuration, an unknown ref, a user without a valid personal ID or a personal ID shared
by several users → nobody but Admin. The personal ID and the key never travel and are never stored or logged."""
import hashlib
import hmac
import re
from collections import defaultdict

from sqlalchemy import func, select

from .. import config, scope
from .. import domain as D
from ..db import SessionLocal
from ..models import ItemPerson, PersonAlias, QcItem, User, UserRole
from .people import clean_name, name_key

PREFIX = "hs1-"
PID = re.compile(r"[0-9]{11}")
MIN_KEY_LENGTH = 32


def surveyor_ref(personal_id, key=None):
    """The value the Sender sends for a surveyor; None without a key or a valid 11-digit personal ID."""
    key = config.PREQC_SURVEYOR_KEY if key is None else key
    pid = "".join(str(personal_id or "").split())
    if not key or not PID.fullmatch(pid):
        return None
    return PREFIX + hmac.new(key.encode("utf-8"), ("qcp-surveyor-v1:" + pid).encode("ascii"), hashlib.sha256).hexdigest()


def keys() -> tuple:
    """The current key first, then the previous ones. A key shorter than MIN_KEY_LENGTH counts as missing."""
    current = config.PREQC_SURVEYOR_KEY
    if len(current) < MIN_KEY_LENGTH:
        return ()
    return (current, *(k for k in config.PREQC_SURVEYOR_KEYS_PREVIOUS if len(k) >= MIN_KEY_LENGTH and k != current))


def ready() -> bool:
    return bool(keys()) and len(set(config.PREQC_PILOT_MANAGER_IDS)) == 2


def payload_refs(protocol) -> list[str]:
    return sorted({*(protocol.get("surveyor_refs") or []), *([protocol["surveyor_ref"]] if protocol.get("surveyor_ref") else [])})


def _pilot_managers(db) -> list[int]:
    return list(db.scalars(select(User.id).where(User.id.in_(config.PREQC_PILOT_MANAGER_IDS), User.active.is_(True))))


def visible_refs(ctx) -> list[str]:
    """Every ref this user may read: own (pilot surveyor) or the team's (pilot field manager). Empty → nothing."""
    if not ready() or ctx.role not in (D.SURVEYOR, D.FIELD_MANAGER):
        return []
    with SessionLocal() as db:
        pilot = _pilot_managers(db)
        if ctx.role == D.FIELD_MANAGER:
            ids = list(db.scalars(scope._team_members(ctx.user.id))) if ctx.user.id in pilot else []
        else:
            ids = [ctx.user.id] if any(ctx.user.id in db.scalars(scope._team_members(m)).all() for m in pilot) else []
        if not ids:
            return []
        pids = [p for p in db.scalars(select(User.personal_id).where(User.id.in_(ids), User.active.is_(True)))
                if p and PID.fullmatch(p)]
        if not pids:
            return []
        shared = set(db.scalars(select(User.personal_id).where(User.personal_id.in_(pids))
                                .group_by(User.personal_id).having(func.count(User.id) > 1)))
    return sorted({surveyor_ref(p, k) for p in pids if p not in shared for k in keys()})


def resolve_refs(db) -> tuple[dict, set]:
    """Read-time attribution for statistics: ({ref: user_id}, {ambiguous refs}). Unknown refs are in neither."""
    owners = defaultdict(list)
    if keys():
        for uid, pid, active in db.execute(select(User.id, User.personal_id, User.active).where(User.personal_id.is_not(None))):
            if PID.fullmatch(pid):
                owners[pid].append((uid, active))
    matched, ambiguous = {}, set()
    for pid, people in owners.items():
        for k in keys():
            ref = surveyor_ref(pid, k)
            if len(people) > 1:
                ambiguous.add(ref)
            elif people[0][1]:
                matched[ref] = people[0][0]
    return matched, ambiguous


# ── D2-ის სახელი → რეგისტრირებული ამზომველი (`protocol.surveyor_name`) ─────────────────────────
def resolve_name(db, name, item_id=None) -> tuple[str, int | None]:
    """(status, user_id). 🔐 მხოლოდ ერთმნიშვნელოვანი დამთხვევა: ზუსტად ერთი აქტიური ამზომველი (სახელით ან ალიასით),
    და სახელი სხვა მომხმარებელსაც არ ემთხვევა; თუ ოქმის QC შემთხვევა არსებობს და ამზომველები აქვს — ის მათ
    შორის უნდა იყოს. სხვა ყველაფერი → მხოლოდ Admin."""
    key = name_key(name)
    if not key:
        return "unresolved", None
    surveyors = select(UserRole.user_id).join(User, User.id == UserRole.user_id).where(
        UserRole.role == D.SURVEYOR, User.active.is_(True))
    owners = set(db.scalars(select(User.id).where(User.name_key == key, User.id.in_(surveyors))))
    owners |= set(db.scalars(select(PersonAlias.user_id).where(PersonAlias.alias_key == key,
                                                               PersonAlias.user_id.in_(surveyors))))
    if not owners:
        return "unresolved", None
    if len(owners) > 1 or len(set(db.scalars(select(User.id).where(User.name_key == key)))) > 1:
        return "ambiguous", None
    uid = owners.pop()
    if item_id is not None:
        case = set(db.scalars(select(ItemPerson.user_id).where(ItemPerson.item_id == item_id,
                                                               ItemPerson.kind == D.P_SURVEYOR,
                                                               ItemPerson.user_id.is_not(None))))
        creator = db.scalar(select(QcItem.protocol_creator_id).where(QcItem.id == item_id))
        if creator:
            case.add(creator)
        if case and uid not in case:
            return "conflict", None
    return "matched", uid


# ── D2-ის სახელები, shadow mode (ეტაპი 1): მხოლოდ Admin-ის დიაგნოსტიკა ────────────────────────────
# 🔐 სახელი ავტორობის მტკიცებულება არ არის: აქ არაფერი იწერება და არავის ეძლევა წვდომა (`visible_validations` სახელს არ კითხულობს).
#    `matched` = „შესაძლო“ უნიკალური დამთხვევა; წვდომა მხოლოდ ეტაპ 2-ში, Admin-ის დადასტურებული mapping-ით.
MAX_NAMES = 20
NAME_STATUSES = ("matched", "unresolved", "ambiguous", "conflict")


def payload_names(protocol) -> list[str]:
    """`surveyor_names` + ძველი ერთი `surveyor_name` → გასუფთავებული სახელები, თითო `name_key`-ზე ერთი (პირველი ჩანაწერი)."""
    out, seen = [], set()
    for raw in [*(protocol.get("surveyor_names") or []), protocol.get("surveyor_name")]:
        name = clean_name(raw) if isinstance(raw, str) else ""
        key = name_key(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out[:MAX_NAMES]


def name_shadow(db, date_from=None, date_to=None) -> dict:
    """რამდენი სახელი მოვიდა და რა მოხდებოდა მათი მიბმისას — მხოლოდ რიცხვები, სახელების გარეშე. ბაზაში არაფერი იწერება."""
    from ..models import PreqcValidation
    q = select(PreqcValidation.item_id, PreqcValidation.payload)
    if date_from is not None:
        q = q.where(PreqcValidation.checked_at >= date_from)
    if date_to is not None:
        q = q.where(PreqcValidation.checked_at <= date_to)
    cache, pairs, distinct = {}, defaultdict(int), defaultdict(set)
    validations = with_names = several = 0
    for item_id, payload in db.execute(q):
        validations += 1
        names = payload_names((payload or {}).get("protocol") or {})
        if not names:
            continue
        with_names += 1
        several += len(names) > 1
        for name in names:
            key = name_key(name)
            if (key, item_id) not in cache:
                cache[key, item_id] = resolve_name(db, name, item_id)[0]
            status = cache[key, item_id]
            pairs[status] += 1
            distinct[status].add(key)
    return {"validations": validations, "with_names": with_names, "several": several,
            "names": sum(pairs.values()), "distinct": len({k for s in distinct.values() for k in s}),
            "pairs": {s: pairs.get(s, 0) for s in NAME_STATUSES},
            "distinct_by_status": {s: len(distinct.get(s, ())) for s in NAME_STATUSES}}
