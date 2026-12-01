# -*- coding: utf-8 -*-
r"""T-053-SCALE-5000 — local PG16 evidence for QCP_POOL_OPEN_MAX 1000 / 2000 / 5000 (synthetic data only).

🔐 Local PostgreSQL `qcp_test*` (localhost) only; the schema is recreated (drop_all / create_all) per profile.
   PIDs are fake (99…), names are "ბენჩ …". Production / real data: never.

    $env:QCP_TEST_DATABASE_URL = "postgresql+psycopg://qcp_app@127.0.0.1:55433/qcp_test_backend_interactive"
    python -I scripts\bench_t053_scale_5000.py --out scale.json                    # 1000, 2000, 5000
    python -I scripts\bench_t053_scale_5000.py --profiles 5000 --out s5000.json   # one profile

Production-like state per profile (same seed): 12 participating operators, 8 managers, 274 surveyors with PIDs
(owners_by_pid at Production scale), ~54 500 background qc_items (existing_by_code at Production scale), pool
settings min_visible 10 / singles 35 %, DB pool 3 + 2 (Production default; nothing is overridden).

Phases (each profile = separate process with QCP_POOL_OPEN_MAX=L):
  A  PUT of exactly L items (v1.4, PIDs) on an empty pool → ms, bytes, SQL; then rolled back (rollback_upload).
  B  fill to L − X (X = min(2000, L/2)) with PUTs of ≤ 2000 items.
  C  contention: PUT of X items while the 12 operators run first_send refills (3 at a time).
  D  D-3: extend ~30 assigned blocks with new items (block owner = current operator).
  E  10 sequential rounds: operators "send" (first_sent_at, D-3 blocks kept), then first_send refill one by one.
  F  10 concurrent rounds: first_send refills 3 at a time + one uploader PUT (≤ 2000) whenever ≥ 200 free.
Per refill: wall ms, logged duration_ms (as Production monitoring), advisory-lock wait, SQL statements, given,
filling (skipped). Seed 53 (+ fixed offsets), so Codex can repeat the run exactly."""
import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import bench_t053_pool_open_max as B  # noqa: E402  (Gen / body / encode / batch — same synthetic generator)

SEED, OPS, MGRS, PID_USERS, QC_BACKGROUND = 53, 12, 8, 274, 54_500
MIN_VISIBLE, REFILL_CONC, ROUNDS, D3_BLOCKS = 10, 3, 10, 30


def stats(xs):
    if not xs:
        return None
    xs = sorted(xs)
    return {"n": len(xs), "median": round(statistics.median(xs), 1),
            "p95": round(xs[max(0, -(-95 * len(xs) // 100) - 1)], 1), "max": round(xs[-1], 1)}


def worker(limit, rounds):
    from fastapi.testclient import TestClient
    from sqlalchemy import event, func, insert, select, update
    from sqlalchemy.engine import make_url

    from app import config
    from app import domain as D
    from app.db import Base, SessionLocal, engine
    from app.main import app
    from app.models import DistPoolItem, DistPoolUpload, QcItem, Setting, User, UserRole
    from app.services import distribution_api as S
    from app.services import distributor_import as imp
    from app.services import pool as P
    from app.services.people import name_key

    u = make_url(config.DATABASE_URL)
    assert u.get_backend_name() == "postgresql" and u.host in ("127.0.0.1", "localhost", "::1") \
        and (u.database or "").startswith("qcp_test"), "bench: only a local qcp_test* PostgreSQL"
    assert P.open_limit() == limit, (P.open_limit(), limit)
    config.DIST_API = config.DIST_POOL = config.DIST_STORE_PID = True
    P._REFILLS = deque(maxlen=1_000_000)

    # ── SQL counters: global (sequential PUT) and per thread (refills) ─────────
    glob = Counter()
    tl = threading.local()

    shape = Counter()                                                            # PUT A: statement shapes

    @event.listens_for(engine, "before_cursor_execute")
    def _count(conn, cursor, statement, *a):
        glob["n"] += 1
        tl.sql = getattr(tl, "sql", 0) + 1
        if glob.get("shape"):
            w = statement.split()
            verb = w[0].upper()
            tbl = next((w[i + 1] for i, x in enumerate(w[:-1]) if x.upper() in ("FROM", "INTO", "UPDATE")), "-")
            shape[f"{verb} {tbl.strip('\"')}"] += 1

    orig_log = P._log_refill

    def _log(db, trigger, t0, lock_wait_ms, given, filling):
        tl.last = ((time.perf_counter() - t0) * 1000, lock_wait_ms, filling)
        return orig_log(db, trigger, t0, lock_wait_ms, given, filling)
    P._log_refill = _log

    # ── state ────────────────────────────────────────────────────────────────
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()

    def mk(name, role, email=None):
        x = User(full_name=name, name_key=name_key(name), email=email)
        x.roles.append(UserRole(role=role))
        db.add(x)
        db.flush()
        return x
    admin = mk("ბენჩ ადმინი", D.ADMIN, "bench-admin@example.com")
    ops = [mk(f"ბენჩ ოპერატორი {i:02d}", D.QC_OPERATOR).id for i in range(OPS)]
    mgrs = [mk(f"ბენჩ მენეჯერი {i:02d}", D.FIELD_MANAGER).id for i in range(MGRS)]
    svs = []
    for i in range(PID_USERS):
        s_ = mk(f"ბენჩ ამზომველი {i:03d}", D.SURVEYOR)
        s_.personal_id = f"99{i:09d}"
        svs.append((s_.full_name, s_.personal_id))
    imp.save_participants(db, ops, mgrs)
    db.add(Setting(key=P.SETTING_KEY, value={"min_visible": MIN_VISIBLE, "singles_ratio_pct": 35,
                                              "default_coverage_pct": 100}))
    db.commit()
    rng = random.Random(SEED)
    for i in range(0, QC_BACKGROUND, 5000):                                     # Production-scale qc_items
        db.execute(insert(QcItem), [{"protocol_number": str(50_000_000 + j), "cadcode": f"3{j % 89 + 10:02d}.{j // 89 % 100:02d}."
                                     f"{j // 8900 % 100:02d}.{j % 97:02d}.{j % 1000:03d}.{j % 997:03d}",
                                     "kind": D.SYSTEMATIC, "state": rng.choice([D.PENDING, D.ARCHIVED])}
                                    for j in range(i, min(QC_BACKGROUND, i + 5000))])
    db.commit()
    _, secret = S.issue_token(db, f"bench-{limit}", admin)
    db.commit()
    hdr = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    client = TestClient(app)
    puts, refills = [], []

    def open_n():
        n = db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.status == "open")) or 0
        db.commit()
        return n

    def put(b, phase, c=client):
        raw = B.encode(b)
        g0, t = glob["n"], time.perf_counter()
        r = c.put(f"{S.BASE}/pool/{b['upload_key']}", content=raw, headers={**hdr, "Idempotency-Key": S.canonical_key(b)})
        rec = {"phase": phase, "status": r.status_code, "items": len(b["items"]), "bytes": len(raw),
               "ms": round((time.perf_counter() - t) * 1000, 1), "sql": glob["n"] - g0 if phase in ("A", "B") else None}
        if r.status_code >= 400:
            rec["error"] = (r.json() or {}).get("error") if r.headers.get("content-type", "").startswith("application/json") else "x"
        puts.append(rec)
        return r

    def refill_one(op, phase):
        tl.sql, tl.last = 0, None
        t = time.perf_counter()
        with SessionLocal() as s:
            r = P.refill(s, op, trigger="first_send", wait_s=2.0)
        dur, lw, filling = tl.last or (None, None, None)
        rec = {"phase": phase, "ms": round((time.perf_counter() - t) * 1000, 1),
               "dur": round(dur, 1) if dur is not None else None, "lock_wait": round(lw, 1) if lw is not None else None,
               "sql": tl.sql, "given": r["given"], "filling": r["filling"]}
        refills.append(rec)
        return rec

    gen = B.Gen(SEED, mgrs, svs)
    pend = []
    X = min(2000, limit // 2)
    res = {"limit": limit, "commit": os.environ.get("BENCH_SHA"), "seed": SEED, "ops": OPS, "pid_users": PID_USERS,
           "qc_background": QC_BACKGROUND, "db_pool": f"{engine.pool.size()}+{engine.pool._max_overflow}"}

    # A — single PUT of exactly L items, then rollback
    items, _ = B.batch(gen, limit, pend)
    glob["shape"] = 1
    r = put(B.body(items), "A")
    glob["shape"] = 0
    res["put_A_sql_shapes"] = dict(shape.most_common(12))
    assert r.status_code == 201, r.text[:300]
    P.rollback_upload(db, r.json()["pool_upload_id"], db.get(User, admin.id))
    db.commit()
    # B — fill to L − X with ≤ 2000-item PUTs
    while open_n() < limit - X:
        items, _ = B.batch(gen, min(2000, limit - X - open_n()), pend)
        assert put(B.body(items), "B").status_code == 201
    # C — PUT X while 12 first_send refills run (3 at a time)
    items, _ = B.batch(gen, X, pend)
    bigC = B.body(items)
    th = threading.Thread(target=lambda: put(bigC, "C", TestClient(app)))
    th.start()
    time.sleep(0.2)
    with ThreadPoolExecutor(REFILL_CONC) as ex:
        list(ex.map(lambda op: refill_one(op, "C"), ops))
    th.join()
    res["after_C_open"] = open_n()
    # D — D-3: extend assigned blocks with new items (owner = current operator)
    d3_blocks = [bk for (bk,) in db.execute(select(DistPoolItem.block_key).where(DistPoolItem.status == "assigned")
                                            .group_by(DistPoolItem.block_key).order_by(DistPoolItem.block_key)
                                            .limit(D3_BLOCKS))]
    db.commit()
    ext, proto = [], 150_000_000
    for k, bk in enumerate(d3_blocks):
        tmpl = gen.block(size=1)[0]
        for j in range(1 + k % 2):
            proto += 1
            ext.append({**tmpl, "cadcode": f"{bk}.{900 + j:03d}", "protocol_number": str(proto),
                        "protocol_numbers": [str(proto)], "protocol_count": 1})
    room = limit - open_n()
    if ext and room >= len(ext):
        assert put(B.body(ext), "D").status_code == 201
    res["d3_blocks"] = len(d3_blocks) if ext and room >= len(ext) else 0

    def consume():                                     # operators send; one pending item per D-3 block keeps the owner
        with SessionLocal() as s:
            keep = select(func.min(QcItem.id)).where(QcItem.block_key.in_(d3_blocks or ["-"]), QcItem.first_sent_at.is_(None),
                                                     QcItem.state == D.PENDING).group_by(QcItem.block_key, QcItem.operator_id)
            s.execute(update(QcItem).where(QcItem.operator_id.in_(ops), QcItem.first_sent_at.is_(None),
                                           QcItem.state == D.PENDING, QcItem.id.not_in(keep))
                      .values(first_sent_at=func.now()))
            s.commit()
    # E — sequential first_send rounds
    for _ in range(rounds):
        consume()
        for op in ops:
            refill_one(op, "E")
    # F — concurrent rounds + uploader
    stop = threading.Event()

    def uploader():
        c, g, pd = TestClient(app), B.Gen(SEED + 100 + limit, mgrs, svs, blk0=100_000), []
        while not stop.is_set():
            cap = c.get(f"{S.BASE}/pool/capacity", headers=hdr).json()
            avail = cap["open_limit"] - cap["open_count"]
            if avail >= 200:
                its, _ = B.batch(g, min(avail, 2000), pd)
                put(B.body(its), "F", c)
            else:
                time.sleep(0.2)
    up = threading.Thread(target=uploader, daemon=True)
    up.start()
    for _ in range(rounds):
        consume()
        with ThreadPoolExecutor(REFILL_CONC) as ex:
            list(ex.map(lambda op: refill_one(op, "F"), ops))
    stop.set()
    up.join(120)

    def summarize(ph):
        rs = [x for x in refills if x["phase"] == ph]
        locked = [x for x in rs if not x["filling"] and x["dur"] is not None]          # took the lock
        return {"n": len(rs), "locked": len(locked), "fast_no_lock": sum(1 for x in rs if x["dur"] is None),
                "skipped": sum(1 for x in rs if x["filling"]), "given": sum(x["given"] for x in rs),
                "dur_ms": stats([x["dur"] for x in locked if x["dur"] is not None]),
                "wall_ms": stats([x["ms"] for x in rs]), "lock_wait_ms": stats([x["lock_wait"] for x in locked]),
                "sql": stats([x["sql"] for x in locked if x["given"]]), "sql_no_give": stats([x["sql"] for x in locked if not x["given"]])}
    res["refill"] = {ph: summarize(ph) for ph in ("C", "E", "F")}
    res["puts"] = {ph: {"n": len(v), "statuses": dict(Counter(p["status"] for p in v)), "ms": stats([p["ms"] for p in v]),
                        "items": stats([p["items"] for p in v]), "bytes": stats([p["bytes"] for p in v]),
                        "sql": stats([p["sql"] for p in v if p["sql"] is not None])}
                   for ph in ("A", "B", "C", "D", "F") for v in [[p for p in puts if p["phase"] == ph]] if v}
    res["final"] = {"open": open_n(), "removed": db.scalar(select(func.count()).select_from(DistPoolItem)
                                                           .where(DistPoolItem.status == "removed")),
                    "uploads": db.scalar(select(func.count()).select_from(DistPoolUpload))}
    db.close()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", type=int)
    ap.add_argument("--profiles", default="1000,2000,5000")
    ap.add_argument("--rounds", type=int, default=ROUNDS)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.worker:
        Path(a.out).write_text(json.dumps(worker(a.worker, a.rounds), ensure_ascii=False, default=str, indent=1),
                               encoding="utf-8")
        return 0
    from sqlalchemy.engine import make_url
    url = os.environ.get("QCP_TEST_DATABASE_URL", "")
    u = make_url(url)
    if not (u.get_backend_name() == "postgresql" and u.host in ("127.0.0.1", "localhost", "::1")
            and (u.database or "").startswith("qcp_test")):
        sys.exit("QCP_TEST_DATABASE_URL must be a local qcp_test* PostgreSQL")
    sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    base = {k: v for k, v in os.environ.items() if not k.startswith("QCP_")}
    base.update({"QCP_DATABASE_URL": url, "QCP_DATABASE_EXPECT": u.database, "QCP_DIST_API": "1", "QCP_DIST_POOL": "1",
                 "QCP_SESSION_SECRET": "bench-only-session-secret-" + "0" * 32, "BENCH_SHA": sha,
                 "QCP_DATA_DIR": str(Path(a.out).resolve().parent / "bench-data")})
    out = {"commit": sha, "command": " ".join(["python", "-I", "scripts/bench_t053_scale_5000.py"] + sys.argv[1:]),
           "profiles": {}}
    for limit in [int(x) for x in a.profiles.split(",")]:
        tmp = Path(a.out).with_suffix(f".{limit}.json")
        t = time.perf_counter()
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--worker", str(limit), "--rounds",
                            str(a.rounds), "--out", str(tmp)], env={**base, "QCP_POOL_OPEN_MAX": str(limit)},
                           capture_output=True, text=True, timeout=7200)
        print(f"profile {limit}: exit={r.returncode} {time.perf_counter() - t:.0f}s", flush=True)
        if r.returncode != 0:
            print(r.stderr[-3000:])
            return 1
        out["profiles"][str(limit)] = json.loads(tmp.read_text(encoding="utf-8"))
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print("written", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
