# -*- coding: utf-8 -*-
"""2026-11-20: რიგი — ჯერ ყველაზე დიდი ბლოკი (ზომა ↓, თანაბარზე ბლოკის კოდით ↑), ბლოკში მთლიანი კოდით ↑ (სეგმენტები
რიცხვით); სისტემური და სპორადული ერთად.
ძველი აღწერა: QC ოპერატორის „გასავლელის“ რიგი ბლოკებით (2026-11-18): ბლოკი გვერდიგვერდ, ნაკვეთი რიცხვით ↑, ბლოკების რიგი
სტაბილური hash-ით (არა assigned_at / არა სრული კოდი), სისტემური — ჯერ, სპორადული — მერე, ძველი შიდა წესით; „შემდეგი ოქმი“ — იგივე რიგი;
გვერდებად დაყოფა — იგივე რიგი; QC მენეჯერის რიგი — უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.routes.qc import next_pending, operator_queue_ids
from app.security import Ctx
from app.workflow import apply
from conftest import make_item
from sqlalchemy import select
from app.models import QcItem
from test_preqc_access import login

BLOCKS = ("202.51.12.40.010", "202.51.12.41.020", "202.51.12.42.030", "202.51.12.43.040")


def build(db, people):
    """4 ბლოკი × 3 ნაკვეთი (10, 2, 1 — რიცხვითი რიგის შესამოწმებლად); assigned_at — ბლოკებს შორის არეული, რომ ძველ
    რიგში ბლოკები დაშლილიყო; + 2 სპორადული."""
    items, k = [], 0
    for parcel in ("010", "002", "001"):
        for b in BLOCKS:
            it = make_item(db, people, protocol=f"65{k:05d}", cad=f"{b}.{parcel}")
            it.kind = D.SYSTEMATIC
            it.assigned_at = dt.datetime(2026, 11, 18, 9, 0) + dt.timedelta(minutes=k)
            it.block_key = "WRONG" if k == 0 else b                     # ბაზის block_key-ს არ ეყრდნობა
            items.append(it)
            k += 1
    for n in (5, 1, 7, 3):                                             # ყველაზე დიდი ბლოკი (4) — თავში; 9 < 12
        it = make_item(db, people, protocol=f"67{n:05d}", cad=f"202.51.9.40.010.{n:03d}")
        it.kind = D.SYSTEMATIC
        it.assigned_at = dt.datetime(2026, 11, 18, 10, n)
        items.append(it)
    spor = []
    for n, minute in ((0, 30), (1, 5)):
        it = make_item(db, people, protocol=f"66{n:05d}", cad=f"202.51.12.50.050.{n + 1:03d}")
        it.kind = D.SPORADIC
        it.assigned_at = dt.datetime(2026, 11, 18, 8, minute)
        spor.append(it)
    db.commit()
    return items, spor


def todo_ids(client, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    html = client.get(f"/qc?tab=todo&{q}").text
    return [int(x) for x in dict.fromkeys(re.findall(r'/items/(\d+)\?', html))]


def expected(db, items, spor):
    seg = lambda c: tuple(int(p) for p in c.split("."))                 # სეგმენტები რიცხვით
    blk = lambda i: i.cadcode.rsplit(".", 1)[0]
    size = {}
    for i in items + spor:
        size[blk(i)] = size.get(blk(i), 0) + 1
    return [i.id for i in sorted(items + spor, key=lambda i: (-size[blk(i)], seg(blk(i)), seg(i.cadcode), i.id))]


def test_biggest_block_first_then_full_cadcode_numeric_asc(db, people):
    items, spor = build(db, people)
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    ids = operator_queue_ids(db, select(QcItem).where(QcItem.operator_id == people["op"].id))
    assert ids == expected(db, items, spor)
    assert operator_queue_ids(db, select(QcItem).where(QcItem.operator_id == people["op"].id), ctx) == ids
    cads = {i.id: i.cadcode for i in items + spor}
    assert [cads[i] for i in ids[:4]] == [f"202.51.9.40.010.00{n}" for n in (1, 3, 5, 7)]  # 4-ნაკვეთიანი ბლოკი თავში
    assert [cads[i] for i in ids[4:7]] == ["202.51.12.40.010.001", "202.51.12.40.010.002", "202.51.12.40.010.010"]
    assert [cads[i] for i in ids[-2:]] == ["202.51.12.50.050.001", "202.51.12.50.050.002"]  # 2-იანი (სპორადული) ბოლოს
    assert next_pending(db, ctx) == ids[0]


def test_list_is_stable_and_pagination_keeps_order(db, people):
    items, spor = build(db, people)
    want = expected(db, items, spor)
    with login(people["op"], D.QC_OPERATOR) as client:
        assert todo_ids(client, per=25) == want and todo_ids(client, per=25) == want   # განახლებისას — იგივე
        pages = []
        for page in (1, 2):                                              # 18 ოქმი, 10-10 — გვერდებად იგივე რიგი
            pages += todo_ids(client, page=page, per=10)   # T-068a: per იმახსოვრება — ცხადად
        assert pages == want
        assert todo_ids(client, per=25, kind=D.SYSTEMATIC) == [i for i in want if i not in {s.id for s in spor}]


def test_next_follows_the_list_order(db, people):
    items, spor = build(db, people)
    want = expected(db, items, spor)
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    got, cur = [], None
    for _ in want:                                                     # შენახვა → შემდეგი, ბოლომდე
        nid = next_pending(db, ctx, cur)
        got.append(nid)
        it = db.get(QcItem, nid)
        apply(db, it, people["op"], D.QC_OPERATOR, "save_review",
              {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "დრაფტი"})
        db.commit()
        cur = nid
    assert got == want and next_pending(db, ctx, cur) is None
    sys_want = [i for i in want if i not in {s.id for s in spor}]
    assert sys_want[0] in got                                           # სისტემური განყოფილებაც იგივე რიგით


def test_next_in_systematic_section_and_qcm_order_unchanged(db, people):
    items, spor = build(db, people)
    want = expected(db, items, spor)
    sys_want = [i for i in want if i not in {s.id for s in spor}]
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_pending(db, ctx, None, D.SYSTEMATIC) == sys_want[0]
    assert next_pending(db, ctx, sys_want[0], D.SYSTEMATIC) == sys_want[1]
    old = sorted(items + spor, key=lambda i: (i.assigned_at, i.block_key, i.cadcode, i.id))
    assert next_pending(db, Ctx(people["qcm"], D.QC_MANAGER)) == old[0].id         # QC მენეჯერი — ძველი რიგი
    assert all(i.state == D.PENDING and i.operator_id == people["op"].id for i in items)  # მონაცემი უცვლელი
