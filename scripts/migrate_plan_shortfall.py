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
  - PR #48-ის წინაპირობა: report_adjustments.obligation_pct და ინდექსი uq_report_adj_active_day — სახელი არ კმარა:
    UNIQUE, სვეტები ზუსტად (operator_id, day) ამ რიგით, ექსპრესიის გარეშე, WHERE revoked_at IS NULL AND kind <> 'count'
    (ნორმალიზებული შედარება — PostgreSQL-ის კანონიკური ფორმაც მიიღება), PostgreSQL-ზე indisvalid / indisready / indislive;
  - თუ plan_shortfalls უკვე არსებობს: სვეტები ზუსტად მოდელისაა, unique uq_plan_shortfall_operator_day (operator_id, day)
    და ინდექსი ix_plan_shortfall_day (day) — იგივე სიმკაცრით (სვეტები, unique / არა-unique, პრედიკატის გარეშე, ვალიდურობა)
    → „უკვე შესრულებულია“, --apply არაფერს ცვლის. სხვა ფორმა → STOP (ALTER / DROP — არასოდეს).
    მოსალოდნელი ფორმა მოდელიდან მოდის (app/models.py).

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ: იმავე ტრანზაქციაში preflight → CREATE TABLE
  plan_shortfalls (+ unique (operator_id, day), ინდექსი day-ზე) → შემოწმება; რომელიმე ნაბიჯის შეცდომა → rollback.
  არსებულ ცხრილს არ ეხება. DELETE / DROP / UPDATE — არა. განმეორებით გაშვება — არაფერს ცვლის.
ცხრილის გარეშე „დღიური გეგმის“ ვერშესრულების სია და მრიცხველი უბრალოდ არ ჩანს; კორექტირება მუშაობს როგორც ადრე.
ცხრილის შექმნის შემდეგ აპლიკაცია (ფონური ნაკადი, ≤ 10 წთ) ისტორიას 2026-05-01-იდან თავად შეავსებს.
იბეჭდება მხოლოდ სახელები და რაოდენობები (URL და პაროლი — არა).
"""
import argparse
import os
import re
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


_CAST = re.compile(r"::\s*(?:character\s+varying|double\s+precision|timestamp\s+without\s+time\s+zone|"
                   r"[a-z_][a-z0-9_]*)(?:\s*\[\])?")
_SQLITE_INDEX = re.compile(
    r"^\s*create\s+(unique\s+)?index\s+(?:if\s+not\s+exists\s+)?(?:\"[^\"]+\"|[\w.]+)\s+"
    r"on\s+\"?(\w+)\"?\s*\(([^)]*)\)\s*(?:where\s+(.*?))?\s*;?\s*$", re.I | re.S)


def pred_parts(pred) -> frozenset[str] | None:
    """WHERE-ის შედარება (fail-closed): string literal-ის შინაარსი არასოდეს იცვლება — ნორმალიზაცია (რეგისტრი, cast-ები
    `::text`, ფრჩხილები, იდენტიფიკატორის ბრჭყალები, `!=` → `<>`, ჰარები, AND-ით დაყოფა) მხოლოდ literal-ის გარეთ.
    'count::text' ≠ 'count', 'COUNT' ≠ 'count'. დაუხურავი ბრჭყალი → შედარება ვერ მოხერხდება (არასოდეს ემთხვევა).
    PostgreSQL-ის კანონიკური `((revoked_at IS NULL) AND ((kind)::text <> 'count'::text))` = `revoked_at IS NULL AND kind <> 'count'`."""
    if pred is None or not str(pred).strip():
        return None
    segs = re.split(r"('(?:[^']|'')*')", str(pred))
    if any("'" in seg for seg in segs[0::2]):                   # დაუხურავი / უცნაური literal — fail-closed
        return frozenset({"<unparsed> " + str(pred)})
    out = []
    for i, seg in enumerate(segs):
        if i % 2:
            out.append(seg)                                     # literal — უცვლელად
            continue
        seg = _CAST.sub("", seg.lower())
        seg = seg.replace('"', "").replace("(", " ").replace(")", " ").replace("!=", "<>")
        seg = re.sub(r"\s*<>\s*", " <> ", seg)
        seg = re.sub(r"\s+and\s+", " <AND> ", f" {seg} ")
        out.append(" ".join(seg.split()) and f" {' '.join(seg.split())} ")
    parts = "".join(out).split("<AND>")
    return frozenset(" ".join(p.split()) if "'" not in p else _squash(p) for p in parts if p.strip())


def _squash(part: str) -> str:
    """ჰარების გასწორება მხოლოდ literal-ის გარეთ."""
    segs = re.split(r"('(?:[^']|'')*')", part)
    return "".join(seg if i % 2 else re.sub(r"\s+", " ", seg) for i, seg in enumerate(segs)).strip()


def _expected(meta):
    """მოსალოდნელი ინდექსები მოდელიდან: (ცხრილი, სახელი, unique, სვეტები, პრედიკატი | None, constraint?)."""
    out = []
    ra = meta.tables["report_adjustments"]
    ix = next(i for i in ra.indexes if i.name == PR48_INDEX)
    out.append(("report_adjustments", PR48_INDEX, bool(ix.unique), [c.name for c in ix.columns],
                ix.dialect_options["postgresql"]["where"], False))
    ps = meta.tables[TABLE]
    uq = next(c for c in ps.constraints if getattr(c, "name", None) == UQ)
    out.append((TABLE, UQ, True, [c.name for c in uq.columns], None, True))
    ix = next(i for i in ps.indexes if i.name == IX)
    out.append((TABLE, IX, bool(ix.unique), [c.name for c in ix.columns], None, False))
    return out


def _index_info(conn, table, name, constraint=False) -> dict | None:
    """ინდექსის რეალური ფორმა ბაზიდან (None — არ არსებობს): unique, columns, predicate, expressions, valid/ready/live."""
    from sqlalchemy import inspect, text
    if conn.dialect.name == "postgresql":
        row = conn.execute(text(
            "SELECT i.indisunique, i.indisvalid, i.indisready, i.indislive, i.indexprs IS NOT NULL, "
            "pg_get_expr(i.indpred, i.indrelid), "
            "ARRAY(SELECT coalesce(a.attname::text, '<expr>') FROM unnest(i.indkey::int2[]) WITH ORDINALITY AS k(attnum, n) "
            "      LEFT JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum ORDER BY k.n) "
            "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_class t ON t.oid = i.indrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relname = :ix AND t.relname = :t"),
            {"ix": name, "t": table}).first()
        if row is None:
            return None
        unique, valid, ready, live, exprs, pred, cols = row
        return {"unique": bool(unique), "columns": list(cols), "predicate": pred, "expressions": bool(exprs),
                "flags": {"indisvalid": valid, "indisready": ready, "indislive": live}}
    sql = conn.execute(text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = :n AND tbl_name = :t"),
                       {"n": name, "t": table}).scalar()
    if sql is None:
        if constraint:                              # UNIQUE CONSTRAINT ცხრილის განსაზღვრაში (sqlite_autoindex_*)
            for u in inspect(conn).get_unique_constraints(table):
                if u["name"] == name:
                    return {"unique": True, "columns": list(u["column_names"]), "predicate": None,
                            "expressions": False, "flags": {}}
        return None
    m = _SQLITE_INDEX.match(sql)
    if not m or m.group(2).lower() != table:
        return {"unique": False, "columns": [], "predicate": None, "expressions": True, "flags": {},
                "unparsed": True}
    cols = [c.strip().strip('"`[]').lower() for c in m.group(3).split(",")]
    return {"unique": bool(m.group(1)), "columns": cols, "predicate": m.group(4),
            "expressions": any(not re.fullmatch(r"\w+", c) for c in cols), "flags": {}}


def _index_problems(name, info, unique, cols, pred) -> list[str]:
    """რეალური ფორმა ↔ მოდელი: unique, სვეტები ზუსტად და იმავე რიგით, პრედიკატი, PostgreSQL-ზე ვალიდურობა."""
    if info.get("unparsed"):
        return [f"{name}: unrecognised definition"]
    problems = []
    if unique and not info["unique"]:
        problems.append(f"{name}: not unique")
    if not unique and info["unique"]:
        problems.append(f"{name}: unexpectedly unique")
    if info["expressions"]:
        problems.append(f"{name}: expression index")
    if info["columns"] != cols:
        problems.append(f"{name}: columns ({', '.join(info['columns'])}), expected ({', '.join(cols)})")
    want, have = pred_parts(pred), pred_parts(info["predicate"])
    if want is None and have is not None:
        problems.append(f"{name}: unexpected predicate {info['predicate']}")
    elif want is not None and have is None:
        problems.append(f"{name}: no predicate, expected WHERE {pred}")
    elif want is not None:
        problems += [f"{name}: predicate missing {p}" for p in sorted(want - have)]
        problems += [f"{name}: predicate has unexpected {p}" for p in sorted(have - want)]
    problems += [f"{name}: invalid ({k}=false)" for k, v in info["flags"].items() if not v]
    return problems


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
    if TABLE in tables:
        cols = {c["name"] for c in insp.get_columns(TABLE)}
        if cols != set(meta.tables[TABLE].columns.keys()):
            problems.append(f"{TABLE} exists with unexpected columns: {', '.join(sorted(cols))}")
        # მოდელს FK არ აქვს (უცნობი ოპერატორის შემთხვევა ინახება): ძველი FK users-ზე → შეუთავსებელია (Codex round 3)
        for fk in insp.get_foreign_keys(TABLE):
            problems.append(f"{TABLE}: incompatible foreign key {fk.get('name') or ''} "
                            f"({', '.join(fk['constrained_columns'])}) -> {fk['referred_table']}")
    missing_msg = {PR48_INDEX: f"report_adjustments: missing index {PR48_INDEX} (PR #48 migration)",
               UQ: f"{TABLE}: missing unique {UQ} (operator_id, day)",
               IX: f"{TABLE}: missing index {IX} (day)"}
    for table, name, unique, icols, pred, constraint in _expected(meta):
        if table not in tables:
            continue
        info = _index_info(conn, table, name, constraint)
        if info is None:
            problems.append(missing_msg[name])
        else:
            problems += _index_problems(name, info, unique, icols, pred)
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
