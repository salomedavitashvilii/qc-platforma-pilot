# -*- coding: utf-8 -*-
"""T-063d (Codex NO-GO c2b0685, P1): scripts/migrate_t063_disputes_to_operator.py --rollback და პარალელური ოპერატორის
გადაწყვეტილება — PostgreSQL-ზე, ორი კავშირით (overlap). rollback ჯერ კეტავს qc_items-ს, მერე კითხულობს qc_events-ს:
გადაწყვეტილ დავაზე revert არ იწერება და version არ იზრდება. 🔐 მხოლოდ ლოკალური qcp_test* ბაზა, იზოლირებული schema;
PostgreSQL მიუწვდომელია → skip. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import importlib
import os
import threading
import time
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import domain as D
from app.models import Base, QcEvent, QcItem, User, UserRole


@pytest.fixture
def pg(monkeypatch):
    raw = os.environ.get("QCP_TEST_DATABASE_URL", "")
    if not raw:
        pytest.skip("PostgreSQL not checked: QCP_TEST_DATABASE_URL is not configured")
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or url.host not in ("localhost", "127.0.0.1", "::1") \
            or not (url.database or "").startswith("qcp_test"):
        pytest.skip("PostgreSQL not checked: only a local qcp_test* database is allowed")
    psycopg = pytest.importorskip("psycopg")
    schema = "qa_t063d_" + uuid.uuid4().hex[:12]
    engine = create_engine(raw)
    try:
        with engine.begin() as c:
            c.execute(text(f'CREATE SCHEMA "{schema}"'))
    except Exception as e:                                       # noqa: BLE001
        pytest.skip(f"PostgreSQL unavailable ({type(e).__name__})")
    binding = engine.execution_options(schema_translate_map={None: schema})
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)

    def connect(**kw):
        return psycopg.connect(dsn, options=f"-c search_path={schema} -c lock_timeout=20000", **kw)
    try:
        Base.metadata.create_all(binding)
        import scripts.migrate_t063_disputes_to_operator as M
        M = importlib.reload(M)
        monkeypatch.setattr(M, "SQLITE", False)
        monkeypatch.setattr(M, "connect", lambda write=False: (connect(), "%s"))
        monkeypatch.setattr(M, "_guard_db", lambda cur, write: None)       # ტესტის ბაზა — არა qcp_pilot
        with Session(binding) as s:
            op = User(full_name="ოპერატორი T063d", name_key="op-t063d", active=True)
            op.roles.append(UserRole(role=D.QC_OPERATOR))
            mgr = User(full_name="მენეჯერი T063d", name_key="mgr-t063d", active=True)
            mgr.roles.append(UserRole(role=D.FIELD_MANAGER))
            s.add_all([op, mgr])
            s.flush()
            it = QcItem(protocol_number="7630901", cadcode="202.51.12.40.901.001", kind=D.SYSTEMATIC,
                        operator_id=op.id, field_manager_id=mgr.id, state=D.AWAITING_QCM, verdict=D.NEGATIVE,
                        first_sent_at=dt.datetime.now(), dispute_count=1)
            s.add(it)
            s.flush()
            s.add(QcEvent(item_id=it.id, actor_id=mgr.id, actor_role=D.FIELD_MANAGER, action="manager_approved",
                          from_state=D.AWAITING_MANAGER, to_state=D.AWAITING_QCM))
            s.commit()
            yield {"M": M, "connect": connect, "item": it.id, "op": op.id}
    finally:
        with engine.begin() as c:
            c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def _redistribute(pg, capsys):
    M = pg["M"]
    M.dry_run()
    sha = capsys.readouterr().out.split("--sha ")[1].split()[0]
    M.apply(1, sha)
    return capsys.readouterr().out.split("TAG (rollback-ისთვის): ")[1].split()[0]


def _state(pg):
    with pg["connect"]() as c, c.cursor() as cur:
        cur.execute("SELECT version FROM qc_items WHERE id = %s", [pg["item"]])
        v = cur.fetchone()[0]
        cur.execute("SELECT action FROM qc_events WHERE item_id = %s ORDER BY id", [pg["item"]])
        return v, [r[0] for r in cur.fetchall()]


def test_rollback_does_not_revert_a_concurrently_decided_dispute(pg, capsys):
    tag = _redistribute(pg, capsys)
    v0, ev0 = _state(pg)
    assert ev0[-1] == "dispute_to_operator"
    # კავშირი A — ოპერატორის „ხარვეზი რჩება“ (workflow-ის რიგით: UPDATE qc_items … version, მერე მოვლენა), ჯერ COMMIT-ის გარეშე
    a = pg["connect"]()
    cur = a.cursor()
    cur.execute("UPDATE qc_items SET version = version + 1 WHERE id = %s AND version = %s", [pg["item"], v0])
    assert cur.rowcount == 1
    cur.execute("INSERT INTO qc_events (item_id, at, actor_id, actor_role, action, from_state, to_state, comment, "
                "approx) VALUES (%s, %s, %s, 'qc_operator', 'operator_dispute_stand', 'awaiting_qcm', 'awaiting_qcm', "
                "'გამოგონილი', false)", [pg["item"], dt.datetime.now(), pg["op"]])
    # კავშირი B — rollback პარალელურად (ჩაკეტვაზე უნდა დაელოდოს A-ს)
    err = []

    def run():
        try:
            pg["M"].rollback(tag)
        except BaseException as e:                               # noqa: BLE001
            err.append(e)
    t = threading.Thread(target=run)
    t.start()
    time.sleep(1.5)
    assert t.is_alive(), "rollback did not wait for the operator's row lock"
    a.commit()
    a.close()
    t.join(30)
    assert not t.is_alive() and not err, err
    assert "დაბრუნდა QC მენეჯერთან: 0" in capsys.readouterr().out
    v1, ev1 = _state(pg)
    assert v1 == v0 + 1                                          # მხოლოდ ოპერატორის +1 — rollback-ის +1 არა
    assert "dispute_operator_reverted" not in ev1 and ev1[-1] == "operator_dispute_stand"


def test_rollback_without_overlap_still_reverts(pg, capsys):
    tag = _redistribute(pg, capsys)
    v0, _ = _state(pg)
    pg["M"].rollback(tag)
    assert "დაბრუნდა QC მენეჯერთან: 1" in capsys.readouterr().out
    v1, ev1 = _state(pg)
    assert v1 == v0 + 1 and ev1[-1] == "dispute_operator_reverted"
