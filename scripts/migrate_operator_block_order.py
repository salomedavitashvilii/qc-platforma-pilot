# -*- coding: utf-8 -*-
"""
QC ოპერატორის ბლოკების გაყინული რიგის migration (2026-11-20) — PostgreSQL. ნაგულისხმევად **მხოლოდ კითხვა**.

    python -I scripts\\migrate_operator_block_order.py              # მდგომარეობა: ცხრილი არსებობს? ღია მოთხოვნები?
    python -I scripts\\migrate_operator_block_order.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\\migrate_operator_block_order.py --apply      # 🔐 მხოლოდ მფლობელის თანხმობით, deploy-ის შემდეგ

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ: CREATE TABLE IF NOT EXISTS
operator_block_order (+ unique operator_id, block_key). არსებული ცხრილი / მონაცემი არ იცვლება.
ცხრილის გარეშე რიგი იგივეა, რაც დღემდე (services/block_order.present); env ცვლადი და restart არ სჭირდება.
ცხრილს აპლიკაცია თავად ავსებს — ოპერატორის „გასავლელის“ პირველ გახსნაზე (მიმდინარე რიგით).
კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL / QCP_PERF_DB_HOST; URL და პაროლი არ იბეჭდება).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import perf_indexes as P  # noqa: E402  (კავშირი, UTF-8 გამოტანა)

TABLES = ("operator_block_order",)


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
            exists = cur.fetchone()[0]
            print(f"  table {t:26s} {'exists' if exists else 'missing'}")
            if exists:
                cur.execute(f"SELECT count(DISTINCT operator_id), count(*) FROM {t}")
                ops, n = cur.fetchone()
                print(f"    operators {ops}, blocks {n}")
        conn.rollback()


def apply():
    statements = ddl()
    with P._connect(read_only=False, statement_ms=60000) as conn:
        with conn.cursor() as cur:
            cur.execute("SET lock_timeout = '5s'")
        with conn.transaction():                        # ერთი ტრანზაქცია: ან ყველაფერი, ან არაფერი
            with conn.cursor() as cur:
                for s in statements:
                    cur.execute(s)
                    print("  ok:", s.split("(")[0].strip()[:70])
    status()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="operator block order migration (read-only by default)")
    ap.add_argument("--apply", action="store_true", help="create the table (owner approval required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    a = ap.parse_args()
    if a.print_sql:
        for s in ddl():
            print(s + ";\n")
    elif a.apply:
        apply()
    else:
        status()
