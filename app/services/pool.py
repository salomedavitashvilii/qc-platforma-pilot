# -*- coding: utf-8 -*-
"""T-044 — განაწილების აუზი (კონტრაქტი: docs/api/distribution-pool-v1.3.md, v1.3.2 + ლუკას საბოლოო დაზუსტებები).

🔐 ყველა ჩაწერა (ატვირთვა, შევსება, მიცემა, დაბრუნება, გაუქმება, refill-all) — საერთო საკეტი 420042 (cad_guard), პირველ
   ნაბიჯად; PID — მხოლოდ T-045-ის პაკეტებით (pid_store, ღია ტექსტი), არასოდეს record / response / audit / events / ლოგში.
P1-2 დაბრუნება: PID-ის კოპირება → qc_item_id FK-ის გათავისუფლება → QC ოქმის წაშლა, ერთ ჩაკეტილ ტრანზაქციაში.
P1-3 View As — ავტომატური განაწილება არა (გამომძახებელი ამოწმებს ctx.viewer-ს; POST-ები ცენტრალურად იბლოკება).
P1-4 give → GiveResult(given, removed); credit / need / coverage — რეალური შედეგით.
P1-5 block_key — სერვერის canonical; შეუსაბამობა → 422 block_key_mismatch."""
import datetime as dt
import logging
import math
import random
import statistics
import threading
import time
from collections import Counter, defaultdict, deque, namedtuple

from sqlalchemy import case, delete, func, insert, inspect, select

from .. import config
from .. import domain as D
from ..db import engine
from ..models import (AuditLog, CadProtocolCount, DistApiRun, DistOperatorState, DistPoolItem, DistPoolMission,
                      DistPoolPid, DistPoolRule, DistPoolUpload, DistributionRun, ItemPerson, ItemPersonPid,
                      Presence, QcEvent, QcItem, Setting, User)
from . import cad_guard as G
from . import distribution_api as S
from . import pid_store
from .distribution import algo
from .people import clean_name, name_key

log = logging.getLogger("qcp.pool")
TRIGGERS = ("page_open", "first_send", "poll", "admin")


def _log_refill(db, trigger, t0, lock_wait_ms, given, filling):
    """🔐 პილოტის მონიტორინგი (Render-ის ლოგი, WARNING — როგორც qcp.perf): ერთი ხაზი თითო refill-ზე (საკეტის აღების
    ცდით). მხოლოდ რიცხვები და trigger — PID, საკადასტრო კოდი, სახელი, ID არასოდეს. შეცდომა ლოგირებისას refill-ს არ აგდებს."""
    duration_ms = (time.perf_counter() - t0) * 1000
    try:
        counts = dict(db.execute(select(DistPoolItem.status, func.count()).where(
            DistPoolItem.status.in_(("open", "assigned"))).group_by(DistPoolItem.status)).all())
        counts = {k: counts.get(k, 0) for k in ("open", "assigned")}       # ჯგუფი არ არის → 0
    except Exception:  # noqa: BLE001
        db.rollback()
        counts = {}                                                       # დათვლა ვერ მოხერხდა → "?"
    trig = trigger if trigger in TRIGGERS else "other"
    log.warning("pool refill trigger=%s duration_ms=%.0f lock_wait_ms=%.0f open_count=%s assigned_count=%s given=%d "
                "filling=%s", trig, duration_ms, lock_wait_ms,
                counts.get("open", "?"), counts.get("assigned", "?"), given, str(bool(filling)).lower())
    try:
        with _REFILL_LOCK:
            _REFILLS.append((dt.datetime.now(dt.timezone.utc), trig, float(duration_ms), float(lock_wait_ms),
                             bool(filling), counts.get("open"), counts.get("assigned")))
    except Exception:  # noqa: BLE001
        pass


# T-046-MON — ბოლო N refill მეხსიერებაში (worker-ზე ცალკე, restart-ზე იშლება; migration არა).
# 🔐 მხოლოდ: ts, trigger, duration_ms, lock_wait_ms, filling, open_count, assigned_count.
REFILL_BUFFER_N = 200
REFILL_LIMITS = {"open_max": config.POOL_OPEN_MAX, "median_ms": 1500, "max_ms": 3000}   # open_max — QCP_POOL_OPEN_MAX
_REFILLS = deque(maxlen=REFILL_BUFFER_N)
_REFILL_LOCK = threading.Lock()


def _pct(xs, p):
    """nearest-rank პროცენტილი (დალაგებულ სიაზე)."""
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


def _agg(xs):
    xs = sorted(xs)
    return {"median": round(statistics.median(xs), 1), "p95": round(_pct(xs, 95), 1), "max": round(xs[-1], 1)}


# ── T-053 P1: აუზის მოცულობა — Hosted ავტორიტეტული წყარო ─────────────────────────────────
# ერთი რიცხვი: ჩვენება (refill_stats / ადმინის ბლოკი), Desktop-ის GET capacity და ატვირთვის admission (put_pool).
# admission cap: ახალი ატვირთვა უარყოფილია, თუ open + incoming > limit. return_operator / refill არ იბლოკება
# (დაბრუნებამ შეიძლება ზღვარს გადააჭარბოს — ჩანს open_count > open_limit-ით; ახალი ატვირთვები მაშინ ელოდება).
CAPACITY_VERSION = 1                                         # T-053 API კონტრაქტი v1 (Codex Lead)
_REJECTS = {"pool_full": 0, "last_at": None}                 # 🔐 მხოლოდ რაოდენობა და დრო (worker-ზე, restart-ზე იშლება)


def open_limit() -> int:
    return int(REFILL_LIMITS["open_max"])


def open_count(db) -> int:
    return db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.status == "open")) or 0


def capacity(db) -> dict:
    """Desktop-ის პროგნოზი (ადგილს არ ჯავშნის): ლიმიტი, ღია, თავისუფალი, მოთხოვნის ტექნიკური ზღვრები."""
    lim, n = open_limit(), open_count(db)
    from . import protocol_meta as PM                    # T-058: ჩაწერის ვერსიები (Codex-ის შეთანხმებული ფორმა)
    return {"capacity_version": CAPACITY_VERSION, "open_limit": lim, "open_count": n, "available": max(0, lim - n),
            "max_items": S.RUN_MAX, "max_body_bytes": S.RUN_BODY, "write_versions": PM.write_versions(db)}


def _admission(db, incoming: int):
    """საკეტის ქვეშ (put_pool, replay-ის შემდეგ): open + incoming > limit → 409 pool_full, ჩაწერის გარეშე."""
    lim, n = open_limit(), open_count(db)
    if n + incoming > lim:
        with _REFILL_LOCK:
            _REJECTS["pool_full"] += 1
            _REJECTS["last_at"] = dt.datetime.now(dt.timezone.utc)
        log.warning("pool upload rejected reason=pool_full open_count=%d open_limit=%d requested=%d", n, lim, incoming)
        raise S.ApiError(409, {"error": "pool_full", "capacity_version": CAPACITY_VERSION, "open_limit": lim,
                               "open_count": n, "available": max(0, lim - n), "requested_items": incoming})


def refill_stats(db=None):
    """ბოლო N refill-ის აგრეგატი ადმინის მონიტორინგისთვის; ჩანაწერი არ არის → None. ბაზას არ კითხულობს."""
    with _REFILL_LOCK:
        rows = list(_REFILLS)
    if not rows:
        return None
    last = rows[-1]
    skipped = sum(1 for r in rows if r[4])
    by = defaultdict(list)
    for r in rows:
        by[r[1]].append(r)
    order = {t: i for i, t in enumerate(TRIGGERS + ("other",))}
    by_trigger = []
    for t in sorted(by, key=lambda t: order.get(t, 99)):
        a = _agg([r[2] for r in by[t]])
        by_trigger.append({"trigger": t, "count": len(by[t]), "median_ms": a["median"], "p95_ms": a["p95"],
                           "max_ms": a["max"], "skipped": sum(1 for r in by[t] if r[4])})
    return {"count": len(rows), "since": rows[0][0],
            "duration_ms": _agg([r[2] for r in rows]), "lock_wait_ms": _agg([r[3] for r in rows]),
            "skipped": skipped, "skipped_pct": round(100 * skipped / len(rows), 1),
            "open_count": last[5], "assigned_count": last[6],
            "by_trigger": by_trigger, "limits": {**REFILL_LIMITS, "open_max": open_limit()},
            "rejected_pool_full": _REJECTS["pool_full"], "rejected_last_at": _REJECTS["last_at"]}

TABLES = ("dist_pool_uploads", "dist_pool_items", "dist_pool_pids", "dist_pool_missions", "dist_pool_rules",
          "dist_operator_state")
SETTING_KEY = "dist_pool"
DEFAULTS = {"min_visible": 10, "singles_ratio_pct": 35, "default_coverage_pct": 100}
SOURCE = "desktop_pool"
THROTTLE_S = 30
RETRY_AFTER_S = 45
RNG = random.SystemRandom()
GiveResult = namedtuple("GiveResult", "given removed")
_present = False


# ── დროშა / ცხრილები / პარამეტრები ──────────────────────────────────────
def present(db=None) -> bool:
    """T-053: ცივ cache-ზე — მხოლოდ სესიის კავშირით (G.has_tables); db=None — კავშირს არ ხსნის, მხოლოდ cache
    (ივსება startup-ზე და პირველივე db-იან შემოწმებაზე). დადებითი ინახება, უარყოფითი — არა (migration-თან თავსებადი)."""
    global _present
    if not _present and db is not None:
        _present = G.has_tables(db, *TABLES)
    return _present


def enabled() -> bool:
    return bool(config.DIST_API and config.DIST_POOL)


def gate(db):
    if not enabled():
        raise S.ApiError(404, {"error": "not_found"})
    if not present(db):
        raise S.ApiError(503, {"error": "unavailable"})


def settings(db) -> dict:
    s = db.get(Setting, SETTING_KEY)
    val = s.value if s and isinstance(s.value, dict) else {}
    return {k: int(val.get(k, v)) for k, v in DEFAULTS.items()}


def save_settings(db, form, actor, request=None) -> dict:
    lim = {"min_visible": (1, 100), "singles_ratio_pct": (0, 500), "default_coverage_pct": (0, 100)}
    new = {}
    for k, (lo, hi) in lim.items():
        v = str(form.get(k, "")).strip()
        if not v.lstrip("-").isdigit() or not lo <= int(v) <= hi:
            raise ValueError(f"{k}: დასაშვებია {lo}–{hi}.")
        new[k] = int(v)
    s = db.get(Setting, SETTING_KEY)
    if s is None:
        db.add(Setting(key=SETTING_KEY, value=new))
    else:
        s.value = new
    _audit(db, actor, "pool_settings_set", "setting", None, new, request)
    return new


def _audit(db, actor, action, entity, entity_id, detail, request=None):
    db.add(AuditLog(actor_id=actor.id if actor is not None else None, action=action, entity=entity,
                    entity_id=entity_id, detail=detail,
                    ip=request.client.host if request is not None and request.client else None))


def canonical_block(cadcode) -> str:
    return algo.block_key(G.norm_code(cadcode))


# ── ატვირთვა (PUT /pool) ─────────────────────────────────────────────────
def validate_upload(db, upload_key, body, header_key, user):
    if isinstance(body, dict) and isinstance(body.get("items"), list) and len(body["items"]) > S.RUN_MAX:
        raise S.ApiError(413, {"error": "too_large"})
    key = S.canonical_key(body)
    if header_key != key:
        raise S.ApiError(422, {"error": "idempotency_key_mismatch"})
    from . import protocol_meta as PM                    # T-058: v1.3 / v1.4 (protocol_numbers) — სქემა body["schema"]-ით
    errs = S._schema_errors(PM.schema_file(body, db), body)
    if errs:
        raise S._validation_error(errs)
    if (body["decided_by"] or "").strip().casefold() != (user.email or "").strip().casefold() or not user.email:
        raise S.ApiError(403, {"error": "forbidden", "reason": "decided_by_mismatch"})
    _, mgrs = S._participants(db)
    errs = []
    if body["upload_key"] != upload_key:
        errs.append(S._err(body, ["upload_key"], "pattern"))
    for path in (["decided_at"], ["source", "snapshot_at"]):
        v = body
        for p in path:
            v = v[p]
        if S._parse_ts(v) is None:
            errs.append(S._err(body, path, "timezone_required"))
    for i, (a, b) in enumerate(body["params"]["ranges"]):
        try:
            if dt.date.fromisoformat(a) > dt.date.fromisoformat(b):
                errs.append(S._err(body, ["params", "ranges", i], "range"))
        except ValueError:
            errs.append(S._err(body, ["params", "ranges", i], "pattern"))
    seen = set()
    for i, it in enumerate(body["items"]):
        nc = G.norm_code(it["cadcode"])
        if not nc:
            errs.append(S._err(body, ["items", i, "cadcode"], "empty_after_clean"))
        elif nc in seen:
            errs.append(S._err(body, ["items", i, "cadcode"], "duplicate"))
        seen.add(nc)
        if it["block_key"] is not None and nc and it["block_key"] != canonical_block(it["cadcode"]):
            errs.append(S._err(body, ["items", i, "block_key"], "block_key_mismatch"))          # P1-5
        for f in ("drawing_created_at", "protocol_created_at"):
            if S._parse_ts(it[f]) is None:
                errs.append(S._err(body, ["items", i, f], "timezone_required"))
        for f in ("drawing_author", "protocol_author"):
            if not clean_name(it[f]):
                errs.append(S._err(body, ["items", i, f], "empty_after_clean"))
        for j, p in enumerate(it["performers"]):
            if not clean_name(p["name"]):
                errs.append(S._err(body, ["items", i, "performers", j, "name"], "empty_after_clean"))
        if it["manager_id"] not in mgrs:
            errs.append(S._err(body, ["items", i, "manager_id"], "unknown_manager"))
    errs += PM.validate_v14(body)
    if errs:
        raise S._validation_error(errs)
    return key


def put_pool(db, token, user, upload_key, body, key, restore_code=None):
    """ერთი ტრანზაქცია; → (status, response). T-046a a4: საკეტის გარეთ — მხოლოდ სუფთა ნორმალიზაცია (ბაზის გარეშე,
    _normalize_upload); საკეტის ქვეშ, 57725ae-ის რიგით — idempotency / replay, კონფლიქტი, შემდეგ ამზომველების ამოცნობა
    (users / roles — საკეტის შიგნით, ჩაწერის წინ) და ჩაწერა. გარეთ ჩავარდნილი ნორმალიზაცია საკეტის ქვეშ, replay-ის
    შემდეგ მეორდება — replay ყოველთვის შენახულ პასუხს აბრუნებს."""
    try:
        norm = _normalize_upload(body)
    except Exception:                                # noqa: BLE001 — ქვემოთ, საკეტის ქვეშ, მეორდება (57725ae-ის ქცევა)
        norm = None
    with S._lock:
        try:
            G.begin_locked(db, "pool_upload")
            prev = db.scalar(select(DistPoolUpload).where(DistPoolUpload.upload_key == upload_key))
            if prev is not None:
                if prev.rolled_back_at is not None:
                    raise S.ApiError(409, {"error": "conflict", "reason": "run_key_rolled_back"})
                if prev.idempotency_key != key:
                    raise S.ApiError(409, {"error": "conflict", "reason": "run_key_reused"})
                db.rollback()
                return 200, prev.response
            _admission(db, len(body["items"]))           # T-053: replay-ის შემდეგ, ჩაწერამდე, იმავე საკეტში
            grant, restored = _removed_ban(db, body, token, restore_code)   # T-053 P2: ამოღებული ოქმი / ავტორიზაცია
            hits = G.existing_by_code(db, [it["cadcode"] for it in body["items"]])
            if hits:
                conf = sorted(({"cadcode": r.cadcode, "protocol_number": r.protocol_number, "reason": "exists"}
                               for rs in hits.values() for r in rs), key=lambda x: (x["cadcode"], x["protocol_number"]))
                raise S.ApiError(409, {"error": "conflict", "conflicts": conf[:S.RUN_MAX]})
            prep = _resolve_upload(db, body, norm if norm is not None else _normalize_upload(body))
            res = _write_upload(db, token, user, upload_key, body, key, prep)
            if grant is not None:
                _consume_grant(db, grant, restored, upload_key)   # ერთჯერადი, მხოლოდ ამ (წარმატებულ) ტრანზაქციაში
            from . import protocol_meta as PM
            PM.store_upload(db, body)                    # T-058: წყაროს მეტამონაცემი, იმავე ტრანზაქციაში (v1.3 → არაფერი)
            db.commit()
            return 201, res
        except S.ApiError:
            db.rollback()
            raise
        except Exception as e:                       # 🔐 SQL-ის ტექსტი მნიშვნელობებს შეიცავს — არ ილოგება
            db.rollback()
            from sqlalchemy.exc import IntegrityError
            S.log.error("pool upload %s failed: %s", upload_key, type(e).__name__)
            if isinstance(e, IntegrityError):
                raise S.ApiError(409, {"error": "conflict", "reason": "unique"}) from None
            raise S.ApiError(500, {"error": "internal"}) from None


def _normalize_upload(body):
    """T-046a a4: სუფთა ნორმალიზაცია, ბაზის გარეშე (საკეტამდე შეიძლება) → (rows, blocks); rows = [(it, fields)] —
    DistPoolItem-ის ველები (record-ის performers / upload_id / created_at-ის გარეშე)."""
    rows, blocks = [], Counter()
    for it in body["items"]:
        bk = canonical_block(it["cadcode"])
        blocks[bk] += 1
        rec = {"protocol_created_at": it["protocol_created_at"], "field_status": it["field_status"],
               "protocol_count": it["protocol_count"], "drawing_author": clean_name(it["drawing_author"]),
               "protocol_author": clean_name(it["protocol_author"])}
        fields = dict(cadcode=it["cadcode"], cad_key=G.norm_code(it["cadcode"]), protocol_number=it["protocol_number"],
                      block_key=bk, zone=algo.zone_of(it["cadcode"]), sector=algo.sector_of(it["cadcode"]),
                      drawing_date=S.to_tbilisi_naive(S._parse_ts(it["drawing_created_at"])),
                      manager_id=it["manager_id"], record=rec, status="open")
        rows.append((it, fields))
    return rows, blocks


def _resolve_upload(db, body, norm):
    """T-046a a4: ამზომველების ამოცნობა — 🔐 მხოლოდ საკეტის ქვეშ (users / roles ჩაწერის მომენტის მდგომარეობით, როგორც
    57725ae-ში) → (rows, stats, blocks); rows = [(fields, pids)]. PID მხოლოდ მეხსიერებაში."""
    nrows, blocks = norm
    people = S._People(db)
    stats = Counter({"by_personal_id": 0, "by_name": 0, "unlinked": 0})
    rows = []
    for it, fields in nrows:
        sv = S._surveyors(it, people)
        performers = []
        for pos, (uid, name, pid, how) in enumerate(sv):
            performers.append({"position": pos, "user_id": uid, "name": None if uid else name, "how": how,
                               "is_primary": pos == 0})
            stats[how] += 1
        pids = [(pos, pn) for pos, (uid, name, pid, how) in enumerate(sv) if (pn := pid_store.normalize(pid))]
        rows.append(({**fields, "record": {**fields["record"], "performers": performers}}, pids))
    return rows, stats, blocks


def _write_upload(db, token, user, upload_key, body, key, prep=None):
    now = dt.datetime.now()
    rows, stats, blocks = prep if prep is not None else _resolve_upload(db, body, _normalize_upload(body))
    src = body["source"]
    run = DistributionRun(created_at=now, created_by_id=user.id, params={"ranges": body["params"]["ranges"]}, seed=0,
                          item_count=len(body["items"]),
                          source_info={"source": SOURCE, "upload_key": upload_key, "token_label": token.label,
                                       "idempotency_key": key, "system": src["system"], "snapshot": src["snapshot"],
                                       "snapshot_at": src["snapshot_at"], "rule": src["rule"],
                                       "decided_at": body["decided_at"]})
    db.add(run)
    db.flush()
    up = DistPoolUpload(upload_key=upload_key, idempotency_key=key, token_id=token.id, created_by_id=user.id,
                        distribution_run_id=run.id, ranges=body["params"]["ranges"], snapshot=src["snapshot"],
                        item_count=len(body["items"]), created_at=now)
    db.add(up)
    db.flush()
    items = [DistPoolItem(upload_id=up.id, created_at=now, **fields) for fields, _ in rows]
    db.add_all(items)
    db.flush()                                            # T-046a a4: ერთი flush (ადრე — თითო ოქმზე)
    pid_rows = []
    if config.DIST_STORE_PID:                             # 🔐 T-045 (საბოლოო): ღია ტექსტი; =0 → ახალი არ ინახება
        pid_rows = [{"pool_item_id": pi.id, "position": pos, "personal_id": pn}
                    for pi, (_, pids) in zip(items, rows) for pos, pn in pids]
    if pid_rows:
        db.execute(insert(DistPoolPid), pid_rows)
    res = {"schema": "qc.distribution.pool-result.v1", "upload_key": upload_key, "pool_upload_id": up.id,
           "created": len(body["items"]), "blocks": sum(1 for n in blocks.values() if n > 1),
           "singles": sum(1 for n in blocks.values() if n == 1), "performers": dict(stats)}
    up.response = res
    _audit(db, user, "desktop_pool_uploaded", "dist_pool_upload", up.id,
           {"upload_key": upload_key, "token_label": token.label, "items": res["created"], "blocks": res["blocks"],
            "singles": res["singles"], "performers": dict(stats)})
    db.flush()
    return res


def lookup_rows(db, codes, protos) -> list:
    """§2.4: მხოლოდ ღია (open) აუზის ჩანაწერები → state = "pool"."""
    if not present(db):
        return []
    out = []
    keys = sorted(codes)
    plist = sorted(protos)
    seen = {}
    for chunk, col in ([(keys[i:i + 500], DistPoolItem.cad_key) for i in range(0, len(keys), 500)]
                       + [(plist[i:i + 500], DistPoolItem.protocol_number) for i in range(0, len(plist), 500)]):
        for r in db.execute(select(DistPoolItem.id, DistPoolItem.cadcode, DistPoolItem.cad_key,
                                   DistPoolItem.protocol_number).where(col.in_(chunk), DistPoolItem.status == "open")):
            seen[r.id] = r
    for r in seen.values():
        c, p = r.cad_key in codes, r.protocol_number in protos
        out.append({"cadcode": r.cadcode, "protocol_number": r.protocol_number, "kind": "systematic", "state": "pool",
                    "match": "both" if c and p else "cadcode" if c else "protocol"})
    return out


def rollback_upload(db, upload_id, actor, request=None) -> dict:
    """§2.5: ღია ჩანაწერები იშლება (CASCADE → PID), მიცემული / removed რჩება; rolled_back_at; audit."""
    with S._lock:
        G.begin_locked(db, "pool_upload_rollback")
        up = db.get(DistPoolUpload, upload_id)
        if up is None:
            db.rollback()
            raise ValueError("ატვირთვა ვერ მოიძებნა.")
        if up.rolled_back_at is not None:
            db.rollback()
            raise ValueError("ეს ატვირთვა უკვე გაუქმებულია.")
        ids = [i for (i,) in db.execute(select(DistPoolItem.id).where(DistPoolItem.upload_id == upload_id,
                                                                      DistPoolItem.status == "open"))]
        kept = db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.upload_id == upload_id,
                                                                               DistPoolItem.status != "open"))
        for i in range(0, len(ids), 500):
            db.execute(delete(DistPoolPid).where(DistPoolPid.pool_item_id.in_(ids[i:i + 500])))
            db.execute(delete(DistPoolItem).where(DistPoolItem.id.in_(ids[i:i + 500])))
        up.rolled_back_at = dt.datetime.now()
        db.execute(DistApiRun.__table__.update().where(DistApiRun.run_key == up.upload_key)
                   .values(rolled_back_at=up.rolled_back_at))
        _audit(db, actor, "desktop_pool_rolled_back", "dist_pool_upload", upload_id,
               {"upload_id": upload_id, "deleted": len(ids), "kept": kept}, request)
        db.commit()
    return {"deleted": len(ids), "kept": kept}


# ── ძრავა: მონაწილეები, „ჩანს“, ბლოკები, დაფარვა, წესები ──────────────────────
class PoolBusy(RuntimeError):
    """საერთო საკეტი (420042) დროულად ვერ აიღო — არაფერი შეცვლილა."""


def participant_ids(db) -> list[int]:
    ops, _ = S._participants(db)
    return list(ops)


def visible_counts(db, ops) -> dict:
    if not ops:
        return {}
    rows = db.execute(select(QcItem.operator_id, func.count()).where(
        QcItem.operator_id.in_(ops), QcItem.kind == D.SYSTEMATIC, QcItem.state == D.PENDING,
        QcItem.first_sent_at.is_(None)).group_by(QcItem.operator_id)).all()
    got = dict(rows)
    return {o: got.get(o, 0) for o in ops}


def _missions(db):
    return list(db.scalars(select(DistPoolMission).where(DistPoolMission.active.is_(True))))


def _rules(db):
    paused, prio = defaultdict(set), defaultdict(set)
    for r in db.scalars(select(DistPoolRule)):
        (paused if r.level == "paused" else prio)[r.kind].add(str(r.value))
    return paused, prio


def _as_date(v):
    """SQL `date(...)`: SQLite → 'YYYY-MM-DD' ტექსტი, PostgreSQL → date."""
    if v is None or isinstance(v, dt.date) and not isinstance(v, dt.datetime):
        return v
    return v.date() if isinstance(v, dt.datetime) else dt.date.fromisoformat(str(v)[:10])


def _sorted_missions(db):
    return sorted(_missions(db), key=lambda m: (-m.coverage_pct, m.id))   # პირველი შესაბამისი = უდიდესი %, მცირე id


def block_facts(db, only_open=False, missions=None) -> dict:
    """{block_key: {...}} — ღია + მიცემული (removed-ის გარეშე) ჩანაწერებით; მენეჯერი უმრავლესობით, მივლინება — უდიდესი %.

    T-046a / a1: ერთი სტრიქონი თითო ჩანაწერზე აღარ იკითხება — SQL `GROUP BY` (ბლოკი; ბლოკი × მენეჯერი; ბლოკი × დღე),
    ღია id-ები მხოლოდ ღია ჩანაწერებიდან, მფლობელების join მხოლოდ ღია ბლოკებზე. შედეგი 1:1 იგივეა; ბლოკები `block_key`-ით
    დალაგებული (ადრე — ბაზის წაკითხვის, განუსაზღვრელი რიგი), `open` — id-ით.
    a1b: only_open=True → მხოლოდ ბლოკები, რომლებშიც ღია ჩანაწერია (ყველა ველი იგივეა; დახურული ბლოკი შევსებაში მხოლოდ
    ფენის რიცხვებს სჭირდება — იხ. refill_facts)."""
    st = settings(db)
    missions = _sorted_missions(db) if missions is None else missions
    live = DistPoolItem.status != "removed"
    is_open = case((DistPoolItem.status == "open", 1), else_=0)
    flt = [live]
    if only_open:
        flt.append(DistPoolItem.block_key.in_(select(DistPoolItem.block_key).where(DistPoolItem.status == "open")))
    blocks = {}
    for bk, zone, sector, n_open, n_all in db.execute(
            select(DistPoolItem.block_key, func.min(DistPoolItem.zone), func.min(DistPoolItem.sector),
                   func.sum(is_open), func.count()).where(*flt)
            .group_by(DistPoolItem.block_key).order_by(DistPoolItem.block_key)):
        blocks[bk] = {"block_key": bk, "zone": zone, "sector": sector, "open": [], "assigned": n_all - (n_open or 0),
                      "mgr": Counter(), "dates": set()}
    for bk, pid in db.execute(select(DistPoolItem.block_key, DistPoolItem.id).where(DistPoolItem.status == "open")
                              .order_by(DistPoolItem.block_key, DistPoolItem.id)):
        blocks[bk]["open"].append(pid)
    for bk, mid, n in db.execute(select(DistPoolItem.block_key, DistPoolItem.manager_id, func.count())
                                 .where(*flt, DistPoolItem.manager_id.is_not(None))
                                 .group_by(DistPoolItem.block_key, DistPoolItem.manager_id)):
        blocks[bk]["mgr"][mid] = n
    if missions:                                   # მივლინების გარეშე დღეები არ გვჭირდება
        day = func.date(DistPoolItem.drawing_date)
        for bk, d in db.execute(select(DistPoolItem.block_key, day)
                                .where(*flt, DistPoolItem.drawing_date.is_not(None)).distinct()):
            blocks[bk]["dates"].add(_as_date(d))
    parts = set(participant_ids(db))
    owners = defaultdict(set)                      # P2-3: მიმდინარე მფლობელები (qc_items.operator_id) — გაუვლელები
    open_blocks = select(DistPoolItem.block_key).where(DistPoolItem.status == "open")
    for bk, op in db.execute(select(DistPoolItem.block_key, QcItem.operator_id)
                             .join(QcItem, QcItem.id == DistPoolItem.qc_item_id)
                             .where(DistPoolItem.status == "assigned", QcItem.first_sent_at.is_(None),
                                    QcItem.state == D.PENDING, QcItem.operator_id.is_not(None),
                                    DistPoolItem.block_key.in_(open_blocks)).distinct()):
        owners[bk].add(op)
    best_on = {}                                   # დღე → საუკეთესო მივლინება (ან None); დღეები ბლოკებს შორის მეორდება
    rank = {m.id: i for i, m in enumerate(missions)}
    for b in blocks.values():
        b["managers"] = set(b["mgr"])
        b["manager_id"] = min(b["mgr"], key=lambda m: (-b["mgr"][m], m)) if b["mgr"] else None
        best = None
        for d in b["dates"]:
            if d not in best_on:
                best_on[d] = next((m for m in missions if m.date_from <= d <= m.date_to), None)
            m = best_on[d]
            if m is not None and (best is None or rank[m.id] < rank[best.id]):
                best = m
        b["mission_id"] = best.id if best else None
        b["mission_name"] = best.name if best else None
        b["pct"] = best.coverage_pct if best else st["default_coverage_pct"]
        b["stratum"] = (b["mission_id"], b["zone"], b["manager_id"])
        b["total"] = len(b["open"]) + b["assigned"]
        # P1-2 (D-3): ბლოკი „მიბმულია“ მხოლოდ ერთადერთ მიმდინარე მფლობელზე, რომელიც აქტიური მონაწილეა; არააქტიური
        # მფლობელი ან რამდენიმე მფლობელი → ჩვეულებრივი აუზი (priority / pause / coverage წესებით), ბლოკი არ იჭედება.
        # T-046a: მფლობელები მხოლოდ ღია ბლოკებზე (D-3 სხვაგან არ გამოიყენება) — დახურულ ბლოკზე owners = set()
        own = owners.get(b["block_key"], set())
        b["owners"] = own if len(own) == 1 and own <= parts else set()
    return blocks


def coverage(db, blocks=None) -> dict:
    """D-4: {stratum: {mission_id, mission_name, zone, manager_id, pct, total, given, target}} — ერთი ფუნქცია."""
    blocks = blocks if blocks is not None else block_facts(db)
    out = {}
    for b in blocks.values():
        s = out.setdefault(b["stratum"], {"mission_id": b["mission_id"], "mission_name": b["mission_name"],
                                          "zone": b["zone"], "manager_id": b["manager_id"], "pct": b["pct"],
                                          "total": 0, "given": 0, "target": 0})
        s["total"] += b["total"]
        s["given"] += b["assigned"]
    for s in out.values():
        s["target"] = math.ceil(s["total"] * s["pct"] / 100) if s["pct"] else 0
    return out


def _closed_strata(db, missions):
    """a1b: დახურული ბლოკები (ღია ჩანაწერის გარეშე) → [(mission | None, zone, manager_id, total)] — ერთი SQL აგრეგატი.
    წესი იგივეა, რაც block_facts-ში: zone = min, მენეჯერი = უმრავლესობა (ტოლობისას მცირე id; მხოლოდ NULL → None),
    მივლინება = ბლოკის რომელიმე დღის შემცველი, უმაღლესი რანგის (missions-ის რიგი); დახურულ ბლოკზე given = total."""
    live = DistPoolItem.status != "removed"
    closed = DistPoolItem.block_key.not_in(select(DistPoolItem.block_key).where(DistPoolItem.status == "open"))
    bm = (select(DistPoolItem.block_key.label("bk"), DistPoolItem.manager_id.label("mid"),
                 func.min(DistPoolItem.zone).label("z"), func.count().label("n"))
          .where(live, closed).group_by(DistPoolItem.block_key, DistPoolItem.manager_id)).subquery()
    rk = select(bm.c.bk, bm.c.mid,
                func.min(bm.c.z).over(partition_by=bm.c.bk).label("zone"),
                func.sum(bm.c.n).over(partition_by=bm.c.bk).label("total"),
                func.row_number().over(partition_by=bm.c.bk,
                                       order_by=(case((bm.c.mid.is_(None), 1), else_=0), bm.c.n.desc(), bm.c.mid))
                .label("rn")).subquery()
    if not missions:
        q = select(rk.c.zone, rk.c.mid, func.sum(rk.c.total)).where(rk.c.rn == 1).group_by(rk.c.zone, rk.c.mid)
        return [(None, z, m, int(n)) for z, m, n in db.execute(q)]
    rank = case({m.id: i for i, m in enumerate(missions)}, value=DistPoolMission.id)
    day = func.date(DistPoolItem.drawing_date)
    days = (select(DistPoolItem.block_key.label("bk"), day.label("d"))
            .where(live, closed, DistPoolItem.drawing_date.is_not(None)).distinct()).subquery()
    best = (select(days.c.bk, func.min(rank).label("r"))
            .join(DistPoolMission, (DistPoolMission.id.in_([m.id for m in missions]))
                  & (DistPoolMission.date_from <= days.c.d) & (DistPoolMission.date_to >= days.c.d))
            .group_by(days.c.bk)).subquery()
    q = (select(best.c.r, rk.c.zone, rk.c.mid, func.sum(rk.c.total))
         .select_from(rk.outerjoin(best, best.c.bk == rk.c.bk)).where(rk.c.rn == 1)
         .group_by(best.c.r, rk.c.zone, rk.c.mid))
    return [(missions[r] if r is not None else None, z, m, int(n)) for r, z, m, n in db.execute(q)]


def refill_facts(db):
    """a1b: შევსების მდგომარეობა → (blocks, strata). blocks = block_facts(db) მხოლოდ ღია ბლოკებით (შევსება სხვას არ
    ირჩევს); strata = coverage(db, block_facts(db)) — დახურული ბლოკების წილი SQL-ში ითვლება (_closed_strata)."""
    st = settings(db)
    missions = _sorted_missions(db)
    blocks = block_facts(db, only_open=True, missions=missions)
    out = coverage(db, blocks)
    for m, zone, mid, n in _closed_strata(db, missions):
        mission_id = m.id if m else None
        s = out.setdefault((mission_id, zone, mid), {
            "mission_id": mission_id, "mission_name": m.name if m else None, "zone": zone, "manager_id": mid,
            "pct": m.coverage_pct if m else st["default_coverage_pct"], "total": 0, "given": 0, "target": 0})
        s["total"] += n
        s["given"] += n
        s["target"] = math.ceil(s["total"] * s["pct"] / 100) if s["pct"] else 0
    return blocks, out


def _paused(b, paused) -> bool:
    return (b["zone"] in paused["zone"] or (b["sector"] or "") in paused["sector"]
            or any(str(m) in paused["manager"] for m in b["managers"]))


def _priority(b, prio) -> bool:
    return (b["zone"] in prio["zone"] or (b["sector"] or "") in prio["sector"]
            or any(str(m) in prio["manager"] for m in b["managers"]))


def _allowed(b, strata) -> bool:
    s = strata[b["stratum"]]
    return s["pct"] > 0 and s["given"] < s["target"]


def _apply(strata, b, r):
    """P1-4: ფენა იცვლება რეალური შედეგით."""
    s = strata[b["stratum"]]
    s["given"] += len(r.given)
    s["total"] -= len(r.removed)
    s["target"] = math.ceil(s["total"] * s["pct"] / 100) if s["pct"] else 0
    b["open"] = [i for i in b["open"] if i not in set(r.given) | set(r.removed)]
    b["assigned"] += len(r.given)


# ── მიცემა ──────────────────────────────────────────────────────────────
def _owner_by_fp(db):
    """D-7 ხელახალი მიბმა: {personal_id: user_id} აქტიური surveyor / field_manager-ების users.personal_id-იდან (ერთი PID —
    ერთი ანგარიში; დუბლიკატი → არა, სახელის წესი)."""
    return pid_store.owners_by_pid(db)               # T-045 (საბოლოო): {personal_id: user_id}, დუბლიკატი → არა


def give(db, pool_ids, op, actor=None, people=None, fp_owner=None) -> GiveResult:
    """§4.6: საკეტის ქვეშ (გამომძახებელმა აიღო). კონფლიქტი → removed + audit; დანარჩენი — ერთად. → GiveResult."""
    items = list(db.scalars(select(DistPoolItem).where(DistPoolItem.id.in_(pool_ids), DistPoolItem.status == "open")
                            .order_by(DistPoolItem.id)))
    if not items:
        return GiveResult([], [])
    hits = G.existing_by_code(db, [p.cadcode for p in items], exclude_pool_ids=[p.id for p in items])
    removed, keep = [], []
    for p in items:
        if p.cad_key in hits:
            p.status, p.removed_reason = "removed", "exists"
            removed.append(p.id)
            _audit(db, actor, "pool_item_removed", "dist_pool_item", p.id,
                   {"pool_item_id": p.id, "cadcode": p.cadcode, "protocol_number": p.protocol_number, "reason": "exists"})
        else:
            keep.append(p)
    if not keep:
        db.flush()
        return GiveResult([], removed)
    now = dt.datetime.now()
    people = people if people is not None else S._People(db)
    fp_owner = fp_owner if fp_owner is not None else _owner_by_fp(db)
    runs, ukeys = {}, {}                                  # T-046a a3: ატვირთვის run_id / upload_key — ერთი მოთხოვნა
    for uid_, run_id, ukey in db.execute(select(DistPoolUpload.id, DistPoolUpload.distribution_run_id,
                                                DistPoolUpload.upload_key)
                                         .where(DistPoolUpload.id.in_({p.upload_id for p in keep}))):
        runs[uid_], ukeys[uid_] = run_id, ukey
    pkgs = defaultdict(dict)
    for r in db.scalars(select(DistPoolPid).where(DistPoolPid.pool_item_id.in_([p.id for p in keep]))):
        pkgs[r.pool_item_id][r.position] = r
    role = D.ADMIN if actor is not None and actor.has_role(D.ADMIN) else D.QC_MANAGER
    given, made = [], []
    for p in keep:
        rec = p.record or {}
        perf = rec.get("performers") or []
        sv = []
        for x in perf:                                    # D-7: მხოლოდ ცარიელი ივსება
            uid = x.get("user_id")
            if uid is None:
                pk = pkgs[p.id].get(x["position"])
                uid = fp_owner.get(pk.personal_id) if pk is not None else None
                if uid is None and x.get("name"):
                    cand, how = people.resolve(x["name"], None)
                    uid = cand
            sv.append((x["position"], uid, None if uid else x.get("name")))
        it = QcItem(protocol_number=p.protocol_number, cadcode=p.cadcode, kind=D.SYSTEMATIC, state=D.PENDING,
                    block_key=p.block_key, zone=p.zone, sector=p.sector, drawing_date=p.drawing_date,
                    field_status=(rec.get("field_status") or None), protocol_creator_name=rec.get("drawing_author"),
                    protocol_creator_id=sv[0][1] if sv else None, operator_id=op, assigned_at=now,
                    field_manager_id=p.manager_id, distribution_run_id=runs.get(p.upload_id))
        ppl = [ItemPerson(kind=D.P_MANAGER, user_id=p.manager_id, position=0, is_primary=True, source="pool")] \
            if p.manager_id else []
        for pos, uid, name in sv:
            ppl.append(ItemPerson(kind=D.P_SURVEYOR, user_id=uid, name=name, position=pos, is_primary=pos == 0,
                                  source="pool"))
        it.people = ppl
        it.events = [QcEvent(at=now, actor_id=actor.id if actor is not None else None, actor_role=role,
                             action="assigned", to_state=D.PENDING,
                             data={"source": "pool", "pool_item_id": p.id, "upload_key": ukeys.get(p.upload_id),
                                   "protocol_author": rec.get("protocol_author"),
                                   "protocol_created_at": rec.get("protocol_created_at"),
                                   "protocol_count": rec.get("protocol_count")})]
        db.add(it)
        made.append((p, it))
    db.flush()                                            # T-046a a3: ბლოკზე ერთი flush (ადრე — თითო ოქმზე)
    counts = {}
    for p, it in made:
        by_pos = {ip.position: ip for ip in it.people if ip.kind == D.P_SURVEYOR}
        for pos, pk in pkgs[p.id].items():               # T-045 / P2-4: პაკეტის გადატანა (STORE_PID-ის მიუხედავად)
            if pos in by_pos:
                db.add(ItemPersonPid(item_person_id=by_pos[pos].id, personal_id=pk.personal_id))
                db.delete(pk)
        counts[p.cadcode] = (p.record or {}).get("protocol_count") or 1   # იგივე კოდი ორჯერ → ბოლო (ადრეც ასე)
        p.status, p.qc_item_id, p.assigned_to_id, p.assigned_at = "assigned", it.id, op, now
        given.append(p.id)
    have = {}                                             # CadProtocolCount: ერთი IN-მოთხოვნა + insert/update
    cl = sorted(counts)
    for i in range(0, len(cl), 500):
        for c in db.scalars(select(CadProtocolCount).where(CadProtocolCount.cadcode.in_(cl[i:i + 500]))):
            have[c.cadcode] = c
    for cad, n in counts.items():
        if cad in have:
            have[cad].count, have[cad].updated_at = n, now
        else:
            db.add(CadProtocolCount(cadcode=cad, count=n, updated_at=now))
    db.flush()
    return GiveResult(given, removed)


# ── შევსება ─────────────────────────────────────────────────────────────
def _state(db, op):
    s = db.get(DistOperatorState, op)
    if s is None:
        s = DistOperatorState(operator_id=op, singles_credit=0)
        db.add(s)
        db.flush()
    return s


def pick(candidates, rng):
    """T-046a a2: ერთადერთი შემთხვევითი არჩევა; `candidates` — block_key-ით (blocks-ის რიგით) დალაგებული სია."""
    return rng.choice(candidates)


def _is_single(b) -> bool:
    return len(b["open"]) == 1 and b["total"] == 1


class _Cands:
    """T-046a a2: (ბ) ფაზის კანდიდატები — {prio: {"S1": [block_key…], "M": {ზომა: [block_key…]}}}, blocks-ის რიგით.
    აიგება ერთხელ (იგივე ფილტრით, რაც ძველ E-ში), შემდეგ მხოლოდ ამოიშლება: არჩეული ბლოკი და დახურული ფენის ბლოკები."""

    def __init__(self, blocks, strata, paused, prio):
        self.blocks = blocks
        self.t = {True: {"S1": [], "M": {}}, False: {"S1": [], "M": {}}}
        self.where = {}                                    # block_key → (prio, size | None)
        self.by_stratum = defaultdict(list)
        for k, b in blocks.items():
            if b["open"] and not b["owners"] and not _paused(b, paused) and _allowed(b, strata):
                p = _priority(b, prio)
                if _is_single(b):
                    self.t[p]["S1"].append(k)
                    self.where[k] = (p, None)
                else:
                    n = len(b["open"])
                    self.t[p]["M"].setdefault(n, []).append(k)
                    self.where[k] = (p, n)
                self.by_stratum[b["stratum"]].append(k)

    def choose(self, credit):
        """→ (ბლოკი, kind) ან (None, None) — ძველი E/tier/S1/M-ის ზუსტი ექვივალენტი."""
        tier = self.t[True] if (self.t[True]["S1"] or self.t[True]["M"]) else self.t[False]
        S1, M = tier["S1"], tier["M"]
        if credit >= 100 and S1:
            return self.blocks[pick(S1, RNG)], "single_paid"
        if M:
            return self.blocks[pick(M[max(M)], RNG)], "block"
        if S1:
            return self.blocks[pick(S1, RNG)], "single_free"
        return None, None

    def drop(self, b):
        k = b["block_key"]
        w = self.where.pop(k, None)
        if w is None:
            return
        p, n = w
        if n is None:
            self.t[p]["S1"].remove(k)
        else:
            lst = self.t[p]["M"][n]
            lst.remove(k)
            if not lst:
                del self.t[p]["M"][n]

    def drop_stratum(self, stratum):
        for k in self.by_stratum.pop(stratum, ()):
            self.drop(self.blocks[k])


def _fill_one(db, op, need, blocks, strata, paused, prio, ratio, actor, people, fp_owner, max_blocks=None):
    """§4.5: ერთი ოპერატორის შევსება მეხსიერებაში მოცემულ მდგომარეობაზე. → მიცემული ოქმების რაოდენობა."""
    st = _state(db, op)
    credit, total, picked = st.singles_credit, 0, 0
    # (ა) D-3 — ერთადერთი მიმდინარე მფლობელი = op
    for b in list(blocks.values()):
        if need <= 0 or (max_blocks is not None and picked >= max_blocks):
            break
        if b["open"] and b["owners"] == {op} and not _paused(b, paused) and _allowed(b, strata):
            r = give(db, list(b["open"]), op, actor, people, fp_owner)
            _apply(strata, b, r)
            credit += len(r.given) * ratio
            need -= len(r.given)
            total += len(r.given)
            picked += 1
    # (ბ) ჩვეულებრივი. T-046a a2: კანდიდატები ერთხელ აიგება (_Cands) და არჩევის შემდეგ ახლდება — თავიდან აგება არ ხდება.
    # ფუნქციის შიგნით სხვა ბლოკის `open` არ იცვლება, `_allowed` მხოლოდ true → false მიდის (given იზრდება, total კლებულობს),
    # ამიტომ ყოველ ბიჯზე სიები ზუსტად ძველ E/tier/S1/M-ს ემთხვევა (იგივე რიგი — blocks-ის რიგი = block_key) და
    # RNG.choice იმავე სიაზე იმავე შედეგს იძლევა.
    cands = _Cands(blocks, strata, paused, prio) if need > 0 and (max_blocks is None or picked < max_blocks) else None
    while need > 0 and (max_blocks is None or picked < max_blocks):
        b, kind = cands.choose(credit)
        if b is None:
            break
        cands.drop(b)
        r = give(db, list(b["open"]), op, actor, people, fp_owner)
        _apply(strata, b, r)
        if not _allowed(b, strata):                        # ფენა დაიხურა → მისი ყველა ბლოკი კანდიდატებიდან
            cands.drop_stratum(b["stratum"])
        if not r.given:                                    # P1-4: ყველა removed → credit / need უცვლელი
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
    st.singles_credit = credit
    st.last_refill_at = dt.datetime.now()
    return total


def on_reassign(db, qc_item_id, new_op):
    """P2-3: workflow `reassign` — იმავე ტრანზაქციაში assigned_to_id-ის სინქრონი (ცხრილი არ არის → არაფერი)."""
    if present(db):
        db.execute(DistPoolItem.__table__.update().where(DistPoolItem.qc_item_id == qc_item_id,
                                                         DistPoolItem.status == "assigned")
                   .values(assigned_to_id=new_op))


def refill(db, op, actor=None, wait_s=2.0, throttle=False, trigger="other") -> dict:
    """§4.5 / D-8: → {"given", "filling", "visible", "min_visible"}. საკეტი ≤ wait_s; ვერ აიღო → filling=True, არაფერი
    იწერება. throttle — polling: ბოლო ცდიდან THROTTLE_S-მდე ახალი ცდა არ ხდება."""
    st0 = settings(db)
    vis0 = visible_counts(db, [op]).get(op, 0)
    base = {"given": 0, "filling": False, "visible": vis0, "min_visible": st0["min_visible"],
            "retry_after": RETRY_AFTER_S}
    if vis0 >= st0["min_visible"]:
        return base                                       # სწრაფი გზა — საკეტის გარეშე
    if throttle:
        s = db.get(DistOperatorState, op)
        age = (dt.datetime.now() - s.last_refill_try_at).total_seconds() if s and s.last_refill_try_at else None
        if age is not None and 0 <= age < THROTTLE_S:
            return {**base, "retry_after": max(1, math.ceil(THROTTLE_S - age))}
    db.rollback()                                          # წაკითხვის ტრანზაქცია → BEGIN IMMEDIATE / advisory lock
    t0 = time.perf_counter()
    if not G.begin_locked(db, "pool_refill", wait_s=wait_s):
        _log_refill(db, trigger, t0, (time.perf_counter() - t0) * 1000, 0, True)
        return {**base, "filling": True}
    lock_wait_ms = (db.info.get("cad_lock") or (None, None, 0.0))[2]
    r = _refill_locked(db, op, actor)
    _log_refill(db, trigger, t0, lock_wait_ms, r["given"], False)
    return {**r, "min_visible": st0["min_visible"], "retry_after": RETRY_AFTER_S}


def _refill_locked(db, op, actor):
    try:
        st = settings(db)
        if op not in participant_ids(db):
            db.commit()
            return {"given": 0, "filling": False, "visible": visible_counts(db, [op]).get(op, 0)}
        vis = visible_counts(db, [op]).get(op, 0)
        need = st["min_visible"] - vis
        given = 0
        if need > 0:
            blocks, strata = refill_facts(db)
            paused, prio = _rules(db)
            given = _fill_one(db, op, need, blocks, strata, paused, prio, st["singles_ratio_pct"], actor,
                              S._People(db), _owner_by_fp(db))
        _state(db, op).last_refill_try_at = dt.datetime.now()
        db.commit()
        return {"given": given, "filling": False, "visible": vis + given}
    except Exception:
        db.rollback()
        raise


def refill_all(db, actor, request=None) -> dict:
    """D-5: რაუნდებად, თითო რაუნდში თითო ბლოკი ოპერატორზე, ჯერ ყველაზე დიდი დეფიციტი (ტოლობისას შემთხვევით)."""
    t0 = time.perf_counter()
    if not G.begin_locked(db, "pool_refill_all", wait_s=30):      # P1-1: საკეტი ვერ აიღო → უარი, არაფერი იწერება
        _log_refill(db, "admin", t0, (time.perf_counter() - t0) * 1000, 0, True)
        raise PoolBusy("pool_refill_all")
    lock_wait_ms = (db.info.get("cad_lock") or (None, None, 0.0))[2]
    try:
        st = settings(db)
        ops = participant_ids(db)
        vis = visible_counts(db, ops)
        blocks, strata = refill_facts(db)
        paused, prio = _rules(db)
        people, fp_owner = S._People(db), _owner_by_fp(db)
        result = Counter()
        while True:
            deficit = {o: st["min_visible"] - vis[o] - result[o] for o in ops}
            order = sorted((o for o in ops if deficit[o] > 0), key=lambda o: (-deficit[o], RNG.random()))
            progressed = False
            for o in order:
                n = _fill_one(db, o, deficit[o], blocks, strata, paused, prio, st["singles_ratio_pct"], actor,
                              people, fp_owner, max_blocks=1)
                if n:
                    result[o] += n
                    progressed = True
            if not progressed:
                break
        _audit(db, actor, "pool_refill_all", "dist_pool", None, {str(k): v for k, v in result.items()}, request)
        db.commit()
        _log_refill(db, "admin", t0, lock_wait_ms, sum(result.values()), False)
        return dict(result)
    except Exception:
        db.rollback()
        raise


# ── აუზში დაბრუნება (D-2, P1-2) ────────────────────────────────────────────
def _touched(db, qc_ids) -> dict:
    """T-042 rollback_plan-ის წესი + "sent" (first_sent_at); აუზის assigned მოვლენა — არა შეხება."""
    why = {i: [] for i in qc_ids}
    if not qc_ids:
        return why
    for r in db.execute(select(QcItem.id, QcItem.state, QcItem.verdict, QcItem.draft_saved_at, QcItem.first_sent_at)
                        .where(QcItem.id.in_(qc_ids))):
        if r.state != D.PENDING:
            why[r.id].append("state")
        if r.verdict:
            why[r.id].append("verdict")
        if r.draft_saved_at:
            why[r.id].append("draft")
        if r.first_sent_at:
            why[r.id].append("sent")
    for i in range(0, len(qc_ids), 500):
        chunk = qc_ids[i:i + 500]
        for iid, action, data in db.execute(select(QcEvent.item_id, QcEvent.action, QcEvent.data)
                                            .where(QcEvent.item_id.in_(chunk))
                                            .execution_options(include_hidden=True)):   # T-072: დამალულიც „შეხებაა“
            mine = action == "assigned" and isinstance(data, dict) and data.get("source") == "pool"
            if not mine and "events" not in why[iid]:
                why[iid].append("events")
        for label, model in S.TOUCH_MODELS:
            for (iid,) in db.execute(select(model.item_id).where(model.item_id.in_(chunk)).distinct()):
                if label not in why[iid]:
                    why[iid].append(label)
        for label, table in S.OPTIONAL_TOUCH:
            if S._has_table(db, table):
                from sqlalchemy import text
                for (iid,) in db.execute(text(f"SELECT DISTINCT item_id FROM {table} WHERE item_id IN "
                                              f"({','.join(map(str, chunk))})")):
                    if iid in why and label not in why[iid]:
                        why[iid].append(label)
    return why


def _op_blocks(db, op):
    """op-ის მიმდინარე (qc_items.operator_id — P2-3) აუზიდან მიცემული ოქმები ბლოკებით."""
    rows = db.execute(select(DistPoolItem.id, DistPoolItem.block_key, DistPoolItem.qc_item_id, QcItem.protocol_number,
                             QcItem.cadcode).join(QcItem, QcItem.id == DistPoolItem.qc_item_id)
                      .where(DistPoolItem.status == "assigned", QcItem.operator_id == op)
                      .order_by(DistPoolItem.block_key, DistPoolItem.id)).all()
    blocks = defaultdict(list)
    for r in rows:
        blocks[r.block_key].append(r)
    return blocks


def return_plan(db, op) -> dict:
    """UI `rp` (§7): {operator: {id, name}, blocks: [{block_key, items, returnable, touched: [...]}]}."""
    u = db.get(User, op)
    blocks = _op_blocks(db, op)
    why = _touched(db, [r.qc_item_id for rs in blocks.values() for r in rs])
    out = []
    for bk, rs in blocks.items():
        touched = [{"item_id": r.qc_item_id, "protocol_number": r.protocol_number, "cadcode": r.cadcode,
                    "why": why[r.qc_item_id]} for r in rs if why[r.qc_item_id]]
        out.append({"block_key": bk, "items": len(rs), "returnable": not touched, "touched": touched})
    return {"operator": {"id": op, "name": u.full_name if u else "—"}, "blocks": out}


def return_operator(db, op, actor, request=None) -> dict:
    """D-2 / P1-2 / P2-2: მხოლოდ მთლიანი შეუხებელი ბლოკი; ერთ ჩაკეტილ ტრანზაქციაში; გაუქმებული ატვირთვის ოქმი →
    QC ოქმი + აუზის ჩანაწერი იშლება (ლუკა, საბოლოო)."""
    with S._lock:
        G.begin_locked(db, "pool_return")
        try:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(select(QcItem.id).join(DistPoolItem, DistPoolItem.qc_item_id == QcItem.id)
                           .where(QcItem.operator_id == op, DistPoolItem.status == "assigned")
                           .order_by(QcItem.id).with_for_update(of=QcItem))
            blocks = _op_blocks(db, op)
            why = _touched(db, [r.qc_item_id for rs in blocks.values() for r in rs])
            ok = [r for rs in blocks.values() if not any(why[x.qc_item_id] for x in rs) for r in rs]
            cancelled = {u for (u,) in db.execute(select(DistPoolUpload.id).where(DistPoolUpload.rolled_back_at.is_not(None)))}
            returned = deleted = 0
            for r in ok:
                p = db.get(DistPoolItem, r.id)
                qc_id = p.qc_item_id
                persons = {ip.id: ip.position for ip in db.scalars(select(ItemPerson).where(
                    ItemPerson.item_id == qc_id, ItemPerson.kind == D.P_SURVEYOR))}
                pk = list(db.scalars(select(ItemPersonPid).where(ItemPersonPid.item_person_id.in_(persons))))
                if p.upload_id in cancelled:              # P2-2 (ლუკა): ორივე იშლება
                    p.qc_item_id = None
                    db.flush()
                    db.execute(delete(DistPoolPid).where(DistPoolPid.pool_item_id == p.id))
                    db.delete(p)
                    deleted += 1
                else:
                    for x in pk:                          # (1) PID-ის კოპირება
                        db.add(DistPoolPid(pool_item_id=p.id, position=persons[x.item_person_id],
                                           personal_id=x.personal_id))
                    p.qc_item_id, p.status = None, "open"  # (2) FK-ის გათავისუფლება
                    p.assigned_to_id = p.assigned_at = None
                    p.returned_count = (p.returned_count or 0) + 1
                    returned += 1
                db.flush()
                for model in (Presence, QcEvent):          # (3) QC ოქმის წაშლა
                    db.execute(delete(model).where(model.item_id == qc_id))
                if persons:
                    db.execute(delete(ItemPersonPid).where(ItemPersonPid.item_person_id.in_(persons)))
                db.execute(delete(ItemPerson).where(ItemPerson.item_id == qc_id))
                db.execute(delete(QcItem).where(QcItem.id == qc_id))
            kept = sum(len(rs) for rs in blocks.values()) - len(ok)
            _audit(db, actor, "pool_returned", "user", op,
                   {"operator_id": op, "blocks": sum(1 for rs in blocks.values() if not any(why[x.qc_item_id] for x in rs)),
                    "items": returned, "deleted_cancelled": deleted, "kept": kept}, request)
            db.commit()
            return {"returned": returned, "deleted_cancelled": deleted, "kept": kept}
        except Exception:
            db.rollback()
            raise


# ── ადმინის მიმოხილვა (UI §7) ─────────────────────────────────────────────
def overview_managers(db):
    _, mgrs = S._participants(db)
    return [(str(i), n) for i, n in mgrs.items()]


def overview_context(db) -> dict:
    st = settings(db)
    blocks = block_facts(db)
    strata = coverage(db, blocks)
    names = dict(db.execute(select(User.id, User.full_name)).all())
    open_rows = db.execute(select(DistPoolItem.zone, DistPoolItem.manager_id, DistPoolItem.block_key)
                           .where(DistPoolItem.status == "open")).all()
    by_zone, by_mgr = Counter(r.zone for r in open_rows), Counter(r.manager_id for r in open_rows)
    nblk = Counter(r.block_key for r in open_rows)
    singles = sum(1 for k, n in nblk.items() if n == 1 and blocks.get(k, {}).get("total", 1) == 1)
    ops = participant_ids(db)
    vis = visible_counts(db, ops)
    today = dt.datetime.combine(dt.date.today(), dt.time.min)
    sent = dict(db.execute(select(QcItem.operator_id, func.count()).where(QcItem.operator_id.in_(ops or [0]),
                                                                            QcItem.first_sent_at >= today)
                           .group_by(QcItem.operator_id)).all())
    states = {s.operator_id: s for s in db.scalars(select(DistOperatorState))}
    uploads = []
    for u in db.scalars(select(DistPoolUpload).order_by(DistPoolUpload.id.desc()).limit(50)):
        left = db.scalar(select(func.count()).select_from(DistPoolItem).where(DistPoolItem.upload_id == u.id,
                                                                               DistPoolItem.status == "open"))
        uploads.append({"id": u.id, "created_at": u.created_at, "created_by": u.created_by.full_name if u.created_by else None,
                        "ranges": [tuple(x) for x in (u.ranges or [])], "item_count": u.item_count, "open_left": left,
                        "rolled_back_at": u.rolled_back_at})
    total_open = len(open_rows)
    mgr_opts = overview_managers(db)
    return {
        "overview": {"open": total_open, "blocks": len(nblk) - singles, "singles": singles,
                     "by_zone": [{"zone": z, "open": n} for z, n in sorted(by_zone.items(), key=lambda x: str(x[0]))],
                     "by_manager": [{"manager_id": m, "name": names.get(m), "open": n} for m, n in by_mgr.most_common()]},
        "strata": [{**s, "manager_name": names.get(s["manager_id"])} for s in strata.values()],
        "settings": st,
        "missions": list(db.scalars(select(DistPoolMission).order_by(DistPoolMission.date_from))),
        "rules": list(db.scalars(select(DistPoolRule).order_by(DistPoolRule.kind, DistPoolRule.value))),
        "manager_options": mgr_opts,
        "operators": [{"id": o, "name": names.get(o), "visible": vis[o], "deficit": max(0, st["min_visible"] - vis[o]),
                       "sent_today": sent.get(o, 0), "credit": states[o].singles_credit if o in states else 0,
                       "last_refill_at": states[o].last_refill_at if o in states else None} for o in ops],
        "uploads": uploads,
        "balance": {"singles_share_pct": round(100 * singles / total_open, 1) if total_open else 0,
                    "singles_ratio_pct": st["singles_ratio_pct"]},
    }


# ── T-053 P2: ადმინის მიერ მთლიანად ღია ბლოკის ამოღება, აკრძალვა და ავტორიზებული აღდგენა ─────────────────────────
# ერთეული = canonical block_key. ამოიღება მხოლოდ ბლოკი, რომლის ყველა live ჩანაწერი open-ია; ნაწილობრივ მიცემული
# ბლოკი დაცულია (skipped_partial). dry-run → plan_hash ზუსტ იდენტობებზე; apply მხოლოდ იგივე hash-ით, საერთო საკეტის
# ქვეშ ხელახალი გადამოწმებით, ერთ ტრანზაქციაში: soft-remove + DistPoolPid-ის წაშლა (მხოლოდ ამოღებული open-ების) + audit.
#
# აკრძალვა: ამოღებული ჩანაწერი (status=removed, removed_reason "adm:<code>") — მდგრადი აკრძალვა მის **წყაროს ოქმზე**
# (იხ. _removed_ban). "adm_done:<code>" — ოქმი აღდგენილია ავტორიზებული ატვირთვით, ისტორია რჩება. აღდგენის ავტორიზაცია —
# ცალკე ცხრილი dist_pool_restore_grants (ერთჯერადი, სერვერზე შემოწმებადი კოდი). ძველი upload_key-ის replay მხოლოდ შენახულ
# პასუხს აბრუნებს — ჩანაწერს არ ქმნის და არ აღადგენს.
REMOVE_MAX_BLOCKS = 500
REMOVE_LIST_MAX = 500


def remove_enabled() -> bool:
    """ადმინის ამოღების / აღდგენის UI — ექსპერიმენტული, ნაგულისხმევად გამორთული (კონტრაქტი §4; Production-ში არ ირთვება).
    ლოკალური / სინთეზური Preview: QCP_POOL_REMOVE=1. ატვირთვისას აკრძალვის შემოწმება ფლაგისგან დამოუკიდებელია."""
    import os
    return os.environ.get("QCP_POOL_REMOVE", "0") == "1"
BAN, DONE = "adm:", "adm_done:"
# სტრუქტურირებული მიზეზები (თავისუფალი ტექსტი არ ინახება — Codex QA P1). საბოლოო სია — დასამტკიცებელი (D-6).
REMOVE_REASON_LABELS = {
    "wrong_upload": "არასწორი ატვირთვა (შერჩევის შეცდომა)",
    "source_error": "წყაროს შეცდომა ან დუბლიკატი",
    "out_of_scope": "QC შემოწმებას არ ექვემდებარება",
    "stale": "მოძველებული — აღარ გაიცემა",
}
REMOVE_REASONS = tuple(REMOVE_REASON_LABELS)


class RemovalError(Exception):
    def __init__(self, status, body):
        super().__init__(body.get("error"))
        self.status, self.body = status, body


def _code(reason):
    return (reason or "").split(":", 1)[1] if ":" in (reason or "") else reason


def _plan_hash(ident):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(ident, separators=(",", ":")).encode()).hexdigest()


def _keys(block_keys):
    keys = sorted({str(k).strip() for k in (block_keys or []) if str(k or "").strip()})
    if len(keys) > REMOVE_MAX_BLOCKS:
        raise RemovalError(413, {"error": "too_large", "max_blocks": REMOVE_MAX_BLOCKS})
    return keys


def removal_plan(db, block_keys) -> dict:
    """READ-ONLY: თითო ბლოკზე open / assigned, რომელი ამოიღება, plan_hash. ჩანაწერი არ იცვლება."""
    keys = _keys(block_keys)
    per = {k: {"open": [], "assigned": 0} for k in keys}
    for i in range(0, len(keys), 500):
        for pid_, bk, st in db.execute(select(DistPoolItem.id, DistPoolItem.block_key, DistPoolItem.status)
                                       .where(DistPoolItem.block_key.in_(keys[i:i + 500]),
                                              DistPoolItem.status.in_(("open", "assigned")))):
            if st == "open":
                per[bk]["open"].append(pid_)
            else:
                per[bk]["assigned"] += 1
    blocks, ident = [], []
    for k in keys:
        o, a = sorted(per[k]["open"]), per[k]["assigned"]
        ok = bool(o) and a == 0
        blocks.append({"block_key": k, "open": len(o), "assigned": a, "removable": ok,
                       "reason": None if ok else ("partially_assigned" if a else "no_open")})
        if ok:
            ident.append([k, o])
    return {"blocks": blocks, "removable_blocks": len(ident), "removable_items": sum(len(o) for _, o in ident),
            "skipped_partial": sum(1 for b in blocks if b["reason"] == "partially_assigned"),
            "plan_hash": _plan_hash(ident), "_ids": [x for _, o in ident for x in o]}


def remove_blocks(db, actor, block_keys, expect_hash, reason, request=None) -> dict:
    """apply: საერთო საკეტი (420042) → plan-ის ხელახალი გამოთვლა → hash → soft-remove (adm:<code>) + PID-ის წაშლა
    (მხოლოდ ამოღებული open-ების) → audit → commit. ცვლილება ორ ნახვას შორის → 409 plan_changed, არაფერი იცვლება."""
    from sqlalchemy import update
    if reason not in REMOVE_REASONS:
        raise RemovalError(422, {"error": "validation", "field": "reason"})
    with S._lock:
        try:
            G.begin_locked(db, "pool_remove")
            plan = removal_plan(db, block_keys)
            if not expect_hash or plan["plan_hash"] != expect_hash:
                raise RemovalError(409, {"error": "conflict", "reason": "plan_changed",
                                         "plan_hash": plan["plan_hash"]})
            ids = plan["_ids"]
            if not ids:
                raise RemovalError(409, {"error": "conflict", "reason": "nothing_to_remove"})
            done = pids = 0
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                done += db.execute(update(DistPoolItem)
                                   .where(DistPoolItem.id.in_(chunk), DistPoolItem.status == "open")
                                   .values(status="removed", removed_reason=BAN + reason)
                                   .execution_options(synchronize_session=False)).rowcount
                # 🔐 PID — მხოლოდ ამოღებული open სტრიქონებისა, იმავე ტრანზაქციაში (მიცემულის item_person_pids — არა)
                pids += db.execute(delete(DistPoolPid).where(DistPoolPid.pool_item_id.in_(chunk))
                                   .execution_options(synchronize_session=False)).rowcount
            if done != len(ids):                       # საკეტის ქვეშ არ უნდა მოხდეს — უსაფრთხოდ უკან
                raise RemovalError(409, {"error": "conflict", "reason": "plan_changed"})
            revoked = _revoke_grants(db, ids)              # ხელახალი ამოღება — ძველი გამოუყენებელი ავტორიზაცია უქმდება
            # 🔐 audit — მიზეზის კოდი, რაოდენობები, ბლოკები და hash; თავისუფალი ტექსტი / PID / სახელები / ოქმები არა
            _audit(db, actor, "pool_blocks_removed", "dist_pool", None,
                   {"reason": reason, "blocks": [b["block_key"] for b in plan["blocks"] if b["removable"]],
                    "items": done, "pids_deleted": pids, "grants_revoked": revoked, "skipped_partial": plan["skipped_partial"],
                    "plan_hash": plan["plan_hash"]}, request)
            db.commit()
        except Exception:
            db.rollback()
            raise
    log.warning("pool blocks removed blocks=%d items=%d skipped_partial=%d", plan["removable_blocks"], done,
                plan["skipped_partial"])
    return {k: v for k, v in plan.items() if k != "_ids"} | {"removed_items": done}


# ── აკრძალვა ატვირთვისას (put_pool, საკეტის ქვეშ, admission-ის შემდეგ, ჩაწერამდე) ─────────────────────────
# T-053: აკრძალვა მიბმულია **კონკრეტულ ამოღებულ ოქმზე** — წყაროს სისტემა + წყაროს ოქმის ნომერი + canonical კოდი.
# ახალი ჩანაწერი r ამოღებულ (adm:) ჩანაწერთან x:
#   * იგივე წყაროს ოქმი (სისტემა + ნომერი; კოდის / ნორმალიზაციის მიუხედავად) → 409 removed_requires_manual_restore,
#     თუ ატვირთვას არ ახლავს ამ ზუსტ ჩანაწერებზე გაცემული, ამ ტოკენის, მოქმედი ერთჯერადი აღდგენის ავტორიზაცია;
#   * იგივე canonical კოდი, სხვა ნომერი: ახალი ოქმი მხოლოდ მაშინ, როცა r.protocol_created_at > x.protocol_created_at
#     → ჩვეულებრივი დუბლიკატისა და ტევადობის შემოწმება; სხვა შემთხვევა → 409 removed_identity_review (ადმინის განხილვა);
#   * სხვა კოდი და სხვა ნომერი → აკრძალვა არ ეხება.
# აღდგენის ავტორიზაცია (dist_pool_restore_grants): ადმინი გასცემს ზუსტ ამოღებულ ჩანაწერებზე და კონკრეტულ Desktop ტოკენზე;
# სერვერი აძლევს ერთჯერად კოდს (ინახება მხოლოდ sha256). Desktop აგზავნის header-ით `X-QC-Restore-Grant` ახალ upload_key-ზე.
# boolean / client-ის დეკლარაცია არ ითვლება. ავტორიზაცია იხარჯება მხოლოდ წარმატებული ტრანზაქციისას (used_at + upload_key);
# ძველი key-ის replay ინახავს შენახულ პასუხს (replay — ყველა შემოწმებაზე ადრე). ხელახალი ამოღება აუქმებს გამოუყენებელს.
GRANT_TTL_H = 72
RESTORE_HEADER = "x-qc-restore-grant"


def grants_present(db) -> bool:
    """T-053: სესიის კავშირით (საკეტის ქვეშ მეორე checkout არა); კავშირის შეცდომა გადაეცემა — „არ არის“ არ არის."""
    return G.has_tables(db, "dist_pool_restore_grants")


def _pnum(v):
    return "".join(str(v or "").split()).upper()


def _ts(v):
    try:
        return S._parse_ts(v)
    except Exception:  # noqa: BLE001
        return None


def _code_hash(code):
    import hashlib
    return hashlib.sha256((code or "").strip().encode()).hexdigest()


def _removed_rows(db, items):
    keys = sorted({G.norm_code(it["cadcode"]) for it in items} - {""})
    protos = sorted({str(it["protocol_number"]).strip() for it in items} - {""})
    rows = {}
    for col, vals in ((DistPoolItem.cad_key, keys), (DistPoolItem.protocol_number, protos)):
        for i in range(0, len(vals), 500):
            for x in db.execute(select(DistPoolItem.id, DistPoolItem.cadcode, DistPoolItem.cad_key, DistPoolItem.protocol_number,
                                       DistPoolItem.removed_reason, DistPoolItem.record, DistPoolItem.upload_id)
                                .where(col.in_(vals[i:i + 500]), DistPoolItem.status == "removed",
                                       DistPoolItem.removed_reason.like(BAN + "%"))):
                rows[x.id] = x
    return rows


def _systems(db, upload_ids):
    out = {}
    if not upload_ids:
        return out
    for uid_, info in db.execute(select(DistPoolUpload.id, DistributionRun.source_info)
                                 .join(DistributionRun, DistributionRun.id == DistPoolUpload.distribution_run_id)
                                 .where(DistPoolUpload.id.in_(set(upload_ids)))):
        out[uid_] = ((info or {}).get("system") or "").strip().upper()
    return out


def _removed_ban(db, body, token=None, restore_code=None):
    """→ (grant | None, [ამოღებული id-ები, რომლებსაც ეს ატვირთვა აღადგენს]); აკრძალვა → ApiError 409."""
    items, system = body["items"], ((body.get("source") or {}).get("system") or "").strip().upper()
    rows = _removed_rows(db, items)
    grant = None
    if restore_code:
        if not grants_present(db):
            raise S.ApiError(409, {"error": "restore_grant_invalid", "capacity_version": CAPACITY_VERSION})
        from ..models import DistPoolRestoreGrant
        grant = db.scalar(select(DistPoolRestoreGrant).where(DistPoolRestoreGrant.code_hash == _code_hash(restore_code)))
        if (grant is None or grant.used_at is not None or grant.revoked_at is not None
                or grant.expires_at < dt.datetime.now() or token is None or grant.token_id != token.id):
            log.warning("pool upload rejected reason=restore_grant_invalid")
            raise S.ApiError(409, {"error": "restore_grant_invalid", "capacity_version": CAPACITY_VERSION})
    if not rows and grant is None:
        return None, []
    up_sys = _systems(db, [x.upload_id for x in rows.values()])
    by_proto, by_cad = defaultdict(list), defaultdict(list)
    for x in rows.values():
        by_proto[_pnum(x.protocol_number)].append(x)
        by_cad[x.cad_key].append(x)
    exact, review, restored = {}, {}, set()
    allowed = set(grant.item_ids or []) if grant is not None else set()

    def _ref(it, why):
        # wire კონტრაქტი (T-053-T-058-WIRE-CONTRACT.md): canonical cadcode + მოთხოვნის ოქმის ტექსტური ID + მიზეზი; PID / სახელი არა
        return {"cadcode": G.norm_code(it["cadcode"]), "protocol_number": str(it["protocol_number"]), "reason": why}

    for idx, it in enumerate(items):
        ck, pn = G.norm_code(it["cadcode"]), _pnum(it["protocol_number"])
        same = [x for x in by_proto.get(pn, []) if up_sys.get(x.upload_id, "") in ("", system)]
        if same:
            ids = {x.id for x in same}
            moved = [x for x in same if x.cad_key != ck]
            if moved:                                          # იგივე ოქმი, სხვა canonical კოდი — აღდგენითაც არა
                exact[idx] = _ref(it, "removed")
            elif ids <= allowed:                               # აღდგენა — სრული იდენტობა: სისტემა + ნომერი + კოდი
                restored |= ids
            else:
                exact[idx] = _ref(it, "removed")
            continue
        new_at = _ts(it.get("protocol_created_at"))
        for x in by_cad.get(ck, []):
            old_at = _ts((x.record or {}).get("protocol_created_at"))
            if not (new_at and old_at and new_at > old_at and up_sys.get(x.upload_id, "") in ("", system)):
                review[idx] = _ref(it, "identity_review")
                break
    if exact or review:
        # ერთი ფორმა: ორივე მიზეზი ერთად → removed_identity_review; items — ყველა დაზარალებული ოქმი (PUT-ის საზღვრებში)
        hits = {**exact, **review}
        err = "removed_identity_review" if review else "removed_requires_manual_restore"
        items_out = [hits[i] for i in sorted(hits)]
        log.warning("pool upload rejected reason=%s items=%d", err, len(items_out))
        raise S.ApiError(409, {"error": err, "capacity_version": CAPACITY_VERSION, "items": items_out,
                               "count": len(items_out)})
    if grant is not None and restored != allowed:              # ავტორიზაცია — ზუსტად მის ჩანაწერებზე, მთლიანად
        log.warning("pool upload rejected reason=restore_grant_mismatch")
        raise S.ApiError(409, {"error": "restore_grant_mismatch", "capacity_version": CAPACITY_VERSION,
                               "expected": len(allowed), "matched": len(restored)})
    return grant, sorted(restored)


def _consume_grant(db, grant, restored_ids, upload_key):
    """იმავე ტრანზაქციაში (ჩაწერის შემდეგ, commit-მდე): ავტორიზაცია გამოყენებულია; ამოღებული ჩანაწერები → adm_done:."""
    from sqlalchemy import update
    grant.used_at, grant.used_upload_key = dt.datetime.now(), upload_key
    for pid_, rr in db.execute(select(DistPoolItem.id, DistPoolItem.removed_reason)
                               .where(DistPoolItem.id.in_(restored_ids))).all():
        db.execute(update(DistPoolItem).where(DistPoolItem.id == pid_, DistPoolItem.removed_reason == rr)
                   .values(removed_reason=DONE + _code(rr)).execution_options(synchronize_session=False))


def _revoke_grants(db, removed_ids, now=None):
    """ხელახალი ამოღება: გამოუყენებელი ავტორიზაცია, რომლის ჩანაწერების წყაროს ოქმი ახლა ხელახლა ამოიღეს → გაუქმდება."""
    if not grants_present(db) or not removed_ids:
        return 0
    from sqlalchemy import update
    from ..models import DistPoolRestoreGrant
    now = now or dt.datetime.now()
    idents = {(_pnum(p), c) for p, c in db.execute(select(DistPoolItem.protocol_number, DistPoolItem.cad_key)
                                                   .where(DistPoolItem.id.in_(removed_ids)))}
    n = 0
    for g in db.scalars(select(DistPoolRestoreGrant).where(DistPoolRestoreGrant.used_at.is_(None),
                                                           DistPoolRestoreGrant.revoked_at.is_(None))):
        gi = {(_pnum(p), c) for p, c in db.execute(select(DistPoolItem.protocol_number, DistPoolItem.cad_key)
                                                   .where(DistPoolItem.id.in_(g.item_ids or [0])))}
        if gi & idents:
            n += db.execute(update(DistPoolRestoreGrant).where(DistPoolRestoreGrant.id == g.id)
                            .values(revoked_at=now).execution_options(synchronize_session=False)).rowcount
    return n


# ── ავტორიზებული აღდგენა (ადმინი): ერთჯერადი კოდის გაცემა ზუსტ ამოღებულ ჩანაწერებზე და კონკრეტულ Desktop ტოკენზე ──────
def restore_plan(db, block_keys) -> dict:
    """READ-ONLY: ამოღებული (adm:) ჩანაწერები მონიშნულ ბლოკებში, რომლებსაც მოქმედი ავტორიზაცია ჯერ არ აქვს; plan_hash."""
    keys = _keys(block_keys)
    covered = set()
    if grants_present(db):
        from ..models import DistPoolRestoreGrant
        now = dt.datetime.now()
        for g in db.scalars(select(DistPoolRestoreGrant).where(DistPoolRestoreGrant.used_at.is_(None),
                                                               DistPoolRestoreGrant.revoked_at.is_(None),
                                                               DistPoolRestoreGrant.expires_at > now)):
            covered |= set(g.item_ids or [])
    per = {k: [] for k in keys}
    for i in range(0, len(keys), 500):
        for pid_, bk in db.execute(select(DistPoolItem.id, DistPoolItem.block_key)
                                   .where(DistPoolItem.block_key.in_(keys[i:i + 500]), DistPoolItem.status == "removed",
                                          DistPoolItem.removed_reason.like(BAN + "%"))):
            if pid_ not in covered:
                per[bk].append(pid_)
    ident = [[k, sorted(v)] for k, v in per.items() if v]
    return {"blocks": [{"block_key": k, "codes": len(per[k]), "restorable": bool(per[k])} for k in keys],
            "restorable_blocks": len(ident), "restorable_codes": sum(len(v) for _, v in ident),
            "plan_hash": _plan_hash(["restore"] + ident), "_ids": [x for _, v in ident for x in v]}


def restore_tokens(db) -> list:
    """აქტიური Desktop ტოკენები (გამგზავნის არჩევანი): id + label. secret / digest არა."""
    from ..models import DistApiToken
    return [{"id": t.id, "label": t.label} for t in db.scalars(select(DistApiToken).where(DistApiToken.revoked.is_(False))
                                                               .order_by(DistApiToken.id))]


def create_restore_grant(db, actor, block_keys, expect_hash, token_id, request=None) -> dict:
    """საკეტის ქვეშ: plan ხელახლა → hash → ტოკენი აქტიურია → ერთჯერადი კოდი (sha256 ინახება) → audit (კოდის გარეშე).
    ამოღებული ჩანაწერი აკრძალული რჩება; ოქმები ბრუნდება მხოლოდ ამ ტოკენის ახალი ატვირთვით, ამ კოდით."""
    import secrets
    from ..models import DistApiToken, DistPoolRestoreGrant
    if not grants_present(db):
        raise RemovalError(503, {"error": "unavailable", "reason": "grants_table_missing"})
    with S._lock:
        try:
            G.begin_locked(db, "pool_restore")
            plan = restore_plan(db, block_keys)
            if not expect_hash or plan["plan_hash"] != expect_hash:
                raise RemovalError(409, {"error": "conflict", "reason": "plan_changed"})
            if not plan["_ids"]:
                raise RemovalError(409, {"error": "conflict", "reason": "nothing_to_restore"})
            tok = db.get(DistApiToken, int(token_id)) if str(token_id or "").isdigit() else None
            if tok is None or tok.revoked:
                raise RemovalError(422, {"error": "validation", "field": "token"})
            code = secrets.token_urlsafe(24)
            now = dt.datetime.now()
            g = DistPoolRestoreGrant(code_hash=_code_hash(code), token_id=tok.id, item_ids=plan["_ids"],
                                     created_by_id=actor.id if actor is not None else None, created_at=now,
                                     expires_at=now + dt.timedelta(hours=GRANT_TTL_H))
            db.add(g)
            db.flush()
            _audit(db, actor, "pool_restore_granted", "dist_pool_restore_grant", g.id,
                   {"blocks": [b["block_key"] for b in plan["blocks"] if b["restorable"]], "codes": len(plan["_ids"]),
                    "token_id": tok.id, "expires_hours": GRANT_TTL_H, "plan_hash": plan["plan_hash"]}, request)
            db.commit()
        except Exception:
            db.rollback()
            raise
    log.warning("pool restore granted blocks=%d codes=%d", plan["restorable_blocks"], len(plan["_ids"]))
    return {k: v for k, v in plan.items() if k != "_ids"} | {"code": code, "grant_id": g.id, "token_label": tok.label,
                                                            "expires_at": g.expires_at}


def revoke_restore_grant(db, actor, grant_id, request=None) -> bool:
    from sqlalchemy import update
    from ..models import DistPoolRestoreGrant
    with S._lock:
        try:
            G.begin_locked(db, "pool_restore")
            n = db.execute(update(DistPoolRestoreGrant).where(DistPoolRestoreGrant.id == grant_id,
                                                              DistPoolRestoreGrant.used_at.is_(None),
                                                              DistPoolRestoreGrant.revoked_at.is_(None))
                           .values(revoked_at=dt.datetime.now()).execution_options(synchronize_session=False)).rowcount
            if n:
                _audit(db, actor, "pool_restore_revoked", "dist_pool_restore_grant", grant_id, {"grant_id": grant_id}, request)
            db.commit()
        except Exception:
            db.rollback()
            raise
    return bool(n)


def restore_grants(db, limit=50) -> list:
    if not grants_present(db):
        return []
    from ..models import DistPoolRestoreGrant
    names = dict(db.execute(select(User.id, User.full_name)).all())
    now = dt.datetime.now()
    out = []
    for g in db.scalars(select(DistPoolRestoreGrant).order_by(DistPoolRestoreGrant.id.desc()).limit(limit)):
        st = ("used" if g.used_at else "revoked" if g.revoked_at else "expired" if g.expires_at < now else "active")
        out.append({"id": g.id, "codes": len(g.item_ids or []), "token_id": g.token_id, "by": names.get(g.created_by_id),
                    "created_at": g.created_at, "expires_at": g.expires_at, "used_at": g.used_at, "status": st})
    return out


# ── ადმინის სიები (READ-ONLY) ─────────────────────────────────────────────────────────────────────
def removal_candidates(db, limit=REMOVE_LIST_MAX) -> dict:
    """ღია ჩანაწერის მქონე ბლოკები — მთლიანად ღია (მოსანიშნი) და ნაწილობრივ მიცემული (დაცული); ამოღებული ბლოკები
    აკრძალვის სტატუსით. ამოღების / აღდგენის გადაწყვეტა მაინც plan-ია (საკეტის ქვეშ ხელახლა)."""
    is_open = case((DistPoolItem.status == "open", 1), else_=0)
    rows = db.execute(
        select(DistPoolItem.block_key, func.min(DistPoolItem.zone), func.min(DistPoolItem.manager_id),
               func.sum(is_open), func.count(), func.min(DistPoolItem.created_at))
        .where(DistPoolItem.status.in_(("open", "assigned")))
        .group_by(DistPoolItem.block_key).having(func.sum(is_open) > 0)
        .order_by(func.min(DistPoolItem.created_at), DistPoolItem.block_key)).all()
    names = dict(db.execute(select(User.id, User.full_name)).all())
    full, partial = [], []
    for bk, zone, mid, n_open, n_all, first in rows:
        r = {"block_key": bk, "zone": zone, "manager": names.get(mid), "open": int(n_open or 0),
             "assigned": int(n_all - (n_open or 0)), "since": first}
        (partial if r["assigned"] else full).append(r)
    covered = set()
    if grants_present(db):
        from ..models import DistPoolRestoreGrant
        now = dt.datetime.now()
        for g in db.scalars(select(DistPoolRestoreGrant).where(DistPoolRestoreGrant.used_at.is_(None),
                                                               DistPoolRestoreGrant.revoked_at.is_(None),
                                                               DistPoolRestoreGrant.expires_at > now)):
            covered |= set(g.item_ids or [])
    removed = {}
    for pid_, bk, zone, rr, ck, pn in db.execute(
            select(DistPoolItem.id, DistPoolItem.block_key, DistPoolItem.zone, DistPoolItem.removed_reason,
                   DistPoolItem.cad_key, DistPoolItem.protocol_number)
            .where(DistPoolItem.status == "removed", DistPoolItem.removed_reason.like(BAN + "%"))
            .order_by(DistPoolItem.block_key, DistPoolItem.cad_key, DistPoolItem.protocol_number)):
        r = removed.setdefault(bk, {"block_key": bk, "zone": zone, "banned": 0, "allowed": 0, "reason": None,
                                    "protocols": []})
        r["allowed" if pid_ in covered else "banned"] += 1
        r["reason"] = r["reason"] or REMOVE_REASON_LABELS.get(_code(rr), _code(rr))
        # T-053 P3 (UI): ამოღებული ბლოკის **სრული** ოქმების სია, wire items[]-ის ფორმით — canonical კოდი + ოქმის ტექსტური ID
        # (წამყვანი ნულებით, ლიმიტის გარეშე). 🔐 PID / სახელი / record არა. ლოგიკას არ ცვლის — მხოლოდ ჩვენებისთვის.
        r["protocols"].append({"cadcode": ck, "protocol_number": str(pn)})
    removed = list(removed.values())
    return {"full": full[:limit], "full_total": len(full), "full_items": sum(r["open"] for r in full),
            "partial": partial[:limit], "partial_total": len(partial), "limit": limit, "removed": removed[:limit]}


def removal_history(db, limit=50) -> list:
    """ამოღება / აღდგენის დაშვება — AuditLog-იდან: ვინ, როდის, მიზეზი, ბლოკები, რაოდენობა."""
    out = []
    labels = {"pool_blocks_removed": "ამოღება", "pool_restore_granted": "აღდგენის კოდი გაიცა",
              "pool_restore_revoked": "აღდგენის კოდი გაუქმდა"}
    for a in db.scalars(select(AuditLog).where(AuditLog.action.in_(tuple(labels)))
                        .order_by(AuditLog.id.desc()).limit(limit)):
        d = a.detail or {}
        rem = a.action == "pool_blocks_removed"
        out.append({"id": a.id, "at": a.at, "actor": a.actor.full_name if a.actor else None, "action": labels[a.action],
                    "reason": REMOVE_REASON_LABELS.get(d.get("reason"), d.get("reason")) if rem else None,
                    "blocks": d.get("blocks") or [], "items": d.get("items" if rem else "codes") or 0})
    return out
