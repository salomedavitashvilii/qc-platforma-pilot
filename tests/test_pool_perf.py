# -*- coding: utf-8 -*-
"""T-044 §9 — წარმადობა (PostgreSQL CI / QCP_TEST_PERF=1; ნაგულისხმევად გამოტოვებულია). მხოლოდ სინთეტიკური მონაცემი.
1) refill: აუზში 10 000 ღია + 50 000 მიცემული → ერთი ოპერატორის შევსება < 300 მწმ (საკეტის ლოდინის გარეშე);
2) PUT /pool: 5000 ოქმი ≤ 30 წმ."""
import datetime as dt
import json
import os
import time
import uuid
import warnings

import pytest
from sqlalchemy import insert, select

from app import domain as D
from app.models import DistApiToken, DistPoolItem, QcItem, Setting, User
from app.services import cad_guard as G
from app.services import pool as P
from test_distribution_api import H, URL, perf, w  # noqa: F401  (fixture w)
from test_pool import it, pbody, pput, pw, upload  # noqa: F401  (fixture pw)

PERF = pytest.mark.skipif("os.environ.get('QCP_TEST_PERF') != '1' and os.environ.get('QCP_TEST_FULL_PG') != '1'",
                          reason="T-044 §9: QCP_TEST_PERF=1 ან PostgreSQL CI (QCP_TEST_FULL_PG=1)")
CHUNK = 2000


def _report(msg):
    print("\n" + msg)
    warnings.warn(msg)                                   # CI-ის ლოგში (warnings summary) ჩანს -s-ის გარეშეც


@PERF
def test_refill_10k_open_50k_given_under_300ms(pw, db):
    s = db.get(Setting, P.SETTING_KEY)
    s.value = {**s.value, "min_visible": 10}
    db.commit()
    seed = upload(pw, [it(pw, "202.95.99.99.999.001", "9599001")])                      # upload / run ჩანაწერი
    up_id = seed["pool_upload_id"]
    now = dt.datetime.now()
    day = dt.datetime(2026, 11, 17, 12, 0)
    mgr, op2 = pw["mgr"].id, pw["op2"].id

    def pool_row(code, bk, status, qc_id=None, op=None):
        return {"upload_id": up_id, "cadcode": code, "cad_key": G.norm_code(code), "protocol_number": code[-9:],
                "block_key": bk, "zone": bk.split(".")[1], "sector": ".".join(bk.split(".")[1:3]),
                "drawing_date": day, "manager_id": mgr, "record": {"performers": []}, "status": status,
                "qc_item_id": qc_id, "assigned_to_id": op, "assigned_at": now if op else None, "created_at": now}

    # 50 000 მიცემული: 10 000 ბლოკი × 5, op2-ზე, უკვე გავლილი (first_sent_at) — D-3-ით არ იბმება
    for start in range(0, 50000, CHUNK):
        codes = [f"202.94.{(i // 5) // 1000:02d}.{(i // 5) % 1000:03d}.001.{i % 5 + 1:03d}" for i in range(start, start + CHUNK)]
        ids = db.execute(insert(QcItem).returning(QcItem.id, sort_by_parameter_order=True), [
            {"protocol_number": f"8{i:08d}", "cadcode": c, "kind": D.SYSTEMATIC, "state": D.CLOSED,
             "operator_id": op2, "assigned_at": now, "first_sent_at": now} for i, c in zip(range(start, start + CHUNK), codes)
        ]).scalars().all()
        db.execute(insert(DistPoolItem), [pool_row(c, c.rsplit(".", 1)[0], "assigned", q, op2) for c, q in zip(codes, ids)])
    # 10 000 ღია: 2 500 ბლოკი × 3 + 2 500 ცალკეული
    rows = []
    for b in range(2500):
        bk = f"202.93.{b // 1000:02d}.{b % 1000:03d}.001"
        rows += [pool_row(f"{bk}.{k:03d}", bk, "open") for k in range(1, 4)]
        sk = f"202.92.{b // 1000:02d}.{b % 1000:03d}.001"
        rows.append(pool_row(f"{sk}.001", sk, "open"))
    for i in range(0, len(rows), CHUNK):
        db.execute(insert(DistPoolItem), rows[i:i + CHUNK])
    db.commit()
    n_open = len(db.scalars(select(DistPoolItem.id).where(DistPoolItem.status == "open")).all())
    n_given = len(db.scalars(select(DistPoolItem.id).where(DistPoolItem.status == "assigned")).all())
    assert n_open >= 10000 and n_given >= 50000
    db.expire_all()
    if db.get_bind().dialect.name == "postgresql":                   # EXPLAIN ANALYZE — existing_by_code-ის ფილტრი
        from sqlalchemy import text as _t
        db.execute(_t("ANALYZE qc_items")); db.execute(_t("ANALYZE dist_pool_items")); db.commit()
        q = select(QcItem.id).where(G.norm_code_sql(QcItem.cadcode).in_(["202.93000001001.001"]))
        sql = str(q.compile(dialect=db.get_bind().dialect, compile_kwargs={"literal_binds": True}))
        plan = "\n".join(r_[0] for r_ in db.execute(_t("EXPLAIN ANALYZE " + sql)))
        db.rollback()
        _report("T-044 perf EXPLAIN existing_by_code:\n" + plan)
    parts = {"existing_by_code": 0.0, "block_facts": 0.0}
    real_e, real_b = G.existing_by_code, P.block_facts

    def timed(name, fn):
        def w_(*a, **k):
            t = time.perf_counter()
            try:
                return fn(*a, **k)
            finally:
                parts[name] += time.perf_counter() - t
        return w_
    G.existing_by_code, P.block_facts = timed("existing_by_code", real_e), timed("block_facts", real_b)
    try:
        t0 = time.perf_counter()
        r = P.refill(db, pw["op"].id)
        took = time.perf_counter() - t0
    finally:
        G.existing_by_code, P.block_facts = real_e, real_b
    _report(f"T-044 perf: refill {took * 1000:.0f} ms (existing_by_code {parts['existing_by_code'] * 1000:.0f} ms, "
            f"block_facts {parts['block_facts'] * 1000:.0f} ms), given {r['given']}, open {n_open}, assigned {n_given}, "
            f"dialect {db.get_bind().dialect.name}")
    assert r["given"] >= 10 and not r["filling"]
    assert took < 0.3


@PERF
def test_put_pool_5000_within_30s(pw, db):
    from conftest import make_user
    svs = [make_user(db, f"ამზომველი Q{i}", D.SURVEYOR) for i in range(300)]
    db.commit()
    items = [it(pw, f"202.91.{i // 1000:02d}.{(i // 100) % 10:02d}.{i % 100:03d}.001", str(9100000 + i),
                author=svs[i % 300].full_name,
                performers=[perf(svs[i % 300].full_name, f"{i % 300:011d}"), perf(svs[(i + 1) % 300].full_name),
                            perf(svs[(i + 2) % 300].full_name), perf(svs[(i + 3) % 300].full_name)])
             for i in range(5000)]
    b = pbody(items, str(uuid.uuid4()))
    raw = json.dumps(b, ensure_ascii=False).encode("utf-8")
    from app.services import distribution_api as S
    if len(raw) > S.RUN_BODY:                    # ლიმიტზე დიდი — სერვისი პირდაპირ (როგორც T-042-ის გაზომვაში)
        tok, user = db.get(DistApiToken, pw["token_id"]), db.get(User, pw["admin"].id)
        t0 = time.perf_counter()
        key = P.validate_upload(db, b["upload_key"], b, S.canonical_key(b), user)
        status, res = P.put_pool(db, tok, user, b["upload_key"], b, key)
    else:
        t0 = time.perf_counter()
        r = pput(pw, b)
        status, res = r.status_code, r.json()
    took = time.perf_counter() - t0
    _report(f"T-044 perf: PUT /pool 5000 items {took:.2f}s, body {len(raw)} bytes, dialect {db.get_bind().dialect.name}")
    assert status == 201 and res["created"] == 5000
    assert took <= 30


# ── მასშტაბირება (გაზომვა, არა მიღება): 300 მწმ-ის მოთხოვნას ეს ტესტი არ ადასტურებს ─────────────────
SCALES = [(1000, 0), (4000, 5000), (5000, 20000), (10000, 50000)]
REPEATS = 5


def _seed(pw, db, n_open, n_given):
    """n_open ღია (ნახევარი 3-კოდიანი ბლოკი, ნახევარი ცალკეული) + n_given მიცემული (5-კოდიანი ბლოკები op2-ზე, გავლილი)."""
    seed = upload(pw, [it(pw, "202.95.99.99.999.001", "9599001")])
    up_id = seed["pool_upload_id"]
    now, day = dt.datetime.now(), dt.datetime(2026, 11, 17, 12, 0)
    mgr, op2 = pw["mgr"].id, pw["op2"].id

    def row(code, bk, status, qc_id=None, op=None):
        return {"upload_id": up_id, "cadcode": code, "cad_key": G.norm_code(code), "protocol_number": code[-9:],
                "block_key": bk, "zone": bk.split(".")[1], "sector": ".".join(bk.split(".")[1:3]),
                "drawing_date": day, "manager_id": mgr, "record": {"performers": []}, "status": status,
                "qc_item_id": qc_id, "assigned_to_id": op, "assigned_at": now if op else None, "created_at": now}
    for start in range(0, n_given, CHUNK):
        rng = range(start, min(start + CHUNK, n_given))
        codes = [f"202.94.{(i // 5) // 1000:02d}.{(i // 5) % 1000:03d}.001.{i % 5 + 1:03d}" for i in rng]
        ids = db.execute(insert(QcItem).returning(QcItem.id, sort_by_parameter_order=True), [
            {"protocol_number": f"8{i:08d}", "cadcode": c, "kind": D.SYSTEMATIC, "state": D.CLOSED,
             "operator_id": op2, "assigned_at": now, "first_sent_at": now} for i, c in zip(rng, codes)]).scalars().all()
        db.execute(insert(DistPoolItem), [row(c, c.rsplit(".", 1)[0], "assigned", q, op2) for c, q in zip(codes, ids)])
    rows, nb = [], n_open // 4                                     # nb × 3 + nb × 1 = n_open
    for b in range(nb):
        bk = f"202.93.{b // 1000:02d}.{b % 1000:03d}.001"
        rows += [row(f"{bk}.{k:03d}", bk, "open") for k in range(1, 4)]
        sk = f"202.92.{b // 1000:02d}.{b % 1000:03d}.001"
        rows.append(row(f"{sk}.001", sk, "open"))
    for i in range(0, len(rows), CHUNK):
        db.execute(insert(DistPoolItem), rows[i:i + CHUNK])
    db.commit()


@PERF
@pytest.mark.parametrize("n_open,n_given", SCALES, ids=[f"{a}open-{b}given" for a, b in SCALES])
def test_refill_scaling_measure(pw, db, n_open, n_given):
    """გაზომვა: REPEATS-ჯერ refill (ყოველ ჯერზე op-ის მიღებული ოქმები „გავლილად“ ინიშნება, რომ დეფიციტი დაბრუნდეს);
    იბეჭდება median / max. ამტკიცებს მხოლოდ, რომ შევსება მუშაობს — 300 მწმ-ის მოთხოვნას არ ადასტურებს."""
    import statistics
    s = db.get(Setting, P.SETTING_KEY)
    s.value = {**s.value, "min_visible": 10}
    db.commit()
    _seed(pw, db, n_open, n_given)
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text as _t
        db.execute(_t("ANALYZE qc_items")); db.execute(_t("ANALYZE dist_pool_items")); db.commit()
    op, times = pw["op"].id, []
    for _ in range(REPEATS):
        db.expire_all()
        t0 = time.perf_counter()
        r = P.refill(db, op)
        times.append(time.perf_counter() - t0)
        assert r["given"] >= 10 and not r["filling"]
        db.query(QcItem).filter(QcItem.operator_id == op, QcItem.first_sent_at.is_(None)).update(
            {"first_sent_at": dt.datetime.now()}, synchronize_session=False)   # დეფიციტი ბრუნდება
        db.commit()
    ms = sorted(t * 1000 for t in times)
    _report(f"T-044 perf scale: open {n_open} given {n_given}: median {statistics.median(ms):.0f} ms, "
            f"max {ms[-1]:.0f} ms, runs {[round(x) for x in ms]}, dialect {db.get_bind().dialect.name}")
