# -*- coding: utf-8 -*-
"""QC ოპერატორის „გასავლელის“ ბლოკების გაყინული რიგი (2026-11-20): თავდაპირველად ზომით ↓, შემდეგ აღარ იცვლება
(გავლისას, დაცარიელებისას, განახლებისას, „restart“-ისას); ახალი ბლოკები — ბოლოში; თითო ოპერატორს — საკუთარი რიგი;
ბლოკში — კოდით ↑; „შემდეგი ოქმი“ — იგივე რიგი; ცხრილის გარეშე — დღევანდელი რიგი. მხოლოდ გამოგონილი მონაცემი."""
import re

from sqlalchemy import select

from app import domain as D
from app.models import OperatorBlockOrder, QcItem
from app.routes.qc import next_pending, operator_queue_ids
from app.security import Ctx
from app.services import block_order
from tests.conftest import make_item
from tests.test_preqc_access import login

A, B, C = "202.51.12.40.010", "202.51.12.41.020", "202.51.12.42.030"
_n = [0]


def add(db, people, block, n, op="op", kind=D.SYSTEMATIC, start=1):
    out = []
    for p in range(start, start + n):
        _n[0] += 1
        it = make_item(db, people, protocol=f"68{_n[0]:05d}", cad=f"{block}.{p:03d}")
        it.kind, it.operator_id = kind, people[op].id
        out.append(it)
    db.commit()
    return out


def blocks(db, people, op="op"):
    ids = operator_queue_ids(db, select(QcItem).where(QcItem.operator_id == people[op].id,
                                                      QcItem.state == D.PENDING), Ctx(people[op], D.QC_OPERATOR))
    seq = [db.get(QcItem, i).cadcode.rsplit(".", 1)[0] for i in ids]
    return list(dict.fromkeys(seq)), ids


def work(db, items):
    for it in items:
        it.state = D.AWAITING_FIELD                                   # გავლილი — გასავლელიდან გავიდა
    db.commit()


def test_initial_by_size_then_frozen_while_working(db, people):
    a, b = add(db, people, A, 5), add(db, people, B, 3)
    add(db, people, C, 4, kind=D.SPORADIC)                           # სპორადული — იმავე რიგში
    assert blocks(db, people)[0] == [A, C, B]
    work(db, a[:4])                                                   # A-ში 1 დარჩა, B-ში 3, C-ში 4
    order, ids = blocks(db, people)
    assert order == [A, C, B]                                         # აღარ გადალაგდა
    assert [db.get(QcItem, i).cadcode for i in ids[:1]] == [f"{A}.005"]
    assert next_pending(db, Ctx(people["op"], D.QC_OPERATOR)) == ids[0]
    rows = db.scalars(select(OperatorBlockOrder).order_by(OperatorBlockOrder.rank)).all()
    assert [(r.block_key, r.rank, r.initial_count) for r in rows] == [(A, 1, 5), (C, 2, 4), (B, 3, 3)]


def test_empty_block_keeps_rank_new_blocks_go_last(db, people):
    a, b = add(db, people, A, 2), add(db, people, B, 3)
    assert blocks(db, people)[0] == [B, A]
    work(db, b)                                                       # B დროებით ცარიელია
    assert blocks(db, people)[0] == [A]
    add(db, people, C, 9)                                             # ახალი, დიდი ბლოკი — ბოლოში
    add(db, people, B, 1, start=50)                                   # B ისევ შეივსო — ძველი ადგილი
    assert blocks(db, people)[0] == [B, A, C]


def test_each_operator_has_own_order_and_restart_keeps_it(db, people):
    add(db, people, A, 4), add(db, people, B, 2)
    add(db, people, A, 1, op="op2", start=20), add(db, people, B, 3, op="op2", start=20)
    assert blocks(db, people)[0] == [A, B] and blocks(db, people, "op2")[0] == [B, A]
    block_order._PRESENT.clear()                                      # „restart“: მეხსიერება ცარიელია, რიგი — ბაზაში
    work(db, db.scalars(select(QcItem).where(QcItem.operator_id == people["op"].id,
                                             QcItem.cadcode.startswith(A))).all()[:3])
    assert blocks(db, people)[0] == [A, B]


def test_list_pages_and_viewer_does_not_write(db, people):
    add(db, people, A, 6), add(db, people, B, 8)
    with login(people["op"], D.QC_OPERATOR) as c:
        def todo(**p):
            q = "&".join(f"{k}={v}" for k, v in p.items())
            return [int(x) for x in dict.fromkeys(re.findall(r'/items/(\d+)\?', c.get(f"/qc?tab=todo&{q}").text))]
        want = todo(per=25)
        assert todo(page=1, per=10) + todo(page=2, per=10) == want and todo(per=25) == want   # T-068a: 5–25
    assert db.get(QcItem, want[0]).cadcode.startswith(B)
    n = len(db.scalars(select(OperatorBlockOrder)).all())
    add(db, people, C, 2)
    v = Ctx(people["op"], D.QC_OPERATOR, viewer=people["admin"])    # მომხმარებლის ხედი — მხოლოდ ნახვა
    operator_queue_ids(db, select(QcItem).where(QcItem.operator_id == people["op"].id, QcItem.state == D.PENDING), v)
    assert len(db.scalars(select(OperatorBlockOrder)).all()) == n


def test_without_table_today_order(db, people, monkeypatch):
    a, b = add(db, people, A, 5), add(db, people, B, 3)
    monkeypatch.setattr(block_order, "present", lambda db_: False)
    work(db, a[:4])
    assert blocks(db, people)[0] == [B, A]                           # ცხრილის გარეშე — ზომით ↓ ყოველ ჯერზე
    assert not db.scalars(select(OperatorBlockOrder)).all()


# ── Codex NO-GO (2026-11-20): პარალელური მოთხოვნები ერთ ოპერატორზე — ერთნაირი rank აღარ ენიჭება ──
def test_concurrent_new_blocks_get_distinct_ranks(db, people, monkeypatch):
    import threading

    from app.db import SessionLocal
    add(db, people, A, 1)
    assert blocks(db, people)[0] == [A]                               # A — rank 1
    real, gate, first = block_order._assign, threading.Barrier(3, timeout=10), threading.local()

    def racing(db_, op, sizes, bl):                                   # სამივე ერთდროულად შედის ჩაწერაში (პირველ ცდაზე)
        if not getattr(first, "done", False):
            first.done = True
            gate.wait()
        return real(db_, op, sizes, bl)
    monkeypatch.setattr(block_order, "_assign", racing)
    op, op2, out, errs = people["op"].id, people["op2"].id, {}, []

    def run(name, who, sizes):
        s = SessionLocal()
        try:
            out[name] = block_order.ranks(s, who, sizes)               # გარე წაკითხვა — ორივე ხედავს მხოლოდ A-ს
        except Exception as e:                                         # pragma: no cover
            errs.append(e)
        finally:
            s.close()
    ts = [threading.Thread(target=run, args=("x", op, {A: 1, B: 2})),
          threading.Thread(target=run, args=("y", op, {A: 1, C: 5})),
          threading.Thread(target=run, args=("z", op2, {B: 4}))]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert not errs
    db.expire_all()
    rows = {(r.operator_id, r.block_key): r.rank for r in db.scalars(select(OperatorBlockOrder))}
    mine = {b: r for (o, b), r in rows.items() if o == op}
    assert set(mine) == {A, B, C} and mine[A] == 1 and sorted(mine.values()) == [1, 2, 3]   # უნიკალური
    assert rows[(op2, B)] == 1                                        # სხვა ოპერატორი — დამოუკიდებელი
    assert out["x"][B] == mine[B] and out["y"][C] == mine[C]          # ორივე მოთხოვნა ბაზის rank-ს ხედავს


def test_equal_rank_never_falls_back_to_current_size():
    from app.routes.qc import operator_queue_key
    small, big = f"{B}.001", f"{A}.001"                                # A < B კოდით; B-ს ზომა — დიდი
    k = lambda cad: operator_queue_key(1, D.SYSTEMATIC, cad, None, None, sizes={A: 1, B: 50}, ranks={A: 2, B: 2})
    assert k(big) < k(small)                                           # თანაბარ rank-ზე — ბლოკის კოდი, არა ზომა
