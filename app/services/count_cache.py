# -*- coding: utf-8 -*-
"""
დათვლების ქეში (T-061, 2026-12-01): მთავარი გვერდის ფერები / ოპერატორების ცხრილი / დავები, /qc-ის ჩანართების
მრიცხველები, /checked-ის და სიების `total`. Production-ზე (PostgreSQL 256 MB, shared_buffers 64 MB, qc_items heap
142 MB) თითოეული ასეთი დათვლა მთელ qc_items-ს კითხულობს დისკიდან — ერთი გვერდი = რამდენიმე სრული სკანირება.

  • In-process, thread-safe, TTL = 30 წმ, ზომის ზღვარი `MAX_ENTRIES` (LRU). 1 worker (Render) — ერთი ქეში.
  • 🔐 მხოლოდ როლები, რომელთა scope = ყველა ოქმი (`list_cache.cacheable`: ადმინი, QC მენეჯერი, კოორდინატორი,
    სამსახურის უფროსი, View As-ის გარეშე). ოპერატორი / საველე როლები — ქეშის გარეშე (მათი დათვლა ინდექსით, საკუთარ
    scope-ზე სრულდება). გასაღები: მნახველის იდენტობა (`list_cache.viewer_key`) + საბოლოო SQL-ის ტექსტი და პარამეტრები.
  • ინახება მხოლოდ რიცხვების tuple-ები — ORM ობიექტი / სესია არა.
  • მკაცრი invalidation: ნებისმიერი ჩაწერა `qc_items` / `qc_events` / `verdict_requests` / წვდომის ცხრილებში
    (ORM flush, bulk insert / update / delete, ცხრილების შექმნა / წაშლა) → **თაობა** იზრდება, ქეში იწმინდება (flush-ზე
    და commit-ზე). ამიტომ საკუთარი მოქმედების შემდეგ რიცხვი მაშინვე ახალია; ქეში ზოგავს გამეორებულ ნახვებს ჩაწერებს შორის
    (გვერდის განახლება, რამდენიმე მენეჯერი ერთდროულად).
  • შეზღუდვა: სკრიპტით / სხვა პროცესიდან / raw SQL-ით (text()) ცვლილება — მხოლოდ TTL (≤ 30 წმ).
"""
import threading
import time
from collections import OrderedDict

from sqlalchemy import Delete, Insert, Update, event
from sqlalchemy.orm import Session

from . import list_cache as LC

TTL = 30.0
MAX_ENTRIES = 256
_now = time.monotonic                  # ტესტში — ჩანაცვლებადი საათი

_lock = threading.Lock()
_data: "OrderedDict[tuple, tuple]" = OrderedDict()     # key → (expires, generation, rows)
_gen = 0
stats = {"hit": 0, "miss": 0}

TABLES = frozenset({"qc_items", "qc_events", "verdict_requests"}) | LC.ACCESS_TABLES
_FLAG = "_qcp_count_cache_dirty"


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


def rows(db, ctx, stmt) -> list:
    """`db.execute(stmt).all()` როგორც tuple-ების სია; ქეშირებადი როლისთვის — ქეშიდან (ასლი)."""
    if ctx is None or not LC.cacheable(ctx):
        return [tuple(r) for r in db.execute(stmt).all()]
    key = ("count",) + LC.viewer_key(ctx) + (LC.sql_key(db, stmt),)
    t = _now()
    with _lock:
        hit = _data.get(key)
        if hit is not None and hit[0] > t and hit[1] == _gen:
            _data.move_to_end(key)
            stats["hit"] += 1
            return list(hit[2])
        gen = _gen
        stats["miss"] += 1
    value = tuple(tuple(r) for r in db.execute(stmt).all())
    with _lock:
        if gen == _gen:                                   # ჩაწერა გამოთვლისას → არ ვინახავთ
            _data[key] = (_now() + TTL, gen, value)
            _data.move_to_end(key)
            while len(_data) > MAX_ENTRIES:
                _data.popitem(last=False)
    return list(value)


def one(db, ctx, stmt) -> tuple:
    """`.one()`-ის ანალოგი (აგრეგატი ყოველთვის ერთ სტრიქონს აბრუნებს)."""
    return rows(db, ctx, stmt)[0]


def scalar(db, ctx, stmt):
    r = rows(db, ctx, stmt)
    return r[0][0] if r else None


# ── ჩაწერის აღმოჩენა ───────────────────────────────────────────────────────────────────────────────────────

def _touches(session) -> bool:
    for objs in (session.new, session.dirty, session.deleted):
        for obj in objs:
            if getattr(getattr(obj, "__table__", None), "name", None) in TABLES:
                return True
    return False


@event.listens_for(Session, "after_flush")
def _after_flush(session, _flush_context):
    if _touches(session):
        session.info[_FLAG] = True
        invalidate()


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    if session.info.pop(_FLAG, False):
        invalidate()                                      # ხელახლა — flush-სა და commit-ს შორის დაწყებული გამოთვლა


@event.listens_for(Session, "after_soft_rollback")
def _after_rollback(session, _previous_transaction):
    session.info.pop(_FLAG, None)


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    stmt = state.statement
    if isinstance(stmt, (Update, Delete, Insert)) and getattr(getattr(stmt, "table", None), "name", None) in TABLES:
        state.session.info[_FLAG] = True
        invalidate()


def _ddl(*_a, **_k):
    invalidate()


def _listen_metadata():
    from ..db import Base
    for name in ("after_create", "after_drop"):
        if not event.contains(Base.metadata, name, _ddl):
            event.listen(Base.metadata, name, _ddl)


_listen_metadata()
