"""Pre-QC: who may see a validation. The only field-role proof is the surveyor's keyed fingerprint.

The Sender sends `protocol.surveyor_refs` (and the older single `surveyor_ref`): 'hs1-' + HMAC-SHA256(key, 'qcp-surveyor-v1:' + personal ID)
for every field worker of the protocol. Hosted computes the same values from users.personal_id on every read, so a corrected
or newly shared personal ID takes effect at once and a user registered later needs no backfill.
Only the pilot field managers' teams (1–3) take part: a surveyor sees his own refs, a pilot manager those of his active team.
🔐 Fail closed: incomplete key or pilot configuration, an unknown ref, a user without a valid personal ID or a personal ID shared
by several users → nobody but Admin. The personal ID and the key never travel and are never stored or logged."""
import hashlib
import hmac
import re
import unicodedata
from collections import defaultdict

from sqlalchemy import func, or_, select  # noqa: F401

from .. import config, scope
from .. import domain as D
from ..db import SessionLocal
from ..models import ItemPerson, PersonAlias, QcItem, User, UserRole
from . import pid_vault
from .people import clean_name, name_key

PREFIX = "hs1-"
_PID_COLS = (User.id, User.personal_id, User.pid_idx, User.pid_enc, User.enc_key_id)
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


def pilot_ids_ok() -> bool:
    """1–3 განსხვავებული მენეჯერის id (config ამას parsing-ისას უკვე ამოწმებს; აქ — ხელახლა, fail closed)."""
    ids = tuple(config.PREQC_PILOT_MANAGER_IDS)
    return 1 <= len(ids) <= config.PREQC_PILOT_MANAGERS_MAX and len(set(ids)) == len(ids)


def ready() -> bool:
    return bool(keys()) and pilot_ids_ok()


def payload_refs(protocol) -> list[str]:
    return sorted({*(protocol.get("surveyor_refs") or []), *([protocol["surveyor_ref"]] if protocol.get("surveyor_ref") else [])})


def _pilot_managers(db) -> list[int]:
    return list(db.scalars(select(User.id).where(User.id.in_(config.PREQC_PILOT_MANAGER_IDS), User.active.is_(True))))


def _visible_user_ids(db, ctx) -> list[int]:
    """Whose results this user may read: a pilot surveyor — himself; a pilot field manager — his active team. Else [].
    QCP_PREQC_ALL_SURVEYORS=1: any active surveyor — himself only (never anyone else), without the pilot team."""
    pilot = _pilot_managers(db)
    if ctx.role == D.FIELD_MANAGER:
        return list(db.scalars(scope._team_members(ctx.user.id))) if ctx.user.id in pilot else []
    if ctx.role != D.SURVEYOR:
        return []
    if config.PREQC_ALL_SURVEYORS and ctx.user.active:
        return [ctx.user.id]
    return [ctx.user.id] if any(ctx.user.id in db.scalars(scope._team_members(m)).all() for m in pilot) else []


def visible_refs(ctx) -> list[str]:
    """Every ref this user may read: own (pilot surveyor) or the team's (pilot field manager). Empty → nothing."""
    if not ready() or ctx.role not in (D.SURVEYOR, D.FIELD_MANAGER):
        return []
    with SessionLocal() as db:
        ids = _visible_user_ids(db, ctx)
        if not ids:
            return []
        # T-045 D: PID — users-ის დაშიფრული ველიდან (decrypt, მხოლოდ მეხსიერებაში); გაზიარებული — ტოლობა pid_idx-ით
        vk = pid_vault._keys_or_none()
        pids = [p for u in db.execute(select(*_PID_COLS).where(User.id.in_(ids), User.active.is_(True)))
                if (p := pid_vault.user_pid(u, vk)) and PID.fullmatch(p)]
        if not pids:
            return []
        shared = {p for p in set(pids) if len(pid_vault.users_with_pid(db, p, vk)) > 1}
    return sorted({surveyor_ref(p, k) for p in pids if p not in shared for k in keys()})


def resolve_refs(db) -> tuple[dict, set]:
    """Read-time attribution for statistics: ({ref: user_id}, {ambiguous refs}). Unknown refs are in neither."""
    owners = defaultdict(list)
    if keys():
        vk = pid_vault._keys_or_none()
        for u in db.execute(select(*_PID_COLS, User.active).where(or_(User.personal_id.is_not(None), User.pid_enc.is_not(None)))):
            pid = pid_vault.user_pid(u, vk)                                # T-045 D: decrypt, მხოლოდ მეხსიერებაში
            if pid and PID.fullmatch(pid):
                owners[pid].append((u.id, u.active))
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
    # ყველა, ვისაც ეს სახელი ეკუთვნის — ნამდვილი სახელით ან ალიასით, ნებისმიერი როლით (QA: ამზომველის ალიასი = სხვა
    # როლის მომხმარებლის ნამდვილი სახელი → ორი სხვადასხვა პირი → ორაზროვანი)
    everyone = set(db.scalars(select(User.id).where(User.name_key == key)))
    everyone |= set(db.scalars(select(PersonAlias.user_id).where(PersonAlias.alias_key == key)))
    if len(owners) > 1 or everyone - owners:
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


def safe_name(raw) -> bool:
    """სახელში არც ერთი ციფრი (ნებისმიერი დამწერლობის: Unicode Nd/No/Nl) და არც მართვის/უხილავი სიმბოლო (კატეგორია C),
    მათ შორის ბოლოში newline. JSON schema-ს `$` ბოლო newline-ს უშვებს, ამიტომ წესი აქ, კოდშია."""
    return isinstance(raw, str) and bool(raw.strip()) and not any(
        ch.isnumeric() or unicodedata.category(ch)[0] == "C" for ch in raw)


def payload_names(protocol) -> list[str]:
    """`surveyor_names` + ძველი ერთი `surveyor_name` → გასუფთავებული სახელები, თითო `name_key`-ზე ერთი (პირველი ჩანაწერი).
    ძველი ველის სახელი, რომელიც `safe_name`-ს ვერ აკმაყოფილებს, არ ითვლება (ახალ ველს ასეთი მიღებისას არ შემოვა)."""
    out, seen = [], set()
    for raw in [*(protocol.get("surveyor_names") or []), protocol.get("surveyor_name")]:
        if not safe_name(raw):
            continue
        name = clean_name(raw)
        key = name_key(name)
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def names_acceptable(protocol) -> bool:
    """მიღების წესი: `surveyor_names`-ის ყველა სახელი `safe_name`; ორივე ველის ერთად მაქსიმუმ 20 განსხვავებული ავტორი
    (ჩუმად არაფერი იჭრება — მეტი → 422)."""
    names = protocol.get("surveyor_names")
    if names is not None and not all(safe_name(n) for n in names):
        return False
    return len(payload_names(protocol)) <= MAX_NAMES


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


# ── D2-ის სახელი → ამზომველი, Admin-ის დადასტურებით (ეტაპი 2) ──────────────────────────────────────
# 🔐 Fail closed. მფლობელი წაკითხვისას დგინდება და მხოლოდ მაშინ, როცა ყველა პირობა სრულდება:
#    QCP_PREQC_NAME_ACCESS=1 და პილოტის 1–3 მენეჯერი; სახელს ზუსტად ერთი აქტიური (გაუუქმებელი) დადასტურება აქვს;
#    მომხმარებელი აქტიური ამზომველია; სხვა აქტიურ მომხმარებელს იგივე სახელი (ან ალიასი) არ აქვს;
#    QC შემთხვევის ამზომველები, თუ ცნობილია, ამ მომხმარებელს შეიცავს. სხვა ყველაფერი → მხოლოდ Admin.
def name_access_ready() -> bool:
    return bool(config.PREQC_NAME_ACCESS) and pilot_ids_ok()


def index_names(db, validation_id, protocol) -> None:
    """მიღებისას: payload-ის სახელები → `preqc_surveyor_names` (თითო `name_key`-ზე ერთი)."""
    from ..models import PreqcSurveyorName
    db.add_all(PreqcSurveyorName(validation_id=validation_id, name_key=name_key(n), name=n) for n in payload_names(protocol))


def sync_names(db) -> int:
    """ადრე მიღებული შედეგების სახელები ინდექსში (idempotent): ემატება მხოლოდ ის, რაც აკლია. აბრუნებს დამატებულ შედეგებს."""
    from ..models import PreqcSurveyorName, PreqcValidation
    have = select(PreqcSurveyorName.validation_id)
    added = 0
    for vid, payload in db.execute(select(PreqcValidation.validation_id, PreqcValidation.payload)
                                   .where(PreqcValidation.validation_id.not_in(have))):
        protocol = (payload or {}).get("protocol") or {}
        if payload_names(protocol):
            index_names(db, vid, protocol)
            added += 1
    if added:
        db.commit()
    return added


def same_name_users(db, keys) -> dict:
    """name_key → ყველა მომხმარებელი (ნებისმიერი როლი, აქტიურიც და არააქტიურიც), ვისაც იგივე სახელი ან ალიასი აქვს.
    🔐 არააქტიურიც ითვლება: წასული სეხნიას ძველი ოქმები სხვას არ უნდა დაუჩნდეს."""
    keys = set(keys)
    out = defaultdict(set)
    if not keys:
        return out
    for uid, k in db.execute(select(User.id, User.name_key).where(User.name_key.in_(keys))):
        out[k].add(uid)
    for uid, k in db.execute(select(PersonAlias.user_id, PersonAlias.alias_key).where(PersonAlias.alias_key.in_(keys))):
        out[k].add(uid)
    return out


def trusted_name_keys(db) -> dict:
    """name_key → user_id: მხოლოდ ის დადასტურება, რომელიც ახლაც ყველა პირობას აკმაყოფილებს."""
    from ..models import PreqcNameMapping
    surveyors = select(UserRole.user_id).where(UserRole.role == D.SURVEYOR)
    by_key = defaultdict(set)
    for k, uid in db.execute(select(PreqcNameMapping.name_key, PreqcNameMapping.user_id)
                             .join(User, User.id == PreqcNameMapping.user_id)
                             .where(PreqcNameMapping.revoked_at.is_(None), User.active.is_(True), User.id.in_(surveyors))):
        by_key[k].add(uid)
    keys = {k: next(iter(us)) for k, us in by_key.items() if len(us) == 1}
    same = same_name_users(db, keys)
    return {k: uid for k, uid in keys.items() if same.get(k, set()) <= {uid}}


def name_owners(db) -> dict:
    """validation_id → {user_id}: ვის ეკუთვნის შედეგი დადასტურებული სახელით. რამდენიმე ავტორი → რამდენიმე მფლობელი."""
    from ..models import PreqcSurveyorName, PreqcValidation
    keys = trusted_name_keys(db)
    if not keys:
        return {}
    rows = db.execute(select(PreqcSurveyorName.validation_id, PreqcSurveyorName.name_key, PreqcValidation.item_id)
                      .join(PreqcValidation, PreqcValidation.validation_id == PreqcSurveyorName.validation_id)
                      .where(PreqcSurveyorName.name_key.in_(keys))).all()
    items = {item for _, _, item in rows if item is not None}
    case = defaultdict(set)
    if items:
        for item, uid in db.execute(select(ItemPerson.item_id, ItemPerson.user_id).where(
                ItemPerson.item_id.in_(items), ItemPerson.kind == D.P_SURVEYOR, ItemPerson.user_id.is_not(None))):
            case[item].add(uid)
        for item, uid in db.execute(select(QcItem.id, QcItem.protocol_creator_id).where(
                QcItem.id.in_(items), QcItem.protocol_creator_id.is_not(None))):
            case[item].add(uid)
    out = defaultdict(set)
    for vid, k, item in rows:
        uid = keys[k]
        if item is None or not case.get(item) or uid in case[item]:
            out[vid].add(uid)
    return dict(out)


def name_visible_ids(ctx) -> list[str]:
    """შედეგები, რომლებიც ამ მომხმარებელს დადასტურებული სახელით ეკუთვნის (საკუთარი / გუნდის). გამორთულია → []."""
    if not name_access_ready() or ctx.role not in (D.SURVEYOR, D.FIELD_MANAGER):
        return []
    with SessionLocal() as db:
        ids = set(_visible_user_ids(db, ctx))
        if not ids:
            return []
        return sorted(vid for vid, owners in name_owners(db).items() if owners & ids)
