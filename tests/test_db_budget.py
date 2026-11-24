# -*- coding: utf-8 -*-
"""Production-ის სტაბილურობა (2026-11-24, QueuePool 3 + 2 ამოწურვა): ტიპური მოთხოვნების DB „ბიუჯეტი“ —
checkout-ები, ერთდროული კავშირები (peak), SQL მოთხოვნები, commit-ები. `-s`-ით ბეჭდავს ცხრილს (გაზომვა).
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import event

from app import domain as D
from app.db import engine
from tests.conftest import make_item
from tests.test_preqc_access import login

ORIGIN = {"origin": "http://testserver"}


class Meter:
    def __init__(self):
        self.reset()

    def reset(self):
        self.now = self.peak = self.checkouts = self.stmts = self.commits = 0

    def out(self, *a):
        self.now += 1
        self.checkouts += 1
        self.peak = max(self.peak, self.now)

    def back(self, *a):
        self.now -= 1

    def stmt(self, *a, **k):
        self.stmts += 1

    def commit(self, *a):
        self.commits += 1


@pytest.fixture
def meter():
    m = Meter()
    pairs = (("checkout", m.out), ("checkin", m.back), ("before_cursor_execute", m.stmt), ("commit", m.commit))
    for name, fn in pairs:
        event.listen(engine, name, fn)
    yield m
    for name, fn in pairs:
        event.remove(engine, name, fn)


def measure(meter, fn):
    meter.reset()
    r = fn()
    assert r.status_code in (200, 303), r.status_code
    return {"checkouts": meter.checkouts, "peak": meter.peak, "sql": meter.stmts, "commits": meter.commits,
            "left": engine.pool.checkedout()}


def test_db_budget(db, people, meter):
    its = [make_item(db, people, protocol=f"69{n:05d}", cad=f"202.51.12.{40 + n}.001.001") for n in range(3)]
    db.commit()
    op = login(people["op"], D.QC_OPERATOR)
    qcm = login(people["qcm"], D.QC_MANAGER)
    rows = {
        "GET /qc (ოპერატორი, ახალი ბლოკები)": measure(meter, lambda: op.get("/qc")),
        "GET /qc (ოპერატორი, განმეორებით)": measure(meter, lambda: op.get("/qc")),
        "GET /items/{id}": measure(meter, lambda: op.get(f"/items/{its[0].id}")),
        "POST /api/presence/{id} (პირველი — წმენდით)": measure(meter, lambda: op.post(f"/api/presence/{its[0].id}", headers=ORIGIN)),
        "POST /api/presence/{id}": measure(meter, lambda: op.post(f"/api/presence/{its[0].id}", headers=ORIGIN)),
        "GET /api/presence?ids=…": measure(meter, lambda: qcm.get("/api/presence?ids=" + ",".join(str(i.id) for i in its))),
    }
    assert qcm.post("/view-as/start", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
                    follow_redirects=False).status_code in (302, 303)
    rows["GET /qc (QC მენეჯერი → View As ოპერატორი)"] = measure(meter, lambda: qcm.get("/qc"))
    print()
    for k, v in rows.items():
        print(f"  {k:46s} {v}")
    for k, v in rows.items():
        assert v["left"] == 0, k                                # მოთხოვნის შემდეგ ყველა კავშირი დაბრუნებულია
        assert v["peak"] == 1, (k, v)                           # ერთდროულად — მხოლოდ ერთი კავშირი (pool-ის ჩიხი არა)
    assert rows["POST /api/presence/{id}"]["commits"] <= 1


def test_parallel_first_open_no_pool_deadlock_ranks_unique(db, people):
    """რამდენიმე ოპერატორი ერთდროულად ხსნის „გასავლელს“ ახალი ბლოკებით: ყველა 200, ჩიხი არა, rank-ები უნიკალური
    და გაყინული (ხელახალ გახსნაზე — იგივე)."""
    import threading
    import time

    from sqlalchemy import select
    from app.models import OperatorBlockOrder as OBO
    from app.services import block_order
    ops = [people["op"], people["op2"]]
    n = 0
    for op in ops:
        for b in range(4):
            it = make_item(db, people, protocol=f"695{n:04d}", cad=f"202.51.13.{10 + b}.0{n % 9}1.001")
            it.operator_id = op.id
            n += 1
    db.commit()
    clients = [login(op, D.QC_OPERATOR) for op in ops for _ in range(3)]   # 2 ოპერატორი × 3 ჩანართი
    if not block_order.present(db):
        import pytest as _p
        _p.skip("operator_block_order არ არის ამ ბაზაში")
    res, t0 = [], time.monotonic()

    def go(c):
        res.append(c.get("/qc").status_code)
    th = [threading.Thread(target=go, args=(c,)) for c in clients]
    [t.start() for t in th]
    [t.join(60) for t in th]
    took = time.monotonic() - t0
    assert res == [200] * len(clients) and took < 30, (res, took)
    assert engine.pool.checkedout() == 0
    db.expire_all()
    for op in ops:
        rows = db.execute(select(OBO.block_key, OBO.rank).where(OBO.operator_id == op.id)).all()
        assert len({r for _, r in rows}) == len(rows) == len({b for b, _ in rows}) > 0, rows     # rank / ბლოკი — უნიკალური
    before = {op.id: dict(db.execute(select(OBO.block_key, OBO.rank).where(OBO.operator_id == op.id)).all()) for op in ops}
    assert clients[0].get("/qc").status_code == 200
    db.expire_all()
    after = dict(db.execute(select(OBO.block_key, OBO.rank).where(OBO.operator_id == ops[0].id)).all())
    assert after == before[ops[0].id]                                                    # გაყინული
