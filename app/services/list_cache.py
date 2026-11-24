# -*- coding: utf-8 -*-
"""
სიების ჩამოსაშლელების ქეში (T-036 C2, 2026-11-24): მენეჯერი / ოპერატორი / ამზომველი — `ListFilter.context`.

  • In-process, thread-safe, TTL = 60 წმ, ზომის ზღვარი `MAX_ENTRIES` (LRU). 1 worker (Render) — ერთი ქეში.
  • ინახება მხოლოდ `(id, full_name)` tuple-ები — DB სესია / ORM ობიექტი არა.
  • 🔐 გასაღები (`key`) — ყველაფერი, რაც შედეგს ცვლის:
      – მნახველის იდენტობა: როლი, მომხმარებელი, View As-ის მნახველი, მონაცვლის მენეჯერი, acting_for_id;
      – სია / ჩანართი / kind / scope / გუნდის შეზღუდვა / მომხმარებლის ფილტრი — **საბოლოო SQL-ის ტექსტი და
        პარამეტრები** (sha256): scope-ის id-ები (`items_of(…, user_id)`), ჩანართის პირობა, მენეჯერის ფილტრი SQL-შია.
    ამიტომ სხვა მომხმარებლის / გუნდის / როლის სია სხვა გასაღებზეა — საველე როლი QC-ის სიას ვერ მიიღებს.
  • 🔐 წვდომის ცვლილება (`users`, `user_roles`, `teams`, `team_members`, `item_people`, `manager_deputies`;
    ოქმის მფლობელი: `field_manager_id` / `operator_id` / `protocol_creator_id`; ოქმის წაშლა) → **თაობა** იზრდება
    და ქეში მთლიანად იწმინდება (flush-ზე და commit-ზე). გამოთვლის დაწყებისას დაფიქსირებული თაობა შენახვისას
    მოწმდება — ცვლილებამდე დაწყებული გამოთვლა ახალ თაობაში არ ინახება.
  • ოქმების სხვა ცვლილება (ახალი ოქმი, სტატუსი, სახელის გადარქმევა) — ≤ 60 წმ-ში (TTL).
  • შეზღუდვა: სკრიპტით / სხვა პროცესიდან / raw SQL-ით (text()) ცვლილება თაობას ვერ ზრდის — მხოლოდ TTL.
"""
import hashlib
import threading
import time
from collections import OrderedDict

from sqlalchemy import Delete, Insert, Update, event, inspect
from sqlalchemy.orm import Session

TTL = 60.0
MAX_ENTRIES = 512
_now = time.monotonic                  # ტესტში — ჩანაცვლებადი საათი

_lock = threading.Lock()
_data: "OrderedDict[tuple, tuple]" = OrderedDict()     # key → (expires, generation, value)
_gen = 0
stats = {"hit": 0, "miss": 0}

ACCESS_TABLES = frozenset({"users", "user_roles", "teams", "team_members", "item_people", "manager_deputies"})
OWNER_COLUMNS = frozenset({"field_manager_id", "operator_id", "protocol_creator_id"})


def generation() -> int:
    return _gen


def invalidate() -> None:
    global _gen
    with _lock:
        _gen += 1
        _data.clear()


def clear() -> None:
    """ტესტებისთვის: ქეში + მრიცხველები."""
    invalidate()
    stats.update(hit=0, miss=0)


# 🔐 Codex Q3 P1 (2026-11-24): ქეში — მხოლოდ როლებზე, რომელთა scope = ყველა ოქმი (`scope.item_filter` → true()).
#    მათი წვდომა მხოლოდ როლზეა დამოკიდებული, როლს კი `require` / `current` ყოველ მოთხოვნაზე ბაზიდან ამოწმებს (როლის
#    მოხსნა / დეაქტივაცია / მონაცვლის გაუქმება / View As → სხვა ctx → სხვა გასაღები ან 401/403). ასეთ სიაში TTL მხოლოდ
#    სახელების სიახლეა, არა წვდომა. ოპერატორი / საველე მენეჯერი / ამზომველი (და View As მათზე) — ქეშის გარეშე: მათი
#    scope ოქმის მფლობელზეა დამოკიდებული, რომელიც სხვა პროცესიდან / პირდაპირ DB-ში შეიძლება შეიცვალოს — ORM-ის
#    event-ები ამას ვერ ხედავს. ასეთ როლებს მოთხოვნა ინდექსით, საკუთარ scope-ზე სრულდება (იაფია).


def cacheable(ctx) -> bool:
    from .. import domain as D
    from .. import scope
    from sqlalchemy.sql.elements import True_
    return (ctx.role in (D.ADMIN, D.QC_MANAGER, D.COORDINATOR, D.HEAD_OF_SERVICE)
            and isinstance(scope.item_filter(ctx), True_))


def viewer_key(ctx) -> tuple:
    u = ctx.user
    return (ctx.role, getattr(u, "id", None), getattr(getattr(ctx, "viewer", None), "id", None),
            getattr(getattr(ctx, "deputy_for", None), "id", None), getattr(u, "acting_for_id", None))


def sql_key(db, stmt) -> str:
    c = stmt.compile(dialect=db.get_bind().dialect)
    raw = c.string + "\x00" + repr(sorted((k, repr(v)) for k, v in c.params.items()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_or_compute(key: tuple, compute):
    """`compute()` → list[tuple]; ბრუნდება ასლი (გამომძახებელი ქეშს ვერ შეცვლის)."""
    t = _now()
    with _lock:
        hit = _data.get(key)
        if hit is not None and hit[0] > t and hit[1] == _gen:
            _data.move_to_end(key)
            stats["hit"] += 1
            return list(hit[2])
        gen = _gen
        stats["miss"] += 1
    value = [tuple(r) for r in compute()]
    with _lock:
        if gen == _gen:                                   # ცვლილება გამოთვლისას → არ ვინახავთ
            _data[key] = (_now() + TTL, gen, tuple(value))
            _data.move_to_end(key)
            while len(_data) > MAX_ENTRIES:
                _data.popitem(last=False)
    return value


# ── წვდომის ცვლილების აღმოჩენა ──────────────────────────────────────────────────────────────────────────────

def _table(obj):
    return getattr(getattr(obj, "__table__", None), "name", None)


def _touches_access(session) -> bool:
    for obj in session.new:
        if _table(obj) in ACCESS_TABLES:
            return True
    for obj in session.deleted:
        if _table(obj) in ACCESS_TABLES or _table(obj) == "qc_items":
            return True
    for obj in session.dirty:
        t = _table(obj)
        if t in ACCESS_TABLES:
            return True
        if t == "qc_items":
            attrs = inspect(obj).attrs
            if any(attrs[c].history.has_changes() for c in OWNER_COLUMNS if c in attrs):
                return True
    return False


@event.listens_for(Session, "after_flush")
def _after_flush(session, _flush_context):
    if _touches_access(session):
        session.info["_qcp_list_cache_dirty"] = True
        invalidate()


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    if session.info.pop("_qcp_list_cache_dirty", False):
        invalidate()                                      # ხელახლა — flush-სა და commit-ს შორის დაწყებული გამოთვლა


@event.listens_for(Session, "after_soft_rollback")
def _after_rollback(session, _previous_transaction):
    session.info.pop("_qcp_list_cache_dirty", None)


def _bulk_names(stmt):
    vals = getattr(stmt, "_values", None) or {}
    out = set()
    for k in vals:
        name = getattr(k, "key", None) or getattr(k, "name", None) or (k if isinstance(k, str) else None)
        if name is None:
            return None                                   # ვერ დავადგინეთ → უსაფრთხოდ: ცვლილებად ჩავთვალოთ
        out.add(name)
    if getattr(stmt, "_ordered_values", None):
        return None
    return out


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    """`db.execute(update(QcItem)…)` / delete / insert — ORM-ის bulk ბრძანებები flush-ს გვერდს უვლიან."""
    stmt = state.statement
    if not isinstance(stmt, (Update, Delete, Insert)):
        return
    table = getattr(getattr(stmt, "table", None), "name", None)
    if table in ACCESS_TABLES:
        hit = True
    elif table == "qc_items":
        if isinstance(stmt, Delete):
            hit = True
        elif isinstance(stmt, Update):
            names = _bulk_names(stmt)
            hit = names is None or bool(names & OWNER_COLUMNS)
        else:
            hit = False
    else:
        hit = False
    if hit:
        state.session.info["_qcp_list_cache_dirty"] = True
        invalidate()


def _ddl(*_a, **_k):
    """ცხრილების შექმნა / წაშლა (ტესტები, build_db) — ქეში ძველ ბაზას არ უნდა ეკუთვნოდეს."""
    invalidate()


def _listen_metadata():
    from ..db import Base
    for name in ("after_create", "after_drop"):
        if not event.contains(Base.metadata, name, _ddl):
            event.listen(Base.metadata, name, _ddl)


_listen_metadata()
