# -*- coding: utf-8 -*-
"""T-045 (საბოლოო, ლუკა + სალომე 2026-11-25) — PID ღია ტექსტად (docs/api/pid-storage-v1.md): STORE_PID 0/1, D-7,
გადატანა pool ↔ item, გაჟონვა, ადმინის რედაქტირება. მხოლოდ სინთეტიკური PID."""
import json
import logging

from sqlalchemy import func, inspect, select

from app import config
from app import domain as D
from app.db import engine
from app.models import AuditLog, ItemPerson, ItemPersonPid, QcItem, User
from app.services import pid_store as V
from conftest import make_user
from test_distribution_api import URL, body, item, perf, put, w  # noqa: F401  (fixture w)

PID_U = "00000000077"           # დაურეგისტრირებელი შემსრულებელი (გამოგონილი)
PID_D = "00000000088"           # დუბლიკატი ანგარიშებზე


# ── 1. ნორმალიზაცია / სქემა ──────────────────────────────────────────────
def test_normalize():
    assert V.normalize(" 000 000 000 01 ") == "00000000001"
    assert V.normalize("123456789") == "123456789" and V.normalize("12345678") is None
    assert V.normalize("123456789012") is None and V.normalize("1234567890a") is None and V.normalize(None) is None


def test_schema_plain_personal_id():
    for t, cols in (("item_person_pids", {"item_person_id", "personal_id", "created_at"}),
                    ("dist_pool_pids", {"pool_item_id", "position", "personal_id", "created_at"})):
        if t in inspect(engine).get_table_names():
            got = {c["name"]: c for c in inspect(engine).get_columns(t)}
            assert set(got) == cols and got["personal_id"]["nullable"] is False


# ── 2. STORE_PID 0 / 1 (503 pid_vault აღარ არსებობს) ─────────────────────────
def test_store_pid_on_off(w, db, monkeypatch):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    r = put(w, body(w, [item(w, "202.80.01.01.001.001", "8000001", performers=[perf("ამზომველი ა", PID_U)])]))
    assert r.status_code == 201 and PID_U not in r.text
    assert [x.personal_id for x in db.scalars(select(ItemPersonPid))] == [PID_U]          # ნორმალიზებული, ღია
    monkeypatch.setattr(config, "DIST_STORE_PID", False)                                  # 0 → ახალი არა, ძველი რჩება
    from test_distribution_api import RK2
    r = put(w, body(w, [item(w, "202.80.01.01.001.002", "8000002", performers=[perf("ამზომველი ა", PID_D)])],
                    rk=RK2))
    assert r.status_code == 201
    assert [x.personal_id for x in db.scalars(select(ItemPersonPid))] == [PID_U]


def test_link_by_pid_ignores_inactive_and_other_roles(w, db):
    a = make_user(db, "ამზომველი აქტიური", D.SURVEYOR)
    off = make_user(db, "ამზომველი წასული", D.SURVEYOR)
    qc = make_user(db, "სხვა როლი", D.QC_OPERATOR)
    a.personal_id = off.personal_id = qc.personal_id = PID_D
    off.active = False
    db.commit()
    assert V.owners_by_pid(db).get(PID_D) == a.id                                         # ზუსტად ერთი აქტიური
    assert V.link_by_pid(db, a)["reason"] is None


# ── 3. D-7 ─────────────────────────────────────────────────────────────────
def test_link_by_pid_only_empty_and_audited(w, db, monkeypatch, caplog):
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
    assert len(au) == 1 and PID_U not in json.dumps(au[0].detail)
    assert V.link_by_pid(db, new)["linked"] == 0                                        # მეორედ — არაფერი
    from app.workflow import apply
    it = db.get(QcItem, it.id)
    apply(db, it, w["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()
    from test_distribution_api import _login
    page = _login(new, D.SURVEYOR).get(f"/items/{it.id}")
    assert page.status_code == 200 and PID_U not in page.text                          # ხედავს, PID-ის გარეშე
    assert PID_U not in caplog.text


def test_link_by_pid_duplicate_is_refused(w, db, monkeypatch):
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




# ── 4. 🔐 გაჟონვა ─────────────────────────────────────────────────────
def test_pid_never_leaks(w, db, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    r = put(w, body(w, [item(w, "202.84.01.01.001.001", "8400001", author="უცნობი X",
                             performers=[perf("უცნობი X", PID_U)])]))
    assert r.status_code == 201
    row = db.scalar(select(ItemPersonPid))
    texts = [r.text, json.dumps([a.detail for a in db.scalars(select(AuditLog))]),
             json.dumps([e.data for it in db.scalars(select(QcItem)) for e in it.events], ensure_ascii=False),
             "\n".join(m.getMessage() for m in caplog.records if not m.name.startswith("httpx"))]
    for t in texts:
        assert PID_U not in t
    assert repr(row) == f"<ItemPersonPid {row.item_person_id}>"
    assert db.scalar(select(func.count()).select_from(ItemPerson)) >= 1


# ── 5. personal_id-ის ადმინისტრაციული რედაქტირება ─────────────────────────────
def test_admin_personal_id_edit(w, db, monkeypatch):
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
    assert db.get(User, u.id).personal_id == PID_U
    assert db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.user_id == u.id)) == 1
    au = db.scalars(select(AuditLog).where(AuditLog.action.in_(["user_personal_id_set", "pid_linked"]))).all()
    assert {a.action for a in au} == {"user_personal_id_set", "pid_linked"}
    assert all(PID_U not in json.dumps(a.detail) for a in au)
    # GET — T-058 (ლუკა): სრული ნომერი მხოლოდ რეალურ ადმინს (ჩაკეცილ ბლოკში); კონტექსტის გარეშე / სხვა როლში — არა
    page = adm.get(f"/admin/users/{u.id}")
    assert page.status_code == 200 and f'<span class="mono">{PID_U}</span>' in page.text
    from app.routes.admin import _pid_edit
    pe = _pid_edit(db, db.get(User, u.id))
    assert pe == {"url": f"/admin/users/{u.id}/personal-id", "has_pid": True, "masked": "•••••••0077", "full": None,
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


def test_admin_dupes_use_d7_criterion(w, db, monkeypatch):
    """Codex P2: არააქტიური / სხვა როლის ანგარიში დუბლიკატად არ ითვლება და D-7 მიბმას არ ბლოკავს."""
    from app.routes.admin import _pid_dupes
    from test_distribution_api import _login
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    assert put(w, body(w, [item(w, "202.86.01.01.001.001", "8600001", author="უცნობი Z",
                                performers=[perf("უცნობი Z", PID_D)])])).status_code == 201
    off = make_user(db, "წასული ამზომველი Z", D.SURVEYOR)
    qc = make_user(db, "ოპერატორი Z", D.QC_OPERATOR)
    off.personal_id = qc.personal_id = PID_D
    off.active = False
    u = make_user(db, "ახალი ამზომველი Z", D.SURVEYOR)
    db.commit()
    assert _pid_dupes(db, u, PID_D) == 0
    r = _login(w["admin"], D.ADMIN).post(f"/admin/users/{u.id}/personal-id", data={"personal_id": PID_D},
                                         headers={"origin": "http://testserver"}, follow_redirects=False)
    assert "ok=" in r.headers["location"] and PID_D not in r.headers["location"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.user_id == u.id)) == 1
    other = make_user(db, "აქტიური ორეული Z", D.FIELD_MANAGER)                            # აქტიური დუბლიკატი → ბლოკავს
    other.personal_id = PID_D
    db.commit()
    assert _pid_dupes(db, u, PID_D) == 1
