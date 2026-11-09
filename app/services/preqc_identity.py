"""Pre-QC before QC: who may see a validation that has no QC case yet.

The Sender sends `protocol.surveyor_ref` = 'hs1-' + HMAC-SHA256(QCP_PREQC_SURVEYOR_KEY, 'qcp-surveyor-v1:' + personal ID)
for the protocol's surveyor, taken from the protocol itself (not from who uses the Desktop or which token sends it).
Hosted computes the same value from the existing users' personal IDs (users.personal_id) and team membership:
a surveyor sees his own refs, a field manager his own and his active team members'.
🔐 Fail closed: no key, no / malformed ref, a user without a personal ID, or a personal ID shared by several users →
nobody but Admin. The personal ID itself never travels and is never stored in a payload."""
import hashlib
import hmac
import re

from sqlalchemy import func, select

from .. import config, scope
from .. import domain as D
from ..db import SessionLocal
from ..models import ItemPerson, PersonAlias, QcItem, User, UserRole
from .people import name_key

PREFIX = "hs1-"
PID = re.compile(r"[0-9]{11}")


def surveyor_ref(personal_id, key=None):
    """The value the Sender sends for a surveyor; None without a key or a valid 11-digit personal ID."""
    key = config.PREQC_SURVEYOR_KEY if key is None else key
    pid = "".join(str(personal_id or "").split())
    if not key or not PID.fullmatch(pid):
        return None
    return PREFIX + hmac.new(key.encode("utf-8"), ("qcp-surveyor-v1:" + pid).encode("ascii"), hashlib.sha256).hexdigest()


def visible_refs(ctx) -> list[str]:
    if not config.PREQC_SURVEYOR_KEY or ctx.role not in (D.SURVEYOR, D.FIELD_MANAGER):
        return []
    ids = [ctx.user.id]
    with SessionLocal() as db:
        if ctx.role == D.FIELD_MANAGER:
            ids += list(db.scalars(scope._team_members(ctx.user.id)))
        pids = [p for p in db.scalars(select(User.personal_id).where(User.id.in_(ids), User.active.is_(True)))
                if p and PID.fullmatch(p)]
        if not pids:
            return []
        shared = set(db.scalars(select(User.personal_id).where(User.personal_id.in_(pids))
                                .group_by(User.personal_id).having(func.count(User.id) > 1)))
    return sorted({surveyor_ref(p) for p in pids if p not in shared})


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
