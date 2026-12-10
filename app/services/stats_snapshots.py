# -*- coding: utf-8 -*-
"""
სტატისტიკის snapshot-ები (T-040, 2026-11-24): მძიმე გამოთვლა (`/api/stats`, `/api/stats/operators`,
`/api/stats/reports/{kind}`) აღარ სრულდება ყოველ მოთხოვნაზე — შედეგი ≤ 10 წუთისაა, წესები და წვდომა უცვლელია.

  • **გასაღები** (`key`): endpoint + მნახველი (როლი, მომხმარებელი, acting_for — მონაცვლის scope, View As-ის მნახველი,
    მონაცვლის მენეჯერი) + როლზე დამოკიდებული უფლებები (`can_see_operator_stats`, `OS.allowed`, `can_see_pending` …)
    + ნორმალიზებული ფილტრები (`parse_filters`) + endpoint-ის პარამეტრები (`by`, `kind`, `since`) + თბილისის დღე.
    სხვა უფლების მქონე მომხმარებელი სხვა გასაღებზეა — შედეგი არ ზიარდება.
  • **ავტორიზაცია** ყოველ მოთხოვნაზე — როგორც ადრე (`security.current`, ბაზიდან); snapshot-ს მხოლოდ მისი შემდეგ ვეძებთ.
    წვდომის ცვლილება (`users`, `user_roles`, `teams`, `team_members`, `item_people`, `manager_deputies`, ოქმის
    მფლობელის სვეტები, ოქმის წაშლა) → **თაობა** იზრდება, ყველა snapshot იშლება; ცვლილებამდე დაწყებული გამოთვლა არ ინახება.
  • **TTL** 10 წთ; ვადაგასული არ ბრუნდება. პასუხს ემატება `computed_at` (ISO 8601, თბილისის დრო, წამებით).
  • **Single-flight:** ერთი გასაღების ერთდროული მოთხოვნები → ერთი გამოთვლა. მომლოდინე ელოდება `asyncio`-ით
    (`concurrent.futures.Future` → `asyncio.wrap_future`): DB კავშირს, საერთო threadpool-ს და heavy slot-ს არ იკავებს.
    გამოთვლა — საკუთარ 2-ნაკადიან executor-ში, `heavy()`-ის slot-ით (ლოდინი > WAIT_S → 503 + Retry-After),
    `statement_timeout`-ით; მოთხოვნის გაწყვეტა გამოთვლას არ წყვეტს.
  • **ფონური განახლება** (ცალკე ნაკადი, lifespan): ფილტრის გარეშე ნაგულისხმევი ხედები, ბოლო 8 სთ-ში გამოყენებული,
    თითო-თითოდ, ერთი DB სესიით; heavy slot — მხოლოდ თავისუფალი (მომხმარებელს არ ართმევს); უფლებები — **ბაზიდან, ახლა**
    (მომხმარებელი აქტიურია და როლი ისევ აქვს; View As / მონაცვლე — ფონურად არა, მხოლოდ მოთხოვნით).
  • **მეხსიერება:** LRU, ჯამი ≤ MAX_BYTES (~30 MB; ზომა — Python-ის ობიექტების რეალური ზომა, `deep_size`), ერთი
    ჩანაწერი ≤ MAX_ENTRY_BYTES, ≤ MAX_ENTRIES ჩანაწერი, ≤ MAX_RECENT ფონური ხედი, ≤ MAX_INFLIGHT გამოთვლა.
  • 🔐 ლოგი — მხოლოდ endpoint, შეცდომის ტიპი, ms; მომხმარებლის / ფილტრის მნიშვნელობა არა.
  • ახალი ცხრილი / migration / engine / pool — არა. 1 worker-ზე — ერთი ქეში (in-process).
"""
import concurrent.futures as cf
import copy
import datetime as dt
import logging
import sys
import threading
import time
from collections import OrderedDict

from sqlalchemy import Delete, Insert, Update, event, inspect, text
from sqlalchemy.orm import Session

from .. import scope
from . import heavy as H

log = logging.getLogger("qcp.stats")

TTL = 600.0
REFRESH_AGE = 540.0                 # ფონური განახლება — ვადის გასვლამდე ~1 წთ-ით ადრე
RECENT_S = 8 * 3600.0
BG_TICK = 30.0
MAX_BYTES = 30 * 2**20
MAX_ENTRY_BYTES = 8 * 2**20
MAX_ENTRIES = 256
MAX_RECENT = 64
MAX_INFLIGHT = 32
ENDPOINTS = ("stats", "operators", "reports")

_now = time.monotonic               # ტესტში — ჩანაცვლებადი საათი


def _wall():
    from . import stats as S
    return dt.datetime.now(S.TBILISI)


_lock = threading.RLock()            # RLock: Future-ის done-callback შეიძლება ლოკის შიგნით გამოიძახოს
_data: "OrderedDict[tuple, dict]" = OrderedDict()   # key → {payload, expires, born, computed_at, size}
_bytes = 0
_gen = 0
_inflight: "dict[tuple, cf.Future]" = {}
_recent: "OrderedDict[tuple, dict]" = OrderedDict()  # key → {spec, used}
_executor = None                    # ზარმაცად; shutdown-ის შემდეგ — ხელახლა (lifespan / ტესტები)
_computers = {}


def _pool():
    """ლოკის შიგნით."""
    global _executor
    if _executor is None:
        _executor = cf.ThreadPoolExecutor(max_workers=H.CONCURRENCY, thread_name_prefix="qcp-stats")
    return _executor
counters = {"hit": 0, "miss": 0, "joined": 0, "computed": 0, "bg_computed": 0, "bg_skipped": 0, "stored": 0,
            "not_stored": 0, "evicted": 0}


def register(endpoint, fn):
    """fn(db, ctx, f, extra) → payload (routes/stats.py)."""
    _computers[endpoint] = fn


# ── გასაღები ─────────────────────────────────────────────────────────────────────────────────────────────────

def viewer_key(ctx) -> tuple:
    from . import operator_stats as OS
    u = ctx.user
    return (ctx.role, getattr(u, "id", None), getattr(u, "acting_for_id", None),
            getattr(getattr(ctx, "viewer", None), "id", None), getattr(getattr(ctx, "deputy_for", None), "id", None),
            scope.can_see_operator_stats(ctx), OS.allowed(ctx), scope.can_see_pending(ctx),
            scope.can_see_restricted_stats(ctx), scope.can_see_qc_error_stats(ctx), scope.can_see_false_fix_stats(ctx))


def _norm(f) -> tuple:
    return tuple(sorted((k, tuple(v) if isinstance(v, (list, tuple)) else v) for k, v in f.items()))


def key(endpoint, ctx, f, extra=()) -> tuple:
    return (endpoint, viewer_key(ctx), _norm(f), tuple(extra), _wall().date().isoformat())


def cacheable(ctx) -> bool:
    """🔐 Codex Q3 (PR #7, 2026-11-24): snapshot — მხოლოდ როლებზე, რომელთა scope = ყველა ოქმი
    (`scope.item_filter` → true(): ადმინი, QC მენეჯერი, კოორდინატორი, სამსახურის უფროსი; მათ შორის მონაცვლე / View As
    ასეთ როლზე). მათი წვდომა მხოლოდ როლზეა დამოკიდებული, როლს კი `current` ყოველ მოთხოვნაზე ბაზიდან ამოწმებს — ძველი
    snapshot გაუქმებული წვდომით ვერ დაბრუნდება. ოპერატორი / საველე მენეჯერი / ამზომველი — scope ოქმის მფლობელზეა
    დამოკიდებული (შეიძლება სხვა პროცესიდან / პირდაპირ DB-ში შეიცვალოს): ყოველთვის პირდაპირი გამოთვლა, ქეშისა და
    შენახვის გარეშე (ანაბეჭდი აღარ გამოიყენება — ის scope-ს ცალსახად ვერ ადგენდა)."""
    from sqlalchemy.sql.elements import True_
    from .. import domain as D
    return (ctx.role in (D.ADMIN, D.QC_MANAGER, D.COORDINATOR, D.HEAD_OF_SERVICE)
            and isinstance(scope.item_filter(ctx), True_))


def default_filters() -> dict:
    from . import stats as S
    return S.parse_filters({})


def _is_default(f) -> bool:
    d = default_filters()
    return {k: v for k, v in f.items() if k != "since"} == d and not f.get("since")


def _plain(ctx) -> bool:
    return (getattr(ctx, "viewer", None) is None and getattr(ctx, "deputy_for", None) is None
            and getattr(ctx.user, "acting_for_id", None) is None)


# ── მეხსიერება ───────────────────────────────────────────────────────────────────────────────────────────────

def deep_size(o, seen=None) -> int:
    """Python-ის ობიექტების რეალური ზომა (dict / list / tuple / str / int / float / date …), გაზიარებული — ერთხელ."""
    seen = set() if seen is None else seen
    stack, total = [o], 0
    while stack:
        x = stack.pop()
        if id(x) in seen:
            continue
        seen.add(id(x))
        total += sys.getsizeof(x)
        if isinstance(x, dict):
            stack.extend(x.keys())
            stack.extend(x.values())
        elif isinstance(x, (list, tuple, set, frozenset)):
            stack.extend(x)
    return total


def memory() -> dict:
    with _lock:
        return {"entries": len(_data), "bytes": _bytes, "recent": len(_recent), "inflight": len(_inflight),
                "max_bytes": MAX_BYTES}


# ── შენახვა / წაკითხვა ───────────────────────────────────────────────────────────────────────────────────────

def generation() -> int:
    return _gen


def invalidate() -> None:
    global _gen, _bytes
    with _lock:
        _gen += 1
        _data.clear()
        _bytes = 0


def clear() -> None:
    """ტესტებისთვის."""
    invalidate()
    with _lock:
        _recent.clear()
    for k in counters:
        counters[k] = 0


def _fresh(k):
    """ლოკის შიგნით: ვადიანი ჩანაწერი ან None (ვადაგასული იშლება)."""
    global _bytes
    e = _data.get(k)
    if e is None:
        return None
    if e["expires"] <= _now():
        _bytes -= e["size"]
        del _data[k]
        return None
    _data.move_to_end(k)
    return e


def lookup(k):
    with _lock:
        e = _fresh(k)
        counters["hit" if e else "miss"] += 1
        return e


def peek_payload(k):
    """Excel: მზა შედეგის ასლი (მხოლოდ ვადიანი) ან None — გამოთვლის გარეშე."""
    with _lock:
        e = _fresh(k)
        if e is None:
            return None
        counters["hit"] += 1
        p = e["payload"]
    return copy.deepcopy(p)


def store(k, payload, gen, computed_at=None):
    """→ ჩანაწერი (ინახება მხოლოდ, თუ გამოთვლის დროს წვდომა არ შეცვლილა და ზომა ზღვარშია)."""
    global _bytes
    size = deep_size(payload)
    e = {"payload": payload, "computed_at": computed_at or _wall().isoformat(timespec="seconds"),
         "born": _now(), "size": size}
    e["expires"] = e["born"] + TTL
    with _lock:
        if gen != _gen or size > MAX_ENTRY_BYTES:
            counters["not_stored"] += 1
            return e
        old = _data.pop(k, None)
        if old:
            _bytes -= old["size"]
        _data[k] = e
        _bytes += size
        counters["stored"] += 1
        while _data and (_bytes > MAX_BYTES or len(_data) > MAX_ENTRIES):
            _, ev = _data.popitem(last=False)
            _bytes -= ev["size"]
            counters["evicted"] += 1
    return e


def note_use(k, endpoint, ctx, f, extra):
    """ფონური განახლების სია: მხოლოდ ფილტრის გარეშე ნაგულისხმევი ხედი, ჩვეულებრივი მომხმარებელი (არა View As / მონაცვლე)."""
    if not (_plain(ctx) and _is_default(f) and cacheable(ctx)):
        return
    with _lock:
        _recent[k] = {"spec": {"endpoint": endpoint, "user_id": ctx.user.id, "role": ctx.role,
                               "f": dict(f), "extra": tuple(extra)}, "used": _now()}
        _recent.move_to_end(k)
        while len(_recent) > MAX_RECENT:
            _recent.popitem(last=False)


# ── გამოთვლა ─────────────────────────────────────────────────────────────────────────────────────────────────

def _compute_with(db, endpoint, ctx, f, extra):
    with H.heavy(db):
        if endpoint == "stats" and db.get_bind().dialect.name == "postgresql":
            # On the small PostgreSQL instance, compiling these one-off aggregates
            # took longer than executing them. Rollback restores the session setting.
            db.execute(text("SET LOCAL jit = off"))
        return _computers[endpoint](db, ctx, f, extra)


def _job(k, endpoint, ctx, f, extra, gen, keep=True):
    """executor-ის ნაკადში: heavy slot (≤ WAIT_S, შემდეგ 503) → ერთი სესია → heavy() → შენახვა."""
    from ..db import SessionLocal
    if not H._slots.acquire(timeout=H.WAIT_S):
        raise H._busy()
    t0 = time.perf_counter()
    try:
        db = SessionLocal()
        try:
            payload = _compute_with(db, endpoint, ctx, f, extra)
        finally:
            db.close()
    except Exception as ex:
        log.warning("stats snapshot %s failed: %s", endpoint, type(ex).__name__)
        raise
    finally:
        H._slots.release()
    _count("computed")
    log.info("stats snapshot %s computed in %.0f ms", endpoint, (time.perf_counter() - t0) * 1000)
    if not keep:                                    # scope-ით შეზღუდული როლი — არ ინახება
        return {"payload": payload, "computed_at": _wall().isoformat(timespec="seconds"), "born": _now(), "size": 0}
    return store(k, payload, gen)


class BackgroundAborted(Exception):
    """ფონური გამოთვლა შეწყდა (უფლება / გასაღები შეიცვალა) — მომლოდინე მოთხოვნა თავად ითვლის."""


def _count(name):
    with _lock:
        counters[name] += 1


def _finish(k, fut):
    with _lock:
        if _inflight.get(k) is fut:
            del _inflight[k]


async def get(endpoint, ctx, f, extra=()):
    """→ (ჩანაწერი, "hit" | "miss" | "joined"). 503 / სხვა შეცდომა — უცვლელად (ყველა მომლოდინეს)."""
    import asyncio
    if not cacheable(ctx):                          # 🔐 პირდაპირი გამოთვლა (იგივე slot / heavy), ქეში — არა
        return await asyncio.wrap_future(_pool().submit(_job, None, endpoint, ctx, f, extra, None, False)), "bypass"
    k = key(endpoint, ctx, f, extra)
    note_use(k, endpoint, ctx, f, extra)
    e = lookup(k)
    if e is not None:
        return e, "hit"
    for _attempt in range(2):
        with _lock:                                     # RLock: done-callback შეიძლება აქვე, იმავე ნაკადში შესრულდეს
            fut = _inflight.get(k)
            how = "joined"
            if fut is None:
                if len(_inflight) >= MAX_INFLIGHT:
                    raise H._busy()
                fut = _pool().submit(_job, k, endpoint, ctx, f, extra, _gen)
                _inflight[k] = fut
                fut.add_done_callback(lambda fu, k=k: _finish(k, fu))
                how = "miss"
            else:
                counters["joined"] += 1
        try:
            return await asyncio.wrap_future(fut), how
        except BackgroundAborted:                       # ფონური ვერ დასრულდა — ერთხელ თავად (ამ მოთხოვნის უფლებით)
            continue
    raise H._busy()


def with_computed_at(e) -> dict:
    p = e["payload"]
    return {**p, "computed_at": e["computed_at"]} if isinstance(p, dict) else p


# ── ფონური განახლება ─────────────────────────────────────────────────────────────────────────────────────────

def _bg_ctx(db, spec):
    """მიმდინარე უფლებები — ბაზიდან: მომხმარებელი აქტიურია და როლი ისევ აქვს. სხვა შემთხვევაში None."""
    from ..models import User
    from ..security import Ctx
    u = db.get(User, spec["user_id"])
    if u is None or not u.active or spec["role"] not in u.role_set:
        return None
    _ = (u.id, u.full_name, u.email, u.active)
    db.expunge(u)
    return Ctx(u, spec["role"])


def due(now=None):
    now = _now() if now is None else now
    out = []
    with _lock:
        for k, r in list(_recent.items()):
            if now - r["used"] > RECENT_S:
                del _recent[k]
                continue
            e = _data.get(k)
            if e is None or now - e["born"] >= REFRESH_AGE:
                out.append((k, r["spec"]))
    return out


def refresh_one(k, spec):
    """ფონური ნაკადში, სინქრონულად: True — განახლდა. მომხმარებლის მოთხოვნას slot-ს არ ართმევს (თავისუფალი ან გამოტოვება)."""
    from ..db import SessionLocal
    with _lock:
        if k in _inflight or spec["endpoint"] not in _computers:
            return False
        gen = _gen
    if not H._slots.acquire(blocking=False):
        _count("bg_skipped")
        return False
    fut = cf.Future()
    with _lock:
        if k in _inflight:
            H._slots.release()
            return False
        _inflight[k] = fut
    fut.set_running_or_notify_cancel()
    try:
        db = SessionLocal()
        try:
            ctx = _bg_ctx(db, spec)
            reason = "access" if ctx is None or not cacheable(ctx) else (   # წვდომა აღარ არის / დღე ან უფლება შეიცვალა
                "key" if key(spec["endpoint"], ctx, spec["f"], spec["extra"]) != k else None)
            if reason:
                with _lock:
                    _recent.pop(k, None)
                _finish(k, fut)                         # ჯერ inflight-იდან — მომლოდინე ხელახლა თავად დაიწყებს
                fut.set_exception(BackgroundAborted(reason))
                return False
            payload = _compute_with(db, spec["endpoint"], ctx, spec["f"], spec["extra"])
        finally:
            db.close()
        e = store(k, payload, gen)
        _count("bg_computed")
        fut.set_result(e)
        return True
    except Exception as ex:
        log.warning("stats background %s failed: %s", spec["endpoint"], type(ex).__name__)
        if not fut.done():
            fut.set_exception(ex)
        return False
    finally:
        H._slots.release()
        _finish(k, fut)
        if fut.done() and not fut.cancelled():
            fut.exception()                                 # „never retrieved“ ლოგის გარეშე


def refresh_due(stop=None) -> int:
    n = 0
    for k, spec in due():
        if stop is not None and stop.is_set():
            break
        n += bool(refresh_one(k, spec))
    return n


class Background:
    def __init__(self):
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.stop = threading.Event()
            self.thread = threading.Thread(target=self._run, name="qcp-stats-bg", daemon=True)
            self.thread.start()

    def _run(self):
        while not self.stop.wait(BG_TICK):
            try:
                from . import stats_scheduler
                if not stats_scheduler.enabled():
                    refresh_due(self.stop)
            except Exception as ex:                         # noqa: BLE001 — ნაკადი არ კვდება
                log.warning("stats background loop: %s", type(ex).__name__)
            try:                                            # T-073: ვადიანი წერილები (QCP_MAIL=1; lazy fallback — /mail/badge)
                from ..db import SessionLocal
                from . import mail
                mail.tick(SessionLocal)
            except Exception as ex:                         # noqa: BLE001
                log.warning("mail background tick: %s", type(ex).__name__)

    def shutdown(self, timeout=5.0):
        self.stop.set()
        global _executor
        if self.thread is not None:
            self.thread.join(timeout)
            self.thread = None
        with _lock:
            ex, _executor = _executor, None
        if ex is not None:
            ex.shutdown(wait=False, cancel_futures=True)


background = Background()


# ── წვდომის ცვლილების აღმოჩენა ──────────────────────────────────────────────────────────────────────────────

INVALIDATING_TABLES = frozenset({"users", "user_roles", "teams", "team_members", "item_people", "manager_deputies",
                                 "report_adjustments"})
OWNER_COLUMNS = frozenset({"field_manager_id", "operator_id", "protocol_creator_id"})
_FLAG = "_qcp_stats_snap_dirty"


def _table(obj):
    return getattr(getattr(obj, "__table__", None), "name", None)


def _touches_snapshot(session) -> bool:
    for obj in session.new:
        if _table(obj) in INVALIDATING_TABLES:
            return True
    for obj in session.deleted:
        if _table(obj) in INVALIDATING_TABLES or _table(obj) == "qc_items":
            return True
    for obj in session.dirty:
        t = _table(obj)
        if t in INVALIDATING_TABLES:
            return True
        if t == "qc_items":
            attrs = inspect(obj).attrs
            if any(attrs[c].history.has_changes() for c in OWNER_COLUMNS if c in attrs):
                return True
    return False


@event.listens_for(Session, "after_flush")
def _after_flush(session, _ctx):
    if _touches_snapshot(session):
        session.info[_FLAG] = True
        invalidate()


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    if session.info.pop(_FLAG, False):
        invalidate()


@event.listens_for(Session, "after_soft_rollback")
def _after_rollback(session, _prev):
    session.info.pop(_FLAG, None)


def _bulk_names(stmt):
    if getattr(stmt, "_ordered_values", None):
        return None
    out = set()
    for k in getattr(stmt, "_values", None) or {}:
        name = getattr(k, "key", None) or getattr(k, "name", None) or (k if isinstance(k, str) else None)
        if name is None:
            return None
        out.add(name)
    return out


@event.listens_for(Session, "do_orm_execute")
def _bulk(state):
    stmt = state.statement
    if not isinstance(stmt, (Update, Delete, Insert)):
        return
    table = getattr(getattr(stmt, "table", None), "name", None)
    hit = table in INVALIDATING_TABLES
    if table == "qc_items":
        if isinstance(stmt, Delete):
            hit = True
        elif isinstance(stmt, Update):
            names = _bulk_names(stmt)
            hit = names is None or bool(names & OWNER_COLUMNS)
    if hit:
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
