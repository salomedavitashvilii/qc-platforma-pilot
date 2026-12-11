# -*- coding: utf-8 -*-
"""scripts/migrate_plan_shortfall.py (Codex QA P1-01): preflight — ბაზა, სქემა, წინაპირობები; არასწორ ბაზაზე / სქემაზე
STOP ჩაწერის გარეშე; --apply ერთ ტრანზაქციაში და იდემპოტენტურად. მხოლოდ დროებითი SQLite / ლოკალური qcp_test* ბაზა."""
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import Base, engine

spec = importlib.util.spec_from_file_location(
    "migrate_plan_shortfall", Path(__file__).resolve().parents[1] / "scripts" / "migrate_plan_shortfall.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

PG = engine.dialect.name == "postgresql"


def _expect():
    return engine.url.database if PG else None


def _tmp_engine(tmp_path, skip=()):
    """დროებითი SQLite: მთელი სქემა plan_shortfalls-ის (და skip-ის) გარეშე."""
    eng = create_engine(f"sqlite:///{(tmp_path / 'x.db').as_posix()}")
    Base.metadata.create_all(eng, tables=[t for t in Base.metadata.sorted_tables
                                          if t.name != M.TABLE and t.name not in skip])
    return eng


def _tables(eng):
    return set(inspect(eng).get_table_names())


def test_preflight_ok_on_current_schema(db):
    with engine.connect() as conn:
        assert M.preflight(conn, _expect()) == []


@pytest.mark.skipif(not PG, reason="PostgreSQL only")
def test_preflight_wrong_database_name(db):
    with engine.connect() as conn:
        assert any("connected database" in p for p in M.preflight(conn, "qcp_pilot_wrong"))
        assert M.preflight(conn, None)                 # PostgreSQL-ზე სახელი სავალდებულოა


def test_preflight_sqlite_refuses_expected_name(tmp_path):
    eng = _tmp_engine(tmp_path)
    with eng.connect() as conn:
        assert M.preflight(conn, "qcp_pilot") == ["PostgreSQL only"]


def test_missing_required_column_stops_without_write(tmp_path):
    eng = _tmp_engine(tmp_path, skip=("settings",))
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE settings (key VARCHAR(64) PRIMARY KEY)"))   # ძველი სქემა: value არ აქვს
    with eng.connect() as conn:
        assert any(p.startswith("settings: missing columns value") for p in M.preflight(conn))
    with pytest.raises(M.Stop):
        M.apply(eng)
    assert M.TABLE not in _tables(eng)


def test_missing_pr48_index_stops(tmp_path):
    eng = _tmp_engine(tmp_path)
    with eng.begin() as conn:
        conn.execute(text(f"DROP INDEX {M.PR48_INDEX}"))
    with pytest.raises(M.Stop, match="PR #48"):
        M.apply(eng)
    assert M.TABLE not in _tables(eng)


def test_existing_table_with_wrong_shape_stops_unchanged(tmp_path):
    eng = _tmp_engine(tmp_path)
    with eng.begin() as conn:
        conn.execute(text(f"CREATE TABLE {M.TABLE} (id INTEGER PRIMARY KEY, operator_id INTEGER, day DATE, total INTEGER)"))
    before = [c["name"] for c in inspect(eng).get_columns(M.TABLE)]
    with eng.connect() as conn:
        problems = M.preflight(conn)
    assert any("unexpected columns" in p for p in problems)
    assert any(M.UQ in p for p in problems) and any(M.IX in p for p in problems)
    with pytest.raises(M.Stop):
        M.apply(eng)
    assert [c["name"] for c in inspect(eng).get_columns(M.TABLE)] == before
    assert inspect(eng).get_indexes(M.TABLE) == []


def test_apply_creates_table_then_noop(tmp_path):
    eng = _tmp_engine(tmp_path)
    with eng.connect() as conn:
        assert M.preflight(conn) == []
    assert M.apply(eng) is True
    insp = inspect(eng)
    assert {c["name"] for c in insp.get_columns(M.TABLE)} == set(Base.metadata.tables[M.TABLE].columns.keys())
    assert (M.UQ, M.UQ_COLS) in [(u["name"], u["column_names"]) for u in insp.get_unique_constraints(M.TABLE)]
    assert (M.IX, M.IX_COLS) in [(i["name"], i["column_names"]) for i in insp.get_indexes(M.TABLE)]
    with eng.connect() as conn:
        assert M.preflight(conn) == []
    assert M.apply(eng) is False                       # მეორედ — ცვლილების გარეშე


def test_apply_guard_requires_postgres_and_expect(monkeypatch):
    monkeypatch.setenv("QCP_DATABASE_EXPECT", "qcp_pilot")
    assert M.apply_guard("postgresql") == []
    assert M.apply_guard("sqlite") == ["--apply: PostgreSQL only"]
    monkeypatch.setenv("QCP_DATABASE_EXPECT", "other_db")
    assert M.apply_guard("postgresql") == ["--apply requires QCP_DATABASE_EXPECT=qcp_pilot"]
    monkeypatch.delenv("QCP_DATABASE_EXPECT")
    assert M.apply_guard("postgresql")


def test_main_apply_refused_without_write(db, monkeypatch, capsys):
    """სატესტო ბაზა: SQLite → „PostgreSQL only“; qcp_test* PostgreSQL → QCP_DATABASE_EXPECT ≠ qcp_pilot. ცხრილი არ იქმნება."""
    Base.metadata.tables[M.TABLE].drop(engine)
    try:
        monkeypatch.setenv("QCP_DATABASE_EXPECT", "other_db")
        assert M.main(["--apply"]) == 2
        assert "STOP:" in capsys.readouterr().err
        assert M.TABLE not in _tables(engine)
    finally:
        Base.metadata.tables[M.TABLE].create(engine, checkfirst=True)


def test_main_read_only_default(db, capsys):
    if PG:
        pytest.skip("CLI preflight expects qcp_pilot; the qcp_test* database is checked via preflight() above")
    assert M.main([]) == 0
    out = capsys.readouterr().out
    assert "PREFLIGHT PASS" in out and f"{M.TABLE} exists, rows: 0" in out
