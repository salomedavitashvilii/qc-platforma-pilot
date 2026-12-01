# -*- coding: utf-8 -*-
"""T-046-MON — refill-ის ring buffer და refill_stats (მხოლოდ რიცხვები და trigger)."""
import json
import time
from collections import deque

import pytest

from app import domain as D
from app.services import pool as P
from test_pool import PID_A, block, pw, upload  # noqa: F401  (fixture)
from test_distribution_api import perf, w  # noqa: F401  (fixture)
from test_workflow_2026_11 import login


@pytest.fixture(autouse=True)
def fresh_buffer(monkeypatch):
    monkeypatch.setattr(P, "_REFILLS", deque(maxlen=P.REFILL_BUFFER_N))


def _feed(db, trigger, ms, lock_ms=0.0, filling=False):
    P._log_refill(db, trigger, time.perf_counter() - ms / 1000, lock_ms, 0, filling)


def test_empty_is_none():
    assert P.refill_stats() is None


def test_aggregates_triggers_and_limits(db):
    for ms in (100, 200, 300, 400):
        _feed(db, "poll", ms, lock_ms=10)
    _feed(db, "page_open", 5000, lock_ms=50, filling=True)
    _feed(db, "weird-trigger", 50)
    s = P.refill_stats()
    assert s["count"] == 6 and s["skipped"] == 1 and s["skipped_pct"] == pytest.approx(16.7)
    assert s["duration_ms"]["max"] >= 5000 and s["duration_ms"]["p95"] >= 5000
    assert 200 <= s["duration_ms"]["median"] < 400
    assert s["lock_wait_ms"] == {"median": 10.0, "p95": 50.0, "max": 50.0}
    assert [t["trigger"] for t in s["by_trigger"]] == ["page_open", "poll", "other"]
    po = s["by_trigger"][0]
    assert po["count"] == 1 and po["skipped"] == 1 and po["max_ms"] >= 5000
    assert s["open_count"] == 0 and s["assigned_count"] == 0 and s["since"] is not None
    assert s["limits"] == {"open_max": 1000, "median_ms": 1500, "max_ms": 3000}


def test_ring_buffer_keeps_last_n(db, monkeypatch):
    monkeypatch.setattr(P, "_REFILLS", deque(maxlen=5))
    for ms in range(1, 9):
        _feed(db, "admin", ms * 1000)
    s = P.refill_stats()
    assert s["count"] == 5 and s["duration_ms"]["max"] >= 8000 and s["duration_ms"]["median"] >= 6000


def test_real_refill_recorded_page_shows_and_no_identifiers(pw, db, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    upload(pw, block(pw, "202.99.01.01.001", 4, performers=[perf("ამზომველი ა", PID_A)]))
    assert login(pw["op"], D.QC_OPERATOR).get("/qc").status_code == 200
    s = P.refill_stats()
    assert s["count"] >= 1 and s["by_trigger"][0]["trigger"] == "page_open"
    assert s["assigned_count"] == 4 and s["open_count"] == 0
    blob = json.dumps(s, default=str, ensure_ascii=False)
    for bad in (PID_A, "202.99.01.01.001", "9000001", "ამზომველი", "ოპერატორი", "@example.com"):
        assert bad not in blob
    assert set(s) == {"count", "since", "duration_ms", "lock_wait_ms", "skipped", "skipped_pct", "open_count",
                      "assigned_count", "by_trigger", "limits",
                      "rejected_pool_full", "rejected_last_at"}           # T-053 (3a5f0f1): 409 pool_full მთვლელი — რიცხვი / დრო
    for row in P._REFILLS:
        assert len(row) == 7 and all(isinstance(v, (int, float, bool, str, type(None))) or hasattr(v, "tzinfo")
                                     for v in row)
    assert login(pw["admin"], D.ADMIN).get("/distribution/pool").status_code == 200
    assert login(pw["op"], D.QC_OPERATOR).get("/distribution/pool").status_code in (302, 303, 403)
