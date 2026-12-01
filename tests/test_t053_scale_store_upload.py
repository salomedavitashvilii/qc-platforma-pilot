# -*- coding: utf-8 -*-
"""T-053-SCALE-5000 — protocol_meta.store_upload პაკეტად (_upsert_many): იგივე შედეგი, რაც _upsert-ს თითო კოდზე
(new / updated / same / older, ვერსია, checksum, ნომრები წამყვანი ნულებით), და SQL-ის რაოდენობა N-ისგან დამოუკიდებლად.
PG16 + SQLite. გამოგონილი მონაცემი."""
import datetime as dt
import uuid

from sqlalchemy import event, select

from app.db import engine
from app.models import SourceProtocolNumber, SourceProtocolSet
from app.services import protocol_meta as PM
from test_pool import pput, pw, w  # noqa: F401  (fixtures)
from test_t058_protocol_meta import item14, v14

T1, T2, T0 = dt.datetime(2026, 11, 25, 1), dt.datetime(2026, 11, 26, 1), dt.datetime(2026, 11, 20, 1)
NOW = dt.datetime(2026, 12, 1, 12)


def _seed(db, system):
    """საწყისი მდგომარეობა: same / updated / older კანდიდატები + ერთი ხელუხლებელი."""
    for ck, nums, at in (("202.10.10.10.001.001", ["1", "05"], T1),          # → same (იგივე სია)
                         ("202.10.10.10.001.002", ["7"], T1),                # → updated (სია იცვლება)
                         ("202.10.10.10.001.003", ["9", "10"], T2),          # → older (ახალი snapshot ძველია)
                         ("202.10.10.10.001.004", ["3"], T1)):               # ატვირთვაში არ არის
        s = SourceProtocolSet(source_system=system, cad_key=ck, snapshot="s0.gdb", snapshot_at=at, version=1,
                              checksum=PM._checksum(nums), protocol_count=len(nums), updated_at=T1)
        db.add(s)
        db.flush()
        db.add_all([SourceProtocolNumber(set_id=s.id, protocol_id=n) for n in nums])
    db.commit()


ROWS = [("202.10.10.10.001.001", ["1", "05"]), ("202.10.10.10.001.002", ["7", "08", "12"]),
        ("202.10.10.10.001.003", ["9"]), ("202.10.10.10.001.009", ["0001", "2", "30"]),
        ("202.10.10.10.001.010", ["44"])]


def _state(db, system):
    db.expire_all()
    out = {}
    for s in db.scalars(select(SourceProtocolSet).where(SourceProtocolSet.source_system == system)):
        nums = sorted(n for (n,) in db.execute(select(SourceProtocolNumber.protocol_id)
                                               .where(SourceProtocolNumber.set_id == s.id)))
        out[s.cad_key] = (s.snapshot, s.snapshot_at, s.version, s.checksum, s.protocol_count, s.updated_at, nums)
    return out


def test_upsert_many_equals_per_item_upsert(db):
    _seed(db, "OLD")
    _seed(db, "NEW")
    old = {}
    for ck, nums in ROWS:
        r = PM._upsert(db, "OLD", ck, nums, "s1.gdb", T1 + dt.timedelta(hours=12), NOW)
        old[r] = old.get(r, 0) + 1
    db.commit()
    new = PM._upsert_many(db, "NEW", ROWS, "s1.gdb", T1 + dt.timedelta(hours=12), NOW)
    db.commit()
    assert new == old == {"same": 1, "updated": 1, "older": 1, "new": 2}
    assert _state(db, "NEW") == _state(db, "OLD")                                          # ყველა ველი + ნომრები
    st = _state(db, "NEW")
    assert st["202.10.10.10.001.002"][2] == 2 and st["202.10.10.10.001.002"][6] == ["08", "12", "7"]
    assert st["202.10.10.10.001.003"][6] == ["10", "9"] and st["202.10.10.10.001.009"][6] == ["0001", "2", "30"]


def test_store_upload_sql_count_is_independent_of_items(pw, db):
    n = 900
    items = [item14(pw, f"202.99.{i // 90 + 1:02d}.{i % 90 + 1:02d}.001.001", str(9_000_000 + i),
                    [f"0{i}", str(9_000_000 + i)]) for i in range(n)]
    body = v14(pw, items)
    stmts = []

    def on(conn, cursor, statement, *a):
        if "source_protocol" in statement:
            stmts.append(statement.split()[0])
    event.listen(engine, "before_cursor_execute", on)
    try:
        assert pput(pw, body).status_code == 201
    finally:
        event.remove(engine, "before_cursor_execute", on)
    assert len(stmts) <= 12, len(stmts)                                                     # ადრე: 3 × 900 = 2700
    db.expire_all()
    assert db.query(SourceProtocolSet).count() == n and db.query(SourceProtocolNumber).count() == 2 * n
    s = db.scalars(select(SourceProtocolSet).where(SourceProtocolSet.cad_key == "202.99.01.01.001.001")).one()
    nums = sorted(x for (x,) in db.execute(select(SourceProtocolNumber.protocol_id)
                                           .where(SourceProtocolNumber.set_id == s.id)))
    assert nums == ["00", "9000000"]                                                        # წამყვანი ნული რჩება


def test_store_upload_replay_and_second_snapshot_same_as_before(pw, db):
    cad = "202.99.01.01.001.001"
    b1 = v14(pw, [item14(pw, cad, "9000001", ["9000001", "9000002"])], uk=str(uuid.uuid4()))
    assert pput(pw, b1).status_code == 201
    assert pput(pw, b1).status_code == 200                                                  # replay — არაფერი იცვლება
    db.expire_all()
    s = db.scalars(select(SourceProtocolSet)).one()
    assert (s.version, s.protocol_count) == (1, 2)
