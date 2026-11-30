# -*- coding: utf-8 -*-
r"""T-053 — QCP_POOL_OPEN_MAX: 2000 / 3000 / 5000 პროფილების ლოკალური გაზომვა (მხოლოდ სინთეზური მონაცემი).

🔐 მხოლოდ ლოკალური PostgreSQL `qcp_test*` (localhost). სქემას თავიდან ქმნის (drop_all / create_all) — Production-ზე
   და რეალურ ბაზაზე უარს ამბობს. PID-ები გამოგონილია (99…), სახელები — „ბენჩ …“.

    $env:QCP_TEST_DATABASE_URL = "postgresql+psycopg://qcp_app@127.0.0.1:55433/qcp_test_backend_interactive"
    python -I scripts\bench_t053_pool_open_max.py --out bench.json            # ყველა პროფილი + შემცირება + payload
    python -I scripts\bench_t053_pool_open_max.py --worker 3000 --out p.json  # ერთი პროფილი (იმავე პროცესში ENV)

თითო პროფილი — ცალკე პროცესი QCP_POOL_OPEN_MAX=<L>-ით, ერთი და იგივე seed / საწყისი მდგომარეობა:
  1) აუზის შევსება ზუსტად L-მდე v1.4 PUT-ებით (≤5000 ელემენტი, ≤24 MiB, მხოლოდ მთელი ბლოკები);
  2) over-cap PUT → 409 + ატომურობა; 3) უკვე მიღებულის replay → 200, იგივე პასუხი;
  4) refill: თანმიმდევრული (კონკურენციის გარეშე) + პარალელური რაუნდები (20 ოპერატორი) ერთდროული PUT-ით;
  5) (--keep) შემცირებული ლიმიტი არსებულ მარაგზე: არაფერი იშლება, PUT → 409, refill გრძელდება."""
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
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

SEED = 53
OPS, MGRS, SURVEYORS = 20, 8, 200
MIN_VISIBLE = 10
REFILL_CONC = 3                                                                              # ერთდროული refill (pool-ის ზღვარი)
RUN_MAX, RUN_BODY = 5000, 24 * 1024 * 1024
SIZES = [((1, 1), 35), ((2, 5), 25), ((6, 20), 25), ((21, 60), 12), ((61, 150), 3)]          # ბლოკის ზომა, წონა
NUMS = [((1, 3), 70), ((4, 20), 25), ((21, 120), 5)]                                         # protocol_numbers / კოდი


def _pick(rng, table):
    (lo, hi), = rng.choices([r for r, _ in table], weights=[w for _, w in table])
    return rng.randint(lo, hi)


class Gen:
    """დეტერმინისტული სინთეზური ბლოკები: უნიკალური კოდი / ოქმი, v1.4 სრული protocol_numbers, 1–3 შემსრულებელი PID-ით."""

    def __init__(self, seed, mgr_ids, surveyors, nums_table=NUMS, blk0=0):
        self.rng = random.Random(seed)
        self.mgr_ids, self.surveyors, self.nums_table = mgr_ids, surveyors, nums_table
        self.blk = blk0                                     # გენერატორებს შორის კოდი / ოქმი არ ემთხვევა
        self.proto = 1_000_000 + blk0 * 200                 # ბლოკი ≤ 150 ოქმი
        self.extra = 20_000_000

    def block(self, size=None):
        self.blk += 1
        n = self.blk
        base = f"2{n % 90 + 10:02d}.{n // 90 % 100:02d}.{n // 9000 % 100:02d}.{n % 97:02d}.{n % 1000:03d}"
        size = size or _pick(self.rng, SIZES)
        mgr = self.rng.choice(self.mgr_ids)
        out = []
        for i in range(1, size + 1):
            self.proto += 1
            own = str(self.proto)
            k = _pick(self.rng, self.nums_table)
            nums = {int(own): own}
            while len(nums) < k:
                self.extra += self.rng.randint(1, 7)
                v = self.extra
                nums[v] = (f"0{v}" if self.rng.random() < 0.05 else str(v))                 # წამყვანი ნული — ზოგიერთზე
            pn = [nums[v] for v in sorted(nums)]
            perf = self.rng.sample(self.surveyors, self.rng.randint(1, 3))
            out.append({"cadcode": f"{base}.{i:03d}", "protocol_number": own, "block_key": None,
                        "drawing_created_at": "2026-11-17T10:15:00+04:00",
                        "protocol_created_at": "2026-11-17T10:02:00+04:00",
                        "field_status": "დასრულებულია საველე წარმოება", "protocol_count": len(pn),
                        "drawing_author": perf[0][0], "protocol_author": perf[0][0], "manager_id": mgr,
                        "performers": [{"name": nm, "personal_id": pid, "role": "field_executor"} for nm, pid in perf],
                        "protocol_numbers": pn})
        return out


def body(items, uk=None):
    return {"schema": "qc.distribution.pool.v1.4", "upload_key": uk or str(uuid.uuid4()),
            "decided_by": "bench-admin@example.com", "decided_at": "2026-11-25T12:30:00+04:00",
            "source": {"system": "REGFIELDALL", "snapshot": "REGFIELDALL_bench.gdb",
                       "snapshot_at": "2026-11-25T01:00:00+04:00", "rule": "first_protocol.v3"},
            "params": {"ranges": [["2026-11-17", "2026-11-18"]]}, "items": items}


def encode(b, ascii_=False):
    return json.dumps(b, ensure_ascii=ascii_).encode("utf-8")


def batch(gen, limit_items, pending):
    """მთელი ბლოკები ≤ limit_items და ≤ RUN_BODY. pending — წინა ზედმეტი ბლოკი (რიგში რჩება)."""
    items, blocks = [], 0
    while True:
        blk = pending.pop() if pending else gen.block()
        if len(items) + len(blk) > limit_items:
            room = limit_items - len(items)
            if room <= 0:
                pending.append(blk)
                break
            pending.append(blk)
            blk = gen.block(size=min(room, 150))                                             # ზუსტად შესავსებად
        trial = items + blk
        if len(encode(body(trial))) > RUN_BODY:
            pending.append(blk)
            break
        items, blocks = trial, blocks + 1
        if len(items) >= limit_items:
            break
    return items, blocks


def stats(xs):
    if not xs:
        return None
    xs = sorted(xs)
    return {"n": len(xs), "median": round(statistics.median(xs), 1), "p95": round(xs[max(0, -(-95 * len(xs) // 100) - 1)], 1),
            "max": round(xs[-1], 1)}


# ── worker: ერთი პროფილი ერთ პროცესში ──────────────────────────────────────────
def worker(limit, keep, rounds):
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select, update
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
    assert P.open_limit() == limit == config.POOL_OPEN_MAX, (P.open_limit(), limit)
    config.DIST_API = config.DIST_POOL = True
    config.DIST_STORE_PID = True
    P._REFILLS = deque(maxlen=1_000_000)                                                      # ყველა refill (არა ბოლო 200)

    if not keep:
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    db = SessionLocal()
    rng = random.Random(SEED)

    def mk(name, role, email=None):
        x = User(full_name=name, name_key=name_key(name), email=email)
        x.roles.append(UserRole(role=role))
        db.add(x)
        db.flush()
        return x

    if not keep:
        admin = mk("ბენჩ ადმინი", D.ADMIN, "bench-admin@example.com")
        ops = [mk(f"ბენჩ ოპერატორი {i:02d}", D.QC_OPERATOR) for i in range(OPS)]
        mgrs = [mk(f"ბენჩ მენეჯერი {i:02d}", D.FIELD_MANAGER) for i in range(MGRS)]
        svs = []
        for i in range(SURVEYORS):
            s_ = mk(f"ბენჩ ამზომველი {i:03d}", D.SURVEYOR)
            s_.personal_id = f"99{i:09d}"                                                    # გამოგონილი
            svs.append(s_)
        imp.save_participants(db, [o.id for o in ops], [m.id for m in mgrs])
        db.add(Setting(key=P.SETTING_KEY, value={"min_visible": MIN_VISIBLE, "singles_ratio_pct": 35,
                                                  "default_coverage_pct": 100}))
        db.commit()
    admin = db.scalar(select(User).where(User.email == "bench-admin@example.com"))
    ops = [x.id for x in db.scalars(select(User).where(User.full_name.like("ბენჩ ოპერატორი%")).order_by(User.id))]
    mgr_ids = [x.id for x in db.scalars(select(User).where(User.full_name.like("ბენჩ მენეჯერი%")).order_by(User.id))]
    svs = [(x.full_name, x.personal_id) for x in
           db.scalars(select(User).where(User.full_name.like("ბენჩ ამზომველი%")).order_by(User.id))]
    _, secret = S.issue_token(db, f"bench-{limit}-{uuid.uuid4().hex[:6]}", admin)
    db.commit()
    gen = Gen(SEED + (7 if keep else 0), mgr_ids, svs, blk0=200_000 if keep else 0)
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    puts, pending = [], []

    def open_n():
        n = db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.status == "open")) or 0
        db.commit()                                                                          # კავშირი pool-ს უბრუნდება
        return n

    def put(b, phase, c=client):
        raw = encode(b)
        t = time.perf_counter()
        r = c.put(f"{S.BASE}/pool/{b['upload_key']}", content=raw,
                  headers={**hdr, "Idempotency-Key": S.canonical_key(b)})
        ms = (time.perf_counter() - t) * 1000
        rec = {"phase": phase, "status": r.status_code, "items": len(b["items"]), "bytes": len(raw), "ms": round(ms, 1)}
        if r.status_code >= 400:
            try:
                rec["error"] = r.json().get("error") or r.json().get("reason")
            except Exception:  # noqa: BLE001
                rec["error"] = r.text[:80]
        puts.append(rec)
        return r

    def capacity():
        return client.get(f"{S.BASE}/pool/capacity", headers=hdr).json()

    res = {"limit": limit, "keep": keep, "commit": os.environ.get("BENCH_SHA")}
    if keep:                                                                                 # 5) შემცირებული ლიმიტი
        tot0 = db.scalar(select(func.count()).select_from(DistPoolItem))
        cap = capacity()
        items, _ = batch(gen, 3, pending)
        r = put(body(items), "lower_overcap")
        res["lower"] = {"capacity": cap, "overcap_status": r.status_code, "overcap_error": puts[-1].get("error"),
                        "open_before": cap["open_count"], "items_total_before": tot0}
    else:                                                                                    # 1) შევსება ზუსტად L-მდე
        t_fill = time.perf_counter()
        while True:
            avail = limit - open_n()
            if avail <= 0:
                break
            items, nb = batch(gen, min(avail, RUN_MAX), pending)
            r = put(body(items), "fill")
            assert r.status_code == 201, (r.status_code, r.text[:300])
            puts[-1]["blocks"] = nb
        res["fill"] = {"seconds": round(time.perf_counter() - t_fill, 1), "open": open_n(), "capacity": capacity()}
        last_ok = next(p for p in reversed(puts) if p["status"] == 201)
        # 2) over-cap → 409, ატომური
        up0 = db.scalar(select(func.count()).select_from(DistPoolUpload))
        items, _ = batch(gen, 3, pending)
        r = put(body(items), "overcap")
        res["overcap"] = {"status": r.status_code, "error": puts[-1].get("error"),
                          "open_unchanged": open_n() == limit,
                          "uploads_unchanged": db.scalar(select(func.count()).select_from(DistPoolUpload)) == up0}
        # 3) replay — უკვე მიღებული (იგივე bytes / key) → 200, იგივე პასუხი
        last_body = json.loads(_LAST["raw"]) if _LAST.get("raw") else None
        del last_ok
        if last_body is not None:
            first = _LAST["resp"]
            r = put(last_body, "replay")
            res["replay"] = {"status": r.status_code, "same_response": r.json() == first, "open_unchanged": open_n() == limit}

    # 4) refill — თანმიმდევრული (კონკურენციის გარეშე), შემდეგ პარალელური რაუნდები + ერთდროული PUT
    def consume():
        with SessionLocal() as s:
            s.execute(update(QcItem).where(QcItem.operator_id.in_(ops), QcItem.first_sent_at.is_(None),
                                           QcItem.state == D.PENDING).values(first_sent_at=func.now()))
            s.commit()

    def refill_one(op, trigger):
        with SessionLocal() as s:
            t = time.perf_counter()
            r = P.refill(s, op, trigger=trigger, wait_s=2.0)
            return (time.perf_counter() - t) * 1000, r

    seq = []
    for op in ops:
        ms, r = refill_one(op, "page_open")
        seq.append({"ms": ms, "given": r["given"], "filling": r["filling"]})
    res["refill_seq"] = {"wall_ms": stats([x["ms"] for x in seq]), "given": sum(x["given"] for x in seq),
                         "skipped": sum(1 for x in seq if x["filling"]), "open_after": open_n()}

    par, open_trace, put_stop = [], [], threading.Event()

    def uploader():                                                                          # ერთდროული PUT: აუზს ავსებს
        c = TestClient(app)
        g = Gen(SEED + 100 + limit, mgr_ids, svs, blk0=(600_000 if keep else 100_000))
        pend = []
        while not put_stop.is_set():
            cap = c.get(f"{S.BASE}/pool/capacity", headers=hdr).json()                       # ერთი მოკლე კავშირი
            avail = cap["open_limit"] - cap["open_count"]
            if avail >= 200:
                items, _ = batch(g, min(avail, 2000), pend)
                put(body(items), "parallel", c)
            else:
                time.sleep(0.2)

    # Production-ის pool: QCP_DB_POOL_SIZE 3 + overflow 2 = 5 კავშირი → 3 ერთდროული refill + 1 PUT + 1 (consume / მთავარი)
    from concurrent.futures import ThreadPoolExecutor
    th_up = threading.Thread(target=uploader, daemon=True)
    th_up.start()
    for rd in range(rounds):
        consume()
        with ThreadPoolExecutor(REFILL_CONC) as ex:
            out = list(ex.map(lambda op: refill_one(op, "poll"), ops))
        par += [{"ms": ms, "given": r["given"], "filling": r["filling"], "round": rd} for ms, r in out]
        open_trace.append(open_n())
    put_stop.set()
    th_up.join(timeout=120)

    recs = list(P._REFILLS)                                                                  # (ts, trig, dur, lock_wait, filling, open, assigned)
    locked = [r for r in recs if not r[4]]
    res["refill_par"] = {"rounds": rounds, "ops": len(ops), "wall_ms": stats([x["ms"] for x in par]),
                         "given": sum(x["given"] for x in par), "skipped": sum(1 for x in par if x["filling"]),
                         "open_trace": open_trace}
    res["refill_logged"] = {"duration_ms": stats([r[2] for r in locked]), "lock_wait_ms": stats([r[3] for r in locked]),
                            "hold_ms": stats([r[2] - r[3] for r in locked]),
                            "seq_duration_ms": stats([r[2] for r in locked[:len(ops)]]),
                            "skipped_filling": sum(1 for r in recs if r[4]), "n": len(recs),
                            "within_limits": None}
    d = res["refill_logged"]["duration_ms"]
    if d:
        res["refill_logged"]["within_limits"] = d["median"] <= 1500 and d["max"] <= 3000
    res["puts"] = puts
    res["put_summary"] = {ph: {"n": len(v), "statuses": sorted({p["status"] for p in v}),
                               "ms": stats([p["ms"] for p in v]), "items": stats([p["items"] for p in v]),
                               "bytes": stats([p["bytes"] for p in v])}
                          for ph in sorted({p["phase"] for p in puts})
                          for v in [[p for p in puts if p["phase"] == ph]]}
    res["busy_503"] = sum(1 for p in puts if p["status"] == 503)
    res["final"] = {"open": open_n(), "capacity": capacity(),
                    "removed": db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.status == "removed")),
                    "items_total": db.scalar(select(func.count()).select_from(DistPoolItem))}
    if keep:
        res["lower"]["items_total_after"] = res["final"]["items_total"]
        res["lower"]["nothing_deleted"] = res["final"]["items_total"] >= res["lower"]["items_total_before"]
    db.close()
    return res


_LAST = {}


def _track_last():
    """replay-სთვის: ბოლო 201-ის ზუსტი bytes და პასუხი (worker-ის put-ის გარეთ, monkeypatch-ის გარეშე)."""
    from fastapi.testclient import TestClient
    orig = TestClient.put

    def put(self, url, *a, **kw):
        r = orig(self, url, *a, **kw)
        if r.status_code == 201 and "/pool/" in url and threading.current_thread() is threading.main_thread():
            _LAST["raw"], _LAST["resp"] = kw.get("content"), r.json()
        return r
    TestClient.put = put


# ── payload: 5000 რეალისტური ელემენტი და 24 MiB ─────────────────────────────────
def payload_analysis():
    out = {}
    svs = [(f"ბენჩ ამზომველი {i:03d}", f"99{i:09d}") for i in range(SURVEYORS)]
    for label, table in (("representative", NUMS), ("heavy_avg~60", [((20, 100), 100)]),
                         ("very_heavy_avg~300", [((200, 400), 100)])):
        g = Gen(SEED, [1, 2, 3], svs, nums_table=table)
        items = []
        while len(items) < RUN_MAX:
            blk = g.block()
            items += blk[:RUN_MAX - len(items)]
        utf8, ascii_ = len(encode(body(items))), len(encode(body(items), True))
        fit = None
        if max(utf8, ascii_) > RUN_BODY:
            g2, n, acc = Gen(SEED, [1, 2, 3], svs, nums_table=table), 0, []
            while True:
                blk = g2.block()
                if len(encode(body(acc + blk), True)) > RUN_BODY:
                    break
                acc += blk
            fit = len(acc)
        out[label] = {"items": len(items), "bytes_utf8": utf8, "bytes_ascii_escaped": ascii_,
                      "fits_24MiB_utf8": utf8 <= RUN_BODY, "fits_24MiB_ascii": ascii_ <= RUN_BODY,
                      "whole_block_items_that_fit_ascii": fit,
                      "avg_protocol_numbers": round(sum(len(x["protocol_numbers"]) for x in items) / len(items), 1)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", type=int)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.worker:
        _track_last()
        Path(a.out).write_text(json.dumps(worker(a.worker, a.keep, a.rounds), ensure_ascii=False, default=str, indent=1),
                               encoding="utf-8")
        return 0
    url = os.environ.get("QCP_TEST_DATABASE_URL", "")
    from sqlalchemy.engine import make_url
    u = make_url(url)
    if not (u.get_backend_name() == "postgresql" and u.host in ("127.0.0.1", "localhost", "::1")
            and (u.database or "").startswith("qcp_test")):
        sys.exit("QCP_TEST_DATABASE_URL must be a local qcp_test* PostgreSQL")
    sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    base = {k: v for k, v in os.environ.items() if not k.startswith("QCP_")}
    base.update({"QCP_DATABASE_URL": url, "QCP_DATABASE_EXPECT": u.database, "QCP_DIST_API": "1", "QCP_DIST_POOL": "1",
                 "QCP_SESSION_SECRET": "bench-only-session-secret-" + "0" * 32, "BENCH_SHA": sha,
                 "QCP_DATA_DIR": str(Path(a.out).resolve().parent / "bench-data")})
    results = {"commit": sha, "profiles": {}, "payload": payload_analysis()}
    for limit, keep in ((2000, False), (3000, False), (5000, False), (2000, True)):
        tmp = Path(a.out).with_suffix(f".{limit}{'-lower' if keep else ''}.json")
        env = {**base, "QCP_POOL_OPEN_MAX": str(limit)}
        cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--worker", str(limit), "--rounds", str(a.rounds),
               "--out", str(tmp)] + (["--keep"] if keep else [])
        t = time.perf_counter()
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=3600)
        print(f"profile {limit}{' lower' if keep else ''}: exit={r.returncode} {time.perf_counter() - t:.0f}s", flush=True)
        if r.returncode != 0:
            print(r.stderr[-3000:])
            return 1
        results["profiles"][f"{limit}{'-lower' if keep else ''}"] = json.loads(tmp.read_text(encoding="utf-8"))
    Path(a.out).write_text(json.dumps(results, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print("written", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
