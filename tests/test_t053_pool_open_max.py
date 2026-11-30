# -*- coding: utf-8 -*-
"""T-053 — QCP_POOL_OPEN_MAX (დელტა): ENV-ის წაკითხვა, გაშვების შეჩერება არასწორზე, ერთი წყარო (Capacity GET /
PUT admission / refill მონიტორინგი) და შემცირებული ლიმიტი — მარაგი არ იშლება, განაწილება გრძელდება.
admission / 409 / ატომურობა / replay / ერთდროულობა — test_t053_pool_capacity.py (იგივე open_limit()). გამოგონილი მონაცემი."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from app import config
from app.models import DistPoolItem, DistPoolUpload
from app.services import pool as P
from test_distribution_api import H, URL
from test_pool import block, give_block, pbody, pput, pool_rows, pw, upload, w  # noqa: F401  (fixtures)
from test_pool_concurrency import _count

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("raw,want", [(None, 1000), ("1", 1), ("2000", 2000), (" 3000 ", 3000), ("5000", 5000)])
def test_env_valid(raw, want):
    assert config._pool_open_max(raw) == want


@pytest.mark.parametrize("raw", ["", "  ", "abc", "0", "5001", "-1", "+2000", "2.5", "1e3", "2 000", "２０００"])
def test_env_invalid_raises(raw):
    with pytest.raises(RuntimeError, match="QCP_POOL_OPEN_MAX must be a whole number 1-5000"):
        config._pool_open_max(raw)


def _boot(value):
    """ცალკე პროცესი, როგორც სერვერის გაშვება: config + pool იმპორტი მოცემული ENV-ით."""
    env = {k: v for k, v in os.environ.items() if k != "QCP_POOL_OPEN_MAX"}
    if value is not None:
        env["QCP_POOL_OPEN_MAX"] = value
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from app.services import pool as P; "
            "print(P.open_limit(), P.REFILL_LIMITS['open_max'])")
    return subprocess.run([sys.executable, "-I", "-c", code, str(ROOT)], env=env, capture_output=True, text=True,
                          timeout=120)


@pytest.mark.parametrize("value,want", [(None, "1000 1000"), ("3000", "3000 3000")])
def test_process_reads_env(value, want):
    r = _boot(value)
    assert r.returncode == 0, r.stderr[-400:]
    assert r.stdout.split()[-2:] == want.split()


@pytest.mark.parametrize("value", ["", "x", "0", "6000"])
def test_process_refuses_to_start_on_bad_value(value):
    r = _boot(value)
    assert r.returncode != 0 and "QCP_POOL_OPEN_MAX must be a whole number 1-5000" in r.stderr


def test_single_source_capacity_admission_monitoring(pw, db, monkeypatch):
    monkeypatch.setitem(P.REFILL_LIMITS, "open_max", 4)
    upload(pw, block(pw, "202.99.01.01.001", 3))
    assert pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).json()["open_limit"] == 4
    r = pput(pw, pbody(block(pw, "202.99.01.01.002", 2, proto0=9100000), uk=str(uuid.uuid4())))
    assert r.status_code == 409 and r.json()["open_limit"] == 4
    give_block(db, "202.99.01.01.001", pw["op"].id)                                          # refill-ის ჩანაწერი
    P._log_refill(db, "admin", 0.0, 0.0, 3, False)
    assert P.refill_stats()["limits"]["open_max"] == 4


def test_lowered_limit_keeps_stock_and_distribution_continues(pw, db, monkeypatch):
    monkeypatch.setitem(P.REFILL_LIMITS, "open_max", 6)
    upload(pw, block(pw, "202.99.01.01.001", 3))
    upload(pw, block(pw, "202.99.01.01.002", 3, proto0=9100000))                            # open 6 = limit
    monkeypatch.setitem(P.REFILL_LIMITS, "open_max", 2)                                    # ENV შემცირდა (restart)
    cap = pw["c"].get(f"{URL}/pool/capacity", headers=H(pw)).json()
    assert (cap["open_limit"], cap["open_count"], cap["available"]) == (2, 6, 0)            # არაფერი წაშლილა
    assert pput(pw, pbody(block(pw, "202.99.01.01.003", 1, proto0=9200000),
                          uk=str(uuid.uuid4()))).json()["error"] == "pool_full"
    assert _count(db, DistPoolItem, status="open") == 6 and _count(db, DistPoolUpload) == 2
    give_block(db, "202.99.01.01.001", pw["op"].id)                                          # განაწილება გრძელდება
    give_block(db, "202.99.01.01.002", pw["op"].id)
    assert _count(db, DistPoolItem, status="open") == 0 and not pool_rows(db, status="removed")
    assert pput(pw, pbody(block(pw, "202.99.01.01.003", 2, proto0=9200000),
                          uk=str(uuid.uuid4()))).status_code == 201                          # ადგილი გათავისუფლდა
