# -*- coding: utf-8 -*-
"""QC ოპერატორის „გასავლელი“: ბლოკები ზომით ↓ (2026-11-19) — ზომა ოპერატორის ყველა გასავლელ სისტემურ ოქმზე
ითვლება (არა მიმდინარე გვერდზე / ფილტრზე); თანაბარზე — ძველი სტაბილური რიგი (SHA-1); ბლოკის შიგნით — ნაკვეთი ↑;
გვერდები / ფილტრი / „შემდეგი ოქმი“ — ერთი რიგი; სპორადული — ბოლოს; QC მენეჯერი — უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.models import QcItem
from app.routes.qc import next_pending
from app.security import Ctx
from app.workflow import apply
from tests.conftest import make_item
from tests.test_preqc_access import login

SIZES = {"202.51.12.40.010": 1, "202.51.12.41.020": 4, "202.51.12.42.030": 2, "202.51.12.43.040": 2}


def build(db, people):
    k, items = 0, []
    for b, n in SIZES.items():
        for parcel in range(n, 0, -1):                                    # 4,3,2,1 — შიგნით ↑ უნდა დალაგდეს
            it = make_item(db, people, protocol=f"67{k:05d}", cad=f"{b}.{parcel:03d}")
            it.assigned_at = dt.datetime(2026, 11, 19, 9, 0) + dt.timedelta(minutes=k)
            items.append(it)
            k += 1
    sp = make_item(db, people, protocol="6799999", cad="202.51.12.50.050.001")
    sp.kind = D.SPORADIC
    db.commit()
    return items, sp


def expected(items, sp):
    def key(b):
        return (-SIZES[b], tuple(int(x) for x in b.split(".")))       # 2026-11-20: თანაბარზე — ბლოკის კოდით ↑
    order = sorted(SIZES, key=key)
    return [i.id for b in order for i in sorted((x for x in items if x.cadcode.startswith(b + ".")),
                                                key=lambda x: int(x.cadcode.rsplit(".", 1)[1]))] + [sp.id]


def todo_ids(client, **p):
    q = "&".join(f"{k}={v}" for k, v in p.items())
    return [int(x) for x in dict.fromkeys(re.findall(r'/items/(\d+)\?', client.get(f"/qc?tab=todo&{q}").text))]


def test_blocks_by_size_desc_across_pages_and_next(db, people):
    items, sp = build(db, people)
    want = expected(items, sp)
    assert [db.get(QcItem, i).cadcode.rsplit(".", 1)[0] for i in want[:4]] == ["202.51.12.41.020"] * 4   # უდიდესი — პირველი
    with login(people["op"], D.QC_OPERATOR) as c:
        assert todo_ids(c, per=30) == want
        assert todo_ids(c, page=1) + todo_ids(c, page=2) == want                       # გვერდი 10 — სწორად
        assert todo_ids(c, per=30, kind=D.SYSTEMATIC) == want[:-1]
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_pending(db, ctx) == want[0]
    first = db.get(QcItem, want[0])                                                    # შენახული — „შემდეგი“ გამოტოვებს,
    apply(db, first, people["op"], D.QC_OPERATOR, "save_review",                       # ბლოკის ზომა / რიგი — უცვლელი
          {"version": first.version, "verdict": D.NEGATIVE, "qc_comment": "დრაფტი"})
    db.commit()
    assert next_pending(db, ctx) == want[1]
    with login(people["op"], D.QC_OPERATOR) as c:
        assert todo_ids(c, per=30) == want


def test_qc_manager_order_unchanged(db, people):
    items, sp = build(db, people)
    old = sorted(items + [sp], key=lambda i: (i.assigned_at is None, i.assigned_at, i.block_key, i.cadcode, i.id))
    assert next_pending(db, Ctx(people["qcm"], D.QC_MANAGER)) == old[0].id
