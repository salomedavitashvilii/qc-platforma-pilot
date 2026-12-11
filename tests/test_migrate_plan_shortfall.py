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


def _replace_pr48_index(eng, ddl):
    with eng.begin() as conn:
        conn.execute(text(f"DROP INDEX {M.PR48_INDEX}"))
        conn.execute(text(ddl))


def _assert_stops_without_write(eng, expected):
    with eng.connect() as conn:
        problems = M.preflight(conn)
    assert any(expected in p for p in problems), problems
    with pytest.raises(M.Stop, match=expected.replace("(", r"\(").replace(")", r"\)")):
        M.apply(eng)
    assert M.TABLE not in _tables(eng)


def test_pr48_index_correct_structure_ok(tmp_path):
    eng = _tmp_engine(tmp_path)
    _replace_pr48_index(eng, f"CREATE UNIQUE INDEX {M.PR48_INDEX} ON report_adjustments (operator_id, day) "
                             "WHERE revoked_at IS NULL AND kind <> 'count'")
    with eng.connect() as conn:
        assert M.preflight(conn) == []


@pytest.mark.parametrize("ddl, expected", [
    ("CREATE INDEX {ix} ON report_adjustments (operator_id, day) WHERE revoked_at IS NULL AND kind <> 'count'",
     "{ix}: not unique"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (day, operator_id) WHERE revoked_at IS NULL AND kind <> 'count'",
     "{ix}: columns (day, operator_id)"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id) WHERE revoked_at IS NULL AND kind <> 'count'",
     "{ix}: columns (operator_id)"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day)",
     "{ix}: no predicate"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day) WHERE revoked_at IS NULL",
     "{ix}: predicate missing kind <> 'count'"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day) WHERE kind <> 'count'",
     "{ix}: predicate missing revoked_at is null"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day) "
     "WHERE revoked_at IS NULL AND kind <> 'count' AND obligation_pct IS NULL",
     "{ix}: predicate has unexpected obligation_pct is null"),
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day) WHERE revoked_at IS NULL AND kind <> 'COUNT'",
     "{ix}: predicate missing kind <> 'count'"),                       # Codex round 3: literal-ის რეგისტრი
    ("CREATE UNIQUE INDEX {ix} ON report_adjustments (operator_id, day) WHERE revoked_at IS NULL AND kind <> 'count::text'",
     "{ix}: predicate missing kind <> 'count'"),                       # Codex round 4: literal-ის შიგთავსი უცვლელია
], ids=["not-unique", "columns-reversed", "columns-short", "no-predicate", "predicate-no-kind",
        "predicate-no-revoked", "predicate-extra", "predicate-literal-case", "predicate-literal-cast-text"])
def test_pr48_index_wrong_structure_stops_without_write(tmp_path, ddl, expected):
    eng = _tmp_engine(tmp_path)
    _replace_pr48_index(eng, ddl.format(ix=M.PR48_INDEX))
    _assert_stops_without_write(eng, expected.format(ix=M.PR48_INDEX))


def test_pred_parts_accepts_postgres_canonical_form():
    want = M.pred_parts("revoked_at IS NULL AND kind <> 'count'")
    assert want == {"revoked_at is null", "kind <> 'count'"}
    assert M.pred_parts("((revoked_at IS NULL) AND ((kind)::text <> 'count'::text))") == want
    assert M.pred_parts("((revoked_at IS NULL) AND ((kind)::character varying <> 'count'::character varying))") == want
    assert M.pred_parts('("revoked_at" IS NULL) AND ("kind" != \'count\')') == want
    assert M.pred_parts("revoked_at IS NULL") != want
    assert M.pred_parts(None) is None and M.pred_parts("  ") is None
    assert M.pred_parts("revoked_at IS NULL AND kind <> 'COUNT'") != want             # literal — რეგისტრი უცვლელი
    assert M.pred_parts("revoked_at IS NULL AND kind <> 'count::text'") != want       # literal-ში cast არ იშლება
    assert M.pred_parts("revoked_at IS NULL AND kind <> 'count AND x'") != want       # literal-ში AND არ იყოფა
    assert M.pred_parts("revoked_at IS NULL AND kind <> 'count") != want              # დაუხურავი — fail-closed


def _create_plan_table(eng, swap=None):
    """plan_shortfalls მოდელის DDL-ით (SQLite); swap=(ძველი, ახალი) — DDL-ის ერთი ნაწილის შეცვლა."""
    from sqlalchemy.dialects import sqlite
    with eng.begin() as conn:
        for s in M.ddl(sqlite.dialect()):
            if swap:
                s = s.replace(*swap)
            conn.execute(text(s))


@pytest.mark.parametrize("swap, expected", [
    (("UNIQUE (operator_id, day)", "UNIQUE (day, operator_id)"), "{uq}: columns (day, operator_id)"),
    (("ON plan_shortfalls (day)", "ON plan_shortfalls (operator_id)"), "{ix}: columns (operator_id)"),
    (("CREATE INDEX IF NOT EXISTS {ix} ON plan_shortfalls (day)",
      "CREATE UNIQUE INDEX IF NOT EXISTS {ix} ON plan_shortfalls (day)"), "{ix}: unexpectedly unique"),
    (("ON plan_shortfalls (day)", "ON plan_shortfalls (day) WHERE norm > 0"), "{ix}: unexpected predicate"),
    (("PRIMARY KEY (id),", "PRIMARY KEY (id), FOREIGN KEY(operator_id) REFERENCES users (id),"),
     "plan_shortfalls: incompatible foreign key"),                     # Codex round 3: ძველი FK users-ზე
], ids=["uq-columns-reversed", "ix-wrong-column", "ix-unique", "ix-partial", "old-users-fk"])
def test_existing_plan_table_wrong_index_structure_stops_unchanged(tmp_path, swap, expected):
    eng = _tmp_engine(tmp_path)
    swap = tuple(s.format(ix=M.IX) for s in swap)
    _create_plan_table(eng, swap)
    schema_sql = text("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
    with eng.connect() as conn:
        before = conn.execute(schema_sql).all()
        problems = M.preflight(conn)
    assert any(expected.format(uq=M.UQ, ix=M.IX) in p for p in problems), problems
    with pytest.raises(M.Stop):
        M.apply(eng)
    with eng.connect() as conn:
        assert conn.execute(schema_sql).all() == before


def test_existing_plan_table_correct_structure_is_noop(tmp_path):
    eng = _tmp_engine(tmp_path)
    _create_plan_table(eng)
    with eng.connect() as conn:
        assert M.preflight(conn) == []
    assert M.apply(eng) is False


@pytest.mark.skipif(not PG, reason="PostgreSQL only (pg_index)")
def test_pg_index_structure_read_from_catalog(db):
    """PostgreSQL: pg_index-იდან — unique, სვეტების რიგი, კანონიკური პრედიკატი, indisvalid/ready/live.
    INVALID ინდექსის სიმულაცია (UPDATE pg_index) superuser-ს მოითხოვს — ამიტომ აქ არ მოწმდება;
    flags-ის ლოგიკა: test_index_problems_reports_invalid_flags."""
    with engine.connect() as conn:
        info = M._index_info(conn, "report_adjustments", M.PR48_INDEX)
        assert info["unique"] and info["columns"] == ["operator_id", "day"] and not info["expressions"]
        assert M.pred_parts(info["predicate"]) == {"revoked_at is null", "kind <> 'count'"}
        assert all(info["flags"].values()) and set(info["flags"]) == {"indisvalid", "indisready", "indislive"}
        uq = M._index_info(conn, M.TABLE, M.UQ, True)
        assert uq["unique"] and uq["columns"] == M.UQ_COLS and uq["predicate"] is None
        ix = M._index_info(conn, M.TABLE, M.IX)
        assert not ix["unique"] and ix["columns"] == M.IX_COLS and ix["predicate"] is None
        assert M.preflight(conn, _expect()) == []


def test_index_problems_reports_invalid_flags():
    info = {"unique": True, "columns": ["operator_id", "day"], "predicate": "revoked_at IS NULL AND kind <> 'count'",
            "expressions": False, "flags": {"indisvalid": False, "indisready": True, "indislive": True}}
    assert M._index_problems(M.PR48_INDEX, info, True, ["operator_id", "day"],
                             "revoked_at IS NULL AND kind <> 'count'") == [f"{M.PR48_INDEX}: invalid (indisvalid=false)"]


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
