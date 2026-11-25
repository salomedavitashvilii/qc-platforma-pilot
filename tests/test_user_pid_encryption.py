# -*- coding: utf-8 -*-
"""T-045 D — users.personal_id-ის დაშიფვრა: seal / AAD "users:<id>", migration (ატომური, იდემპოტენტური, fail-closed,
restore), Pre-QC-ის თავსებადობა, ტოლობა pid_idx-ით, როტაცია, STORE_PID=0, გაჟონვა. ყველა PID — გამოგონილი."""
import importlib.util
import logging
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import AuditLog, User
from app.services import pid_vault as V
from app.services import preqc_identity as Q
from conftest import make_user
from pid_test_keys import b64, use_test_keys
from test_workflow_2026_11 import ORIGIN, login

ROOT = Path(__file__).resolve().parents[1]
PID_A, PID_B, PID_C = "00000000011", "00000000022", "00000000033"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


M = _script("migrate_user_pid")


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEY", "p" * 40)
    monkeypatch.setattr(config, "PREQC_SURVEYOR_KEYS_PREVIOUS", ())
    return use_test_keys(monkeypatch)


def _users(db):
    a = make_user(db, "ამზომველი ა", D.SURVEYOR)
    b = make_user(db, "ამზომველი ბ", D.SURVEYOR)
    c = make_user(db, "ამზომველი გ", D.SURVEYOR)
    a.personal_id, b.personal_id, c.personal_id = PID_A, f" {PID_B} ", PID_C      # ღია — როგორც migration-მდე
    db.commit()
    return a, b, c


def _plain_left(db):
    return db.scalar(select(func.count()).select_from(User).where(User.personal_id.is_not(None)))


# ── 1. seal / AAD ────────────────────────────────────────────────────────────
def test_set_user_pid_seals_and_binds_to_user_id(db, keys):
    a, b, _ = _users(db)
    V.set_user_pid(a, PID_A)
    V.set_user_pid(b, PID_B)
    db.commit()
    assert a.personal_id is None and a.pid_enc and a.pid_idx.startswith("pv1-")
    assert V.user_pid(a) == PID_A and V.user_pid(b) == PID_B
    a.pid_enc, a.pid_idx, a.enc_key_id = b.pid_enc, b.pid_idx, b.enc_key_id                 # სხვისი ciphertext
    assert V.user_pid(a) is None                                                         # AAD-ში user id
    with pytest.raises(ValueError):
        V.set_user_pid(b, "123")


def test_write_fail_closed_without_vault(db, monkeypatch):
    a, _, _ = _users(db)
    monkeypatch.setattr(config, "PID_IDX_KEY", "")
    with pytest.raises(V.VaultNotReady):
        V.set_user_pid(a, PID_C)
    assert a.personal_id == PID_A and a.pid_enc is None                                  # არაფერი შეიცვალა


# ── 2. migration ───────────────────────────────────────────────────────────────
def test_migration_apply_idempotent_restore(db, keys):
    a, b, c = _users(db)
    eng = db.get_bind()
    with eng.connect() as conn:
        assert M.status(conn) == {"columns": True, "plain": 3, "invalid": 0, "sealed": 0}
    before = Q.resolve_refs(db)
    assert M.apply(eng) == {"sealed": 3, "skipped": 0}
    db.expire_all()
    assert _plain_left(db) == 0
    assert [V.user_pid(u) for u in (a, b, c)] == [PID_A, PID_B, PID_C]
    assert Q.resolve_refs(db) == before                                                  # Pre-QC — იგივე შედეგი
    assert M.apply(eng) == {"sealed": 0, "skipped": 0}                                   # მეორედ — უცვლელად
    assert M.restore(eng) == {"restored": 3}
    db.expire_all()
    assert [u.personal_id for u in (a, b, c)] == [PID_A, PID_B, PID_C] and a.pid_enc is None
    assert Q.resolve_refs(db) == before


def test_migration_refuses_invalid_and_without_vault_changes_nothing(db, keys, monkeypatch):
    a, b, c = _users(db)
    c.personal_id = "12-34"
    db.commit()
    eng = db.get_bind()
    with pytest.raises(M.MigrationError) as e:
        M.apply(eng)
    assert e.value.args == ("invalid_personal_id", 1)
    db.expire_all()
    assert _plain_left(db) == 3 and db.scalar(select(func.count()).select_from(User).where(User.pid_enc.is_not(None))) == 0
    c.personal_id = PID_C
    db.commit()
    monkeypatch.setattr(config, "PID_ENC_KEY", "")
    with pytest.raises(V.VaultNotReady):
        M.apply(eng)
    db.expire_all()
    assert _plain_left(db) == 3


def test_migration_is_atomic_on_verify_failure(db, keys, monkeypatch):
    _users(db)
    eng = db.get_bind()
    calls = {"n": 0}
    real = V.decrypt

    def flaky(*a, **k):
        calls["n"] += 1
        return None if calls["n"] == 2 else real(*a, **k)
    monkeypatch.setattr(V, "decrypt", flaky)
    with pytest.raises(M.MigrationError):
        M.apply(eng)
    db.expire_all()
    assert _plain_left(db) == 3                                                          # rollback — ერთიც არა


# ── 3. ტოლობა pid_idx-ით, Pre-QC, D-7 ─────────────────────────────────────────────
def test_lookups_use_pid_idx_after_migration(db, keys, monkeypatch):
    a, b, c = _users(db)
    b.personal_id = PID_A                                                                # დუბლიკატი
    db.commit()
    M.apply(db.get_bind())
    db.expire_all()
    assert V.users_with_pid(db, PID_A) == {a.id, b.id} and V.users_with_pid(db, PID_C) == {c.id}
    idx, k = V.user_match_index(db)
    assert all(m.startswith("pv1-") for m in idx)                                       # ღია ტექსტი ინდექსში არა
    assert V.link_by_pid(db, a)["reason"] == "ambiguous"
    monkeypatch.setattr(config, "PID_IDX_KEY", "")                                       # საცავის გარეშე → fail-closed
    assert V.user_pid(a) is None and V.users_with_pid(db, PID_A) == set()


def test_rotation_includes_users(db, keys, monkeypatch):
    a, b, c = _users(db)
    M.apply(db.get_bind())
    R = _script("pid_rotate")
    old = f"{keys['enc_id']}:{keys['enc']}"
    monkeypatch.setattr(config, "PID_ENC_KEY", b64(32))
    monkeypatch.setattr(config, "PID_ENC_KEY_ID", "t-enc-2")
    monkeypatch.setattr(config, "PID_ENC_KEYS_PREVIOUS", old)
    res = R.rotate(db, "enc", apply=True)
    assert res["failed"] == 0 and res["rotated"] >= 3
    db.expire_all()
    assert {u.enc_key_id for u in (a, b, c)} == {"t-enc-2"}
    assert [V.user_pid(u) for u in (a, b, c)] == [PID_A, PID_B, PID_C]


def test_store_pid_off_keeps_existing_data(db, keys, monkeypatch):
    a, _, _ = _users(db)
    M.apply(db.get_bind())
    monkeypatch.setattr(config, "DIST_STORE_PID", False)
    db.expire_all()
    assert V.user_pid(a) == PID_A and a.pid_enc


# ── 4. ადმინის ფორმა: დაშიფრულად, PID არსად ─────────────────────────────────────────
def test_admin_edit_seals_and_never_leaks(db, keys, caplog):
    caplog.set_level(logging.DEBUG)
    admin = make_user(db, "ადმინი", D.ADMIN, email="admin@example.com")
    u = make_user(db, "ამზომველი დ", D.SURVEYOR)
    db.commit()
    c = login(admin, D.ADMIN)
    r = c.post(f"/admin/users/{u.id}/personal-id", data={"personal_id": PID_B}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and PID_B not in r.headers["location"]
    db.expire_all()
    u = db.get(User, u.id)
    assert u.personal_id is None and V.user_pid(u) == PID_B
    page = c.get(f"/admin/users/{u.id}").text
    assert PID_B not in page and PID_B[-4:] in page
    assert PID_B not in caplog.text
    assert all(PID_B not in str(x.detail) for x in db.scalars(select(AuditLog)))
