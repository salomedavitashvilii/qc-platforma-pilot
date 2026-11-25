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


def _aad(pid_idx: str, enc_key_id: str) -> bytes:
    return (AAD_PREFIX + pid_idx + "|" + enc_key_id).encode("ascii")


def seal(pid, keys=None) -> dict | None:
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
    ct = AESGCM(enc_key).encrypt(nonce, p.encode("ascii"), _aad(pid_idx, enc_id))
    return {"pid_idx": pid_idx, "idx_key_id": idx_id,
            "pid_enc": base64.b64encode(nonce + ct).decode("ascii"), "enc_key_id": enc_id}


def decrypt(pid_idx: str, pid_enc: str, enc_key_id: str, keys=None) -> str | None:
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
        pid = AESGCM(key).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _aad(pid_idx or "", enc_key_id)).decode("ascii")
    except (InvalidTag, binascii.Error, ValueError, UnicodeDecodeError):
        log.warning("pid vault: a record could not be decrypted (key id %s)", enc_key_id)
        return None
    return pid if normalize(pid) == pid else None


def reseal(row: dict, keys=None) -> dict | None:
    """როტაცია: არსებული (pid_idx, pid_enc, enc_key_id) → ახალი seal მიმდინარე გასაღებებით; ვერ გაიშიფრა → None."""
    k = keys or load_keys()
    pid = decrypt(row["pid_idx"], row["pid_enc"], row["enc_key_id"], k)
    return seal(pid, k) if pid else None


# ── D-7: ანგარიშის შექმნისას / personal_id-ის ცვლილებისას ძველ ოქმებთან მიბმა ─────────────────────
def link_by_pid(db, user, actor=None, request=None) -> dict:
    """მხოლოდ ცარიელი `item_people.user_id` (kind=surveyor) ივსება; არსებული მიბმა არასოდეს იცვლება.
    დუბლიკატი PID (> 1 ანგარიში) → არაფერი, audit `pid_link_ambiguous`. audit / შედეგი — PID-ისა და ანაბეჭდის გარეშე.
    commit — გამომძახებლის ტრანზაქციაში."""
    from sqlalchemy import select

    from .. import domain as D
    from ..models import AuditLog, ItemPerson, ItemPersonPid, QcItem, User
    pid = normalize(user.personal_id)
    if pid is None:
        return {"linked": 0, "reason": "no_pid"}
    if not ready():
        return {"linked": 0, "reason": "vault_not_ready"}
    owners = [u for (u, p) in db.execute(select(User.id, User.personal_id).where(User.personal_id.is_not(None)))
              if normalize(p) == pid]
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
