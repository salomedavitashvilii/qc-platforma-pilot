# -*- coding: utf-8 -*-
r"""
migration (2026-12-11) — „დღიური გეგმა“: **ერთი ახალი ცხრილი** `plan_shortfalls` (additive), PostgreSQL.
ნაგულისხმევად **მხოლოდ კითხვა** (read-only preflight + მდგომარეობა).

კავშირი — აპლიკაციის კონფიგურაციით (app.db.engine), როგორც scripts/bootstrap_admin.py:
    $env:QCP_DATABASE_URL    = "<qcp_pilot_app-ის External URL — ეკრანზე არ იბეჭდება>"
    $env:QCP_DATABASE_EXPECT = "qcp_pilot"

    python -I scripts\migrate_plan_shortfall.py              # read-only preflight + მდგომარეობა (ჩაწერის გარეშე)
    python -I scripts\migrate_plan_shortfall.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\migrate_plan_shortfall.py --apply      # 🔐 მხოლოდ სალომეს ცალკე თანხმობით

რიგი (თითო ნაბიჯი — მფლობელის ცალკე თანხმობით): 1) read-only preflight → 2) backup → 3) --apply → 4) კოდის PR-ის merge.

preflight (ორივე რეჟიმში; პრობლემისას — STOP, ბაზაში არაფერი იწერება):
  - PostgreSQL: current_database() = qcp_pilot, current_schema() = public, login არ არის superuser;
  - არსებობს users, qc_items, qc_events, report_adjustments, settings და მათში — მოდელის ყველა სვეტი.
    სქემის ვერსიის ცხრილი პროექტში არ არის — „აპლიკაციასთან თავსებადი ვერსია“ ნიშნავს ამ სვეტების არსებობას;
  - PR #48-ის წინაპირობა: report_adjustments.obligation_pct და ინდექსი uq_report_adj_active_day;
  - თუ plan_shortfalls უკვე არსებობს: სვეტები ზუსტად მოდელისაა, unique uq_plan_shortfall_operator_day (operator_id, day)
    და ინდექსი ix_plan_shortfall_day არსებობს → „უკვე შესრულებულია“, --apply არაფერს ცვლის. სხვა ფორმა → STOP
    (ALTER / DROP — არასოდეს).

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ: იმავე ტრანზაქციაში preflight → CREATE TABLE
  plan_shortfalls (+ unique (operator_id, day), ინდექსი day-ზე) → შემოწმება; რომელიმე ნაბიჯის შეცდომა → rollback.
  არსებულ ცხრილს არ ეხება (მხოლოდ FK users-ზე). DELETE / DROP / UPDATE — არა. განმეორებით გაშვება — არაფერს ცვლის.
ცხრილის გარეშე „დღიური გეგმის“ ვერშესრულების სია და მრიცხველი უბრალოდ არ ჩანს; კორექტირება მუშაობს როგორც ადრე.
ცხრილის შექმნის შემდეგ აპლიკაცია (ფონური ნაკადი, ≤ 10 წთ) ისტორიას 2026-05-01-იდან თავად შეავსებს.
იბეჭდება მხოლოდ სახელები და რაოდენობები (URL და პაროლი — არა).
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

EXPECTED_DB = "qcp_pilot"
TABLE = "plan_shortfalls"
UQ, UQ_COLS = "uq_plan_shortfall_operator_day", ["operator_id", "day"]
IX, IX_COLS = "ix_plan_shortfall_day", ["day"]
REQUIRED = ("users", "qc_items", "qc_events", "report_adjustments", "settings")
PR48_INDEX = "uq_report_adj_active_day"


class Stop(Exception):
    """preflight / შემოწმების პრობლემა — ტრანზაქცია უკან ბრუნდება."""


def _metadata():
    from app.db import Base
    import app.models  # noqa: F401
    return Base.metadata


def ddl(dialect=None) -> list[str]:
    """DDL მოდელიდან (ნაგულისხმევად PostgreSQL dialect) — ზუსტად ის, რასაც აპლიკაცია ელოდება."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable
    dialect = dialect or postgresql.dialect()
    t = _metadata().tables[TABLE]
    out = [str(CreateTable(t, if_not_exists=True).compile(dialect=dialect)).strip()]
    for ix in sorted(t.indexes, key=lambda i: i.name):
        out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=dialect)).strip())
    return out


def _index_names(conn, insp, table) -> set[str]:
    from sqlalchemy import text
    names = {ix["name"] for ix in insp.get_indexes(table)}
    if conn.dialect.name == "postgresql":           # partial unique index — pg_indexes-იდანაც
        names |= set(conn.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = :t"),
            {"t": table}).scalars())
    return names


def preflight(conn, expect_db=None) -> list[str]:
    """პრობლემების სია (ცარიელი = OK); მხოლოდ კითხულობს. PostgreSQL-ზე expect_db სავალდებულოა;
    expect_db=None მხოლოდ SQLite-ზე (ტესტები) — სახელის / superuser-ის შემოწმება მაშინ არ ხდება."""
    from sqlalchemy import inspect, text
    problems = []
    if expect_db is not None or conn.dialect.name == "postgresql":
        if conn.dialect.name != "postgresql":
            return ["PostgreSQL only"]
        name, schema, superuser = conn.execute(text(
            "SELECT current_database(), current_schema(), "
            "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user)")).one()
        if expect_db is None or name != expect_db:
            problems.append(f"connected database is not {expect_db!r}")
        if schema != "public":
            problems.append("current schema is not 'public'")
        if superuser:
            problems.append("superuser login")
        if problems:
            return problems
    meta = _metadata()
    insp = inspect(conn)
    tables = set(insp.get_table_names())
    for t in REQUIRED:
        if t not in tables:
            problems.append(f"missing table {t}")
            continue
        have = {c["name"] for c in insp.get_columns(t)}
        missing = [c for c in meta.tables[t].columns.keys() if c not in have]
        if missing:
            problems.append(f"{t}: missing columns {', '.join(missing)} (schema older than the application)")
    if "report_adjustments" in tables and PR48_INDEX not in _index_names(conn, insp, "report_adjustments"):
        problems.append(f"report_adjustments: missing index {PR48_INDEX} (PR #48 migration)")
    if TABLE in tables:
        cols = {c["name"] for c in insp.get_columns(TABLE)}
        if cols != set(meta.tables[TABLE].columns.keys()):
            problems.append(f"{TABLE} exists with unexpected columns: {', '.join(sorted(cols))}")
        uqs = [(u["name"], u["column_names"]) for u in insp.get_unique_constraints(TABLE)]
        ixs = [(i["name"], i["column_names"], bool(i["unique"])) for i in insp.get_indexes(TABLE)]
        if (UQ, UQ_COLS) not in uqs and (UQ, UQ_COLS, True) not in ixs:
            problems.append(f"{TABLE}: missing unique {UQ} (operator_id, day)")
        if not any(n == IX and c == IX_COLS for n, c, _ in ixs):
            problems.append(f"{TABLE}: missing index {IX} (day)")
    return problems


def _exists(conn) -> bool:
    from sqlalchemy import inspect
    return TABLE in inspect(conn).get_table_names()


def apply(engine, expect_db=None) -> bool:
    """ერთი ტრანზაქცია: preflight → DDL → შემოწმება. True — შეიქმნა, False — უკვე იყო (არაფერი შეცვლილა).
    პრობლემა → Stop და rollback (არაფერი იწერება)."""
    from sqlalchemy import text
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            conn.execute(text("SET LOCAL statement_timeout = '60s'"))
        problems = preflight(conn, expect_db)
        if problems:
            raise Stop("; ".join(problems))
        if _exists(conn):
            return False
        for s in ddl(engine.dialect):
            conn.execute(text(s))
        problems = preflight(conn, expect_db)       # ახალი ცხრილის ფორმა, unique და ინდექსი
        if problems or not _exists(conn):
            raise Stop("post-check failed: " + ("; ".join(problems) or f"{TABLE} not created"))
    return True


def check(engine, expect_db=None):
    """read-only: (პრობლემები, plan_shortfalls-ის ჩანაწერები ან None). PostgreSQL — READ ONLY ტრანზაქცია."""
    from sqlalchemy import text
    with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '60s'"))
        problems = preflight(conn, expect_db)
        rows = conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar() if _exists(conn) else None
        conn.rollback()
    return problems, rows


def apply_guard(dialect_name) -> list[str]:
    """--apply მხოლოდ PostgreSQL-ზე და QCP_DATABASE_EXPECT=qcp_pilot-ით."""
    if dialect_name != "postgresql":
        return ["--apply: PostgreSQL only"]
    if os.environ.get("QCP_DATABASE_EXPECT") != EXPECTED_DB:
        return [f"--apply requires QCP_DATABASE_EXPECT={EXPECTED_DB}"]
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="plan_shortfalls migration (read-only preflight by default)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="create plan_shortfalls (owner approval required)")
    g.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    a = ap.parse_args(argv)
    if a.print_sql:
        print(";\n".join(ddl()) + ";")
        return 0
    from app.db import engine, verify_database
    pg = engine.dialect.name == "postgresql"
    print(f"database: {engine.dialect.name}")
    try:
        if a.apply:
            problems = apply_guard(engine.dialect.name)
            if problems:
                raise Stop("; ".join(problems))
            verify_database()                       # QCP_DATABASE_EXPECT, არა superuser
            print("APPLIED: plan_shortfalls created" if apply(engine, EXPECTED_DB)
                  else "ALREADY APPLIED: no change")
        problems, rows = check(engine, EXPECTED_DB if pg else None)
        if problems:
            raise Stop("; ".join(problems))
        print(f"  table {TABLE} {'missing' if rows is None else f'exists, rows: {rows}'}")
        print("PREFLIGHT PASS")
    except (Stop, RuntimeError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:                        # URL / პაროლი არ იბეჭდება — მხოლოდ ტიპი და SQLSTATE
        code = getattr(getattr(exc, "orig", exc), "sqlstate", None) or "unknown"
        print(f"STOP: {type(exc).__name__} SQLSTATE={code}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
