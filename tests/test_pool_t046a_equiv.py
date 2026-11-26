# -*- coding: utf-8 -*-
"""T-046a / a1 — `block_facts` (SQL GROUP BY) = ძველი, სტრიქონ-სტრიქონ ვერსია (57725ae) შემთხვევით სინთეზურ აუზზე.
ყველა მონაცემი გამოგონილია."""
import datetime as dt
import random
from collections import Counter, defaultdict

import pytest
from sqlalchemy import delete, select

from app import domain as D
from app.models import DistPoolItem, DistPoolMission, DistPoolUpload, QcItem
from app.services import pool as P
from test_pool import pw  # noqa: F401  (fixture)
from test_distribution_api import w  # noqa: F401  (fixture)


def ref_block_facts(db) -> dict:
    """57725ae-ის `block_facts` სიტყვასიტყვით (reference)."""
    st = P.settings(db)
    missions = P._missions(db)
    rows = db.execute(select(DistPoolItem.id, DistPoolItem.block_key, DistPoolItem.zone, DistPoolItem.sector,
                             DistPoolItem.manager_id, DistPoolItem.drawing_date, DistPoolItem.status,
                             DistPoolItem.qc_item_id).where(DistPoolItem.status != "removed")).all()
    parts = set(P.participant_ids(db))
    owners = defaultdict(set)
    for bk, op in db.execute(select(DistPoolItem.block_key, QcItem.operator_id)
                             .join(QcItem, QcItem.id == DistPoolItem.qc_item_id)
                             .where(DistPoolItem.status == "assigned", QcItem.first_sent_at.is_(None),
                                    QcItem.state == D.PENDING)):
        if op is not None:
            owners[bk].add(op)
    blocks = {}
    for r in rows:
        b = blocks.setdefault(r.block_key, {"block_key": r.block_key, "zone": r.zone, "sector": r.sector, "open": [],
                                            "assigned": 0, "mgr": Counter(), "dates": set()})
        if r.status == "open":
            b["open"].append(r.id)
        else:
            b["assigned"] += 1
        if r.manager_id is not None:
            b["mgr"][r.manager_id] += 1
        if r.drawing_date:
            b["dates"].add(r.drawing_date.date())
    for b in blocks.values():
        b["managers"] = set(b["mgr"])
        b["manager_id"] = min(b["mgr"], key=lambda m: (-b["mgr"][m], m)) if b["mgr"] else None
        best = None
        for m in missions:
            if any(m.date_from <= d <= m.date_to for d in b["dates"]):
                if best is None or (m.coverage_pct, -m.id) > (best.coverage_pct, -best.id):
                    best = m
        b["mission_id"] = best.id if best else None
        b["mission_name"] = best.name if best else None
        b["pct"] = best.coverage_pct if best else st["default_coverage_pct"]
        b["stratum"] = (b["mission_id"], b["zone"], b["manager_id"])
        b["total"] = len(b["open"]) + b["assigned"]
        own = owners.get(b["block_key"], set())
        b["owners"] = own if len(own) == 1 and own <= parts else set()
    return blocks


def _norm(blocks, with_dates):
    out = {}
    for k, b in blocks.items():
        x = {**b, "open": sorted(b["open"])}
        if not with_dates:
            x.pop("dates")                       # მივლინების გარეშე ახალი ვერსია დღეებს არ კითხულობს (არ გამოიყენება)
        if not b["open"]:
            x.pop("owners")                      # D-3 მხოლოდ ღია ბლოკზე; დახურულზე ახალი ვერსია join-ს არ აკეთებს
        out[k] = x
    return out


def _populate(db, w, rnd, with_missions):
    db.execute(delete(DistPoolItem))
    db.execute(delete(DistPoolMission))
    up = DistPoolUpload(upload_key=f"00000000-0000-4000-8000-{rnd.randrange(16 ** 12):012x}", idempotency_key="x" * 64)
    db.add(up)
    db.flush()
    ops = [w["op"].id, w["op2"].id, None]
    mgrs = [w["mgr"].id, w["op"].id, None]          # manager_id = ნებისმიერი user (FK); უმრავლესობის/ტოლობის შემოწმება
    day0 = dt.datetime(2026, 11, 1, 9, 30)
    n = 0
    for bi in range(rnd.randint(1, 25)):
        bk = f"202.{bi // 10:02d}.{bi % 10:02d}.01.{bi:03d}"
        zone, sector = f"Z{bi % 3}", (None if bi % 4 == 0 else f"S{bi % 5}")
        for _ in range(rnd.randint(1, 6)):
            n += 1
            status = rnd.choice(["open", "open", "assigned", "removed"])
            qid = None
            if status == "assigned":
                q = QcItem(protocol_number=str(800000 + n), cadcode=f"{bk}.{n:03d}", kind=D.SYSTEMATIC,
                           state=rnd.choice([D.PENDING, D.PENDING, D.CLOSED]), operator_id=rnd.choice(ops),
                           first_sent_at=rnd.choice([None, None, day0]))
                db.add(q)
                db.flush()
                qid = q.id
            dd = rnd.choice([None, day0 + dt.timedelta(days=rnd.randint(0, 20), hours=rnd.randint(0, 12))])
            db.add(DistPoolItem(upload_id=up.id, cadcode=f"{bk}.{n:03d}", cad_key=f"{bk}.{n:03d}",
                                protocol_number=str(800000 + n), block_key=bk, zone=zone, sector=sector,
                                drawing_date=dd, manager_id=rnd.choice(mgrs), status=status, qc_item_id=qid))
    if with_missions:
        for mi in range(rnd.randint(1, 4)):
            a = dt.date(2026, 11, 1) + dt.timedelta(days=rnd.randint(0, 15))
            db.add(DistPoolMission(name=f"მივლინება {mi}", date_from=a, date_to=a + dt.timedelta(days=rnd.randint(0, 6)),
                                   coverage_pct=rnd.choice([0, 30, 50, 50, 100]), active=rnd.random() < 0.85))
    db.commit()


@pytest.mark.parametrize("seed", range(30))
def test_block_facts_equivalent(db, pw, seed):
    rnd = random.Random(seed)
    with_missions = seed % 3 != 0
    _populate(db, pw, rnd, with_missions)
    new = P.block_facts(db)
    assert list(new) == sorted(new)                                        # რიგი: block_key
    with_dates = bool(P._missions(db))                                     # აქტიური მივლინება არსებობს
    a, b = _norm(new, with_dates), _norm(ref_block_facts(db), with_dates)
    assert set(a) == set(b)
    diff = [(k, f, a[k].get(f), b[k].get(f)) for k in a for f in set(a[k]) | set(b[k]) if a[k].get(f) != b[k].get(f)]
    assert not diff
    assert P.coverage(db, new) == P.coverage(db, ref_block_facts(db))
