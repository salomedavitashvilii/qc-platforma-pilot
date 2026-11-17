# -*- coding: utf-8 -*-
"""
ოქმის არქივირების migration (2026-11-17) — PostgreSQL. ნაგულისხმევად **მხოლოდ კითხვა**.

    python -I scripts\\migrate_archive.py              # მდგომარეობა: ცხრილები არსებობს? CHECK უშვებს 'archived'-ს?
    python -I scripts\\migrate_archive.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\\migrate_archive.py --apply      # 🔐 მხოლოდ მფლობელის თანხმობით, deploy-ის შემდეგ

--apply — **ერთი ტრანზაქცია** (ან ყველაფერი, ან არაფერი), lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ:
  1. CREATE TABLE IF NOT EXISTS item_delete_requests (+ unique: ერთ ოქმზე ერთი pending) და item_archive;
  2. qc_items-ის CHECK ck_item_state — იგივე მნიშვნელობები + 'archived' (მონაცემი არ იცვლება).
ფუნქცია ამის შემდეგაც გამორთულია, სანამ Render-ზე `QCP_ARCHIVE=1` არ დაყენდება.
კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL / QCP_PERF_DB_HOST; URL და პაროლი არ იბეჭდება).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import perf_indexes as P  # noqa: E402  (კავშირი, UTF-8 გამოტანა)

TABLES = ("item_delete_requests", "item_archive")


def ddl():
    """DDL მოდელიდან (PostgreSQL dialect) — ტექსტი ზუსტად ემთხვევა იმას, რასაც აპლიკაცია ელოდება."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app import domain as D
    from app.db import Base
    import app.models  # noqa: F401
    dialect = postgresql.dialect()
    out = []
    for name in TABLES:
        t = Base.metadata.tables[name]
        out.append(str(CreateTable(t, if_not_exists=True).compile(dialect=dialect)).strip())
        for ix in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=dialect)).strip())
    states = ", ".join(f"'{s}'" for s in D.ALL_STATES)
    out.append("ALTER TABLE qc_items DROP CONSTRAINT IF EXISTS ck_item_state")
    out.append(f"ALTER TABLE qc_items ADD CONSTRAINT ck_item_state CHECK (state IN ({states}))")
    return out


def status():
    with P._connect() as conn, conn.cursor() as cur:
        for t in TABLES:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (t,))
            print(f"  table {t:22s} {'exists' if cur.fetchone()[0] else 'missing'}")
        cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ck_item_state'")
        row = cur.fetchone()
        print("  ck_item_state           " + ("allows archived" if row and "archived" in row[0] else
                                              "does NOT allow archived" if row else "missing"))
        cur.execute("SELECT count(*) FROM qc_items WHERE state = 'archived'")
        print(f"  archived protocols      {cur.fetchone()[0]}")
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
    ap = argparse.ArgumentParser(description="QC archive migration (read-only by default)")
    ap.add_argument("--apply", action="store_true", help="create tables + update CHECK (owner approval required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    a = ap.parse_args()
    if a.print_sql:
        for s in ddl():
            print(s + ";\n")
    elif a.apply:
        apply()
    else:
        status()
