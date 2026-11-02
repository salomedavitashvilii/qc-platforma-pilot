"""PostgreSQL-ის მოსამზადებელი სკრიპტები — მხოლოდ ლოგიკა, ქსელთან კავშირის გარეშე."""
import base64
import hashlib
import hmac
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


create = load("pg_create_qc_db")
check = load("pg_check_qc_db")


def test_scram_verifier_format_and_math():
    salt = bytes(range(16))
    v = create.scram_verifier("synthetic-password-0123456789", salt=salt)
    head, keys = v.split("$", 1)[1].split("$")
    iterations, salt_b64 = head.split(":")
    stored, server = (base64.b64decode(x) for x in keys.split(":"))
    assert v.startswith("SCRAM-SHA-256$4096:") and base64.b64decode(salt_b64) == salt
    salted = hashlib.pbkdf2_hmac("sha256", b"synthetic-password-0123456789", salt, int(iterations))
    assert stored == hashlib.sha256(hmac.new(salted, b"Client Key", hashlib.sha256).digest()).digest()
    assert server == hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    assert "synthetic-password" not in v
    assert create.scram_verifier("x" * 24) != create.scram_verifier("x" * 24)      # random salt


@pytest.mark.parametrize("password", ["short", "x" * 23, "x" * 20 + " " * 4, "პაროლი" * 5])
def test_weak_password_refused(password):
    with pytest.raises(SystemExit):
        create.check_password(password)


def test_fixed_names_never_target_other_projects():
    assert create.DB_NAME == "qcp_pilot" and create.ROLE == "qcp_pilot_app"
    assert create.DB_NAME not in ("preqc", "hotel_pp") and create.ROLE not in ("preqc", "hotel_pp")


def snap(**extra):
    base = {"databases": [("preqc", "preqc_user", "{acl}", -1, True), ("hotel_pp", "hotel_user", "{acl}", -1, True)],
            "roles": [("preqc_user", False, False, False, True, True, False, False, -1, ""),
                      ("hotel_user", False, False, False, True, True, False, False, -1, "")],
            "members": [], "role_settings": []}
    for k, rows in extra.items():
        base[k] = base[k] + rows
    return base


def test_new_objects_are_not_foreign_changes():
    after = snap(databases=[("qcp_pilot", "qcp_pilot_app", "{}", -1, True)],
                 roles=[("qcp_pilot_app", False, False, False, True, True, False, False, 10, "")],
                 members=[("qcp_pilot_app", "admin", True)])
    assert create.foreign_changes(snap(), after) == []


def test_changes_to_other_projects_are_reported():
    after = snap()
    after["databases"] = [("preqc", "preqc_user", "{changed}", -1, True), after["databases"][1]]
    after["roles"] = after["roles"] + [("intruder", True, False, False, True, True, False, False, -1, "")]
    changed = create.foreign_changes(snap(), after)
    assert any("preqc" in line for line in changed) and any("intruder" in line for line in changed)


def pre(**kw):
    p = {"version": 160004, "me": "admin", "createdb": True, "createrole": True, "superuser": False,
         "role": None, "db_owner": None, "others": ["hotel_pp", "preqc"]}
    p.update(kw)
    return p


@pytest.mark.parametrize("kw,problem", [
    (dict(version=150000), "16+"),
    (dict(createrole=False), "CREATEROLE"),
    (dict(createdb=False), "CREATEDB"),
    (dict(role=(True, False, False, True, False, False)), "elevated"),
    (dict(role=(False, False, False, False, False, False)), "cannot log in"),
    (dict(role=(False,) * 3 + (True, False, False), db_owner="preqc_user"), "owned by another"),
    (dict(db_owner="qcp_pilot_app"), "without"),
])
def test_preflight_stops_on_unsafe_state(capsys, kw, problem):
    assert any(problem in p for p in create.report(pre(**kw)))


def test_preflight_rerun_is_clean(capsys):
    assert create.report(pre(role=(False,) * 3 + (True, False, False), db_owner="qcp_pilot_app")) == []
    assert create.report(pre()) == []


def test_agent_cannot_target_remote_server(monkeypatch):
    monkeypatch.setenv("QCP_AGENT", "1")
    assert not create.agent_allowed("postgresql://admin@db.example.com/postgres")
    assert create.agent_allowed("postgresql://admin@127.0.0.1/postgres")
    with pytest.raises(SystemExit):
        monkeypatch.setenv("QCP_PG_ADMIN_URL", "postgresql://admin@db.example.com/postgres")
        create.main([])


def result(**kw):
    r = {"who": ("qcp_pilot", "qcp_pilot_app"), "attrs": (False,) * 5 + (10,), "public_acl": False,
         "foreign_objects": 0, "own_tables": 0, "other_dbs": [("hotel_pp", False), ("preqc", False)],
         "version": "160004"}
    r.update(kw)
    return r


def test_isolation_ok():
    assert check.evaluate(result(), "qcp_pilot") == ([], [])


@pytest.mark.parametrize("kw,text,is_error", [
    (dict(who=("preqc", "qcp_pilot_app")), "different database", True),
    (dict(attrs=(True,) + (False,) * 4 + (10,)), "superuser", True),
    (dict(public_acl=True), "PUBLIC", True),
    (dict(foreign_objects=3), "other roles", True),
    (dict(other_dbs=[("preqc", True)]), "preqc", False),
    (dict(attrs=(False,) * 5 + (-1,)), "connection limit", False),
])
def test_isolation_problems(kw, text, is_error):
    errors, warnings = check.evaluate(result(**kw), "qcp_pilot")
    assert any(text in m for m in (errors if is_error else warnings))


def test_render_url_uses_psycopg3():
    from app.config import _normalize_db_url
    assert _normalize_db_url("postgres://u@h/d") == "postgresql+psycopg://u@h/d"
    assert _normalize_db_url("postgresql://u@h/d") == "postgresql+psycopg://u@h/d"
    assert _normalize_db_url("postgresql+psycopg://u@h/d") == "postgresql+psycopg://u@h/d"
    assert _normalize_db_url("sqlite:///x.db") == "sqlite:///x.db"


def test_postgres_startup_requires_expected_database(monkeypatch):
    from app import db
    monkeypatch.setattr(db, "_is_sqlite", False)
    monkeypatch.setattr(db, "DATABASE_EXPECT", "")
    with pytest.raises(RuntimeError, match="QCP_DATABASE_EXPECT"):
        db.verify_database()


def test_preflight_stops_when_creator_would_inherit_new_role():
    assert any("createrole_self_grant" in p for p in create.report(pre(self_grant="set, inherit")))
    assert create.report(pre(self_grant="")) == []


@pytest.mark.parametrize("rows,text", [
    ([("qcp_pilot_app", "preqc_app", True, False, True)], "can use the privileges"),
    ([("qcp_pilot_app", "preqc_app", True, True, False)], "can use the privileges"),
    ([("qcp_pilot_app", "hotel_user", False, False, False)], "unexpected member"),
    ([("preqc_app", "qcp_pilot_app", False, True, True)], "is a member of preqc_app"),
])
def test_membership_problems_after_apply(rows, text):
    assert any(text in p for p in create.membership_problems(rows, "preqc_app"))


def test_postgres16_creator_admin_only_is_accepted():
    assert create.membership_problems([("qcp_pilot_app", "preqc_app", True, False, False)], "preqc_app") == []


def test_isolation_membership_checks():
    errors, warnings = check.evaluate(result(member_of=["preqc_app"]), "qcp_pilot")
    assert any("member of preqc_app" in e for e in errors)
    errors, _ = check.evaluate(result(members=[("preqc_app", True, False, True)]), "qcp_pilot")
    assert any("SET/INHERIT" in e for e in errors)
    errors, warnings = check.evaluate(result(members=[("preqc_app", True, False, False)]), "qcp_pilot")
    assert errors == [] and any("administers" in w for w in warnings)


def probe(**kw):
    r = {"tables": 0, "sequences": 0, "schema_create": 0, "db_create": False, "secdef_exec": 0, "temp": False}
    r.update(kw)
    return r


def test_other_database_without_access_passes():
    assert check.evaluate_other("preqc", probe()) == ([], [])


@pytest.mark.parametrize("kw,text", [
    (dict(tables=2), "table"), (dict(sequences=1), "sequence"), (dict(schema_create=1), "CREATE in"),
    (dict(db_create=True), "create schemas"), (dict(secdef_exec=1), "SECURITY DEFINER"),
])
def test_other_database_data_access_is_fail(kw, text):
    errors, _ = check.evaluate_other("hotel_pp", probe(**kw))
    assert any(text in e and "hotel_pp" in e for e in errors)


def test_other_database_temp_is_warning_only():
    errors, warnings = check.evaluate_other("preqc", probe(temp=True))
    assert errors == [] and any("TEMP" in w for w in warnings)


@pytest.mark.skipif(__import__("os").environ.get("QCP_TEST_FULL_PG") != "1",
                    reason="runs the catalog probes on the PostgreSQL CI database")
def test_isolation_probes_run_on_postgres(db):
    """PROBE / CHECKS must execute on real PostgreSQL (tables and sequences present)."""
    from sqlalchemy import text
    from app.db import engine
    with engine.connect() as conn:
        r = {key: conn.execute(text(sql)).first() for key, sql in {**check.PROBE, **check.CHECKS}.items()}
    assert r["tables"][0] > 0 and r["sequences"][0] > 0          # the owner sees its own objects
    assert r["who"][0].startswith("qcp_test")
