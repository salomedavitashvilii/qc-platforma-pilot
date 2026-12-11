# -*- coding: utf-8 -*-
r"""
migration (2026-12-11) — „დღიური გეგმა“: **ერთი ახალი ცხრილი** `plan_shortfalls` (additive), PostgreSQL.
ნაგულისხმევად **მხოლოდ კითხვა**.

    python -I scripts\migrate_plan_shortfall.py              # მდგომარეობა: ცხრილი არსებობს? რამდენი ჩანაწერი / ზომა
    python -I scripts\migrate_plan_shortfall.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\migrate_plan_shortfall.py --apply      # 🔐 მხოლოდ სალომეს ცალკე თანხმობით და ავტორიზაციით

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ:
  CREATE TABLE IF NOT EXISTS plan_shortfalls (+ unique (operator_id, day), ინდექსი day-ზე). არსებულ ცხრილს არ ეხება
  (მხოლოდ FK users-ზე). DELETE / DROP / UPDATE — არა. განმეორებით გაშვება — არაფერს ცვლის (idempotent).
ცხრილის გარეშე „დღიური გეგმის“ ვერშესრულების სია და მრიცხველი უბრალოდ არ ჩანს; კორექტირება მუშაობს როგორც ადრე.
ცხრილის შექმნის შემდეგ აპლიკაცია (ფონური ნაკადი, ≤ 10 წთ) ისტორიას 2026-05-01-იდან თავად შეავსებს.
კავშირი — perf_indexes.py-ის წესით (URL და პაროლი არ იბეჭდება).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import perf_indexes as P  # noqa: E402  (კავშირი, UTF-8 გამოტანა)

TABLES = ("plan_shortfalls",)


def ddl():
    """DDL მოდელიდან (PostgreSQL dialect) — ზუსტად ის, რასაც აპლიკაცია ელოდება."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app.db import Base
    import app.models  # noqa: F401
    dialect = postgresql.dialect()
    out = []
    for name in TABLES:
        t = Base.metadata.tables[name]
        out.append(str(CreateTable(t, if_not_exists=True).compile(dialect=dialect)).strip())
        for ix in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=dialect)).strip())
    return out


def status():
    with P._connect() as conn, conn.cursor() as cur:
        for t in TABLES:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (t,))
            ok = cur.fetchone()[0]
            extra = ""
            if ok:
                cur.execute(f"SELECT count(*), pg_size_pretty(pg_total_relation_size('{t}')) FROM {t}")
                n, size = cur.fetchone()
                extra = f" rows={n} size={size}"
            print(f"  table {t:16s} {'exists' if ok else 'missing'}{extra}")
        conn.rollback()


def apply():
    statements = ddl()
    with P._connect(read_only=False, statement_ms=60000) as conn:
        with conn.cursor() as cur:
            cur.execute("SET lock_timeout = '5s'")
        with conn.transaction():
            with conn.cursor() as cur:
                for s in statements:
                    cur.execute(s)
                    print("  ok:", s.split("(")[0].strip()[:70])
    status()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="plan_shortfalls migration (read-only by default)")
    ap.add_argument("--apply", action="store_true", help="create plan_shortfalls (authorization required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    a = ap.parse_args()
    if a.print_sql:
        print(";\n".join(ddl()) + ";")
    elif a.apply:
        apply()
    else:
        status()
