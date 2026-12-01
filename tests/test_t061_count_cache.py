# -*- coding: utf-8 -*-
"""T-061 (2): დათვლების ქეში — მხოლოდ „ყველა ოქმის“ როლები, მკაცრი invalidation ჩაწერისას, TTL 30 წმ.
მონაცემი გამოგონილია."""
import re

import pytest
from sqlalchemy import func, select, update

from app import domain as D
from app.models import QcItem
from app.services import count_cache as CC
from tests.conftest import make_item
from tests.test_workflow_2026_11 import login


def _get(client, path):
    r = client.get(path)
    assert r.status_code == 200 and r.url.path == path
    return r, int(re.search(r'sql;desc="(\d+)"', r.headers["Server-Timing"]).group(1))


@pytest.fixture
def items(db, people):
    CC.clear()
    out = [make_item(db, people, protocol=f"61{i:05d}", cad=f"202.61.12.40.{i:03d}.001") for i in range(6)]
    db.commit()
    return out


@pytest.mark.parametrize("who,role,path", [("qcm", D.QC_MANAGER, "/"), ("admin", D.ADMIN, "/"),
                                           ("qcm", D.QC_MANAGER, "/qc"), ("coord", D.COORDINATOR, "/checked")])
def test_second_view_hits_cache_with_fewer_sql(db, people, items, who, role, path):
    c = login(people[who], role)
    _, first = _get(c, path)
    hits = CC.stats["hit"]
    r2, second = _get(c, path)
    assert CC.stats["hit"] > hits and second < first


def test_operator_and_field_roles_are_never_cached(db, people, items):
    for who, role, path in (("op", D.QC_OPERATOR, "/"), ("op", D.QC_OPERATOR, "/qc"), ("mgr", D.FIELD_MANAGER, "/"),
                            ("sv", D.SURVEYOR, "/")):
        c = login(people[who], role)
        _get(c, path)
        _get(c, path)
    assert CC.stats["hit"] == 0 and not CC._data


def test_orm_write_invalidates_immediately(db, people, items):
    c = login(people["qcm"], D.QC_MANAGER)
    _get(c, "/qc")
    gen = CC.generation()
    it = db.get(QcItem, items[0].id)
    it.state = D.AWAITING_QCM                                       # a dispute appears
    db.commit()
    assert CC.generation() > gen and not CC._data
    hits = CC.stats["hit"]
    _get(c, "/qc")
    assert CC.stats["hit"] == hits                                  # recomputed, not served from the cache
    _get(login(people["qcm"], D.QC_MANAGER), "/")
    assert CC.scalar(db, None, select(func.count()).where(QcItem.state == D.AWAITING_QCM)) == 1


def test_bulk_update_and_insert_invalidate(db, people, items):
    c = login(people["admin"], D.ADMIN)
    _get(c, "/")
    assert CC._data
    db.execute(update(QcItem).where(QcItem.id == items[1].id).values(state=D.CLOSED))
    db.commit()
    assert not CC._data
    _get(c, "/")
    assert CC._data
    make_item(db, people, protocol="6199999", cad="202.61.12.49.999.001")
    db.commit()
    assert not CC._data


def test_rollback_does_not_keep_dirty_flag(db, people, items):
    it = db.get(QcItem, items[2].id)
    it.state = D.CLOSED
    db.flush()
    db.rollback()
    assert "_qcp_count_cache_dirty" not in db.info


def test_counts_equal_uncached_values(db, people, items):
    """ქეშირებული და პირდაპირი გამოთვლა იძლევა ერთსა და იმავე რიცხვებს (/qc ჩანართები, მთავარი გვერდის ფერები)."""
    c = login(people["qcm"], D.QC_MANAGER)
    first, _ = _get(c, "/qc")
    second, _ = _get(c, "/qc")
    strip = lambda h: re.sub(r'name="csrf[^"]*" value="[^"]*"|nonce="[^"]*"', "", h)        # noqa: E731
    assert strip(first.text) == strip(second.text)


def test_ttl_expires(db, people, items, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(CC, "_now", lambda: t[0])
    c = login(people["qcm"], D.QC_MANAGER)
    _get(c, "/qc")
    hits = CC.stats["hit"]
    t[0] += CC.TTL - 1
    _get(c, "/qc")
    assert CC.stats["hit"] > hits
    hits = CC.stats["hit"]
    t[0] += 2
    _get(c, "/qc")
    assert CC.stats["hit"] == hits


def test_change_during_compute_is_not_stored(db, people, items):
    stmt = select(func.count()).select_from(QcItem)
    ctx = type("C", (), {"role": D.ADMIN, "user": people["admin"], "viewer": None, "deputy_for": None})()
    real = db.execute

    def racing(s, *a, **k):
        CC.invalidate()                                             # a write lands while the count runs
        return real(s, *a, **k)
    db.execute = racing
    try:
        assert CC.scalar(db, ctx, stmt) == 6
    finally:
        db.execute = real
    assert not CC._data
