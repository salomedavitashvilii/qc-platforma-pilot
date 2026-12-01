# -*- coding: utf-8 -*-
"""T-058 §3–4 — კოდის ყველა ოქმის სია (protocol_numbers): v1.4 ვალიდაცია, შენახვა და ისტორიული backfill.
კონტრაქტი: 03_DOCUMENTATION/api-contracts/T-058-pid-protocols-v1.4.md.

• v1.4 = body["schema"] == "qc.distribution.pool.v1.4"; v1.3 ("qc.distribution.pool.v1") უცვლელად მიიღება.
• თითო ელემენტზე: `protocol_numbers` — არაცარიელი decimal სტრიქონები, უნიკალური (რიცხვითი მნიშვნელობითაც), რიცხვითი
  ზრდადობით; არჩეული `protocol_number` სიაშია; `protocol_count == len(protocol_numbers)`; 999-იანი ზღვარი მხოლოდ v1.4-ზე
  მოხსნილია (პრაქტიკული ზღვარი — 5 000 / 24 MiB HTTP სხეული). დარღვევა → 422, ნაწილობრივი მიღება არ ხდება.
• შენახვა: source_protocol_sets (source_system + canonical cad_key) + source_protocol_numbers. ძველი snapshot ახალს
  ვერ გადაწერს; იგივე checksum → no-op. QC ოქმს არ ქმნის; lookup / conflict / D3 / T-053-ის აკრძალვა / PID — ხელუხლებელი.
• backfill (ადმინისტრაციული, PUT-ისგან დამოუკიდებელი): dry-run → რაოდენობები (ახალი / განახლდება / უცვლელი / ძველი
  snapshot / კონფლიქტი); apply — მხოლოდ იგივე manifest digest-ითა და ნანახ ვერსიებზე (stale → უარი), პაკეტებად, საერთო
  საკეტის ქვეშ. ცარიელი / გაურკვეველი წყარო არსებულ სიას არ გადაწერს.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from sqlalchemy import delete, func, select

from ..models import SourceProtocolNumber, SourceProtocolSet
from . import cad_guard as G
from . import distribution_api as S

V13, V14 = "qc.distribution.pool.v1", "qc.distribution.pool.v1.4"
WRITE_SCHEMAS = (V13, V14)
SCHEMA_FILE = {V13: "pool.request", V14: "pool.request.v1_4"}
BACKFILL_MAX = 5000
TABLES = ("source_protocol_sets", "source_protocol_numbers")


class MetadataUnavailable(RuntimeError):
    """v1.4: მეტამონაცემის საცავი ვერ დადასტურდა ჩაწერისას → ატვირთვა ატომურად უქმდება (არა ჩუმი 201)."""


def present(db) -> bool:
    """T-053: სესიის კავშირით (საკეტის ქვეშ მეორე checkout არა). კავშირის შეცდომა გადაეცემა — „ცხრილი არ არის“ არ არის."""
    return G.has_tables(db, *TABLES)


def write_versions(db) -> list:
    """capacity GET-ის `write_versions` (Codex-ის შეთანხმებული ერთადერთი capability): v1.4 — მხოლოდ საცავის არსებობისას."""
    return ["1.3", "1.4"] if present(db) else ["1.3"]


def schema_file(body, db) -> str:
    s = body.get("schema") if isinstance(body, dict) else None
    if s == V14 and not present(db):
        raise S.ApiError(422, {"error": "validation", "errors": [
            {"index": None, "cadcode": None, "field": "schema", "reason": "unsupported"}]})
    return SCHEMA_FILE.get(s, "pool.request")


def _numbers_errors(body, i, it) -> list:
    nums = it.get("protocol_numbers") or []
    errs = []
    vals = [int(n) for n in nums]
    if len(set(vals)) != len(vals):
        errs.append(S._err(body, ["items", i, "protocol_numbers"], "duplicate"))
    elif vals != sorted(vals):
        errs.append(S._err(body, ["items", i, "protocol_numbers"], "order"))
    if str(it["protocol_number"]) not in nums:
        errs.append(S._err(body, ["items", i, "protocol_number"], "not_in_protocol_numbers"))
    if it["protocol_count"] != len(nums):
        errs.append(S._err(body, ["items", i, "protocol_count"], "count_mismatch"))
    return errs


def validate_v14(body) -> list:
    if body.get("schema") != V14:
        return []
    out = []
    for i, it in enumerate(body["items"]):
        out += _numbers_errors(body, i, it)
    return out


def _checksum(nums) -> str:
    return hashlib.sha256(",".join(nums).encode()).hexdigest()


def _upsert(db, system, cad_key, nums, snapshot, snapshot_at, now) -> str:
    """→ "new" | "updated" | "same" | "older". საკეტი — გამომძახებლის."""
    ck = _checksum(nums)
    s = db.scalar(select(SourceProtocolSet).where(SourceProtocolSet.source_system == system,
                                                  SourceProtocolSet.cad_key == cad_key))
    if s is None:
        s = SourceProtocolSet(source_system=system, cad_key=cad_key, snapshot=snapshot, snapshot_at=snapshot_at,
                              version=1, checksum=ck, protocol_count=len(nums), updated_at=now)
        db.add(s)
        db.flush()
        db.add_all([SourceProtocolNumber(set_id=s.id, protocol_id=n) for n in nums])
        return "new"
    if s.snapshot_at and snapshot_at and snapshot_at < s.snapshot_at:
        return "older"                                    # ძველი snapshot ახალს ვერ გადაწერს
    if s.checksum == ck:
        return "same"
    db.execute(delete(SourceProtocolNumber).where(SourceProtocolNumber.set_id == s.id))
    db.add_all([SourceProtocolNumber(set_id=s.id, protocol_id=n) for n in nums])
    s.snapshot, s.snapshot_at, s.checksum, s.protocol_count = snapshot, snapshot_at, ck, len(nums)
    s.version, s.updated_at = (s.version or 1) + 1, now
    return "updated"


def store_upload(db, body):
    """put_pool-ის ტრანზაქციაში (საკეტის ქვეშ, ჩაწერის შემდეგ): v1.4 ელემენტების სია → საცავი. v1.3 → არაფერი.
    T-053: v1.4 და საცავი ვერ დადასტურდა / ჩაწერა ჩავარდა → შეცდომა → put_pool მთელ ტრანზაქციას აბრუნებს (ოქმი, PID,
    grant, idempotency ჩანაწერი — არაფერი რჩება) და იგივე key / bytes უსაფრთხოდ მეორდება. 201 მეტამონაცემის გარეშე — არა."""
    if body.get("schema") != V14:
        return {}
    if not present(db):
        raise MetadataUnavailable("protocol metadata tables are not present")
    src = body["source"]
    snap_at = S.to_tbilisi_naive(S._parse_ts(src["snapshot_at"]))
    rows = [(G.norm_code(it["cadcode"]), list(it["protocol_numbers"])) for it in body["items"]]
    return _upsert_many(db, src["system"], rows, src["snapshot"], snap_at, dt.datetime.now())


def _upsert_many(db, system, rows, snapshot, snapshot_at, now) -> dict:
    """T-053-SCALE-5000: `_upsert`-ის იგივე წესი (new / updated / same / older), პაკეტად — PUT-ის საკეტი მოკლდება.
    ადრე თითო კოდზე SELECT + INSERT set + INSERT numbers (5000 ელემენტი → ~15 000 SQL, ~8 წმ საკეტი); ახლა: SELECT 500
    კოდზე, ახალი ნაკრებები ერთი INSERT … RETURNING-ით (1000-იანი ნაწილებით), ნომრები executemany-ით.
    rows = [(cad_key, nums)] — cad_key ერთ ატვირთვაში უნიკალურია (validate_upload: duplicate → 422). საკეტი — გამომძახებლის."""
    from sqlalchemy import insert
    out, cur = {}, {}
    keys = [k for k, _ in rows]
    for i in range(0, len(keys), 500):
        for s in db.scalars(select(SourceProtocolSet).where(SourceProtocolSet.source_system == system,
                                                            SourceProtocolSet.cad_key.in_(keys[i:i + 500]))):
            cur[s.cad_key] = s
    new, upd = [], []
    for ck, nums in rows:
        s, chk = cur.get(ck), _checksum(nums)
        if s is None:
            r = "new"
            new.append((ck, nums, chk))
        elif s.snapshot_at and snapshot_at and snapshot_at < s.snapshot_at:
            r = "older"                                   # ძველი snapshot ახალს ვერ გადაწერს
        elif s.checksum == chk:
            r = "same"
        else:
            r = "updated"
            upd.append((s, nums, chk))
        out[r] = out.get(r, 0) + 1
    numbers = []
    for i in range(0, len(new), 1000):
        part = new[i:i + 1000]
        ids = dict(db.execute(insert(SourceProtocolSet).returning(SourceProtocolSet.cad_key, SourceProtocolSet.id),
                              [{"source_system": system, "cad_key": ck, "snapshot": snapshot, "snapshot_at": snapshot_at,
                                "version": 1, "checksum": chk, "protocol_count": len(nums), "updated_at": now}
                               for ck, nums, chk in part]).all())
        numbers += [{"set_id": ids[ck], "protocol_id": n} for ck, nums, _ in part for n in nums]
    if upd:
        sids = [s.id for s, _, _ in upd]
        for i in range(0, len(sids), 500):
            db.execute(delete(SourceProtocolNumber).where(SourceProtocolNumber.set_id.in_(sids[i:i + 500])))
        for s, nums, chk in upd:
            numbers += [{"set_id": s.id, "protocol_id": n} for n in nums]
            s.snapshot, s.snapshot_at, s.checksum, s.protocol_count = snapshot, snapshot_at, chk, len(nums)
            s.version, s.updated_at = (s.version or 1) + 1, now
    for i in range(0, len(numbers), 5000):
        db.execute(insert(SourceProtocolNumber), numbers[i:i + 5000])
    return out


# ── ისტორიული backfill ────────────────────────────────────────────────────────
class BackfillError(Exception):
    def __init__(self, status, body):
        super().__init__(body.get("error"))
        self.status, self.body = status, body


def _manifest_digest(m) -> str:
    return hashlib.sha256(json.dumps(m, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _validate_manifest(m):
    errs = []
    if not isinstance(m, dict) or m.get("schema") != "qc.distribution.protocols.backfill.v1":
        raise BackfillError(422, {"error": "validation", "field": "schema"})
    src = m.get("source") or {}
    if src.get("system") != "REGFIELDALL" or not str(src.get("snapshot") or "").strip() \
            or S._parse_ts(src.get("snapshot_at") or "") is None:
        raise BackfillError(422, {"error": "validation", "field": "source"})
    items = m.get("items")
    if not isinstance(items, list) or not items:
        raise BackfillError(422, {"error": "validation", "field": "items"})
    if len(items) > BACKFILL_MAX:
        raise BackfillError(413, {"error": "too_large", "max_items": BACKFILL_MAX})
    seen = set()
    for i, it in enumerate(items):
        cad, nums = (it or {}).get("cadcode"), (it or {}).get("protocol_numbers")
        ck = G.norm_code(cad or "")
        if not ck:
            errs.append({"index": i, "field": "cadcode", "reason": "empty_after_clean"})
        elif ck in seen:
            errs.append({"index": i, "field": "cadcode", "reason": "duplicate"})
        seen.add(ck)
        if not isinstance(nums, list) or not nums:               # ცარიელი სია — არსებულს არ გადაწერს
            errs.append({"index": i, "field": "protocol_numbers", "reason": "empty"})
            continue
        if any(not isinstance(n, str) or not n.isascii() or not n.isdigit() or len(n) > 32 for n in nums):
            errs.append({"index": i, "field": "protocol_numbers", "reason": "pattern"})
            continue
        vals = [int(n) for n in nums]
        if len(set(vals)) != len(vals):
            errs.append({"index": i, "field": "protocol_numbers", "reason": "duplicate"})
        elif vals != sorted(vals):
            errs.append({"index": i, "field": "protocol_numbers", "reason": "order"})
    if errs:
        raise BackfillError(422, {"error": "validation", "errors": errs[:S.ERRORS_MAX]})
    return src


def backfill_plan(db, manifest) -> dict:
    """READ-ONLY: თითო კოდზე new / update / same / older + manifest digest და ნანახი ვერსიები."""
    if not present(db):
        raise BackfillError(503, {"error": "unavailable", "reason": "tables_missing"})
    src = _validate_manifest(manifest)
    snap_at = S.to_tbilisi_naive(S._parse_ts(src["snapshot_at"]))
    keys = [G.norm_code(it["cadcode"]) for it in manifest["items"]]
    cur = {}
    for i in range(0, len(keys), 500):
        for s in db.scalars(select(SourceProtocolSet).where(SourceProtocolSet.source_system == src["system"],
                                                            SourceProtocolSet.cad_key.in_(keys[i:i + 500]))):
            cur[s.cad_key] = s
    counts = {"new": 0, "update": 0, "same": 0, "older": 0}
    seen = {}
    for it, ck in zip(manifest["items"], keys):
        s = cur.get(ck)
        seen[ck] = s.version if s else 0
        if s is None:
            counts["new"] += 1
        elif s.snapshot_at and snap_at < s.snapshot_at:
            counts["older"] += 1
        elif s.checksum == _checksum(it["protocol_numbers"]):
            counts["same"] += 1
        else:
            counts["update"] += 1
    return {"counts": counts, "items": len(keys), "digest": _manifest_digest(manifest),
            "seen_version": hashlib.sha256(json.dumps(sorted(seen.items())).encode()).hexdigest()}


def backfill_apply(db, manifest, expect_digest, expect_seen, batch=500) -> dict:
    """საერთო საკეტის ქვეშ: plan ხელახლა → digest + ნანახი ვერსიები → პაკეტებად upsert (ერთი ტრანზაქცია თითო პაკეტზე,
    checkpoint = დამუშავებული ელემენტების რაოდენობა). განმეორება უსაფრთხოა (same / older → no-op)."""
    with S._lock:
        try:
            G.begin_locked(db, "protocol_backfill")
            plan = backfill_plan(db, manifest)
            if plan["digest"] != expect_digest or plan["seen_version"] != expect_seen:
                raise BackfillError(409, {"error": "conflict", "reason": "stale"})
            src = manifest["source"]
            snap_at = S.to_tbilisi_naive(S._parse_ts(src["snapshot_at"]))
            now = dt.datetime.now()
            res = {"new": 0, "updated": 0, "same": 0, "older": 0}
            done = 0
            items = manifest["items"]
            for i in range(0, len(items), batch):
                if i:
                    G.begin_locked(db, "protocol_backfill")
                for it in items[i:i + batch]:
                    r = _upsert(db, src["system"], G.norm_code(it["cadcode"]), list(it["protocol_numbers"]),
                                src["snapshot"], snap_at, now)
                    res[r] += 1
                db.commit()
                done = min(len(items), i + batch)
        except Exception:
            db.rollback()
            raise
    return res | {"processed": done, "digest": plan["digest"]}


def count_for(db, system, cadcode):
    s = db.scalar(select(SourceProtocolSet).where(SourceProtocolSet.source_system == system,
                                                  SourceProtocolSet.cad_key == G.norm_code(cadcode)))
    return None if s is None else {"protocol_count": s.protocol_count, "snapshot": s.snapshot, "version": s.version}


def for_item(db, cadcode, system="REGFIELDALL"):
    """ოქმის გვერდის route context (READ-ONLY; UI-ს — UI Claude ფლობს items/detail.html-ს): კოდის ყველა ოქმის რაოდენობა
    და **სრული** სია (ტექსტად, წამყვანი ნულებით, რიცხვითი რიგით) — ან None, თუ წყაროს მეტამონაცემი არ არის (არა 0).
    კომპაქტური „+N“ მხოლოდ UI-ში, თუ სრული სიის ნახვაც შესაძლებელია. 🔐 მხოლოდ წყაროს ოქმის ID-ები; PID / სახელი არა."""
    if not cadcode or not present(db):
        return None
    s = db.scalar(select(SourceProtocolSet).where(SourceProtocolSet.source_system == system,
                                                  SourceProtocolSet.cad_key == G.norm_code(cadcode)))
    if s is None:
        return None
    nums = [n for (n,) in db.execute(select(SourceProtocolNumber.protocol_id)
                                     .where(SourceProtocolNumber.set_id == s.id))]
    nums.sort(key=lambda n: (int(n), n))
    return {"count": s.protocol_count, "numbers": nums, "snapshot": s.snapshot, "snapshot_at": s.snapshot_at,
            "version": s.version}


def totals(db) -> dict:
    if not present(db):
        return {"sets": 0, "numbers": 0}
    return {"sets": db.scalar(select(func.count()).select_from(SourceProtocolSet)) or 0,
            "numbers": db.scalar(select(func.count()).select_from(SourceProtocolNumber)) or 0}
