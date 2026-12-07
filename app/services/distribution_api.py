# -*- coding: utf-8 -*-
"""T-042 — Desktop-იდან განაწილების API (კონტრაქტი: docs/api/distribution-v1.md, v1.1).

🔐 მოკლედ:
- ტოკენი მიბმულია ერთ მომხმარებელზე (admin / qc_manager); ავტორი ყველგან — ტოკენის მფლობელი (არა სხეული).
- run — ერთი ტრანზაქცია და ერთი საკეტი (PostgreSQL: pg_advisory_xact_lock; ყველგან — პროცესის Lock).
- პირადი ნომერი: მხოლოდ მიბმისთვის; ინახება მხოლოდ `item_person_pids`-ში და მხოლოდ QCP_DIST_STORE_PID=1-ზე.
  ის არ ხვდება პასუხში, შეცდომაში, ლოგში, audit_log-ში, qc_events-ში, distribution_runs-ში და dist_api_runs-ში.
  მოთხოვნის სხეული არ ინახება (მხოლოდ SHA-256).
- შეცდომის ტექსტში მომხმარებლის მიერ გაგზავნილი მნიშვნელობა არ ბრუნდება (გარდა cadcode / protocol_number-ისა).
"""
import datetime as dt
import hashlib
import json
import logging
import re
import threading
from collections import Counter
from pathlib import Path

from sqlalchemy import delete, func, insert, inspect, literal, select, text, update

from .. import config
from .. import domain as D
from ..config import SESSION_COOKIE
from ..db import engine
from ..models import (Attachment, AuditLog, CadProtocolCount, DistApiRun, DistApiToken, DistributionRun,
                      EmailMessage, FeedbackNote, ItemPerson, ItemPersonPid, PreqcApiToken, PreqcCheck,
                      PreqcValidation, Presence, QcEvent, QcItem, QcItemCode, QcReview, User, UserRole,
                      VerdictRequest)
from .distribution import algo
from . import pid_store  # T-045 (საბოლოო): normalize / D-7, ღია ტექსტი
from .people import clean_name, name_key
from .qc_notes import TBILISI

log = logging.getLogger("qcp.distribution_api")

TABLES = ("dist_api_tokens", "dist_api_runs", "item_person_pids")
BASE = "/api/v1/distribution"
SOURCE = "desktop"
LOOKUP_MAX, LOOKUP_BODY = 5000, 1024 * 1024
RUN_MAX = 5000                          # ოქმი run-ში
RUN_BODY = 24 * 1024 * 1024             # 25 165 824 ბაიტი — run-ის სხეული (v1.2, P1-02); 5000-ისგან დამოუკიდებელი ლიმიტი
RETRY_AFTER_S = 15                      # 503 (სხვა run მუშავდება) → Retry-After
ERRORS_MAX = 200
CHUNK = 500
RUN_KEY_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SCHEMA_DIR = Path(__file__).resolve().parents[2] / "docs" / "api" / "distribution-v1"
DECIDERS = (D.ADMIN, D.QC_MANAGER)

# კოდის ნორმალიზაცია და საერთო საკეტი — app/services/cad_guard.py (T-043; T-042-ის ქცევა უცვლელია: 29 whitespace
# სიმბოლო, Python = SQL; advisory key 420042). აქ — იგივე სახელებით (ტესტები / თავსებადობა).
from .cad_guard import LOCK_KEY, WS, _WS_TABLE, begin_locked as _cad_begin_locked, norm_code, norm_code_sql  # noqa: E402,F401

_lock = threading.Lock()
# 🔐 v1.2 §7.7: ერთი აქტიური run-ის მოთხოვნა სერვისზე (პროცესზე) — non-blocking, სხეულის წაკითხვამდე.
#    მხოლოდ PUT /runs; სხვა endpoint-ები და QC ამას არ ეხება. ერთი worker — deployment-ის მოთხოვნა.
run_guard = threading.BoundedSemaphore(1)


def worker_status(env=None, argv=None):
    """v1.2 §7.7: worker-ების კონფიგურაცია (QCP_DIST_API=1-ზე — ყოველთვის ლოგში). → (risk, ტექსტი) ან None.
    ფაქტობრივ რაოდენობას აპლიკაცია საიმედოდ ვერ ადგენს (uvicorn-ის --workers / Render-ის start command გარედანაა) —
    ამიტომ რიცხვი არ იბეჭდება, მხოლოდ ის, რაც ჩანს (WEB_CONCURRENCY, --workers argv-ში), და გადამოწმების მითითება."""
    import os
    import sys
    env = os.environ if env is None else env
    argv = sys.argv if argv is None else argv
    if str(env.get("QCP_DIST_API", "0")) != "1":
        return None
    wc = str(env.get("WEB_CONCURRENCY", "") or "").strip()
    flag = None
    for i, a in enumerate(argv):
        if a == "--workers" and i + 1 < len(argv):
            flag = str(argv[i + 1]).strip()
        elif a.startswith("--workers="):
            flag = a.split("=", 1)[1].strip()
    seen = [f"WEB_CONCURRENCY={wc or 'unset'}", f"--workers={flag if flag is not None else 'not visible'}"]
    risk = any(v.isdigit() and int(v) > 1 for v in (wc, flag or ""))
    text = ("T-042 workers: " + ("RISK - multi-worker setting detected" if risk else "no multi-worker setting detected")
            + " (" + ", ".join(seen) + "). The actual worker count cannot be verified from inside the app - check the "
            "Render startup log (uvicorn: 'Started server process' = single worker, 'Started parent process' = "
            "several). The one-active-run guard requires a single worker (docs/api/distribution-v1.md section 7.7).")
    return risk, text


def worker_warning(env=None, argv=None):
    """მხოლოდ რისკის ტექსტი (თავსებადობა) — None, თუ რისკი არ ჩანს."""
    st = worker_status(env, argv)
    return st[1] if st and st[0] else None


_ws = worker_status()
if _ws:                                         # 🔐 ყოველთვის ჩანს (WARNING — lastResort handler-ითაც)
    log.warning(_ws[1])
_present = False


class ApiError(Exception):
    def __init__(self, status, body, headers=None):
        super().__init__(status)
        self.status, self.body, self.headers = status, body, headers or {}


def canonical_key(body) -> str:
    """Idempotency-Key — კონტრაქტი §7.2 (Desktop იმავეს ითვლის)."""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def present(db=None) -> bool:
    """სამივე ცხრილი არსებობს? (migration-only). დადებითი პასუხი ინახება — ცხრილი აღარ ქრება.
    T-053: ცივ cache-ზე — **მხოლოდ სესიის კავშირით** (`cad_guard.has_tables`), არასოდეს pool-ის მეორე კავშირით.
    db=None (ნავიგაცია) — კავშირს არ ხსნის, მხოლოდ cache (ივსება startup-ზე, main._lifespan, და პირველივე db-იან
    შემოწმებაზე). უარყოფითი პასუხი არ ინახება → migration შემდეგივე db-იან შემოწმებაზე ჩანს."""
    global _present
    if not _present and db is not None:
        from .cad_guard import has_tables
        _present = has_tables(db, *TABLES)
    return _present


def _has_table(db, name) -> bool:
    from .cad_guard import has_tables                      # T-053: სესიის კავშირით — საკეტის ქვეშ მეორე checkout არ ხდება
    return has_tables(db, name)


# ── JSON Schema ──────────────────────────────────────────────────────────
_validators = {}


def _validator(name):
    if name not in _validators:
        from jsonschema import Draft202012Validator
        doc = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))
        _validators[name] = Draft202012Validator(doc)
    return _validators[name]


_REASON = {"required": "required", "minLength": "required", "type": "type", "const": "type", "enum": "type",
           "additionalProperties": "type", "pattern": "pattern", "format": "pattern", "maxLength": "too_long",
           "minimum": "range", "maximum": "range", "minItems": "range", "maxItems": "range",
           "maxProperties": "range", "propertyNames": "pattern"}


def _field(path) -> str:
    out = ""
    for p in path:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out


def _err(body, path, reason):
    path = list(path)
    index = path[1] if len(path) > 1 and path[0] == "items" and isinstance(path[1], int) else None
    cad = None
    if index is not None:
        it = (body.get("items") or [])[index] if isinstance(body.get("items"), list) else None
        c = it.get("cadcode") if isinstance(it, dict) else None
        cad = c if isinstance(c, str) and len(c) <= 64 else None
    return {"index": index, "cadcode": cad, "field": _field(path)[:120], "reason": reason}


def _schema_errors(name, body) -> list:
    out = []
    for e in sorted(_validator(name).iter_errors(body), key=lambda e: list(map(str, e.absolute_path))):
        path = list(e.absolute_path)
        if e.validator == "required" and isinstance(e.instance, dict):
            missing = [k for k in e.validator_value if k not in e.instance]
            path += missing[:1]
        reason = _REASON.get(e.validator, "type")
        if reason == "pattern" and path and str(path[-1]).endswith("_at"):
            reason = "timezone_required"
        out.append(_err(body, path, reason))
    return out


def _validation_error(errors):
    body = {"error": "validation", "errors": errors[:ERRORS_MAX]}
    if len(errors) > ERRORS_MAX:
        body["truncated"] = True
    return ApiError(422, body)


def _parse_ts(v):
    try:
        t = dt.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def to_tbilisi_naive(t: dt.datetime) -> dt.datetime:
    """§5: ზონიანი დრო → თბილისი (UTC+4) → ზონის გარეშე (როგორც სხვა იმპორტებში)."""
    return t.astimezone(TBILISI).replace(tzinfo=None)


# ── ავტორიზაცია ───────────────────────────────────────────────────────────
def gate(db):
    if not config.DIST_API:
        raise ApiError(404, {"error": "not_found"})
    if not present(db):
        raise ApiError(503, {"error": "unavailable"})


def authenticate(request, db):
    """→ (token, user). 🔐 სესიის cookie — არა; Pre-QC-ის ტოკენი → 403; secret არ ილოგება."""
    if SESSION_COOKIE in request.cookies:
        raise ApiError(403, {"error": "forbidden", "reason": "session_cookie"})
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise ApiError(401, {"error": "unauthorized"})
    parts = headers[0].split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or len(parts[1]) > 512:
        raise ApiError(401, {"error": "unauthorized"})
    digest = hashlib.sha256(parts[1].encode()).hexdigest()
    tok = db.scalar(select(DistApiToken).where(DistApiToken.digest == digest))
    if tok is None or tok.revoked:
        if tok is None and db.scalar(select(PreqcApiToken.id).where(PreqcApiToken.digest == digest)) is not None:
            raise ApiError(403, {"error": "forbidden", "reason": "wrong_token_scope"})
        raise ApiError(401, {"error": "unauthorized"})
    user = db.get(User, tok.user_id)
    if user is None or not user.active or not user.has_role(*DECIDERS):
        raise ApiError(403, {"error": "forbidden", "reason": "owner_not_allowed"})
    return tok, user


def owner_role(user) -> str:
    return D.ADMIN if user.has_role(D.ADMIN) else D.QC_MANAGER


def issue_token(db, label: str, user: User):
    """→ (id, raw secret). secret მხოლოდ ერთხელ ბრუნდება (scripts/dist_token.py)."""
    import secrets
    if not user.active or not user.has_role(*DECIDERS):
        raise ValueError("token owner must be an active admin or qc_manager")
    raw = secrets.token_urlsafe(32)
    tok = DistApiToken(label=label[:64], digest=hashlib.sha256(raw.encode()).hexdigest(), user_id=user.id)
    db.add(tok)
    db.commit()
    return tok.id, raw


# ── context ─────────────────────────────────────────────────────────────
def _participants(db):
    from .distributor_import import participants
    p = participants(db)
    return ({i: n for i, n in p["operators"]}, {i: n for i, n in p["managers"]})


def context(db) -> dict:
    ops, mgrs = _participants(db)
    base = (QcItem.checked_at.is_not(None), QcItem.kind == D.SYSTEMATIC, QcItem.state != D.ARCHIVED)
    by_manager = [{"manager_id": m, "codes": n} for m, n in db.execute(
        select(QcItem.field_manager_id, func.count(func.distinct(QcItem.cadcode)))
        .where(*base, QcItem.field_manager_id.is_not(None))
        .group_by(QcItem.field_manager_id).order_by(QcItem.field_manager_id))]
    codes_by_key = {}
    for cad, full, raw in db.execute(
            select(QcItem.cadcode, User.full_name, ItemPerson.name)
            .join(ItemPerson, (ItemPerson.item_id == QcItem.id) & (ItemPerson.kind == D.P_SURVEYOR)
                  & ItemPerson.is_primary.is_(True))
            .outerjoin(User, User.id == ItemPerson.user_id).where(*base)):
        k = name_key(full or raw)
        if k:
            codes_by_key.setdefault(k, set()).add(cad)
    return {
        "schema": "qc.distribution.context.v1",
        "server_time": dt.datetime.now(TBILISI).replace(microsecond=0).isoformat(),
        "operators": [{"id": i, "name": n, "name_key": name_key(n)} for i, n in ops.items()],
        "managers": [{"id": i, "name": n, "name_key": name_key(n)} for i, n in mgrs.items()],
        "checked": {"by_manager": by_manager,
                    "by_surveyor": [{"name_key": k, "codes": len(v)} for k, v in sorted(codes_by_key.items())]},
    }


# ── lookup ──────────────────────────────────────────────────────────────
def _items_by_codes(db, codes, cols):
    codes = sorted({c for c in codes if c})
    expr = norm_code_sql(QcItem.cadcode)
    for i in range(0, len(codes), CHUNK):
        yield from db.execute(select(*cols).where(expr.in_(codes[i:i + CHUNK])))


def lookup(db, body) -> dict:
    if isinstance(body, dict) and any(isinstance(body.get(k), list) and len(body[k]) > LOOKUP_MAX
                                      for k in ("cadcodes", "protocol_numbers")):
        raise ApiError(413, {"error": "too_large"})
    errs = _schema_errors("lookup.request", body)
    if errs:
        raise _validation_error(errs)
    codes = {norm_code(c) for c in body["cadcodes"]} - {""}
    protos = set(body["protocol_numbers"])
    cols = (QcItem.id, QcItem.cadcode, QcItem.protocol_number, QcItem.kind, QcItem.state)
    rows = {r.id: r for r in _items_by_codes(db, codes, cols)}
    plist = sorted(protos)
    for i in range(0, len(plist), CHUNK):
        for r in db.execute(select(*cols).where(QcItem.protocol_number.in_(plist[i:i + CHUNK]))):
            rows[r.id] = r
    out = []
    for r in rows.values():
        c, p = norm_code(r.cadcode) in codes, r.protocol_number in protos
        out.append({"cadcode": r.cadcode, "protocol_number": r.protocol_number, "kind": r.kind, "state": r.state,
                    "match": "both" if c and p else "cadcode" if c else "protocol"})
    from . import pool                                   # T-044 §2.4 — ღია აუზის ჩანაწერები: state = "pool"
    out += pool.lookup_rows(db, codes, protos)
    out.sort(key=lambda x: (x["cadcode"], x["protocol_number"]))
    return {"existing": out}


# ── run: ვალიდაცია ──────────────────────────────────────────────────────
def validate_run(db, run_key, body, header_key, user):
    """→ (key, ops, mgrs). 🔐 შეცდომა მნიშვნელობას არ აბრუნებს."""
    if isinstance(body, dict) and isinstance(body.get("items"), list) and len(body["items"]) > RUN_MAX:
        raise ApiError(413, {"error": "too_large"})
    key = canonical_key(body)
    if header_key != key:
        raise ApiError(422, {"error": "idempotency_key_mismatch"})
    errs = _schema_errors("run.request", body)
    if errs:
        raise _validation_error(errs)
    if (body["decided_by"] or "").strip().casefold() != (user.email or "").strip().casefold() or not user.email:
        raise ApiError(403, {"error": "forbidden", "reason": "decided_by_mismatch"})
    ops, mgrs = _participants(db)
    errs = []
    if body["run_key"] != run_key:
        errs.append(_err(body, ["run_key"], "pattern"))
    for path in (["decided_at"], ["source", "snapshot_at"]):
        v = body
        for p in path:
            v = v[p]
        if _parse_ts(v) is None:
            errs.append(_err(body, path, "timezone_required"))
    for i, (a, b) in enumerate(body["params"]["ranges"]):
        try:
            if dt.date.fromisoformat(a) > dt.date.fromisoformat(b):
                errs.append(_err(body, ["params", "ranges", i], "range"))
        except ValueError:
            errs.append(_err(body, ["params", "ranges", i], "pattern"))
    for k in body["params"]["operators"]:
        if int(k) not in ops:
            errs.append(_err(body, ["params", "operators", k], "unknown_operator"))
    seen = {}
    for i, it in enumerate(body["items"]):
        nc = norm_code(it["cadcode"])
        if not nc:
            errs.append(_err(body, ["items", i, "cadcode"], "empty_after_clean"))
        elif nc in seen:
            errs.append(_err(body, ["items", i, "cadcode"], "duplicate"))
        seen.setdefault(nc, i)
        for f in ("drawing_created_at", "protocol_created_at"):
            if _parse_ts(it[f]) is None:
                errs.append(_err(body, ["items", i, f], "timezone_required"))
        for f in ("drawing_author", "protocol_author"):
            if not clean_name(it[f]):
                errs.append(_err(body, ["items", i, f], "empty_after_clean"))
        for j, p in enumerate(it["performers"]):
            if not clean_name(p["name"]):
                errs.append(_err(body, ["items", i, "performers", j, "name"], "empty_after_clean"))
        if it["operator_id"] not in ops:
            errs.append(_err(body, ["items", i, "operator_id"], "unknown_operator"))
        if it["manager_id"] not in mgrs:
            errs.append(_err(body, ["items", i, "manager_id"], "unknown_manager"))
    if errs:
        raise _validation_error(errs)
    return key


# ── run: ადამიანები ─────────────────────────────────────────────────────
class _People:
    """აქტიური surveyor / field_manager: პირადი ნომრით და name_key-ით (ერთხელ, ჩაწერამდე). PID მხოლოდ მეხსიერებაში."""

    def __init__(self, db):
        self.by_pid, self.by_key = {}, {}
        rows = db.execute(select(User.id, User.full_name, User.personal_id).join(UserRole)
                          .where(User.active.is_(True), UserRole.role.in_([D.SURVEYOR, D.FIELD_MANAGER]))
                          .group_by(User.id, User.full_name, User.personal_id))
        for uid, full, pid in rows:
            npid = pid_store.normalize(pid)
            if npid:
                self.by_pid.setdefault(npid, set()).add(uid)
            self.by_key.setdefault(name_key(full), set()).add(uid)

    def resolve(self, name, pid):
        """§8.4 + D-013 (T-058, ორივე მხარე): (1) PID — ზუსტად ერთი აქტიური → PID-ით; (2) PID **მოწოდებულია**, მაგრამ
        არასწორია / არ ემთხვევა / ორაზროვანია → დაუკავშირებელი (სახელით fallback **არა**); (3) PID არ არის → სახელი, მხოლოდ
        ზუსტად ერთი კანდიდატი; (4) დაუკავშირებელი. არსებული მიბმა (user_id) აქ არ იცვლება."""
        raw = "".join(str(pid or "").split())
        if raw:
            npid = pid_store.normalize(raw)
            if npid and len(self.by_pid.get(npid, ())) == 1:
                return next(iter(self.by_pid[npid])), "by_personal_id"
            return None, "unlinked"
        cands = self.by_key.get(name_key(name), ())
        if len(cands) == 1:
            return next(iter(cands)), "by_name"
        return None, "unlinked"


def _surveyors(it, people):
    """§8.3 → [(user_id, name, pid, how)] — პირველი მთავარია. დუბლიკატი (იგივე user / იგივე name_key) — ერთხელ."""
    author = clean_name(it["drawing_author"])
    akey = name_key(author)
    perf = [(clean_name(p["name"]), p["personal_id"]) for p in it["performers"]]
    first = next((i for i, (n, _) in enumerate(perf) if name_key(n) == akey), None)
    if first is None:
        ordered = [(author, None)] + perf
    else:
        ordered = [perf[first]] + perf[:first] + perf[first + 1:]
    out, seen = [], set()
    for n, pid in ordered:
        uid, how = people.resolve(n, pid)
        mark = ("u", uid) if uid else ("n", name_key(n))
        if mark in seen:
            continue
        seen.add(mark)
        out.append((uid, n, pid, how))
    return out


# ── run: ჩაწერა ─────────────────────────────────────────────────────────
def _conflicts(db, body):
    codes = {norm_code(it["cadcode"]) for it in body["items"]}
    rows = list(_items_by_codes(db, codes, (QcItem.cadcode, QcItem.protocol_number)))
    return sorted(({"cadcode": c, "protocol_number": p, "reason": "exists"} for c, p in rows),
                  key=lambda x: (x["cadcode"], x["protocol_number"]))[:RUN_MAX]


def begin_locked(db, path="desktop"):
    """🔐 საერთო საკეტი (cad_guard): PostgreSQL pg_advisory_xact_lock(420042) / SQLite BEGIN IMMEDIATE — ოთხივე
    განაწილების გზა და Desktop run-ის გაუქმება ერთი რიგით (T-043). QC ჩაწერა ამ საკეტს არ იყენებს (P1-01: run-ის
    ოქმების FOR UPDATE / BEGIN IMMEDIATE)."""
    _cad_begin_locked(db, path)


def put_run(db, token, user, run_key, body, key):
    """ერთი ტრანზაქცია; → (status, response). შეცდომა → ApiError, არაფერი იწერება."""
    with _lock:
        try:
            begin_locked(db, "desktop")
            prev = db.get(DistApiRun, run_key)
            if prev is not None:
                if prev.rolled_back_at is not None:
                    raise ApiError(409, {"error": "conflict", "reason": "run_key_rolled_back"})
                if prev.idempotency_key != key:
                    raise ApiError(409, {"error": "conflict", "reason": "run_key_reused"})
                db.rollback()
                return 200, prev.response
            conflicts = _conflicts(db, body)
            if conflicts:
                raise ApiError(409, {"error": "conflict", "conflicts": conflicts})
            res = _write(db, token, user, run_key, body, key)
            db.commit()
            return 201, res
        except ApiError:
            db.rollback()
            raise
        except Exception as e:                       # 🔐 SQL-ის შეტყობინება მნიშვნელობებს შეიცავს — არ ილოგება
            db.rollback()
            from sqlalchemy.exc import IntegrityError
            log.error("distribution run %s failed: %s", run_key, type(e).__name__)
            if isinstance(e, IntegrityError):
                raise ApiError(409, {"error": "conflict", "reason": "unique"}) from None
            raise ApiError(500, {"error": "internal"}) from None


def _write(db, token, user, run_key, body, key):
    now = dt.datetime.now()
    role = owner_role(user)
    people = _People(db)
    p = body["params"]
    src = body["source"]
    run = DistributionRun(created_at=now, created_by_id=user.id, params=p, seed=p["seed"],
                          item_count=len(body["items"]),
                          source_info={"source": SOURCE, "token_id": token.id, "token_label": token.label,
                                       "run_key": run_key, "idempotency_key": key, "system": src["system"],
                                       "snapshot": src["snapshot"], "snapshot_at": src["snapshot_at"],
                                       "rule": src["rule"], "decided_at": body["decided_at"]})
    db.add(run)
    db.flush()
    stats = Counter({"by_personal_id": 0, "by_name": 0, "unlinked": 0})
    # 🚀 batch insert (insert … RETURNING, პარამეტრების რიგით) — 5000 ოქმზე ათეულობით ბრძანება და არა ათასობით
    item_rows, plans = [], []
    for it in body["items"]:
        sv = _surveyors(it, people)
        cad = it["cadcode"]
        item_rows.append({
            "protocol_number": it["protocol_number"], "cadcode": cad, "kind": D.SYSTEMATIC, "state": D.PENDING,
            "block_key": it["block_key"] or algo.block_key(cad), "zone": algo.zone_of(cad),
            "sector": algo.sector_of(cad), "drawing_date": to_tbilisi_naive(_parse_ts(it["drawing_created_at"])),
            "field_status": (it["field_status"] or "").strip() or None,
            "protocol_creator_name": clean_name(it["drawing_author"]), "protocol_creator_id": sv[0][0],
            "operator_id": it["operator_id"], "assigned_at": now, "field_manager_id": it["manager_id"],
            "distribution_run_id": run.id})
        plans.append((it, sv))
    ids = db.execute(insert(QcItem).returning(QcItem.id, sort_by_parameter_order=True), item_rows).scalars().all()
    people_rows, pid_of_row, event_rows = [], {}, []
    for iid, (it, sv) in zip(ids, plans):
        people_rows.append({"item_id": iid, "kind": D.P_MANAGER, "user_id": it["manager_id"], "name": None,
                            "position": 0, "is_primary": True, "source": SOURCE})
        for pos, (uid, name, pid, how) in enumerate(sv):
            if pid and config.DIST_STORE_PID:
                pid_of_row[len(people_rows)] = pid
            people_rows.append({"item_id": iid, "kind": D.P_SURVEYOR, "user_id": uid, "name": None if uid else name,
                                "position": pos, "is_primary": pos == 0, "source": SOURCE})
            stats[how] += 1
        event_rows.append({"item_id": iid, "at": now, "actor_id": user.id, "actor_role": role, "action": "assigned",
                           "from_state": None, "to_state": D.PENDING, "comment": None,
                           "data": {"source": SOURCE, "run_key": run_key, "distribution_run": run.id,
                                    "protocol_author": clean_name(it["protocol_author"]),
                                    "protocol_created_at": it["protocol_created_at"],
                                    "protocol_count": it["protocol_count"]}})
    pids = db.execute(insert(ItemPerson).returning(ItemPerson.id, sort_by_parameter_order=True),
                      people_rows).scalars().all()
    db.execute(insert(QcEvent), event_rows)
    if pid_of_row:                                     # 🔐 T-045 (საბოლოო): ღია ტექსტი, ნორმალიზებული, მხოლოდ STORE_PID=1
        rows = [{"item_person_id": pids[i], "personal_id": p} for i, pid in pid_of_row.items()
                if (p := pid_store.normalize(pid))]
        if rows:
            db.execute(insert(ItemPersonPid), rows)
    items = [{"cadcode": r["cadcode"], "protocol_number": r["protocol_number"], "item_id": iid,
              "operator_id": r["operator_id"]} for iid, r in zip(ids, item_rows)]
    counts = {it["cadcode"]: it["protocol_count"] for it in body["items"]}
    have = {}
    cl = sorted(counts)
    for i in range(0, len(cl), CHUNK):
        for c in db.scalars(select(CadProtocolCount).where(CadProtocolCount.cadcode.in_(cl[i:i + CHUNK]))):
            have[c.cadcode] = c
    for cad, n in counts.items():
        if cad in have:
            have[cad].count, have[cad].updated_at = n, now
        else:
            db.add(CadProtocolCount(cadcode=cad, count=n, updated_at=now))
    per_op = Counter(str(i["operator_id"]) for i in items)
    summary = {"performers": dict(stats), "operators": dict(per_op)}
    run.summary = summary
    res = {"schema": "qc.distribution.run-result.v1", "run_key": run_key, "run_id": run.id, "created": len(items),
           "items": [{k: i[k] for k in ("cadcode", "protocol_number", "item_id")} for i in items],
           "performers": dict(stats)}
    db.add(DistApiRun(run_key=run_key, idempotency_key=key, distribution_run_id=run.id, token_id=token.id,
                      created_at=now, response=res))
    db.add(AuditLog(at=now, actor_id=user.id, action="desktop_distribution_confirmed", entity="distribution_run",
                    entity_id=run.id, detail={"run_key": run_key, "token_label": token.label, "items": len(items),
                                              "operators": dict(per_op), "performers": dict(stats)}))
    db.flush()
    return res


# ── გაუქმება (ადმინი) ──────────────────────────────────────────────────
TOUCH_MODELS = (("codes", QcItemCode), ("attachment", Attachment), ("email", EmailMessage),
                ("review", QcReview), ("verdict_request", VerdictRequest), ("preqc", PreqcCheck),
                ("preqc", PreqcValidation), ("feedback", FeedbackNote))
OPTIONAL_TOUCH = (("delete_request", "item_delete_requests"), ("archive", "item_archive"),
                  ("decision_change", "decision_change_requests"))


def desktop_runs(db):
    runs = db.scalars(select(DistributionRun).order_by(DistributionRun.id.desc())).all()
    return [r for r in runs if (r.source_info or {}).get("source") == SOURCE]


def rollback_plan(db, run_id) -> dict:
    """§9: შეუხებელია, თუ ყველა ოქმი pending-ია, ვერდიქტი / დრაფტი არ აქვს და ამ run-ის `assigned`-ის გარდა სხვა
    ჩანაწერი (მოვლენა, კოდი, ფაილი, მეილი, შეფასება, მოთხოვნა, Pre-QC, შენიშვნა) არ აქვს."""
    run = db.get(DistributionRun, run_id)
    if run is None or (run.source_info or {}).get("source") != SOURCE:
        return None
    items = db.execute(select(QcItem.id, QcItem.cadcode, QcItem.protocol_number, QcItem.state, QcItem.verdict,
                              QcItem.draft_saved_at).where(QcItem.distribution_run_id == run_id)
                       .order_by(QcItem.id)).all()
    ids = [r.id for r in items]
    why = {i: [] for i in ids}
    for r in items:
        if r.state != D.PENDING:
            why[r.id].append("state")
        if r.verdict:
            why[r.id].append("verdict")
        if r.draft_saved_at:
            why[r.id].append("draft")
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        for iid, action, data in db.execute(select(QcEvent.item_id, QcEvent.action, QcEvent.data)
                                            .where(QcEvent.item_id.in_(chunk))
                                            .execution_options(include_hidden=True)):   # T-072: დამალულიც „შეხებაა“
            mine = action == "assigned" and isinstance(data, dict) and data.get("source") == SOURCE \
                and data.get("distribution_run") == run_id
            if not mine and "events" not in why[iid]:
                why[iid].append("events")
        for label, model in TOUCH_MODELS:
            for (iid,) in db.execute(select(model.item_id).where(model.item_id.in_(chunk)).distinct()):
                if label not in why[iid]:
                    why[iid].append(label)
        for label, table in OPTIONAL_TOUCH:
            if _has_table(db, table):
                q = text(f"SELECT DISTINCT item_id FROM {table} WHERE item_id IN ({','.join(map(str, chunk))})")
                for (iid,) in db.execute(q):
                    if iid in why and label not in why[iid]:
                        why[iid].append(label)
    touched = [{"item_id": r.id, "cadcode": r.cadcode, "protocol_number": r.protocol_number, "why": why[r.id]}
               for r in items if why[r.id]]
    dar = db.scalar(select(DistApiRun).where(DistApiRun.distribution_run_id == run_id))
    rolled = dar is not None and dar.rolled_back_at is not None
    return {"run": run, "items": len(items), "ids": ids, "touched": touched, "rolled_back": rolled,
            "can_delete": bool(ids) and not touched and not rolled}


def lock_run_items(db, run_id):
    """🔐 QA P1-01: run-ის ოქმების საკეტი **შეხებულობის შემოწმებამდე**, იმავე ტრანზაქციაში, რაც წაშლა.

    PostgreSQL (READ COMMITTED): `SELECT … FOR UPDATE` qc_items-ზე, id-ის რიგით (deadlock-ის გარეშე). ის ბლოკავს:
    - ოქმის UPDATE-ს — ყველა ვერსიირებული QC მოქმედების პირველი ჩაწერაა (`workflow._bump_version`: დრაფტი, ვერდიქტი,
      გადანაწილება …) და ყოველი `apply`-ის ბოლოს `updated_at`;
    - ნებისმიერ ჩანაწერს ცხრილებში, რომლებიც qc_items-ს FK-ით უკავშირდება (qc_events — კომენტარი, attachments,
      email_messages, qc_item_codes, qc_reviews, verdict_requests, presence, preqc_*, feedback_notes, item_people,
      წაშლის / არქივის / გადაწყვეტილების მოთხოვნები): FK-ის შემოწმება მშობელზე FOR KEY SHARE-ს იღებს, რაც
      FOR UPDATE-თან კონფლიქტშია.
    ამიტომ: (ა) უკვე დაწყებული QC ტრანზაქცია → ვიცდით მის commit-ს, შემდეგ შემოწმება მის შედეგს ხედავს → უარი, მისი
    სამუშაო რჩება; (ბ) ჩვენ პირველები → QC ჩაწერა ელოდება, ჩვენი commit-ის შემდეგ ოქმი აღარ არის → UPDATE 0 მწკრივი
    (ConflictError) ან FK-ის დარღვევა → მისი ტრანზაქცია rollback-ით უქმდება, არაფერი ინახება.
    SQLite: იგივეს `begin_locked`-ის BEGIN IMMEDIATE იძლევა (ერთი ჩამწერი ბაზაზე; foreign_keys=ON)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(DistributionRun.id).where(DistributionRun.id == run_id).with_for_update())
        db.execute(select(QcItem.id).where(QcItem.distribution_run_id == run_id).order_by(QcItem.id)
                   .with_for_update())


def rollback(db, run_id, actor, request=None) -> dict:
    """ერთი ტრანზაქცია: საკეტი → შემოწმება → წაშლა. შეხებული → ValueError და არაფერი იშლება."""
    with _lock:
        begin_locked(db, "desktop_rollback")
        lock_run_items(db, run_id)
        pl = rollback_plan(db, run_id)
        if pl is None:
            db.rollback()
            raise ValueError("Desktop run ვერ მოიძებნა.")
        if pl["rolled_back"]:
            db.rollback()
            raise ValueError("ეს run უკვე გაუქმებულია.")
        if pl["touched"]:
            db.rollback()
            raise ValueError(f"{len(pl['touched'])} ოქმი უკვე შეხებულია — run არ წაიშლება.")
        if not pl["ids"]:
            db.rollback()
            raise ValueError("წასაშლელი ოქმი არ არის.")
        now = dt.datetime.now()
        try:
            for i in range(0, len(pl["ids"]), CHUNK):
                chunk = pl["ids"][i:i + CHUNK]
                pids = select(ItemPerson.id).where(ItemPerson.item_id.in_(chunk))
                db.execute(delete(ItemPersonPid).where(ItemPersonPid.item_person_id.in_(pids)))
                for model in (Presence, QcEvent, ItemPerson):
                    db.execute(delete(model).where(model.item_id.in_(chunk)))
                db.execute(delete(QcItem).where(QcItem.id.in_(chunk)))
            run = pl["run"]
            summary = dict(run.summary or {})
            summary["rolled_back_at"] = now.isoformat(timespec="seconds")
            summary["rolled_back_items"] = len(pl["ids"])
            run.summary = summary
            db.execute(update(DistApiRun).where(DistApiRun.distribution_run_id == run_id)
                       .values(rolled_back_at=now))
            db.add(AuditLog(at=now, actor_id=actor.id if actor else None, action="desktop_distribution_rolled_back",
                            entity="distribution_run", entity_id=run_id,
                            detail={"items": len(pl["ids"]), "run_key": (run.source_info or {}).get("run_key")},
                            ip=request.client.host if request is not None and request.client else None))
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {"deleted": len(pl["ids"])}
