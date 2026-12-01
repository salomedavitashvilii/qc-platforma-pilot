# -*- coding: utf-8 -*-
"""
დათვლების ქეში (T-061, 2026-12-01): მთავარი გვერდის ფერები / ოპერატორების ცხრილი / დავები, /qc-ის ჩანართების
მრიცხველები, /checked-ის და /qc-ის `total`. Production-ზე (PostgreSQL 256 MB, shared_buffers 64 MB, qc_items heap
142 MB) თითოეული ასეთი დათვლა მთელ qc_items-ს კითხულობს დისკიდან — ერთი გვერდი = რამდენიმე სრული სკანირება.

  • In-process, thread-safe, TTL = 30 წმ, ზომის ზღვარი `MAX_ENTRIES` (LRU). 1 worker (Render) — ერთი ქეში.
  • 🔐 მხოლოდ როლები, რომელთა scope = ყველა ოქმი (`list_cache.cacheable`: ადმინი, QC მენეჯერი, კოორდინატორი,
    სამსახურის უფროსი, View As-ის გარეშე). ოპერატორი / საველე როლები — ქეშის გარეშე (მათი დათვლა ინდექსით, საკუთარ
    scope-ზე სრულდება). View As (`ctx.viewer`) — ცხადად ქეშის გარეშე: არც კითხვა, არც ჩაწერა.
    გასაღები: მნახველის იდენტობა (`list_cache.viewer_key`) + საბოლოო SQL-ის ტექსტი და პარამეტრები.
  • რა ინახება (მხოლოდ აგრეგატების შედეგი, tuple-ები; ORM ობიექტი / სესია არა; ოქმების სიები არ ქეშირდება):
      – მთავარი გვერდი: ფერები (state, kind, draft, რაოდენობა); ოპერატორების ცხრილი — **ოპერატორის id და სახელი**
        + 4 რაოდენობა; დავების და მოთხოვნების რაოდენობა;
      – /qc: ჩანართების და სტატუსების რაოდენობები; /qc და /checked: `total`.
  • რბილი invalidation (ლუკა, 2026-12-01): ქეში იწმინდება მხოლოდ წვდომის / მფლობელის / მონაწილის ცვლილებისას —
    `list_cache`-ის იგივე **თაობა** (users, user_roles, teams, team_members, item_people, manager_deputies; ოქმის
    field_manager_id / operator_id / protocol_creator_id; ოქმის წაშლა). ოქმის სტატუსის / მოვლენის / verdict-ის ჩაწერა
    ქეშს არ წმენდს — მრიცხველი ≤ 30 წმ (TTL) შეიძლება ჩამორჩეს.
  • შეზღუდვა: სკრიპტით / სხვა პროცესიდან / raw SQL-ით (text()) ცვლილება — მხოლოდ TTL.
"""
import threading
import time
from collections import OrderedDict

from . import list_cache as LC

TTL = 30.0
MAX_ENTRIES = 256
_now = time.monotonic                  # ტესტში — ჩანაცვლებადი საათი

_lock = threading.Lock()
_data: "OrderedDict[tuple, tuple]" = OrderedDict()     # key → (expires, list_cache generation, rows)
stats = {"hit": 0, "miss": 0}


def clear() -> None:
    """ტესტებისთვის: ქეში + მრიცხველები."""
    with _lock:
        _data.clear()
    stats.update(hit=0, miss=0)


def rows(db, ctx, stmt) -> list:
    """`db.execute(stmt).all()` როგორც tuple-ების სია; ქეშირებადი როლისთვის — ქეშიდან (ასლი)."""
    if ctx is None or getattr(ctx, "viewer", None) is not None or not LC.cacheable(ctx):     # View As → არასოდეს
        return [tuple(r) for r in db.execute(stmt).all()]
    key = LC.viewer_key(ctx) + (LC.sql_key(db, stmt),)
    t = _now()
    with _lock:
        gen = LC.generation()
        hit = _data.get(key)
        if hit is not None and hit[0] > t and hit[1] == gen:
            _data.move_to_end(key)
            stats["hit"] += 1
            return list(hit[2])
        stats["miss"] += 1
    value = tuple(tuple(r) for r in db.execute(stmt).all())
    with _lock:
        if gen == LC.generation():                        # წვდომის ცვლილება გამოთვლისას → არ ვინახავთ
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
