# -*- coding: utf-8 -*-
"""Targeted migration and concurrent submission checks on the synthetic PG fixture."""
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
from threading import Barrier

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import domain as D
from app.models import ReportAdjustment, User
from app.services import plan_adjustments as PA
from scripts.migrate_report_obligation import migrate


def _postgres(db):
    if db.get_bind().dialect.name != "postgresql":
        pytest.skip("PostgreSQL 16 test only")
    name = db.scalar(text("SELECT current_database()"))
    assert name.startswith("qcp_test") and db.get_bind().url.host in ("localhost", "127.0.0.1", "::1")
    assert not db.scalar(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))
    return name


def test_obligation_migration_keeps_old_statuses(db, people):
    name = _postgres(db)
    row = ReportAdjustment(operator_id=people["op"].id, kind=D.ADJ_VACATION, day=dt.date(2026, 7, 1),
                           note="synthetic original")
    db.add(row)
    db.flush()
    row_id = row.id
    db.execute(text("DROP INDEX uq_report_adj_active_day"))
    db.execute(text("ALTER TABLE report_adjustments DROP COLUMN obligation_pct"))
    db.commit()

    raw = db.get_bind().raw_connection()
    try:
        conn = raw.driver_connection
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            migrate(conn, name, False)
        migrate(conn, name, True)
        migrate(conn, name, True)
    finally:
        raw.close()

    db.expire_all()
    same = db.get(ReportAdjustment, row_id)
    assert (same.kind, same.note, same.obligation_pct) == (D.ADJ_VACATION, "synthetic original", None)
    assert db.scalar(text("SELECT count(*) FROM report_adjustments")) == 1


def test_parallel_applies_cannot_duplicate_operator_day(db, people):
    _postgres(db)
    body = {"operators": [people["op"].id], "date_from": "2026-07-01", "reason": "duty", "pct": 50}
    actor_id, engine = people["qcm"].id, db.get_bind()
    db.commit()
    ready = Barrier(2, timeout=10)

    def submit():
        with Session(engine, autoflush=False) as session:
            author = session.get(User, actor_id)
            pv = PA.preview(session, D.QC_MANAGER, body)
            ready.wait()
            try:
                PA.apply(session, author, D.QC_MANAGER, {**body, "version": pv["version"]})
                session.commit()
                return "created"
            except PA.Conflict:
                session.rollback()
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(submit), pool.submit(submit)
        assert sorted((a.result(timeout=15), b.result(timeout=15))) == ["conflict", "created"]
    rows = db.scalars(select(ReportAdjustment).where(ReportAdjustment.revoked_at.is_(None))).all()
    assert len(rows) == 1 and rows[0].obligation_pct == 50
