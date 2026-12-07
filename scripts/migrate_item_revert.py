# -*- coding: utf-8 -*-
r"""
T-072 migration (2026-12-04) — ადმინის „დაბრუნება ეტაპზე“: სამი ახალი ცხრილი (additive), PostgreSQL. ნაგულისხმევად **მხოლოდ კითხვა**.

    python -I scripts\migrate_item_revert.py              # მდგომარეობა: ცხრილები არსებობს? undo-log-ის დასაწყისი?
    python -I scripts\migrate_item_revert.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\migrate_item_revert.py --apply      # 🔐 მხოლოდ ლუკასა და სალომეს შეთანხმებით + სალომეს ავტორიზაციით

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ, მოთხოვნა ≤ 60 წმ:
  0. LOCK qc_items, qc_events IN SHARE MODE — მიმდინარე ჩაწერები სრულდება, ახალი ელოდება commit-ს (წამები): ასე ზღვარს
     (2) და undo-log-ის დაწყებას შორის ჩაუწერელი ეტაპი არ რჩება. დაკავებულია → 5 წმ-ში შეცდომა, არაფერი იცვლება.
  1. CREATE TABLE IF NOT EXISTS qc_event_undo, item_reverts, qc_event_hidden (+ ინდექსები) — არსებული ცხრილი / მონაცემი არ იცვლება;
  2. settings.item_undo_since_event_id = max(qc_events.id) (მხოლოდ თუ ჯერ არ არის) — ამ id-მდე მოვლენები „ძველია“:
     მათზე დაბრუნება მხოლოდ დამტკიცებადი წესებით (services/item_revert.OLD_RULES).
undo-log ცხრილის შექმნისთანავე იწერება (ყოველი ახალი ტრანზაქცია ამოწმებს); ფუნქცია (ღილაკი, დამალვა) — მხოლოდ `QCP_ITEM_REVERT=1`-ით.
DELETE / DROP / UPDATE არსებულ ცხრილზე — არა. კავშირი — perf_indexes.py-ის წესით (URL და პაროლი არ იბეჭდება).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import perf_indexes as P  # noqa: E402  (კავშირი, UTF-8 გამოტანა)

TABLES = ("item_reverts", "qc_event_undo", "qc_event_hidden")      # FK-ის რიგით
SINCE_KEY = "item_undo_since_event_id"


def ddl():
    """DDL მოდელიდან (PostgreSQL dialect) — ზუსტად ის, რასაც აპლიკაცია ელოდება."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app.db import Base
    import app.models  # noqa: F401
    dialect = postgresql.dialect()
    out = ["LOCK TABLE qc_items, qc_events IN SHARE MODE"]
    for name in TABLES:
        t = Base.metadata.tables[name]
        out.append(str(CreateTable(t, if_not_exists=True).compile(dialect=dialect)).strip())
        for ix in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=dialect)).strip())
    out.append("INSERT INTO settings (key, value) SELECT '%s', to_json(coalesce(max(id), 0)) FROM qc_events "
               "ON CONFLICT (key) DO NOTHING" % SINCE_KEY)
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
        cur.execute("SELECT value FROM settings WHERE key = %s", (SINCE_KEY,))
        row = cur.fetchone()
        print(f"  {SINCE_KEY}: {row[0] if row else 'not set'}")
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
    ap = argparse.ArgumentParser(description="T-072 item revert migration (read-only by default)")
    ap.add_argument("--apply", action="store_true", help="create the 3 tables + undo start marker (authorization required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    a = ap.parse_args()
    if a.print_sql:
        print(";\n".join(ddl()) + ";")
    elif a.apply:
        apply()
    else:
        status()
