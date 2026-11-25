# -*- coding: utf-8 -*-
"""T-042 — Desktop-იდან განაწილების API (docs/api/distribution-v1.md v1.1). 🔐 მხოლოდ გამოგონილი მონაცემი:
ყალბი პირადი ნომრები (0000000000N), example.com, არარსებული კოდები."""
import copy
import datetime as dt
import hashlib
import importlib.util
import json
import logging
import sqlite3
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text

from app import config
from app import domain as D
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import (AuditLog, CadProtocolCount, DistApiRun, DistApiToken, DistributionRun, ItemPerson,
                        ItemPersonPid, PreqcApiToken, QcEvent, QcItem, Setting, User, UserRole)
from app.services import distribution_api as S
from app.services import distributor_import as imp
from app.services.people import name_key
from conftest import make_item, make_user

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "docs" / "api" / "distribution-v1"
RK = "6f1c2b9e-0d4a-4c3b-9a51-7e2f00000001"
RK2 = "6f1c2b9e-0d4a-4c3b-9a51-7e2f00000002"
PID_A, PID_T1, PID_T2, PID_X = "00000000001", "00000000003", "00000000004", "00000000009"
ROLE = "field_executor"                     # v1.2 §7.3.1 — კოდი (სია შესათანხმებელია Desktop-თან)
URL = "/api/v1/distribution"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── სამყარო ─────────────────────────────────────────────────────────────
@pytest.fixture
def w(db, monkeypatch):
    monkeypatch.setattr(config, "DIST_API", True)
    monkeypatch.setattr(config, "DIST_STORE_PID", False)
    monkeypatch.setattr(S, "_present", False)
    p = {
        "admin": make_user(db, "ადმინი დემო", D.ADMIN, email="admin@example.com"),
        "qcm": make_user(db, "QC მენეჯერი დემო", D.QC_MANAGER, email="qcm@example.com"),
        "op": make_user(db, "ოპერატორი ა", D.QC_OPERATOR, email="op@example.com"),
        "op_out": make_user(db, "ოპერატორი გარეშე", D.QC_OPERATOR),
        "mgr": make_user(db, "მენეჯერი ბ", D.FIELD_MANAGER, email="mgr@example.com"),
        "mgr_out": make_user(db, "მენეჯერი გარეშე", D.FIELD_MANAGER),
        "sv_a": make_user(db, "ამზომველი ა", D.SURVEYOR),
        "sv_b": make_user(db, "ამზომველი ბ", D.SURVEYOR),
        "twin1": make_user(db, "სეხნია ამზომველი", D.SURVEYOR),
        "twin2": make_user(db, "სეხნია ამზომველი", D.SURVEYOR),
        "sv_c": make_user(db, "ამზომველი გ", D.SURVEYOR),
    }
    p["sv_a"].personal_id, p["twin1"].personal_id, p["twin2"].personal_id = PID_A, PID_T1, PID_T2
    p["sv"], p["sv2"] = p["sv_a"], p["sv_b"]                                     # conftest.make_item
    imp.save_participants(db, [p["op"].id], [p["mgr"].id])
    db.commit()
    p["token_id"], p["secret"] = S.issue_token(db, "test-pc", p["admin"])
    p["c"] = TestClient(app)
    return p


def H(w, secret=None, **extra):
    return {"Authorization": f"Bearer {secret or w['secret']}", **extra}


def item(w, cad, proto, author="ამზომველი ა", performers=None, **kw):
    it = {"cadcode": cad, "protocol_number": proto, "block_key": None,
          "drawing_created_at": "2026-11-24T06:40:00Z", "protocol_created_at": "2026-11-24T10:02:00+04:00",
          "field_status": "დასრულებულია საველე წარმოება", "protocol_count": 1, "drawing_author": author,
          "protocol_author": author, "operator_id": w["op"].id, "manager_id": w["mgr"].id,
          "performers": [] if performers is None else performers}
    it.update(kw)
    return it


def perf(name, pid=None):
    return {"name": name, "personal_id": pid, "role": ROLE}


def body(w, items, rk=RK, decided_by="admin@example.com"):
    return {"schema": "qc.distribution.run.v1", "run_key": rk, "decided_by": decided_by,
            "decided_at": "2026-11-25T12:30:00+04:00",
            "source": {"system": "REGFIELDALL", "snapshot": "REGFIELDALL_test.gdb",
                       "snapshot_at": "2026-11-25T01:00:00+04:00", "rule": "first_protocol.v2"},
            "params": {"ranges": [["2026-11-24", "2026-11-24"]], "principle": "quota", "seed": 123456,
                       "operators": {str(w["op"].id): len(items)}},
            "items": items}


def put(w, b, rk=None, key=None, secret=None, **hdr):
    rk = rk or b["run_key"]
    return w["c"].put(f"{URL}/runs/{rk}", content=json.dumps(b),
                      headers=H(w, secret, **{"Content-Type": "application/json",
                                              "Idempotency-Key": key or S.canonical_key(b), **hdr}))


def counts(db):
    db.expire_all()
    out = {}
    for m in (QcItem, ItemPerson, QcEvent, DistributionRun, DistApiRun, AuditLog, CadProtocolCount, ItemPersonPid):
        out[m.__tablename__] = db.scalar(select(func.count()).select_from(m))
    return out


# ── 1. ავტორიზაცია ──────────────────────────────────────────────────────
def test_flag_off_404_everywhere(w, monkeypatch):
    monkeypatch.setattr(config, "DIST_API", False)
    c = w["c"]
    assert c.get(f"{URL}/context", headers=H(w)).status_code == 404
    assert c.post(f"{URL}/lookup", json={"cadcodes": [], "protocol_numbers": []}, headers=H(w)).status_code == 404
    assert put(w, body(w, [item(w, "202.99.01.01.001.001", "9000001")])).status_code == 404


def test_tokens_401_403(w, db):
    c = w["c"]
    assert c.get(f"{URL}/context").status_code == 401
    assert c.get(f"{URL}/context", headers=H(w, "nope")).status_code == 401
    assert c.get(f"{URL}/context", headers={"Authorization": "Basic x"}).status_code == 401
    raw = "preqc-secret-for-test"
    db.add(PreqcApiToken(label="preqc", digest=hashlib.sha256(raw.encode()).hexdigest()))
    db.commit()
    r = c.get(f"{URL}/context", headers=H(w, raw))
    assert r.status_code == 403 and r.json() == {"error": "forbidden", "reason": "wrong_token_scope"}
    # განაწილების ტოკენი Pre-QC-ზე — Pre-QC უცვლელია (401, როგორც ნებისმიერი უცნობი)
    assert c.post("/api/v1/preqc/validations", content="{}", headers=H(w, **{
        "Content-Type": "application/json", "Idempotency-Key": "x"})).status_code == 401
    assert r.headers["cache-control"] == "no-store"
    db.get(DistApiToken, w["token_id"]).revoked = True
    db.commit()
    assert c.get(f"{URL}/context", headers=H(w)).status_code == 401


def test_owner_and_decided_by_403(w, db):
    c = w["c"]
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001")], decided_by="qcm@example.com")
    r = put(w, b)
    assert r.status_code == 403 and r.json()["reason"] == "decided_by_mismatch"
    assert counts(db)["qc_items"] == 0
    w["admin"].active = False
    db.commit()
    assert c.get(f"{URL}/context", headers=H(w)).json()["reason"] == "owner_not_allowed"
    w["admin"].active = True
    db.execute(UserRole.__table__.delete().where(UserRole.user_id == w["admin"].id))
    db.add(UserRole(user_id=w["admin"].id, role=D.QC_OPERATOR))
    db.commit()
    assert c.get(f"{URL}/context", headers=H(w)).status_code == 403


def test_session_cookie_and_content_type(w):
    c = TestClient(app, cookies={config.SESSION_COOKIE: "x"})
    assert c.get(f"{URL}/context", headers=H(w)).json()["reason"] == "session_cookie"
    c = w["c"]
    assert c.get(f"{URL}/context", headers=H(w)).status_code == 200            # GET — Content-Type-ის გარეშე
    assert c.post(f"{URL}/lookup", content="{}", headers=H(w, **{"Content-Type": "text/plain"})).status_code == 415
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001")])
    assert put(w, b, **{"Content-Type": "text/plain"}).status_code == 415


def test_tables_missing_503(w):
    S._present = False
    with engine.begin() as conn:
        for t in reversed(S.TABLES):
            conn.execute(text(f"DROP TABLE {t}{" CASCADE" if conn.dialect.name == "postgresql" else ""}"))
    r = w["c"].get(f"{URL}/context", headers=H(w))
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}
    assert w["c"].get("/login").status_code == 200                                # საიტი მუშაობს


# ── 2. context ─────────────────────────────────────────────────────────
def test_context(w, db):
    now = dt.datetime(2026, 11, 20, 12, 0)
    a = make_item(db, w, protocol="7000001", cad="202.10.01.01.001.001", managers=("mgr",), surveyors=("sv_a",))
    b = make_item(db, w, protocol="7000002", cad="202.10.01.01.001.001", managers=("mgr",), surveyors=("sv_a",))
    leg = make_item(db, w, protocol="7000003", cad="202.10.01.01.001.002", managers=("mgr",), surveyors=("sv_a",))
    arch = make_item(db, w, protocol="7000004", cad="202.10.01.01.001.003", managers=("mgr",), surveyors=("sv_a",))
    spor = make_item(db, w, protocol="7000005", cad="202.10.01.01.001.004", managers=("mgr",), surveyors=("sv_a",))
    make_item(db, w, protocol="7000006", cad="202.10.01.01.001.005", managers=("mgr",), surveyors=("sv_a",))
    for i in (a, b, leg, arch, spor):
        i.checked_at = now
    leg.is_legacy = True
    arch.state = D.ARCHIVED
    spor.kind = D.SPORADIC
    db.commit()
    r = w["c"].get(f"{URL}/context", headers=H(w))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    j = r.json()
    assert [o["id"] for o in j["operators"]] == [w["op"].id] and [m["id"] for m in j["managers"]] == [w["mgr"].id]
    assert j["operators"][0]["name_key"] == name_key("ოპერატორი ა") == "ოპერატორია"
    assert j["checked"]["by_manager"] == [{"manager_id": w["mgr"].id, "codes": 2}]   # 1 ორჯერ + ისტორიული
    assert j["checked"]["by_surveyor"] == [{"name_key": "ამზომველია", "codes": 2}]
    assert j["server_time"].endswith("+04:00")
    assert "@example.com" not in r.text and PID_A not in r.text


# ── 3. lookup ──────────────────────────────────────────────────────────
def test_whitespace_rule_identical_python_sql():
    every = {chr(i) for i in range(0x110000) if chr(i).isspace()}
    assert set(S.WS) == every
    s = "".join(every) + "202. 1\t2\r\n.3"
    assert S.norm_code(s) == "".join(s.split()) == "202.12.3"


def test_lookup_matches(w, db):
    make_item(db, w, protocol="8000001", cad="202.20.01.01.001.001")
    x = make_item(db, w, protocol="8000002", cad="202.20.01.01.001.002")
    x.state = D.ARCHIVED
    s = make_item(db, w, protocol="8000003", cad="202.20.01.01.001.003")
    s.kind = D.SPORADIC
    make_item(db, w, protocol="8000004", cad="202.20.01.01 .001.004")              # ჰარე
    make_item(db, w, protocol="8000005", cad="202.20.01.01.001 .005")         # NBSP
    make_item(db, w, protocol="8000006", cad="202.20.01.01.001.\t006")             # ტაბი
    db.commit()
    req = {"cadcodes": ["202.20.01.01.001.001", "202.20.01.01.001.002", "202.20.01.01.001.004",
                        "202.20.01.01.001.005", "202.20.01.01.001.006", "202.20.01.01.001.099"],
           "protocol_numbers": ["8000001", "8000003"]}
    r = w["c"].post(f"{URL}/lookup", json=req, headers=H(w))
    assert r.status_code == 200
    got = {(e["protocol_number"], e["match"], e["state"], e["kind"]) for e in r.json()["existing"]}
    assert ("8000001", "both", D.PENDING, D.SYSTEMATIC) in got
    assert ("8000002", "cadcode", D.ARCHIVED, D.SYSTEMATIC) in got
    assert ("8000003", "protocol", D.PENDING, D.SPORADIC) in got
    assert {"8000004", "8000005", "8000006"} <= {g[0] for g in got}
    assert any(e["cadcode"] == "202.20.01.01 .001.004" for e in r.json()["existing"])  # შენახული კოდი
    assert len(got) == 6


def test_lookup_limits(w):
    c = w["c"]
    r = c.post(f"{URL}/lookup", json={"cadcodes": ["1"] * 5001, "protocol_numbers": []}, headers=H(w))
    assert r.status_code == 413
    big = json.dumps({"cadcodes": ["ა" * 64] * 4000, "protocol_numbers": []})     # ASCII-escape → > 1 MB
    assert len(big) > S.LOOKUP_BODY
    r = c.post(f"{URL}/lookup", content=big, headers=H(w, **{"Content-Type": "application/json"}))
    assert r.status_code == 413
    r = c.post(f"{URL}/lookup", json={"cadcodes": ["a"]}, headers=H(w))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "protocol_numbers"


# ── 4. run — წარმატება ───────────────────────────────────────────────────
def _ok_body(w):
    return body(w, [
        item(w, "202.99.01.01.001.001", "9000001", author="ამზომველი ა",
             performers=[perf("ამზომველი ბ"), perf("ამზომველი ა", PID_A), perf("უცნობი ამზომველი", PID_X)]),
        item(w, "202.99.01.01.001.002", "9000002", author="სეხნია ამზომველი",
             performers=[perf("სეხნია ამზომველი", PID_T2)], protocol_count=3, block_key="202.99.01.01.777"),
        item(w, "202.99.01.01.001.003", "9000003", author="ამზომველი გ", performers=[]),
        item(w, "202.99.01.01.001.004", "9000004", author="ამზომველი ბ", performers=[perf("ამზომველი ა", PID_A)]),
    ])


def _people(db, iid):
    return sorted(db.scalars(select(ItemPerson).where(ItemPerson.item_id == iid)),
                  key=lambda p: (p.kind, p.position))


@pytest.mark.parametrize("store", [False, True])
def test_run_success(w, db, monkeypatch, store):
    monkeypatch.setattr(config, "DIST_STORE_PID", store)
    from pid_test_keys import use_test_keys
    use_test_keys(monkeypatch)                                                # T-045: სინთეტიკური გასაღებები
    db.add(CadProtocolCount(cadcode="202.99.01.01.001.002", count=1))
    db.commit()
    r = put(w, _ok_body(w))
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["schema"] == "qc.distribution.run-result.v1" and j["created"] == 4 and j["run_key"] == RK
    assert j["performers"] == {"by_personal_id": 3, "by_name": 3, "unlinked": 1}
    ids = {x["cadcode"]: x["item_id"] for x in j["items"]}
    db.expire_all()
    a = db.get(QcItem, ids["202.99.01.01.001.001"])
    assert (a.kind, a.state, a.protocol_number, a.operator_id, a.field_manager_id) == \
        (D.SYSTEMATIC, D.PENDING, "9000001", w["op"].id, w["mgr"].id)
    assert a.block_key == "202.99.01.01.001" and a.zone == "99" and a.sector == "99.01"
    assert a.drawing_date == dt.datetime(2026, 11, 24, 10, 40)                     # 06:40Z → თბილისი, ზონის გარეშე
    assert a.field_status == "დასრულებულია საველე წარმოება" and a.assigned_at is not None
    assert a.protocol_creator_name == "ამზომველი ა" and a.protocol_creator_id == w["sv_a"].id
    assert a.distribution_run_id == j["run_id"]
    pp = _people(db, a.id)
    mgrs = [p for p in pp if p.kind == D.P_MANAGER]
    assert len(mgrs) == 1 and mgrs[0].user_id == w["mgr"].id and mgrs[0].is_primary
    sv = [p for p in pp if p.kind == D.P_SURVEYOR]
    assert [(p.user_id, p.name, p.is_primary) for p in sv] == [
        (w["sv_a"].id, None, True), (w["sv_b"].id, None, False), (None, "უცნობი ამზომველი", False)]
    # სეხნია: მთავარი PID-ით მიება → protocol_creator_id იგივე ადამიანი (v1.1 შესწორება 1)
    t = db.get(QcItem, ids["202.99.01.01.001.002"])
    assert t.protocol_creator_id == w["twin2"].id and t.block_key == "202.99.01.01.777"
    assert [p.user_id for p in _people(db, t.id) if p.kind == D.P_SURVEYOR] == [w["twin2"].id]
    # შემსრულებელი არ არის → მხოლოდ ავტორი; ავტორი შემსრულებლებში არ არის → ავტორი მთავარი, შემდეგ დანარჩენი
    g = db.get(QcItem, ids["202.99.01.01.001.003"])
    assert [(p.user_id, p.is_primary) for p in _people(db, g.id) if p.kind == D.P_SURVEYOR] == [(w["sv_c"].id, True)]
    b4 = db.get(QcItem, ids["202.99.01.01.001.004"])
    assert [p.user_id for p in _people(db, b4.id) if p.kind == D.P_SURVEYOR] == [w["sv_b"].id, w["sv_a"].id]
    assert b4.protocol_creator_id == w["sv_b"].id
    # cad_protocol_counts — ახალი და განახლებული
    assert db.get(CadProtocolCount, "202.99.01.01.001.002").count == 3
    assert db.get(CadProtocolCount, "202.99.01.01.001.001").count == 1
    # თითო ოქმზე ერთი assigned, ავტორი — ტოკენის მფლობელი
    evs = db.scalars(select(QcEvent).where(QcEvent.item_id.in_(ids.values()))).all()
    assert len(evs) == 4 and {e.action for e in evs} == {"assigned"}
    assert {e.actor_id for e in evs} == {w["admin"].id} and {e.actor_role for e in evs} == {D.ADMIN}
    assert evs[0].data["source"] == "desktop" and evs[0].data["run_key"] == RK
    run = db.get(DistributionRun, j["run_id"])
    assert run.created_by_id == w["admin"].id and run.seed == 123456 and run.item_count == 4
    si = run.source_info
    assert (si["source"], si["token_label"], si["run_key"], si["idempotency_key"], si["rule"]) == \
        ("desktop", "test-pc", RK, S.canonical_key(_ok_body(w)), "first_protocol.v2")
    au = db.scalar(select(AuditLog).where(AuditLog.action == "desktop_distribution_confirmed"))
    assert au.actor_id == w["admin"].id and au.detail["operators"] == {str(w["op"].id): 4}
    dar = db.get(DistApiRun, RK)
    assert dar.response == j
    from app.services import pid_vault
    rows = list(db.scalars(select(ItemPersonPid)))
    pids = {pid_vault.decrypt(x.pid_idx, x.pid_enc, x.enc_key_id) for x in rows}     # T-045: მხოლოდ დაშიფრული
    assert pids == ({PID_A, PID_T2, PID_X} if store else set())
    assert all(x.pid_idx.startswith("pv1-") and len(x.pid_idx) == 68 for x in rows)
    assert not any(p in (x.pid_idx + x.pid_enc) for x in rows for p in (PID_A, PID_T2, PID_X))
    for blob in (json.dumps(dar.response), json.dumps(au.detail), json.dumps(si), json.dumps(run.summary),
                 json.dumps([e.data for e in evs]), r.text):
        for pid in (PID_A, PID_T2, PID_X):
            assert pid not in blob


# ── 5. Idempotency ─────────────────────────────────────────────────────
def test_reference_idempotency_key():
    b = json.loads((EX / "run.request.json").read_text(encoding="utf-8"))
    want = (EX / "run.request.idempotency-key.txt").read_text(encoding="ascii").strip()
    assert S.canonical_key(b) == want and want.startswith("18b47c68") and want.endswith("7c2b")


def test_idempotency(w, db):
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001")])
    r1 = put(w, b)
    assert r1.status_code == 201
    before = counts(db)
    r2 = put(w, copy.deepcopy(b))
    assert r2.status_code == 200 and r2.json() == r1.json() and counts(db) == before
    b2 = copy.deepcopy(b)
    b2["items"][0]["protocol_count"] = 2
    r3 = put(w, b2)
    assert r3.status_code == 409 and r3.json()["reason"] == "run_key_reused"
    r4 = put(w, body(w, [item(w, "202.99.01.01.001.009", "9000009")], rk=RK2), key="0" * 64)
    assert r4.status_code == 422 and r4.json() == {"error": "idempotency_key_mismatch"}
    assert counts(db) == before


# ── 6. ატომურობა ───────────────────────────────────────────────────────
def test_atomic_conflict_and_validation(w, db):
    make_item(db, w, protocol="5000001", cad="202.99.01.01 .001.003")             # არსებული (ჰარით)
    db.commit()
    before = counts(db)
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001", performers=[perf("ამზომველი ა", PID_A)]),
                 item(w, "202.99.01.01.001.003", "9000003")])
    r = put(w, b)
    assert r.status_code == 409
    assert r.json()["conflicts"] == [{"cadcode": "202.99.01.01 .001.003", "protocol_number": "5000001",
                                      "reason": "exists"}]
    assert counts(db) == before
    for bad in ({"operator_id": w["op_out"].id}, {"manager_id": w["mgr_out"].id}):
        b = body(w, [item(w, "202.99.01.01.001.001", "9000001"), item(w, "202.99.01.01.001.002", "9000002", **bad)])
        r = put(w, b)
        assert r.status_code == 422, r.text
        e = r.json()["errors"]
        assert e[0]["index"] == 1 and e[0]["cadcode"] == "202.99.01.01.001.002"
        assert e[0]["reason"] in ("unknown_operator", "unknown_manager")
        assert counts(db) == before


def test_validation_never_echoes_values(w, db):
    bad_pid = "12AB"
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001", performers=[perf("ამზომველი ა", bad_pid)]),
                 item(w, "202.99.01.01.001.001", "99", drawing_created_at="2026-11-24T10:00:00")])
    r = put(w, b)
    assert r.status_code == 422
    reasons = {(e["field"], e["reason"]) for e in r.json()["errors"]}
    assert ("items[0].performers[0].personal_id", "pattern") in reasons
    assert ("items[1].protocol_number", "pattern") in reasons
    assert ("items[1].drawing_created_at", "timezone_required") in reasons
    assert bad_pid not in r.text and "ამზომველი" not in r.text
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001"), item(w, "202.99.01.01.001 .001", "9000002")])
    e = put(w, b).json()["errors"]
    assert e == [{"index": 1, "cadcode": "202.99.01.01.001 .001", "field": "items[1].cadcode",
                  "reason": "duplicate"}]
    assert put(w, body(w, [item(w, "1", str(9000000 + i)) for i in range(5001)])).status_code == 413


# ── 7. ერთდროულობა ─────────────────────────────────────────────────────
def test_concurrent_overlapping_runs_one_wins(w, db):
    tok = db.get(DistApiToken, w["token_id"])
    user = db.get(User, w["admin"].id)
    b1 = body(w, [item(w, "202.99.01.01.001.001", "9000001"), item(w, "202.99.01.01.001.002", "9000002")])
    b2 = body(w, [item(w, "202.99.01.01.001.002", "9000002"), item(w, "202.99.01.01.001.003", "9000003")], rk=RK2)
    out, start = [], threading.Barrier(2)

    def go(b):
        s = SessionLocal()
        try:
            start.wait()
            out.append(S.put_run(s, s.get(DistApiToken, tok.id), s.get(User, user.id), b["run_key"], b,
                                 S.canonical_key(b))[0])
        except S.ApiError as e:
            out.append(e.status)
        finally:
            s.close()
    th = [threading.Thread(target=go, args=(b,)) for b in (b1, b2)]
    [t.start() for t in th]
    [t.join() for t in th]
    assert sorted(out) == [201, 409]
    assert counts(db)["qc_items"] == 2 and counts(db)["dist_api_runs"] == 1


# ── 8. პირადი ნომერი არსად ───────────────────────────────────────────────
def _login(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers={"origin": "http://testserver"},
                  follow_redirects=False).status_code == 303
    return c


def test_pid_nowhere(w, db, monkeypatch, caplog):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    from pid_test_keys import use_test_keys
    use_test_keys(monkeypatch)                                                # T-045: სინთეტიკური გასაღებები
    caplog.set_level(logging.DEBUG)
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001",
                      performers=[perf("ამზომველი ა", PID_A), perf("უცნობი ამზომველი", PID_X)])])
    r = put(w, b)
    assert r.status_code == 201
    iid = r.json()["items"][0]["item_id"]
    run_id = r.json()["run_id"]
    assert db.scalar(select(func.count()).select_from(ItemPersonPid)) == 2       # მართლა ინახება
    texts = [r.text, w["c"].get(f"{URL}/context", headers=H(w)).text,
             w["c"].post(f"{URL}/lookup", json={"cadcodes": ["202.99.01.01.001.001"], "protocol_numbers": []},
                         headers=H(w)).text, put(w, b).text]
    adm = _login(w["admin"], D.ADMIN)
    for u in (f"/items/{iid}", "/qc", "/admin/desktop-runs", f"/admin/desktop-runs/{run_id}", "/admin/users",
              "/admin/audit", "/distribution", "/stats"):
        texts.append(adm.get(u).text)
    assert "9000001" in adm.get("/qc?tab=all").text                              # ფილტრის გარეშე — ჩანს
    for pid in (PID_A, PID_X):           # ძებნა ნომრით (სიის ყველა ტექსტური ფილტრი) ოქმს ვერ პოულობს
        for key in ("protocol", "cad", "surveyor", "manager"):
            assert "9000001" not in adm.get(f"/qc?tab=all&{key}={pid}").text, key
    xl = adm.get("/qc/export.xlsx")
    texts.append(xl.content.decode("latin-1"))
    import io
    import zipfile
    if xl.status_code == 200 and xl.content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(xl.content)) as z:
            texts += [z.read(n).decode("utf-8", "replace") for n in z.namelist()]
    for who, role in (("op", D.QC_OPERATOR), ("sv_a", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = _login(w[who], role)
        texts += [c.get(f"/items/{iid}").text, c.get("/field" if role != D.QC_OPERATOR else "/qc").text]
    db.expire_all()
    for m, col in ((AuditLog, AuditLog.detail), (QcEvent, QcEvent.data), (DistributionRun, DistributionRun.source_info),
                   (DistributionRun, DistributionRun.summary), (DistApiRun, DistApiRun.response)):
        texts += [json.dumps(v) for v in db.scalars(select(col))]
    # სერვერის ლოგი (ტესტის საკუთარი HTTP კლიენტის — httpx — ჩანაწერები, რომლებიც ძებნის URL-ს შეიცავს, არა)
    texts.append("\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx")))
    for t in texts:
        assert PID_A not in t and PID_X not in t


# ── 9. 4 შემსრულებელი; ხელით ზღვარი უცვლელი ─────────────────────────────
def test_four_performers_kept_manual_limit_unchanged(w, db):
    from app.workflow import WorkflowError, apply
    sv4 = make_user(db, "ამზომველი დ", D.SURVEYOR)
    extra = make_user(db, "ამზომველი ე", D.SURVEYOR)
    db.commit()
    b = body(w, [item(w, "202.99.01.01.001.001", "9000001", performers=[
        perf("ამზომველი ა", PID_A), perf("ამზომველი ბ"), perf("ამზომველი გ"), perf("ამზომველი დ")])])
    r = put(w, b)
    assert r.status_code == 201
    it = db.get(QcItem, r.json()["items"][0]["item_id"])
    ids = [p.user_id for p in sorted(it.surveyors, key=lambda p: p.position)]
    assert ids == [w["sv_a"].id, w["sv_b"].id, w["sv_c"].id, sv4.id]
    with pytest.raises(WorkflowError):
        apply(db, it, w["op"], D.QC_OPERATOR, "save_review", {"version": it.version, "verdict": D.NEGATIVE,
              "qc_comment": "x", "surveyors": [str(i) for i in ids + [extra.id]]})
    db.rollback()
    it = db.get(QcItem, it.id)
    apply(db, it, w["op"], D.QC_OPERATOR, "save_review", {"version": it.version, "verdict": D.NEGATIVE,
          "qc_comment": "x", "surveyors": [str(i) for i in ids]})
    db.commit()
    assert len(db.get(QcItem, it.id).surveyors) == 4


# ── 10. გაუქმება ───────────────────────────────────────────────────────
def test_rollback_untouched_then_touched(w, db, monkeypatch):
    from app.workflow import apply
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    from pid_test_keys import use_test_keys
    use_test_keys(monkeypatch)                                                # T-045: სინთეტიკური გასაღებები
    r = put(w, body(w, [item(w, "202.99.01.01.001.001", "9000001", performers=[perf("ამზომველი ა", PID_A)])]))
    run_id = r.json()["run_id"]
    adm = _login(w["admin"], D.ADMIN)
    page = adm.get(f"/admin/desktop-runs/{run_id}").text
    assert "წაშლა #" in page
    bad = adm.post(f"/admin/desktop-runs/{run_id}/rollback", data={"confirm": "წაშლა"},
                   headers={"origin": "http://testserver"}, follow_redirects=False)
    assert bad.status_code == 303 and counts(db)["qc_items"] == 1
    ok = adm.post(f"/admin/desktop-runs/{run_id}/rollback", data={"confirm": f"წაშლა #{run_id}"},
                  headers={"origin": "http://testserver"}, follow_redirects=False)
    assert ok.status_code == 303
    c = counts(db)
    assert (c["qc_items"], c["item_people"], c["qc_events"], c["item_person_pids"]) == (0, 0, 0, 0)
    db.expire_all()
    assert db.get(DistApiRun, RK).rolled_back_at is not None
    assert db.get(DistributionRun, run_id).summary["rolled_back_items"] == 1
    assert db.scalar(select(AuditLog).where(AuditLog.action == "desktop_distribution_rolled_back")) is not None
    r = put(w, body(w, [item(w, "202.99.01.01.001.001", "9000001", performers=[perf("ამზომველი ა", PID_A)])]))
    assert r.status_code == 409 and r.json()["reason"] == "run_key_rolled_back"
    # შეხებული: კომენტარი → უარი, ჩამონათვალით; არაფერი იშლება
    r = put(w, body(w, [item(w, "202.99.01.01.001.002", "9000002"), item(w, "202.99.01.01.001.003", "9000003")],
                    rk=RK2))
    run2 = r.json()["run_id"]
    it = db.get(QcItem, r.json()["items"][1]["item_id"])
    import secrets
    apply(db, it, w["op"], D.QC_OPERATOR, "comment", {"comment": "შენიშვნა", "once": secrets.token_urlsafe(24)})
    db.commit()
    pl = S.rollback_plan(db, run2)
    assert [t["protocol_number"] for t in pl["touched"]] == ["9000003"] and pl["touched"][0]["why"] == ["events"]
    adm.post(f"/admin/desktop-runs/{run2}/rollback", data={"confirm": f"წაშლა #{run2}"},
             headers={"origin": "http://testserver"})
    assert counts(db)["qc_items"] == 2
    assert "9000003" in adm.get(f"/admin/desktop-runs/{run2}").text
    # დრაფტი / ვერდიქტი / გადანაწილება — იგივე წესი
    first = db.get(QcItem, r.json()["items"][0]["item_id"])
    first.draft_saved_at, first.verdict = dt.datetime.now(), D.NEGATIVE
    db.commit()
    why = {t["protocol_number"]: t["why"] for t in S.rollback_plan(db, run2)["touched"]}
    assert set(why["9000002"]) == {"draft", "verdict"}


def test_rollback_admin_only(w, db):
    r = put(w, body(w, [item(w, "202.99.01.01.001.001", "9000001")]))
    run_id = r.json()["run_id"]
    q = _login(w["qcm"], D.QC_MANAGER)
    assert q.get(f"/admin/desktop-runs/{run_id}").status_code == 403
    assert q.post(f"/admin/desktop-runs/{run_id}/rollback", data={"confirm": f"წაშლა #{run_id}"},
                  headers={"origin": "http://testserver"}).status_code == 403
    assert counts(db)["qc_items"] == 1


# ── 11. migration ─────────────────────────────────────────────────────
def test_migration_script(tmp_path):
    M = _script("migrate_dist_api")
    eng = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    Base.metadata.create_all(eng, tables=[t for t in Base.metadata.sorted_tables if t.name not in S.TABLES])
    assert M.status(eng) == {t: None for t in S.TABLES}
    ddl = M.ddl(eng)
    assert any("CREATE TABLE IF NOT EXISTS dist_api_tokens" in s for s in ddl)
    assert M.status(eng) == {t: None for t in S.TABLES}                          # dry-run — არაფერი
    M.apply(eng)
    M.apply(eng)                                                                  # მეორედ — შეცდომის გარეშე
    assert M.status(eng) == {t: 0 for t in S.TABLES}
    cols = {c["name"] for c in inspect(eng).get_columns("item_person_pids")}
    assert cols == {"item_person_id", "pid_idx", "idx_key_id", "pid_enc", "enc_key_id", "created_at"}   # T-045: ღია PID არა


def test_migration_on_app_engine_idempotent(db, monkeypatch):
    """იგივე, აპლიკაციის ბაზაზე (SQLite ან — QCP_TEST_FULL_PG=1-ით — ლოკალური qcp_test* PostgreSQL)."""
    M = _script("migrate_dist_api")
    db.close()
    with engine.begin() as conn:
        for t in reversed(S.TABLES):
            conn.execute(text(f"DROP TABLE IF EXISTS {t}{" CASCADE" if conn.dialect.name == "postgresql" else ""}"))
    assert M.status(engine) == {t: None for t in S.TABLES}
    assert M.ddl(engine) and M.status(engine) == {t: None for t in S.TABLES}     # dry-run — არაფერი
    M.apply(engine)
    M.apply(engine)
    assert M.status(engine) == {t: 0 for t in S.TABLES}


def test_main_does_not_create_tables():
    import app.main as m
    assert set(S.TABLES) <= set(m._MIGRATION_ONLY)


# ── 12. დემო დაცვა (--users / --demo-participants) ───────────────────────
def _demo_db(path, marker=True, version=None):
    import build_demo_db as B  # noqa: F401  (scripts/ — dist_token-ის ჩატვირთვისას sys.path-ში)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    if marker:
        con.execute("INSERT INTO settings VALUES (?, ?)", (B.MARKER_KEY, json.dumps(
            {"generator": B.GENERATOR, "version": B.MARKER_VERSION if version is None else version})))
    con.commit()
    con.close()


def test_demo_guard_four_conditions(tmp_path):
    T = _script("dist_token")
    db_file = tmp_path / "platform.db"
    _demo_db(db_file)
    url = f"sqlite:///{db_file.as_posix()}"
    assert T.demo_guard(url, "", tmp_path) is None
    assert "SQLite" in T.demo_guard("postgresql+psycopg://u@localhost/qcp", "", tmp_path)
    assert "RENDER" in T.demo_guard(url, "true", tmp_path)
    other = tmp_path / "x"
    other.mkdir()
    assert "DATA_DIR" in T.demo_guard(url, "", other)
    nomark = tmp_path / "n"
    nomark.mkdir()
    _demo_db(nomark / "platform.db", marker=False)
    assert "marker" in T.demo_guard(f"sqlite:///{(nomark / 'platform.db').as_posix()}", "", nomark)
    oldv = tmp_path / "v"
    oldv.mkdir()
    _demo_db(oldv / "platform.db", version=99)
    assert "marker" in T.demo_guard(f"sqlite:///{(oldv / 'platform.db').as_posix()}", "", oldv)


def test_demo_commands_refuse_on_test_db_without_writing(w, db):
    T = _script("dist_token")
    before = db.get(Setting, D.PILOT_IMPORT_SETTING).value
    for flag in ("--demo-participants", "--users"):
        with pytest.raises(SystemExit) as e:
            T.main([flag])
        assert "refused" in str(e.value)
    db.expire_all()
    assert db.get(Setting, D.PILOT_IMPORT_SETTING).value == before


def test_demo_participants_only_is_demo(w, db):
    T = _script("dist_token")
    demo_op = make_user(db, "დემო ოპერატორი", D.QC_OPERATOR)
    demo_mgr = make_user(db, "დემო მენეჯერი", D.FIELD_MANAGER)
    demo_adm = make_user(db, "დემო ადმინი", D.ADMIN, email="demo.admin@example.com")
    gone = make_user(db, "დემო გასული", D.QC_OPERATOR)
    for u in (demo_op, demo_mgr, demo_adm, gone):
        u.is_demo = True
    gone.active = False
    w["sv_a"].phone = None if hasattr(w["sv_a"], "phone") else None
    db.commit()
    r = T.demo_participants(db)
    assert [i for i, _ in r["after"]["operators"]] == [demo_op.id]
    assert [i for i, _ in r["after"]["managers"]] == [demo_mgr.id]
    rows = T.demo_users(db)
    assert rows == [(demo_adm.id, "დემო ადმინი", "demo.admin@example.com", D.ADMIN)]
    assert PID_A not in json.dumps(rows)
