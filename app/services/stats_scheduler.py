"""Scheduled refresh and read admission for published statistics."""
import contextlib
import datetime as dt
import hmac
import json
import logging
import os
import threading
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .. import domain as D
from ..db import SessionLocal
from ..security import Ctx
from . import heavy as H
from . import report_adjustments as RA
from . import stats as S
from . import stats_snapshot_store as STORE
from . import stats_snapshots as SNAP

log = logging.getLogger("qcp.stats.schedule")
MACHINE_PATH = "/internal/stats/scheduled-refresh"
HOURS = (9, 13, 18)
ROLES = (D.ADMIN, D.QC_MANAGER, D.COORDINATOR, D.HEAD_OF_SERVICE)
MANUAL_DEDUP = dt.timedelta(seconds=30)
TICK = 60
try:
    TZ = ZoneInfo("Asia/Tbilisi")
except ZoneInfoNotFoundError:
    TZ = S.TBILISI                 # Windows Python may have no IANA zone database.


def enabled():
    return os.environ.get("QCP_STATS_SCHEDULED") == "1"


def schedule(now):
    now = now.astimezone(TZ)
    today = [now.replace(hour=h, minute=0, second=0, microsecond=0) for h in HOURS]
    latest = max([today[-1] - dt.timedelta(days=1)] + [slot for slot in today if slot <= now])
    upcoming = min([today[0] + dt.timedelta(days=1)] + [slot for slot in today if slot > now])
    return latest, upcoming


def authorized(ctx):
    return ctx.role in RA.MANAGERS and SNAP._plain(ctx)


def authenticate_wake(request):
    token = os.environ.get("QCP_STATS_SCHEDULE_TOKEN", "")
    if not enabled() or len(token) < 32:
        raise HTTPException(404, "Not Found")
    expected = ("Bearer " + token).encode()
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected):
        raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})


def _unavailable():
    return HTTPException(503, "სტატისტიკის განახლებული მონაცემები ჯერ მზადდება.",
                         headers={"Retry-After": str(H.RETRY_AFTER_S)})


def _metadata(state, now, ctx, running):
    return {
        "last_successful_refresh_at": state["last_successful_refresh_at"],
        "next_scheduled_refresh_at": schedule(now)[1],
        "refresh_in_progress": bool(running or (state["manual_requested_at"] and
                                               (not state["retry_at"] or state["retry_at"] <= now))),
        "refresh_failed": state["failed_at"] is not None,
        "can_refresh": authorized(ctx),
    }


def refresh_state(ctx):
    now = dt.datetime.now(TZ)
    if not enabled():
        raise HTTPException(404, "Not Found")
    with SessionLocal() as db:
        if not STORE.configured(db):
            raise _unavailable()
        state = STORE.state(db)
        return _metadata(state, now, ctx, STORE.writer_running(db))


def request_manual(ctx):
    if not enabled():
        raise HTTPException(404, "Not Found")
    if not authorized(ctx):
        raise HTTPException(403, "სტატისტიკის განახლების უფლება არ გაქვთ.")
    now = dt.datetime.now(TZ)
    with SessionLocal.begin() as db:
        if not STORE.configured(db):
            raise _unavailable()
        db.execute(text("SET LOCAL lock_timeout = '750ms'"))
        # pg_locks is not a queue. A busy worker already satisfies a duplicate click.
        if STORE.writer_lock(db, shared=True):
            db.execute(text("""
                UPDATE qcp_stats.refresh_state SET manual_requested_at=:now, retry_at=NULL
                WHERE singleton AND manual_requested_at IS NULL
                  AND (last_successful_refresh_at IS NULL OR last_successful_refresh_at <= :dedup)
            """), {"now": now, "dedup": now - MANUAL_DEDUP})
    background.wake.set()
    return refresh_state(ctx)


@contextlib.contextmanager
def as_of(cutoff):
    token = S.snapshot_cutoff.set(cutoff)
    try:
        yield
    finally:
        S.snapshot_cutoff.reset(token)


def _stage_defaults(db, slot, cutoff):
    STORE.set_search_path(db, slot)
    with as_of(cutoff):
        for role in ROLES:
            # These views have the same effective access regardless of viewer identity.
            ctx = Ctx(SimpleNamespace(id=None), role)
            data = SNAP._computers["stats"](db, ctx, SNAP.default_filters(), ())
            STORE.put_payload(db, slot, "stats", role, json.dumps(jsonable_encoder(data)))
        # The operator series uses the same metric and global scope for all four allowed roles.
        ctx = Ctx(SimpleNamespace(id=None), D.ADMIN)
        operators = SNAP._computers["operators"](db, ctx, SNAP.default_filters(), ("week",))
        STORE.put_payload(db, slot, "operators", "*", json.dumps(jsonable_encoder(operators)))


def run_once(now=None, *, prepare=_stage_defaults):
    """Build at most one due or manually requested generation, using one checkout."""
    now = now if now is not None else dt.datetime.now(TZ)
    due, next_slot = schedule(now)
    try:
        with SessionLocal.begin() as db:
            if db.get_bind().dialect.name != "postgresql":
                return "unavailable"
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            db.execute(text(f"SET LOCAL statement_timeout = {H.STATEMENT_MS}"))
            db.execute(text("SET LOCAL lock_timeout = '750ms'"))
            db.execute(text("SET LOCAL jit = off"))
            if not STORE.configured(db):
                return "unavailable"
            if not STORE.writer_lock(db):
                return "busy"
            # In REPEATABLE READ this also rejects a stale transaction that began
            # just before the previous writer committed, before touching a slot.
            before = STORE.state(db, lock=True)
            if before["retry_at"] and now < before["retry_at"]:
                return "backoff"
            scheduled_due = not before["covered_slot_at"] or before["covered_slot_at"] < due
            if not scheduled_due and before["manual_requested_at"] is None:
                return "idle"
            slot = 1 if before["slot"] == 0 else 0
            cutoff = db.scalar(text("SELECT transaction_timestamp()"))
            budget = int(os.environ.get("QCP_STATS_STORAGE_MIB", "112")) * 2**20
            try:
                with db.begin_nested():
                    STORE.stage(db, slot, fresh=before["generation"] < 2)
                    prepare(db, slot, cutoff)
                    sizes = STORE.footprint(db)
                    if sum(heap + indexes for _, heap, indexes in sizes) > budget:
                        raise STORE.SnapshotTooLarge()
                    # The test clock can be supplied independently of PostgreSQL's wall clock.
                    covered = due if cutoff >= due else before["covered_slot_at"]
                    db.execute(text("""
                        UPDATE qcp_stats.refresh_state SET slot=:slot, generation=generation+1,
                            cutoff_at=:cutoff, last_successful_refresh_at=clock_timestamp(),
                            covered_slot_at=:covered, manual_requested_at=NULL,
                            failed_at=NULL, retry_at=NULL, failure_category=NULL
                        WHERE singleton
                    """), {"slot": slot, "cutoff": cutoff, "covered": covered})
            except STORE.SnapshotBusy:
                return "busy"
            except Exception as exc:
                category = type(exc).__name__
                db.execute(text("""
                    UPDATE qcp_stats.refresh_state SET failed_at=clock_timestamp(),
                        retry_at=:retry, failure_category=:category, manual_requested_at=NULL WHERE singleton
                """), {"retry": next_slot, "category": category})
                log.warning("Scheduled statistics refresh failed (%s)", category)
                return "failed"
            return "published"
    except SQLAlchemyError as exc:
        log.warning("Scheduled statistics transaction failed (%s)", type(exc).__name__)
        return "failed"


def _get_default(db, published, endpoint, ctx, f, extra):
    if not SNAP.cacheable(ctx) or not SNAP._is_default(f):
        return None
    if endpoint == "stats" and not extra:
        role = ctx.role
    elif endpoint == "operators" and extra == ("week",):
        role = "*"
    else:
        return None
    return STORE.default_payload(db, published["slot"], endpoint, role)


@contextlib.contextmanager
def published_view(db):
    """Pinned facts for custom views and exports. Ends before serializing an XLSX."""
    db.rollback()
    with H.heavy(db):
        if not STORE.configured(db):
            raise _unavailable()
        published = STORE.pin(db)
        if published is None:
            raise _unavailable()
        # Allow one exact filtered read beside the refresh, from the old immutable
        # generation. The light default path needs neither computation nor this lock.
        if not STORE.filter_lock(db):
            raise H._busy()
        db.execute(text("SET LOCAL jit = off"))
        with as_of(published["cutoff_at"]):
            yield published


def get(endpoint, ctx, f, extra=()):
    now = dt.datetime.now(TZ)
    with SessionLocal() as db:
        if not STORE.configured(db):
            raise _unavailable()
        published = STORE.pin(db)
        if published is None:
            raise _unavailable()
        payload = _get_default(db, published, endpoint, ctx, f, extra)
        if payload is not None:
            meta = _metadata(published, now, ctx, STORE.writer_running(db))
            return {**payload, **meta, "computed_at": published["last_successful_refresh_at"]}, "published"
        cacheable = SNAP.cacheable(ctx)
        k = ("scheduled", published["generation"], *SNAP.key(endpoint, ctx, f, extra))
        existing = SNAP.lookup(k) if cacheable else None
        if existing is not None:
            meta = _metadata(published, now, ctx, STORE.writer_running(db))
            return {**existing["payload"], **meta, "computed_at": published["last_successful_refresh_at"]}, "hit"
        # The quick read transaction has ended before entering the heavy guard.
        cache_generation = SNAP.generation()
        with published_view(db) as published:
            k = ("scheduled", published["generation"], *SNAP.key(endpoint, ctx, f, extra))
            payload = SNAP._computers[endpoint](db, ctx, f, extra)
            running = STORE.writer_running(db)
        if cacheable:
            SNAP.store(k, payload, cache_generation)
        meta = _metadata(published, now, ctx, running)
        return {**payload, **meta, "computed_at": published["last_successful_refresh_at"]}, "published-filter"


class Background:
    def __init__(self):
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def start(self):
        if enabled() and (self.thread is None or not self.thread.is_alive()):
            self.stop.clear()
            self.thread = threading.Thread(target=self._run, name="qcp-stats-scheduled", daemon=True)
            self.thread.start()

    def _run(self):
        while not self.stop.is_set():
            try:
                run_once()
            except Exception as exc:
                log.warning("Scheduled statistics loop failed (%s)", type(exc).__name__)
            self.wake.wait(TICK)
            self.wake.clear()

    def shutdown(self):
        self.stop.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=5)


background = Background()
