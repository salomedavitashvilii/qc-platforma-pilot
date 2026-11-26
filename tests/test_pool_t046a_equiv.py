# -*- coding: utf-8 -*-
"""T-046a / a1 — `block_facts` (SQL GROUP BY) = ძველი, სტრიქონ-სტრიქონ ვერსია (57725ae) შემთხვევით სინთეზურ აუზზე.
ყველა მონაცემი გამოგონილია."""
import datetime as dt
import random
from collections import Counter, defaultdict

import pytest
from sqlalchemy import delete, select

from app import domain as D
from app.models import DistPoolItem, DistPoolMission, DistPoolUpload, QcItem, User
from app.services import cad_guard as G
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


@pytest.mark.parametrize("seed", range(60))
def test_refill_facts_equivalent(db, pw, seed):
    """a1b: refill_facts = (57725ae-ის block_facts-ის ღია ბლოკები, coverage ყველა ბლოკზე)."""
    rnd = random.Random(1000 + seed)
    with_missions = seed % 3 != 0
    _populate(db, pw, rnd, with_missions)
    blocks, strata = P.refill_facts(db)
    ref = ref_block_facts(db)
    with_dates = bool(P._missions(db))
    assert list(blocks) == sorted(blocks)
    assert _norm(blocks, with_dates) == _norm({k: b for k, b in ref.items() if b["open"]}, with_dates)
    assert strata == P.coverage(db, ref)


# ── a2: `_fill_one` (კანდიდატები ერთხელ) = 57725ae-ის ციკლი; მხოლოდ მეხსიერება, give — ყალბი ─────────────────
def _ref_fill_b(need, blocks, strata, paused, prio, ratio, credit, give):
    """57725ae-ის (ბ) ფაზა სიტყვასიტყვით (reference)."""
    total, picked, tried = 0, 0, set()
    while need > 0:
        E = [b for k, b in blocks.items() if b["open"] and k not in tried and not b["owners"]
             and not P._paused(b, paused) and P._allowed(b, strata)]
        if not E:
            break
        tier = [b for b in E if P._priority(b, prio)] or [b for b in E if not P._priority(b, prio)]
        S1 = [b for b in tier if len(b["open"]) == 1 and b["total"] == 1]
        M = [b for b in tier if not (len(b["open"]) == 1 and b["total"] == 1)]
        if credit >= 100 and S1:
            b, kind = P.RNG.choice(S1), "single_paid"
        elif M:
            top = max(len(x["open"]) for x in M)
            b, kind = P.RNG.choice([x for x in M if len(x["open"]) == top]), "block"
        elif S1:
            b, kind = P.RNG.choice(S1), "single_free"
        else:
            break
        tried.add(b["block_key"])
        r = give(None, list(b["open"]), 1)
        P._apply(strata, b, r)
        if not r.given:
            continue
        if kind == "single_paid":
            credit -= 100
        elif kind == "block":
            credit += len(r.given) * ratio
        else:
            credit = max(0, credit - 100)
        need -= len(r.given)
        total += len(r.given)
        picked += 1
    return total, credit


def _synthetic(rnd):
    blocks, nid = {}, 0
    for bi in range(rnd.randint(1, 60)):
        bk = f"202.{bi // 10:02d}.{bi % 10:02d}.01.{bi:03d}"
        n_open = rnd.choice([0, 1, 1, 1, 2, 3, 5, 8, 40])
        ids = list(range(nid, nid + n_open))
        nid += n_open
        assigned = rnd.choice([0, 0, 0, 1, 3])
        mgr = rnd.choice([None, 1, 2, 3])
        b = {"block_key": bk, "zone": f"Z{bi % 3}", "sector": rnd.choice([None, "S1", "S2"]), "open": ids,
             "assigned": assigned, "managers": {mgr} if mgr else set(), "manager_id": mgr,
             "mission_id": None, "mission_name": None, "total": n_open + assigned,
             "owners": {1} if rnd.random() < 0.05 else set()}
        b["mission_id"] = rnd.choice([None, 7])
        b["stratum"] = (b["mission_id"], b["zone"], mgr)
        blocks[bk] = b
    pct = {s: rnd.choice([0, 30, 50, 100]) for s in sorted({b["stratum"] for b in blocks.values()}, key=repr)}
    for b in blocks.values():
        b["pct"] = pct[b["stratum"]]
    return blocks


def _fake_give(db, ids, op, *a, **k):
    removed = [i for i in ids if i % 7 == 3]
    return P.GiveResult([i for i in ids if i % 7 != 3], removed)


@pytest.mark.parametrize("seed", range(200))
def test_fill_one_candidates_equivalent(monkeypatch, seed):
    import copy
    from types import SimpleNamespace
    rnd = random.Random(seed)
    blocks = _synthetic(rnd)
    paused = {"zone": {"Z2"} if seed % 5 == 0 else set(), "sector": set(), "manager": {"3"} if seed % 7 == 0 else set()}
    prio = {"zone": {"Z1"} if seed % 2 else set(), "sector": {"S2"} if seed % 3 == 0 else set(), "manager": set()}
    need, credit0, ratio = rnd.randint(1, 120), rnd.choice([0, 50, 100, 250]), rnd.choice([0, 10, 25])
    b1, b2 = copy.deepcopy(blocks), copy.deepcopy(blocks)
    for b in list(b1.values()) + list(b2.values()):
        b["owners"] = set()                       # (ა) ფაზა აქ არ მოწმდება — მხოლოდ (ბ)
    s1, s2 = P.coverage(None, b1), P.coverage(None, b2)
    picks1, picks2 = [], []

    def g1(db, ids, op, *a, **k):
        picks1.append(tuple(ids))
        return _fake_give(db, ids, op)

    def g2(db, ids, op, *a, **k):
        picks2.append(tuple(ids))
        return _fake_give(db, ids, op)

    monkeypatch.setattr(P, "RNG", random.Random(seed))   # prod: SystemRandom (seed-ს არ იღებს)
    ref_total, ref_credit = _ref_fill_b(need, b1, s1, paused, prio, ratio, credit0, g1)
    state = SimpleNamespace(singles_credit=credit0, last_refill_at=None)
    monkeypatch.setattr(P, "_state", lambda db, op: state)
    monkeypatch.setattr(P, "give", g2)
    monkeypatch.setattr(P, "RNG", random.Random(seed))
    total = P._fill_one(None, 1, need, b2, s2, paused, prio, ratio, None, None, None)
    assert picks2 == picks1
    assert (total, state.singles_credit) == (ref_total, ref_credit)
    assert s2 == s1


# ── a3: `give()` ჯგუფურად — CadProtocolCount (insert + update), upload_key, ერთი flush ─────────────────────
def test_give_bulk_counts_and_events(db, pw):
    from app.models import CadProtocolCount, QcEvent
    from test_pool import block, it, upload
    items = block(pw, "202.98.01.01.001", 3) + [it(pw, "202.98.01.01.001.004", "9000004", protocol_count=4)]
    db.add(CadProtocolCount(cadcode="202.98.01.01.001.002", count=9, updated_at=dt.datetime(2026, 1, 1)))
    db.commit()
    uk = "6f1c2b9e-0d4a-4c3b-9a51-7e2f00000a03"
    upload(pw, items, uk)
    ids = [r.id for r in db.scalars(select(DistPoolItem).order_by(DistPoolItem.id))]
    r = P.give(db, ids, pw["op"].id)
    db.commit()
    assert r.given == ids and r.removed == []
    db.expire_all()
    cpc = {c.cadcode: c.count for c in db.scalars(select(CadProtocolCount))}
    assert cpc == {"202.98.01.01.001.001": 1, "202.98.01.01.001.002": 1, "202.98.01.01.001.003": 1,
                   "202.98.01.01.001.004": 4}
    rows = list(db.scalars(select(DistPoolItem).order_by(DistPoolItem.id)))
    q = {x.id: x for x in db.scalars(select(QcItem))}
    assert all(x.status == "assigned" and q[x.qc_item_id].cadcode == x.cadcode for x in rows)
    assert [q[x.qc_item_id].id for x in rows] == sorted(q)                     # QcItem-ები ოქმების რიგით
    ev = list(db.scalars(select(QcEvent).where(QcEvent.action == "assigned")))
    assert len(ev) == 4 and {e.data["upload_key"] for e in ev} == {uk}


# ── a4: PUT /pool — replay ამოცნობამდე, ამზომველების ამოცნობა საკეტის ქვეშ (QA RR5/RR6, Codex) ──────────────────
@pytest.mark.parametrize("stage", ["_normalize_upload", "_resolve_upload"])
def test_replay_survives_preparation_failure(pw, db, monkeypatch, stage):
    """Codex-ის probe (test_replay_preparation_probe_fixed.py), ახალ ფუნქციებზე: შენახული ატვირთვის გამეორება
    მომზადების ჩავარდნის დროსაც შენახულ პასუხს აბრუნებს (57725ae-ის ქცევა)."""
    from sqlalchemy import func
    from app.models import DistPoolUpload
    from test_pool import block, pbody, pput
    body = pbody(block(pw, "202.99.01.01.001", 1))
    initial = pput(pw, body)
    assert initial.status_code == 201, initial.text

    def fail(*a, **k):
        raise RuntimeError("synthetic preparation failure")
    monkeypatch.setattr(P, stage, fail)
    replay = pput(pw, body)
    assert replay.status_code == 200, replay.text
    assert replay.json() == initial.json()
    assert db.scalar(select(func.count()).select_from(DistPoolUpload)) == 1


def test_new_upload_normalize_failure_outside_lock_is_retried_under_lock(pw, db, monkeypatch):
    """საკეტის გარეთ ჩავარდნილი ნორმალიზაცია საკეტის ქვეშ მეორდება — ახალი ატვირთვა ჩვეულებრივ იწერება."""
    from test_pool import block, pbody, pput
    real, calls = P._normalize_upload, []

    def flaky(body):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic")
        return real(body)
    monkeypatch.setattr(P, "_normalize_upload", flaky)
    r = pput(pw, pbody(block(pw, "202.99.01.01.002", 2)))
    assert r.status_code == 201, r.text
    assert len(calls) == 2


@pytest.mark.parametrize("change", ["deactivate", "rename", "twin"])
def test_identity_change_before_lock_is_seen_at_write(pw, db, monkeypatch, change):
    """Identity race: ამზომველი იცვლება საკეტის აღებამდე (ნორმალიზაციის შემდეგ) → ჩაწერა ახალ მდგომარეობას იყენებს
    (0c89048-ში users / roles საკეტამდე იკითხებოდა და ძველი user_id იწერებოდა)."""
    from conftest import make_user
    from test_pool import block, pbody, pput
    sv = pw["sv_b"]
    real = G.begin_locked

    def racing(db_, *a, **k):
        if change == "deactivate":
            db_.get(User, sv.id).active = False
        elif change == "rename":
            db_.get(User, sv.id).full_name = "ამზომველი სხვა"
        else:
            make_user(db_, "ამზომველი ბ", D.SURVEYOR)                # დუბლიკატი სახელი → by_name აღარ ერთადერთია
        db_.commit()
        return real(db_, *a, **k)
    monkeypatch.setattr(G, "begin_locked", racing)
    r = pput(pw, pbody(block(pw, "202.99.01.01.003", 1, author="ამზომველი ბ")))
    assert r.status_code == 201, r.text
    assert r.json()["performers"] == {"by_personal_id": 0, "by_name": 0, "unlinked": 1}
    db.expire_all()
    rec = db.scalar(select(DistPoolItem).where(DistPoolItem.block_key == "202.99.01.01.003")).record
    assert [(p["user_id"], p["name"], p["how"]) for p in rec["performers"]] == [(None, "ამზომველი ბ", "unlinked")]
