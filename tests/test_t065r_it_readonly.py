# -*- coding: utf-8 -*-
"""T-065r: scripts/it_readonly_role.py — IT-ის read-only როლი. ლოკალურ PostgreSQL-ზე (QCP_TEST_ROLE_DATABASE_URL —
**ლოკალური** qcp_test* ბაზა, მომხმარებელი CREATEROLE / superuser-ით; სხვა შემთხვევაში skip): SELECT მუშაობს;
INSERT / UPDATE / DELETE / TRUNCATE / CREATE — უარი (read write-ზე გადართვის შემდეგაც); ახალი ცხრილი default
privileges-ით იკითხება; პაროლით შესვლა (კლიენტზე გამოთვლილი SCRAM verifier); idempotent; revoke სესიას წყვეტს და
როლს შლის. როლის სახელი — უნიკალური (კლასტერის დონეზე), ბოლოს იშლება. მხოლოდ გამოგონილი მონაცემი."""
import os
import re
import secrets
import uuid

import pytest

from scripts import it_readonly_role as R


def test_scram_verifier_format_and_salt():
    v = R.scram_verifier("x" * 24)
    assert re.fullmatch(r"SCRAM-SHA-256\$4096:[A-Za-z0-9+/=]{24}\$[A-Za-z0-9+/=]{44}:[A-Za-z0-9+/=]{44}", v)
    assert R.scram_verifier("x" * 24) != v and "x" * 24 not in v                       # ახალი salt, ღია პაროლი არა
    fixed = R.scram_verifier("p" * 20, salt=b"\0" * 16)
    assert fixed == R.scram_verifier("p" * 20, salt=b"\0" * 16)


@pytest.fixture
def pg():
    raw = os.environ.get("QCP_TEST_ROLE_DATABASE_URL", "")
    if not raw:
        pytest.skip("role tests not run: QCP_TEST_ROLE_DATABASE_URL is not configured (local CREATEROLE user)")
    from sqlalchemy.engine import make_url
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or url.host not in ("localhost", "127.0.0.1", "::1") \
            or not (url.database or "").startswith("qcp_test"):
        pytest.skip("role tests not run: only a local qcp_test* database is allowed")
    psycopg = pytest.importorskip("psycopg")
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    tag = uuid.uuid4().hex[:10]
    schema, role = f"qa_t065r_{tag}", f"it_ro_test_{tag}"
    admin = psycopg.connect(dsn, autocommit=False)
    cur = admin.cursor()
    cur.execute(f'CREATE SCHEMA "{schema}"')
    cur.execute(f'CREATE TABLE "{schema}".qc_items (id serial PRIMARY KEY, cadcode varchar(64), note text)')
    cur.execute(f"INSERT INTO \"{schema}\".qc_items (cadcode, note) VALUES ('202.00.00.00.000.001', 'გამოგონილი')")
    admin.commit()
    pw = secrets.token_urlsafe(24)

    def as_role(password=pw, **kw):
        u = url.set(drivername="postgresql", username=role, password=password)
        return psycopg.connect(u.render_as_string(hide_password=False), options=f"-c search_path={schema}", **kw)
    try:
        yield {"admin": admin, "schema": schema, "role": role, "pw": pw, "as_role": as_role, "psycopg": psycopg}
    finally:
        admin.rollback()
        cur = admin.cursor()
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        if cur.fetchone():
            admin.rollback()
            R.revoke(admin, schema, role)
        cur = admin.cursor()
        cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        admin.commit()
        admin.close()


def test_check_create_readonly_default_privileges_and_revoke(pg):
    psycopg, admin, schema, role = pg["psycopg"], pg["admin"], pg["schema"], pg["role"]
    c = R.check(admin.cursor(), schema, role)
    admin.rollback()
    assert c["can_create"] and c["can_grant"] and not c["role_exists"] and c["tables"] == 1
    with pytest.raises(SystemExit):                                       # პაროლი < 20
        R.create(admin, "short", schema, role)
    admin.rollback()
    c = R.create(admin, pg["pw"], schema, role)
    assert c["role_exists"] and c["role"]["login"] and c["role"]["connection_limit"] == R.CONN_LIMIT
    assert "default_transaction_read_only=on" in c["role"]["config"]
    R.create(admin, pg["pw"], schema, role)                              # idempotent — შეცდომის გარეშე
    with pytest.raises(psycopg.OperationalError):                         # არასწორი პაროლი — შესვლა არა
        pg["as_role"]("w" * 24).close()
    with pg["as_role"](autocommit=True) as ro:                            # SCRAM verifier → პაროლით შესვლა მუშაობს
        assert ro.execute("SELECT count(*) FROM qc_items").fetchone()[0] == 1
        assert ro.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
        for stmt in ("INSERT INTO qc_items (cadcode) VALUES ('x')", "UPDATE qc_items SET note = 'x'",
                     "DELETE FROM qc_items", "TRUNCATE qc_items", "CREATE TABLE t_ro (id int)"):
            with pytest.raises((psycopg.errors.ReadOnlySqlTransaction, psycopg.errors.InsufficientPrivilege)):
                ro.execute(stmt)
        ro.execute("SET default_transaction_read_only = off")            # თავად გამორთო — უფლება მაინც არ აქვს
        for stmt in ("INSERT INTO qc_items (cadcode) VALUES ('x')", "UPDATE qc_items SET note = 'x'",
                     "DELETE FROM qc_items", "TRUNCATE qc_items", f'CREATE TABLE "{schema}".t_ro (id int)'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                ro.execute(stmt)
    cur = admin.cursor()                                                  # ახალი ცხრილი — default privileges
    cur.execute(f'CREATE TABLE "{schema}".new_table (id int)')
    cur.execute(f'INSERT INTO "{schema}".new_table VALUES (7)')
    admin.commit()
    live = pg["as_role"](autocommit=True)
    assert live.execute("SELECT id FROM new_table").fetchone()[0] == 7
    out = R.revoke(admin, schema, role)                                   # ღია სესია წყდება, როლი იშლება
    assert out["dropped"] and out["terminated"] == 1
    with pytest.raises(psycopg.OperationalError):
        live.execute("SELECT 1")
    live.close()
    with pytest.raises(psycopg.OperationalError):
        pg["as_role"]().close()
    assert not R.check(admin.cursor(), schema, role)["role_exists"]
    admin.rollback()
    assert R.revoke(admin, schema, role) == {"dropped": False, "terminated": 0}       # განმეორებით — უსაფრთხო


def test_create_refuses_without_createrole(pg, monkeypatch):
    real = R.check

    def no_createrole(*a, **kw):
        d = real(*a, **kw)
        return {**d, "can_create": False}
    monkeypatch.setattr(R, "check", no_createrole)
    with pytest.raises(SystemExit):
        R.create(pg["admin"], pg["pw"], pg["schema"], pg["role"])
    pg["admin"].rollback()
    monkeypatch.setattr(R, "check", real)
    assert not R.check(pg["admin"].cursor(), pg["schema"], pg["role"])["role_exists"]
    pg["admin"].rollback()


def test_db_dictionary_is_current_and_flags_pii():
    from app.models import Base
    from scripts import db_dictionary as DD
    text = DD.build()
    assert (DD.OUT).read_text(encoding="utf-8") == text                     # გაუშვით scripts/db_dictionary.py
    assert len(Base.metadata.tables) == 58
    for t in Base.metadata.tables:
        assert f"\n## {t}\n" in text, t
    users = text.split("\n## users\n", 1)[1].split("\n## ", 1)[0]
    rows = {ln.split("|")[1].strip(): ln for ln in users.splitlines() if ln.startswith("| `")}
    assert "🔐 PII — პირადი ნომერი" in rows["`personal_id`"] and "🔐 PII — ელფოსტა" in rows["`email`"]
    assert "🔐 PII — სახელი" in rows["`full_name`"]
    assert "`awaiting_qcm`" in text and "`dispute_to_operator`" in text and "**FK:**" in text
