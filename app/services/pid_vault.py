# -*- coding: utf-8 -*-
"""T-045 — პირადი ნომრის დაცული საცავი (კონტრაქტი: docs/api/pid-vault-v1.md, ვარიანტი B — server-only HMAC).

ორი ფორმა, ორი დამოუკიდებელი გასაღები (`key_id`-ით, როტაციით):
- **ანაბეჭდი** `pid_idx` = "pv1-" + HMAC-SHA256(QCP_PID_IDX_KEY, "qcp-pid-v1:" + normalize(pid)) — იდენტიფიკაცია / ძებნა;
- **დაშიფვრა** `pid_enc` = base64(nonce(12) ‖ AES-256-GCM(QCP_PID_ENC_KEY, pid, AAD)) — აღდგენა მხოლოდ სერვერის შიგნით.
  AAD = "qcp-pid-v1|" + pid_idx + "|" + enc_key_id → ciphertext მიბმულია თავის ანაბეჭდსა და გასაღებზე.

🔐 fail-closed: გასაღები არ არის / არასწორია / IDX = ENC / რომელიმე = Pre-QC-ის გასაღები / ბიბლიოთეკა არ არის →
   `ready()` = False (`QCP_DIST_STORE_PID=1`-ზე `/runs` 503 `pid_vault`). PID, გასაღები და ანაბეჭდი — ლოგში / შეცდომაში არასოდეს.
   გაშიფვრა — მხოლოდ `decrypt` (როტაცია, `preqc_ref_for`, მომავალი ავტორიზებული ადმინ-ამოცანა)."""
import base64
import binascii
import hashlib
import hmac
import logging
import os
import re

from .. import config

log = logging.getLogger("qcp.pid_vault")

PREFIX = "pv1-"
DOMAIN = "qcp-pid-v1:"
AAD_PREFIX = "qcp-pid-v1|"
KEY_ID_RE = re.compile(r"^[a-z0-9-]{1,16}$")
PID_RE = re.compile(r"^\d{9,11}$")
MIN_IDX_BYTES = 32
ENC_BYTES = 32
NONCE_BYTES = 12


class VaultNotReady(RuntimeError):
    """მიზეზის კოდი (`args[0]`) — მნიშვნელობის გარეშე."""


def normalize(pid) -> str | None:
    """whitespace-ის მოცილება, მხოლოდ ციფრები, 9–11 → სტრიქონი (წინა ნულები რჩება); სხვა → None."""
    s = "".join(str(pid or "").split())
    return s if PID_RE.fullmatch(s) else None


# ── გასაღებები ───────────────────────────────────────────────────────────
def _decode(raw: str) -> bytes:
    return base64.b64decode(raw.strip(), validate=True)


def _parse_previous(raw: str) -> list[tuple[str, bytes]]:
    out = []
    for part in (p.strip() for p in (raw or "").split(",")):
        if not part:
            continue
        kid, sep, b64 = part.partition(":")
        if not sep or not KEY_ID_RE.fullmatch(kid.strip()):
            raise VaultNotReady("previous_key_invalid")
        try:
            out.append((kid.strip(), _decode(b64)))
        except (binascii.Error, ValueError):
            raise VaultNotReady("previous_key_invalid") from None
    return out


def load_keys() -> dict:
    """→ {"idx": (id, key), "idx_all": {id: key}, "enc": (id, key), "enc_all": {id: key}}; არასწორი → VaultNotReady(code)."""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    except ImportError:
        raise VaultNotReady("no_library") from None
    idx_raw, enc_raw = config.PID_IDX_KEY or "", config.PID_ENC_KEY or ""
    idx_id, enc_id = (config.PID_IDX_KEY_ID or "").strip(), (config.PID_ENC_KEY_ID or "").strip()
    if not idx_raw:
        raise VaultNotReady("idx_key_missing")
    if not enc_raw:
        raise VaultNotReady("enc_key_missing")
    if not KEY_ID_RE.fullmatch(idx_id):
        raise VaultNotReady("idx_key_id_invalid")
    if not KEY_ID_RE.fullmatch(enc_id):
        raise VaultNotReady("enc_key_id_invalid")
    try:
        idx, enc = _decode(idx_raw), _decode(enc_raw)
    except (binascii.Error, ValueError):
        raise VaultNotReady("key_not_base64") from None
    if len(idx) < MIN_IDX_BYTES:
        raise VaultNotReady("idx_key_short")
    if len(enc) != ENC_BYTES:
        raise VaultNotReady("enc_key_size")
    if hmac.compare_digest(idx, enc):
        raise VaultNotReady("idx_equals_enc")
    idx_prev = _parse_previous(config.PID_IDX_KEYS_PREVIOUS)
    enc_prev = _parse_previous(config.PID_ENC_KEYS_PREVIOUS)
    if any(len(k) < MIN_IDX_BYTES for _, k in idx_prev) or any(len(k) != ENC_BYTES for _, k in enc_prev):
        raise VaultNotReady("previous_key_invalid")
    idx_all = _keyring([*idx_prev, (idx_id, idx)])             # P1-4: ერთი id — ერთი გასაღები (ჩუმი overwrite არა)
    enc_all = _keyring([*enc_prev, (enc_id, enc)])
    # P1-3: გამიჯვნა ყველა გასაღებზე (მიმდინარე + ყველა წინა): IDX ∩ ENC = ∅ და არცერთი = Pre-QC-ის (მიმდინარე / წინა) გასაღები
    if any(hmac.compare_digest(a, b) for a in idx_all.values() for b in enc_all.values()):
        raise VaultNotReady("idx_equals_enc")
    preqc = [k for k in (config.PREQC_SURVEYOR_KEY, *config.PREQC_SURVEYOR_KEYS_PREVIOUS) if k]
    pre = set()
    for p in preqc:                                            # Pre-QC-ის გასაღები სტრიქონია: ბაიტები utf-8 / latin-1 ფორმით
        for codec in ("utf-8", "latin-1"):
            try:
                pre.update({p.encode(codec), p.strip().encode(codec)})
            except UnicodeEncodeError:
                pass
    for v in (*idx_all.values(), *enc_all.values()):
        forms = (v, base64.b64encode(v))
        if any(hmac.compare_digest(p, f) for p in pre for f in forms):
            raise VaultNotReady("equals_preqc_key")
    return {"idx": (idx_id, idx), "idx_all": idx_all, "enc": (enc_id, enc), "enc_all": enc_all}


def _keyring(pairs) -> dict:
    """[(key_id, key)] → {key_id: key}; ერთი key_id სხვადასხვა გასაღებით → VaultNotReady (fail-closed)."""
    out = {}
    for kid, key in pairs:
        if kid in out and not hmac.compare_digest(out[kid], key):
            raise VaultNotReady("key_id_conflict")
        out[kid] = key
    return out


def status() -> str | None:
    """None — მზადაა; სხვა შემთხვევაში მიზეზის კოდი (მნიშვნელობის გარეშე)."""
    try:
        load_keys()
    except VaultNotReady as e:
        return str(e.args[0])
    return None


def ready() -> bool:
    return status() is None


# ── ანაბეჭდი / დაშიფვრა ──────────────────────────────────────────────────
def _fp(key: bytes, pid: str) -> str:
    return PREFIX + hmac.new(key, (DOMAIN + pid).encode("ascii"), hashlib.sha256).hexdigest()


def fingerprints(pid, keys=None) -> dict:
    """{idx_key_id: pid_idx} — ყველა IDX გასაღებით (მიმდინარე + წინა); ძებნისთვის, როტაციის დროსაც."""
    p = normalize(pid)
    if p is None:
        return {}
    k = keys or load_keys()
    return {kid: _fp(key, p) for kid, key in k["idx_all"].items()}


def _aad(pid_idx: str, enc_key_id: str, context: str | None = None) -> bytes:
    # context — domain separation (users: "users:<id>"); ოქმის PID-ები (item_person_pids / dist_pool_pids) — უცვლელად None
    return (AAD_PREFIX + (context + "|" if context else "") + pid_idx + "|" + enc_key_id).encode("ascii")


def seal(pid, keys=None, context: str | None = None) -> dict | None:
    """→ {"pid_idx", "idx_key_id", "pid_enc", "enc_key_id"} მიმდინარე გასაღებებით; არასწორი PID → None."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    p = normalize(pid)
    if p is None:
        return None
    k = keys or load_keys()
    idx_id, idx_key = k["idx"]
    enc_id, enc_key = k["enc"]
    pid_idx = _fp(idx_key, p)
    nonce = os.urandom(NONCE_BYTES)                                # 🔐 ყოველ დაშიფვრაზე ახალი
    ct = AESGCM(enc_key).encrypt(nonce, p.encode("ascii"), _aad(pid_idx, enc_id, context))
    return {"pid_idx": pid_idx, "idx_key_id": idx_id,
            "pid_enc": base64.b64encode(nonce + ct).decode("ascii"), "enc_key_id": enc_id}


def decrypt(pid_idx: str, pid_enc: str, enc_key_id: str, keys=None, context: str | None = None) -> str | None:
    """🔐 მხოლოდ სერვერის შიდა კოდი. უცნობი გასაღები / დაზიანებული / AAD არ ემთხვევა → None (მნიშვნელობის ლოგის გარეშე)."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    k = keys or load_keys()
    key = k["enc_all"].get(enc_key_id or "")
    if key is None:
        return None
    try:
        raw = base64.b64decode(pid_enc or "", validate=True)
        if len(raw) <= NONCE_BYTES + 16:
            return None
        pid = AESGCM(key).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _aad(pid_idx or "", enc_key_id, context)).decode("ascii")
    except (InvalidTag, binascii.Error, ValueError, UnicodeDecodeError):
        log.warning("pid vault: a record could not be decrypted (key id %s)", enc_key_id)
        return None
    return pid if normalize(pid) == pid else None


def reseal(row: dict, keys=None, context: str | None = None) -> dict | None:
    """როტაცია: არსებული (pid_idx, pid_enc, enc_key_id) → ახალი seal მიმდინარე გასაღებებით; ვერ გაიშიფრა → None."""
    k = keys or load_keys()
    pid = decrypt(row["pid_idx"], row["pid_enc"], row["enc_key_id"], k, context)
    return seal(pid, k, context) if pid else None


# ── users: დაშიფრული personal_id (T-045 D) ──────────────────────────────────────────────────
# users.pid_idx — იგივე HMAC domain, რაც ოქმის PID-ებს (D-7 მიბმა ანაბეჭდით); users.pid_enc — AES-GCM, AAD-ში "users:<id>".
# users.personal_id (ღია ტექსტი) — მხოლოდ migration-მდე (scripts/migrate_user_pid.py) ან საცავის გარეშე აწყობილ დემო ბაზაში.
USER_FIELDS = ("pid_idx", "idx_key_id", "pid_enc", "enc_key_id")


def user_context(user_id) -> str:
    return f"users:{int(user_id)}"


def _keys_or_none():
    try:
        return load_keys()
    except VaultNotReady:
        return None


def user_pid(u, keys=None) -> str | None:
    """🔐 სერვერის შიდა: მომხმარებლის PID (ობიექტი / რიგი id, personal_id, pid_idx, pid_enc, enc_key_id).
    დაშიფრული → decrypt (საცავი მზად არ არის / ვერ გაიშიფრა → None, fail-closed); migration-მდე — ღია ველი."""
    if getattr(u, "pid_enc", None):
        k = keys or _keys_or_none()
        if k is None:
            return None
        return decrypt(u.pid_idx, u.pid_enc, u.enc_key_id, k, user_context(u.id))
    return normalize(getattr(u, "personal_id", None))


def has_user_pid(u) -> bool:
    return bool(getattr(u, "pid_enc", None)) or normalize(getattr(u, "personal_id", None)) is not None


def set_user_pid(user, pid, keys=None) -> None:
    """🔐 ჩაწერა მხოლოდ დაშიფრულად: seal (AAD "users:<id>") → შემოწმება decrypt-ით → personal_id = NULL.
    არასწორი PID → ValueError("invalid"); საცავი მზად არ არის → VaultNotReady (fail-closed, არაფერი იცვლება)."""
    p = normalize(pid)
    if p is None:
        raise ValueError("invalid")
    if user.id is None:
        raise ValueError("user_not_flushed")
    k = keys or load_keys()
    sealed = seal(p, k, user_context(user.id))
    if decrypt(sealed["pid_idx"], sealed["pid_enc"], sealed["enc_key_id"], k, user_context(user.id)) != p:
        raise VaultNotReady("verify_failed")
    for f in USER_FIELDS:
        setattr(user, f, sealed[f])
    user.personal_id = None


def match_keys(pid, keys=None) -> set:
    """ტოლობის გასაღებები: საცავით — ანაბეჭდები ყველა IDX გასაღებით; საცავის გარეშე — მხოლოდ მეხსიერებაში "raw:"."""
    p = normalize(pid)
    if p is None:
        return set()
    return set(fingerprints(p, keys).values()) if keys else {"raw:" + p}


def user_match_index(db, *where, keys=None):
    """→ ({match_key: {user_id}}, keys). დაშიფრული რიგი — შენახული pid_idx (საცავის გარეშე არ ემთხვევა: fail-closed);
    migration-მდე დარჩენილი ღია რიგი — match_keys-ით. PID მხოლოდ მეხსიერებაში."""
    from collections import defaultdict

    from sqlalchemy import or_, select

    from ..models import User
    k = keys if keys is not None else _keys_or_none()
    idx = defaultdict(set)
    q = select(User.id, User.personal_id, User.pid_idx).where(or_(User.personal_id.is_not(None), User.pid_idx.is_not(None)),
                                                              *where)
    for uid, plain, fp in db.execute(q):
        if fp:
            if k is not None:
                idx[fp].add(uid)
        elif plain:
            for m in match_keys(plain, k):
                idx[m].add(uid)
    return idx, k


def users_with_pid(db, pid, keys=None) -> set:
    """ვის აქვს ეს PID — ტოლობა pid_idx-ით (ყველა IDX გასაღები), migration-მდე დარჩენილ ღია რიგებზეც."""
    from sqlalchemy import select

    from ..models import User
    k = keys if keys is not None else _keys_or_none()
    p = normalize(pid)
    if p is None:
        return set()
    out = set()
    if k is not None:
        out |= set(db.scalars(select(User.id).where(User.pid_idx.in_(list(fingerprints(p, k).values())))))
    for uid, plain in db.execute(select(User.id, User.personal_id).where(User.personal_id.is_not(None),
                                                                         User.pid_enc.is_(None))):
        if normalize(plain) == p:
            out.add(uid)
    return out


# ── D-7: ანგარიშის შექმნისას / personal_id-ის ცვლილებისას ძველ ოქმებთან მიბმა ─────────────────────
def link_by_pid(db, user, actor=None, request=None) -> dict:
    """მხოლოდ ცარიელი `item_people.user_id` (kind=surveyor) ივსება; არსებული მიბმა არასოდეს იცვლება.
    დუბლიკატი PID (> 1 ანგარიში) → არაფერი, audit `pid_link_ambiguous`. audit / შედეგი — PID-ისა და ანაბეჭდის გარეშე.
    commit — გამომძახებლის ტრანზაქციაში."""
    from sqlalchemy import select

    from .. import domain as D
    from ..models import AuditLog, ItemPerson, ItemPersonPid, QcItem, User
    if not has_user_pid(user):
        return {"linked": 0, "reason": "no_pid"}
    if not ready():
        return {"linked": 0, "reason": "vault_not_ready"}
    pid = user_pid(user)
    if pid is None:
        return {"linked": 0, "reason": "no_pid"}
    owners = users_with_pid(db, pid)
    actor_id = actor.id if actor is not None else None
    ip = request.client.host if request is not None and request.client else None
    if len(owners) > 1:
        db.add(AuditLog(actor_id=actor_id, action="pid_link_ambiguous", entity="user", entity_id=user.id,
                        detail={"user_id": user.id, "accounts": len(owners)}, ip=ip))
        return {"linked": 0, "reason": "ambiguous"}
    if not user.active or not user.has_role(D.SURVEYOR, D.FIELD_MANAGER):
        return {"linked": 0, "reason": "not_eligible"}
    fps = list(fingerprints(pid).values())
    rows = db.execute(select(ItemPerson, QcItem).join(ItemPersonPid, ItemPersonPid.item_person_id == ItemPerson.id)
                      .join(QcItem, QcItem.id == ItemPerson.item_id)
                      .where(ItemPersonPid.pid_idx.in_(fps), ItemPerson.user_id.is_(None),
                             ItemPerson.kind == D.P_SURVEYOR)).all()
    for person, item in rows:
        person.user_id, person.name = user.id, None
        if person.is_primary and item.protocol_creator_id is None:
            item.protocol_creator_id = user.id
        db.add(AuditLog(actor_id=actor_id, action="pid_linked", entity="qc_item", entity_id=item.id,
                        detail={"item_id": item.id, "item_person_id": person.id, "user_id": user.id}, ip=ip))
    return {"linked": len(rows), "reason": None}
