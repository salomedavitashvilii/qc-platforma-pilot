# -*- coding: utf-8 -*-
"""T-045 (საბოლოო, ლუკა + სალომე 2026-11-25) — შემსრულებლის პირადი ნომრის შენახვა ღია ტექსტად (docs/api/pid-storage-v1.md).

- `item_person_pids.personal_id` / `dist_pool_pids.personal_id` — String(11), მხოლოდ `QCP_DIST_STORE_PID=1`-ზე ინახება;
  `=0` → ახალი PID არ ინახება, არსებული რჩება (არაფერი იშლება).
- ნორმალიზაცია: whitespace-ის მოცილება, მხოლოდ 9–11 ციფრი.
- 🔐 სრული PID არსად ჩანს: UI, API პასუხი, ექსპორტი, audit, events, record / response, ლოგი, შეცდომის ტექსტი.
  PID-ით ძებნა (UI / API) არ არსებობს — მხოლოდ შიდა მიბმა (D-7)."""
import re

PID_RE = re.compile(r"^\d{9,11}$")


def normalize(pid) -> str | None:
    """whitespace-ის მოცილება, მხოლოდ ციფრები, 9–11 → სტრიქონი (წინა ნულები რჩება); სხვა → None."""
    s = "".join(str(pid or "").split())
    return s if PID_RE.fullmatch(s) else None


def owners_by_pid(db) -> dict:
    """D-7: {normalize(users.personal_id): user_id} — მხოლოდ თუ ნომერი ზუსტად ერთ აქტიურ surveyor / field_manager-ს აქვს.

    T-053-POOL-PERFORMANCE-FIX: **ერთი JOIN მოთხოვნა**. ადრე `select(User)` + თითო მომხმარებელზე lazy `user_roles`
    (`User.has_role`) = 1 + N SQL ყოველ refill-ზე (Production: 275 SQL). წესი უცვლელია: აქტიური, personal_id არაცარიელი,
    surveyor ან field_manager როლი (ორი როლი — ერთხელ), normalize, მხოლოდ ერთადერთი მფლობელი. `User.roles`-ის loading
    strategy არ იცვლება."""
    from collections import defaultdict

    from sqlalchemy import select

    from .. import domain as D
    from ..models import User, UserRole
    owners = defaultdict(set)
    for uid, pid in db.execute(select(User.id, User.personal_id).join(UserRole, UserRole.user_id == User.id)
                               .where(User.active.is_(True), User.personal_id.is_not(None),
                                      UserRole.role.in_((D.SURVEYOR, D.FIELD_MANAGER))).distinct()):
        p = normalize(pid)
        if p:
            owners[p].add(uid)
    return {p: next(iter(ids)) for p, ids in owners.items() if len(ids) == 1}


def same_pid_owners(db, pid) -> list:
    """D-7 კრიტერიუმი (ერთი ადგილი): აქტიური surveyor / field_manager, რომლის normalize(personal_id) = normalize(pid)."""
    from sqlalchemy import select

    from .. import domain as D
    from ..models import User
    p = normalize(pid)
    if p is None:
        return []
    return [u for u in db.scalars(select(User).where(User.active.is_(True), User.personal_id.is_not(None)))
            if normalize(u.personal_id) == p and u.has_role(D.SURVEYOR, D.FIELD_MANAGER)]


def link_by_pid(db, user, actor=None, request=None) -> dict:
    """D-7 (ანგარიშის შექმნისას / personal_id-ის ცვლილებისას): normalize(PID) = normalize(users.personal_id), ზუსტად ერთი
    აქტიური surveyor / field_manager → მიბმა. მხოლოდ ცარიელი `item_people.user_id` (kind=surveyor) ივსება; არსებული
    მიბმა არასოდეს იცვლება. დუბლიკატი → არაფერი (სახელის წესი რჩება), audit `pid_link_ambiguous` PID-ის გარეშე.
    commit — გამომძახებლის ტრანზაქციაში."""
    from sqlalchemy import select

    from .. import domain as D
    from ..models import AuditLog, ItemPerson, ItemPersonPid, QcItem
    pid = normalize(user.personal_id)
    if pid is None:
        return {"linked": 0, "reason": "no_pid"}
    actor_id = actor.id if actor is not None else None
    ip = request.client.host if request is not None and request.client else None
    same = same_pid_owners(db, pid)
    if len(same) > 1:
        db.add(AuditLog(actor_id=actor_id, action="pid_link_ambiguous", entity="user", entity_id=user.id,
                        detail={"user_id": user.id, "accounts": len(same)}, ip=ip))
        return {"linked": 0, "reason": "ambiguous"}
    if not user.active or not user.has_role(D.SURVEYOR, D.FIELD_MANAGER):
        return {"linked": 0, "reason": "not_eligible"}
    rows = db.execute(select(ItemPerson, QcItem).join(ItemPersonPid, ItemPersonPid.item_person_id == ItemPerson.id)
                      .join(QcItem, QcItem.id == ItemPerson.item_id)
                      .where(ItemPersonPid.personal_id == pid, ItemPerson.user_id.is_(None),
                             ItemPerson.kind == D.P_SURVEYOR)).all()
    for person, item in rows:
        person.user_id, person.name = user.id, None
        if person.is_primary and item.protocol_creator_id is None:
            item.protocol_creator_id = user.id
        db.add(AuditLog(actor_id=actor_id, action="pid_linked", entity="qc_item", entity_id=item.id,
                        detail={"item_id": item.id, "item_person_id": person.id, "user_id": user.id}, ip=ip))
    return {"linked": len(rows), "reason": None}
