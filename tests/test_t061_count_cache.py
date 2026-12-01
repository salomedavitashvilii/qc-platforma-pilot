# -*- coding: utf-8 -*-
"""T-061 (2): დათვლების ქეში — მხოლოდ „ყველა ოქმის“ როლები; რბილი invalidation (ლუკა, 2026-12-01): წვდომის /
მფლობელის / მონაწილის ცვლილება მაშინვე წმენდს, სტატუსის / მოვლენის ჩაწერა — არა (≤ TTL 30 წმ). მონაცემი გამოგონილია."""
import re

import pytest
from sqlalchemy import func, select, update

from app import domain as D
from app.models import ItemPerson, QcItem, UserRole
from app.services import count_cache as CC
from app.services import list_cache as LC
from tests.conftest import make_item
from tests.test_workflow_2026_11 import login

DISPUTES = select(func.count()).where(QcItem.state == D.AWAITING_QCM)


def _get(client, path):
    r = client.get(path)
    assert r.status_code == 200 and r.url.path == path
    return r, int(re.search(r'sql;desc="(\d+)"', r.headers["Server-Timing"]).group(1))


def _ctx(user, role=D.ADMIN):
    return type("C", (), {"role": role, "user": user, "viewer": None, "deputy_for": None})()


@pytest.fixture
def items(db, people):
    CC.clear()
    out = [make_item(db, people, protocol=f"61{i:05d}", cad=f"202.61.12.40.{i:03d}.001") for i in range(6)]
    db.commit()
    return out


@pytest.fixture
def clock(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(CC, "_now", lambda: t[0])
    return t


@pytest.mark.parametrize("who,role,path", [("qcm", D.QC_MANAGER, "/"), ("admin", D.ADMIN, "/"),
                                           ("qcm", D.QC_MANAGER, "/qc"), ("coord", D.COORDINATOR, "/checked")])
def test_second_view_hits_cache_with_fewer_sql(db, people, items, who, role, path):
    c = login(people[who], role)
    _, first = _get(c, path)
    hits = CC.stats["hit"]
    _, second = _get(c, path)
    assert CC.stats["hit"] > hits and second < first


def test_operator_and_field_roles_are_never_cached(db, people, items):
    for who, role, path in (("op", D.QC_OPERATOR, "/"), ("op", D.QC_OPERATOR, "/qc"), ("mgr", D.FIELD_MANAGER, "/"),
                            ("sv", D.SURVEYOR, "/")):
        c = login(people[who], role)
        _get(c, path)
        _get(c, path)
    assert CC.stats["hit"] == 0 and not CC._data


def test_status_write_may_lag_until_ttl(db, people, items, clock):
    ctx = _ctx(people["admin"])
    assert CC.scalar(db, ctx, DISPUTES) == 0
    db.get(QcItem, items[0].id).state = D.AWAITING_QCM                # a dispute appears (status only)
    db.commit()
    db.execute(update(QcItem).where(QcItem.id == items[1].id).values(state=D.AWAITING_QCM))     # bulk, status only
    db.commit()
    assert CC.scalar(db, ctx, DISPUTES) == 0                          # ≤ TTL: the old number is allowed
    clock[0] += CC.TTL + 1
    assert CC.scalar(db, ctx, DISPUTES) == 2                          # after TTL: fresh


def test_owner_change_invalidates_immediately(db, people, items, clock):
    ctx = _ctx(people["admin"])
    q = select(func.count()).where(QcItem.operator_id == people["op2"].id)
    assert CC.scalar(db, ctx, q) == 0
    db.get(QcItem, items[0].id).operator_id = people["op2"].id        # owner (ORM)
    db.commit()
    assert CC.scalar(db, ctx, q) == 1
    db.execute(update(QcItem).where(QcItem.id == items[1].id).values(operator_id=people["op2"].id))   # owner (bulk)
    db.commit()
    assert CC.scalar(db, ctx, q) == 2


def test_access_and_participant_changes_invalidate_immediately(db, people, items, clock):
    ctx = _ctx(people["admin"])
    q = select(func.count()).select_from(ItemPerson)
    n0 = CC.scalar(db, ctx, q)
    db.add(ItemPerson(item_id=items[0].id, user_id=people["other"].id, name="სხვა ამზომველი", kind=D.P_SURVEYOR,
                      position=9, is_primary=False, source="test"))                     # participant
    db.commit()
    assert CC.scalar(db, ctx, q) == n0 + 1
    gen = LC.generation()
    db.add(UserRole(user_id=people["sv"].id, role=D.QC_OPERATOR))                         # role / access
    db.commit()
    assert LC.generation() > gen and CC.scalar(db, ctx, q) == n0 + 1
    db.delete(db.get(QcItem, items[5].id))                                                # item deleted
    db.commit()
    assert CC.scalar(db, ctx, select(func.count()).select_from(QcItem)) == 5


def test_cached_and_uncached_pages_render_the_same(db, people, items):
    c = login(people["qcm"], D.QC_MANAGER)
    first, _ = _get(c, "/qc")
    second, _ = _get(c, "/qc")
    strip = lambda h: re.sub(r'name="csrf[^"]*" value="[^"]*"|nonce="[^"]*"', "", h)        # noqa: E731
    assert strip(first.text) == strip(second.text)


def test_ttl_expires(db, people, items, clock):
    c = login(people["qcm"], D.QC_MANAGER)
    _get(c, "/qc")
    hits = CC.stats["hit"]
    clock[0] += CC.TTL - 1
    _get(c, "/qc")
    assert CC.stats["hit"] > hits
    hits = CC.stats["hit"]
    clock[0] += 2
    _get(c, "/qc")
    assert CC.stats["hit"] == hits


def test_access_change_during_compute_is_not_stored(db, people, items):
    stmt = select(func.count()).select_from(QcItem)
    real = db.execute

    def racing(s, *a, **k):
        LC.invalidate()                                             # an access change lands while the count runs
        return real(s, *a, **k)
    db.execute = racing
    try:
        assert CC.scalar(db, _ctx(people["admin"]), stmt) == 6
    finally:
        db.execute = real
    assert not CC._data


def test_view_as_never_reads_or_writes_the_cache(db, people, items):
    """Codex P2: ადმინი → View As QC მენეჯერი — ორი წაკითხვა, hit და ჩანაწერი არ არის."""
    from tests.test_workflow_2026_11 import ORIGIN
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    CC.clear()
    for path in ("/qc", "/qc", "/", "/"):
        r = a.get(path)
        assert r.status_code == 200
    assert CC.stats["hit"] == 0 and not CC._data
    va = type("C", (), {"role": D.QC_MANAGER, "user": people["qcm"], "viewer": people["admin"], "deputy_for": None})()
    assert CC.scalar(db, va, DISPUTES) == 0 and CC.scalar(db, va, DISPUTES) == 0
    assert CC.stats["hit"] == 0 and not CC._data
