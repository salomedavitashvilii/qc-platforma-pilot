# -*- coding: utf-8 -*-
"""T-045 — PID-ის დაცული საცავი (docs/api/pid-vault-v1.md v1.1). მხოლოდ სინთეტიკური PID / გასაღებები."""
import base64
import importlib.util
import json
import logging
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app import config
from app import domain as D
from app.db import engine
from app.models import AuditLog, ItemPerson, ItemPersonPid, QcItem, User
from app.services import pid_vault as V
from conftest import make_user
from pid_test_keys import b64, use_test_keys
from test_distribution_api import RK, RK2, URL, body, item, perf, put, w  # noqa: F401  (fixture w)

PID_U = "00000000077"           # დაურეგისტრირებელი შემსრულებელი (გამოგონილი)
PID_D = "00000000088"           # დუბლიკატი ანგარიშებზე


def _script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def keys(monkeypatch):
    return use_test_keys(monkeypatch)


# ── 1. ნორმალიზაცია / ანაბეჭდი / დაშიფვრა ─────────────────────────────────
def test_normalize():
    assert V.normalize(" 000 000 000 01 ") == "00000000001"
    assert V.normalize("123456789") == "123456789" and V.normalize("12345678") is None
    assert V.normalize("123456789012") is None and V.normalize("1234567890a") is None and V.normalize(None) is None


def test_fingerprint_format_and_seal_roundtrip(keys):
    s = V.seal(" 000000 00001")
    assert s["pid_idx"].startswith("pv1-") and len(s["pid_idx"]) == 68 and s["idx_key_id"] == "t-idx-1"
    assert V.decrypt(s["pid_idx"], s["pid_enc"], s["enc_key_id"]) == "00000000001"
    assert "00000000001" not in json.dumps(s)
    assert V.fingerprints("00000000001") == {"t-idx-1": s["pid_idx"]}
    assert V.seal("abc") is None


def test_nonce_unique_and_same_fingerprint(keys):
    seals = [V.seal("00000000001") for _ in range(2000)]
    nonces = {base64.b64decode(x["pid_enc"])[:12] for x in seals}
    assert len(nonces) == 2000 and len({x["pid_enc"] for x in seals}) == 2000
    assert len({x["pid_idx"] for x in seals}) == 1


def test_aad_binds_ciphertext_to_fingerprint_and_key(keys):
    a, b = V.seal("00000000001"), V.seal("00000000002")
    assert V.decrypt(a["pid_idx"], b["pid_enc"], b["enc_key_id"]) is None              # სხვა რიგის ciphertext
    assert V.decrypt(a["pid_idx"], a["pid_enc"], "other-id") is None                   # უცნობი გასაღები
    bad = base64.b64encode(base64.b64decode(a["pid_enc"])[:-1] + b"\x00").decode()
    assert V.decrypt(a["pid_idx"], bad, a["enc_key_id"]) is None                       # დაზიანებული tag


# ── 2. fail-closed ────────────────────────────────────────────────────
@pytest.mark.parametrize("setup,code", [
    (dict(idx=""), "idx_key_missing"), (dict(enc=""), "enc_key_missing"),
    (dict(idx=base64.b64encode(b"x" * 16).decode()), "idx_key_short"),
    (dict(enc=base64.b64encode(b"x" * 31).decode()), "enc_key_size"),
    (dict(idx="***not-base64***"), "key_not_base64"), (dict(idx_id="Bad ID"), "idx_key_id_invalid"),
    (dict(enc_id=""), "enc_key_id_invalid"), (dict(idx_prev="nocolon"), "previous_key_invalid"),
])
def test_fail_closed_reasons(monkeypatch, setup, code):
    k = use_test_keys(monkeypatch)
    for name, attr in (("idx", "PID_IDX_KEY"), ("enc", "PID_ENC_KEY"), ("idx_id", "PID_IDX_KEY_ID"),
                       ("enc_id", "PID_ENC_KEY_ID"), ("idx_prev", "PID_IDX_KEYS_PREVIOUS")):
        if name in setup:
            monkeypatch.setattr(config, attr, setup[name])
    assert V.status() == code and not V.ready()
    assert k


def test_fail_closed_same_and_preqc_keys(monkeypatch):
    same = b64(32)
    use_test_keys(monkeypatch, idx=same, enc=same)
    assert V.status() == "idx_equals_enc"
    k = use_test_keys(monkeypatch)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", k["idx"])                        # Pre-QC = IDX (სტრიქონი)
    assert V.status() == "equals_preqc_key"
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "")
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", (base64.b64decode(k["enc"]).decode("latin-1"),))
    assert V.status() in ("equals_preqc_key", None)                                    # ბაიტებით დამთხვევა (თუ utf-8 ემთხვევა)


def test_fail_closed_without_library(monkeypatch, keys):
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.primitives.ciphers.aead", None)
    assert V.status() == "no_library"


def test_runs_503_when_store_pid_and_vault_not_ready(w, db, monkeypatch):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    monkeypatch.setattr(config, "PID_IDX_KEY", "")
    r = put(w, body(w, [item(w, "202.80.01.01.001.001", "8000001", performers=[perf("ამზომველი ა", PID_U)])]))
    assert r.status_code == 503 and r.json() == {"error": "unavailable", "reason": "pid_vault"}
    assert db.scalar(select(func.count()).select_from(QcItem)) == 0
    assert w["c"].get(f"{URL}/context", headers={"Authorization": f"Bearer {w['secret']}"}).status_code == 200
    monkeypatch.setattr(config, "DIST_STORE_PID", False)                               # 0 → PID არ ინახება, მუშაობს
    r = put(w, body(w, [item(w, "202.80.01.01.001.001", "8000001", performers=[perf("ამზომველი ა", PID_U)])]))
    assert r.status_code == 201 and db.scalar(select(func.count()).select_from(ItemPersonPid)) == 0


# ── 3. არასწორი / დაკარგული გასაღები, როტაცია, backup / restore ─────────────
def _store(w, db, monkeypatch, n=3):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    its = [item(w, f"202.81.01.01.001.{i:03d}", str(8100000 + i), author=f"უცნობი შემსრულებელი {i}",
                performers=[perf(f"უცნობი შემსრულებელი {i}", f"0000000010{i}")]) for i in range(1, n + 1)]
    assert put(w, body(w, its)).status_code == 201
    return list(db.scalars(select(ItemPersonPid)))


def test_wrong_key_cannot_read_or_match(w, db, monkeypatch, keys):
    rows = _store(w, db, monkeypatch)
    use_test_keys(monkeypatch)                                                         # იგივე key_id, სხვა გასაღები
    assert all(V.decrypt(r.pid_idx, r.pid_enc, r.enc_key_id) is None for r in rows)
    assert V.fingerprints("00000000101")["t-idx-1"] not in {r.pid_idx for r in rows}


def test_rotation_enc_and_idx(w, db, monkeypatch, keys):
    R = _script("pid_rotate")
    rows = _store(w, db, monkeypatch)
    old_fp = {r.item_person_id: r.pid_idx for r in rows}
    new = use_test_keys(monkeypatch, idx=b64(), enc=b64(), idx_id="t-idx-2", enc_id="t-enc-2",
                        idx_prev=f"t-idx-1:{keys['idx']}", enc_prev=f"t-enc-1:{keys['enc']}")
    assert new and V.ready()
    fps = V.fingerprints("00000000101")                                                 # როტაციის დროს — ორივე გასაღებით
    assert set(fps) == {"t-idx-1", "t-idx-2"} and fps["t-idx-1"] in old_fp.values()
    assert R.rotate(db, "enc", apply=False) == {"pending": 3, "rotated": 0, "failed": 0}
    assert R.status(db)["item_person_pids"]["enc"] == {"t-enc-1": 3}                   # dry-run — არაფერი
    assert R.rotate(db, "enc", apply=True)["rotated"] == 3
    db.expire_all()                                                                     # reseal — ორივე მიმდინარე გასაღებით
    assert R.rotate(db, "idx", apply=True) == {"pending": 0, "rotated": 0, "failed": 0}
    db.expire_all()
    st = R.status(db)["item_person_pids"]
    assert st == {"idx": {"t-idx-2": 3}, "enc": {"t-enc-2": 3}}
    got = {V.decrypt(r.pid_idx, r.pid_enc, r.enc_key_id) for r in db.scalars(select(ItemPersonPid))}
    assert got == {"00000000101", "00000000102", "00000000103"}
    # წინა გასაღებების ამოღება — 0 რიგი მათზე, ყველაფერი იკითხება
    use_test_keys(monkeypatch, idx=new["idx"], enc=new["enc"], idx_id="t-idx-2", enc_id="t-enc-2")
    assert {V.decrypt(r.pid_idx, r.pid_enc, r.enc_key_id) for r in db.scalars(select(ItemPersonPid))} == got


def test_rotation_idx_only(w, db, monkeypatch, keys):
    R = _script("pid_rotate")
    _store(w, db, monkeypatch, n=2)
    use_test_keys(monkeypatch, idx=b64(), idx_id="t-idx-3", enc=keys["enc"], enc_id="t-enc-1",
                  idx_prev=f"t-idx-1:{keys['idx']}")
    assert R.rotate(db, "idx", apply=True)["rotated"] == 2
    db.expire_all()
    assert R.status(db)["item_person_pids"] == {"idx": {"t-idx-3": 2}, "enc": {"t-enc-1": 2}}


def test_lost_keys(w, db, monkeypatch, keys):
    R = _script("pid_rotate")
    rows = _store(w, db, monkeypatch, n=1)
    use_test_keys(monkeypatch, idx=keys["idx"], enc=b64(), enc_id="t-enc-9")            # ENC დაიკარგა
    assert V.decrypt(rows[0].pid_idx, rows[0].pid_enc, rows[0].enc_key_id) is None
    assert V.fingerprints("00000000101")["t-idx-1"] == rows[0].pid_idx                  # ძებნა / მიბმა მუშაობს
    use_test_keys(monkeypatch, idx=b64(), idx_id="t-idx-9", enc=keys["enc"], enc_id="t-enc-1")   # IDX დაიკარგა
    assert rows[0].pid_idx not in V.fingerprints("00000000101").values()
    assert R.rotate(db, "idx", apply=True)["rotated"] == 1                              # ENC-ით აღდგება
    db.expire_all()
    r = db.scalar(select(ItemPersonPid))
    assert r.idx_key_id == "t-idx-9" and r.pid_idx == V.fingerprints("00000000101")["t-idx-9"]


def test_backup_restore_with_and_without_keys(w, db, monkeypatch, keys, tmp_path):
    _store(w, db, monkeypatch, n=2)
    db.close()
    if engine.url.get_backend_name() != "sqlite":
        pytest.skip("file backup / restore — SQLite (PostgreSQL: pg_dump, ოპერაციული პროცედურა)")
    engine.dispose()
    backup = tmp_path / "backup.db"
    import sqlite3                                       # WAL-ის ჩათვლით (ფაილის კოპირება WAL-ს ტოვებს, თუ კავშირი ღიაა)
    with sqlite3.connect(engine.url.database) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
    src.close()
    dst.close()
    restored = create_engine(f"sqlite:///{backup.as_posix()}")
    with Session(restored) as s:
        rows = list(s.scalars(select(ItemPersonPid)))
        assert {V.decrypt(r.pid_idx, r.pid_enc, r.enc_key_id) for r in rows} == {"00000000101", "00000000102"}
        use_test_keys(monkeypatch)                                                     # backup გასაღებების გარეშე
        assert all(V.decrypt(r.pid_idx, r.pid_enc, r.enc_key_id) is None for r in rows)
    raw = backup.read_bytes()
    assert b"00000000101" not in raw and b"00000000102" not in raw                     # ფაილში ღია PID არ არის
    restored.dispose()


# ── 4. D-7: link_by_pid ───────────────────────────────────────────────
def test_link_by_pid_only_empty_and_audited(w, db, monkeypatch, keys, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    b = body(w, [item(w, "202.82.01.01.001.001", "8200001", author="ახალი თანამშრომელი",
                      performers=[perf("ახალი თანამშრომელი", PID_U), perf("ამზომველი ა", "00000000001")])])
    assert put(w, b).status_code == 201
    unlinked = db.scalar(select(ItemPerson).where(ItemPerson.user_id.is_(None), ItemPerson.kind == D.P_SURVEYOR))
    linked_before = {p.id: p.user_id for p in db.scalars(select(ItemPerson).where(ItemPerson.user_id.is_not(None)))}
    new = make_user(db, "ახალი თანამშრომელი (ანგარიში)", D.SURVEYOR)
    new.personal_id = PID_U
    db.commit()
    res = V.link_by_pid(db, new, actor=w["admin"])
    db.commit()
    assert res == {"linked": 1, "reason": None}
    db.expire_all()
    assert db.get(ItemPerson, unlinked.id).user_id == new.id
    assert {p.id: p.user_id for p in db.scalars(select(ItemPerson).where(ItemPerson.id.in_(linked_before)))} == linked_before
    it = db.get(QcItem, unlinked.item_id)
    assert it.protocol_creator_id == new.id                                             # მთავარი, ცარიელი იყო
    au = db.scalars(select(AuditLog).where(AuditLog.action == "pid_linked")).all()
    assert len(au) == 1 and PID_U not in json.dumps(au[0].detail) and "pv1-" not in json.dumps(au[0].detail)
    assert V.link_by_pid(db, new)["linked"] == 0                                        # მეორედ — არაფერი
    from app.workflow import apply
    it = db.get(QcItem, it.id)
    apply(db, it, w["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()
    from test_distribution_api import _login
    page = _login(new, D.SURVEYOR).get(f"/items/{it.id}")
    assert page.status_code == 200 and PID_U not in page.text                          # ხედავს, PID-ის გარეშე
    assert PID_U not in caplog.text


def test_link_by_pid_duplicate_is_refused(w, db, monkeypatch, keys):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert put(w, body(w, [item(w, "202.83.01.01.001.001", "8300001", author="სეხნია უცნობი",
                                performers=[perf("სეხნია უცნობი", PID_D)])])).status_code == 201
    a = make_user(db, "ანგარიში ა", D.SURVEYOR)
    b2 = make_user(db, "ანგარიში ბ", D.SURVEYOR)
    a.personal_id, b2.personal_id = PID_D, " " + PID_D
    db.commit()
    assert V.link_by_pid(db, a, actor=w["admin"]) == {"linked": 0, "reason": "ambiguous"}
    db.commit()
    assert db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.user_id.in_([a.id, b2.id]))) == 0
    au = db.scalar(select(AuditLog).where(AuditLog.action == "pid_link_ambiguous"))
    assert au is not None and PID_D not in json.dumps(au.detail)


def test_preqc_identity_unchanged(keys):
    """Pre-QC-ის ანაბეჭდი (hs1) — უცვლელი, საცავისგან დამოუკიდებელი გასაღებით."""
    from app.services import preqc_identity as P
    key = "k" * 40
    assert P.surveyor_ref("00000000001", key).startswith("hs1-")
    assert P.surveyor_ref("00000000001", key) not in V.fingerprints("00000000001").values()


# ── 5. 🔐 გაჟონვა ─────────────────────────────────────────────────────
def test_pid_never_leaks(w, db, monkeypatch, keys, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    r = put(w, body(w, [item(w, "202.84.01.01.001.001", "8400001", author="უცნობი X",
                             performers=[perf("უცნობი X", PID_U)])]))
    assert r.status_code == 201
    row = db.scalar(select(ItemPersonPid))
    V.decrypt(row.pid_idx, row.pid_enc, "t-enc-1")
    V.decrypt(row.pid_idx, "AAAA" + row.pid_enc[4:], "t-enc-1")                          # წარუმატებელი — ლოგში PID არა
    texts = [r.text, json.dumps([a.detail for a in db.scalars(select(AuditLog))]),
             "\n".join(m.getMessage() for m in caplog.records if not m.name.startswith("httpx"))]
    for t in texts:
        assert PID_U not in t and row.pid_idx not in t
    assert repr(row) == f"<ItemPersonPid {row.item_person_id}>"


def test_full_package_transfer_allowed_without_decryption(w, db, monkeypatch, keys):
    """P2-1: სრული პაკეტი (pid_idx, idx_key_id, pid_enc, enc_key_id) სხვა რიგში გადადის (pool ↔ item) — გაშიფვრა მუშაობს;
    გადატანა გასაღების გარეშეც შესაძლებელია (ბაიტების ასლი)."""
    rows = _store(w, db, monkeypatch, n=2)
    a, b = rows[0], rows[1]
    pkg = {k: getattr(a, k) for k in ("pid_idx", "idx_key_id", "pid_enc", "enc_key_id")}
    monkeypatch.setattr(config, "PID_ENC_KEY", "")                                     # გასაღები არ არის — ასლი მაინც
    for k, v in pkg.items():
        setattr(b, k, v)
    db.commit()
    use_test_keys(monkeypatch, idx=keys["idx"], enc=keys["enc"])
    db.expire_all()
    moved = db.get(ItemPersonPid, b.item_person_id)
    assert V.decrypt(moved.pid_idx, moved.pid_enc, moved.enc_key_id) == "00000000101"


# ── 6. personal_id-ის ადმინისტრაციული რედაქტირება (§8.1) ─────────────────────
def test_admin_personal_id_edit(w, db, monkeypatch, keys):
    from test_distribution_api import _login
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert put(w, body(w, [item(w, "202.85.01.01.001.001", "8500001", author="უცნობი Y",
                                performers=[perf("უცნობი Y", PID_U)])])).status_code == 201
    u = make_user(db, "ახალი ამზომველი Y", D.SURVEYOR)
    db.commit()
    adm = _login(w["admin"], D.ADMIN)
    h = {"origin": "http://testserver"}
    r = adm.post(f"/admin/users/{u.id}/personal-id", data={"personal_id": "12ab"}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"] and "12ab" not in r.headers["location"]
    r = adm.post(f"/admin/users/{u.id}/personal-id", data={"personal_id": " " + PID_U}, headers=h, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"] and PID_U not in r.headers["location"]
    db.expire_all()
    nu = db.get(User, u.id)
    assert nu.personal_id is None and nu.pid_enc and V.user_pid(nu) == PID_U                # T-045 D: მხოლოდ დაშიფრულად
    assert db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.user_id == u.id)) == 1
    au = db.scalars(select(AuditLog).where(AuditLog.action.in_(["user_personal_id_set", "pid_linked"]))).all()
    assert {a.action for a in au} == {"user_personal_id_set", "pid_linked"}
    assert all(PID_U not in json.dumps(a.detail) for a in au)
    # GET — pid_edit კონტექსტი (ნიღბით); გვერდზე სრული ნომერი არა
    page = adm.get(f"/admin/users/{u.id}")
    assert page.status_code == 200 and PID_U not in page.text
    from app.routes.admin import _pid_edit
    pe = _pid_edit(db, db.get(User, u.id))
    assert pe == {"url": f"/admin/users/{u.id}/personal-id", "has_pid": True, "masked": "•••••••0077",
                  "duplicate": 0, "err": None}
    # დუბლიკატი → გაფრთხილება, მიბმა არა
    other = make_user(db, "სხვა ანგარიში Y", D.SURVEYOR)
    db.commit()
    r = adm.post(f"/admin/users/{other.id}/personal-id", data={"personal_id": PID_U}, headers=h, follow_redirects=False)
    assert "err=" in r.headers["location"] and PID_U not in r.headers["location"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.user_id == other.id)) == 0
    assert _pid_edit(db, db.get(User, other.id))["duplicate"] == 1
    # არა-ადმინი → 403
    q = _login(w["qcm"], D.QC_MANAGER)
    assert q.post(f"/admin/users/{u.id}/personal-id", data={"personal_id": PID_U}, headers=h).status_code == 403
