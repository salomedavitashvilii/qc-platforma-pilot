# -*- coding: utf-8 -*-
"""
გადამოწმების გადაწყვეტილების შეცვლა — მესამე ვარიანტი „დაიხურა გამოსწორების გარეშე“ (close_no_fix), 2026-11-19.
PostgreSQL. ნაგულისხმევად **მხოლოდ კითხვა**.

    python -I scripts\\migrate_decision_change_nofix.py              # მდგომარეობა: CHECK-ის ტექსტი, მოთხოვნები
    python -I scripts\\migrate_decision_change_nofix.py --print-sql  # რას შეასრულებდა --apply (კავშირის გარეშე)
    python -I scripts\\migrate_decision_change_nofix.py --apply      # 🔐 მხოლოდ მფლობელის თანხმობით

--apply — **ერთი ტრანზაქცია**, lock-ის ლოდინი ≤ 5 წმ: decision_change_requests-ზე CHECK ck_decision_change_values
იცვლება (confirm / return → confirm / return / close_no_fix). სხვა ცხრილი, სვეტი ან მონაცემი არ იცვლება.
უკან თავსებადია: ძველი კოდი (confirm / return) ახალ CHECK-ს აკმაყოფილებს. ახალი კოდი მიგრაციამდეც უსაფრთხოა —
მესამე ვარიანტი მანამ არ ჩანს (services/decision_change.nofix_supported). ხელახლა გაშვება — უვნებელი.
კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL / QCP_PERF_DB_HOST; URL და პაროლი არ იბეჭდება).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.dirname(HERE))
import perf_indexes as P  # noqa: E402

TABLE, NAME = "decision_change_requests", "ck_decision_change_values"
VALUES = "('confirm', 'return', 'close_no_fix')"
SQL = [
    f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {NAME}",
    f"ALTER TABLE {TABLE} ADD CONSTRAINT {NAME} CHECK (from_decision IN {VALUES} AND to_decision IN {VALUES} "
    f"AND from_decision <> to_decision)",
]


def status():
    with P._connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        print("  database:", cur.fetchone()[0])
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (TABLE,))
        if not cur.fetchone()[0]:
            print(f"  STOP: {TABLE} არ არსებობს (ჯერ migrate_decision_change.py)")
            conn.rollback()
            return False
        cur.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s", (NAME,))
        row = cur.fetchone()
        print(f"  {NAME}: {row[0] if row else 'არ არის'}")
        print(f"  close_no_fix დაშვებულია: {'კი' if row and 'close_no_fix' in row[0] else 'არა'}")
        cur.execute(f"SELECT status, count(*) FROM {TABLE} GROUP BY status ORDER BY status")
        print("  მოთხოვნები:", dict(cur.fetchall()) or "0")
        cur.execute("""SELECT count(*) FILTER (WHERE xact_start < now() - interval '30 seconds'),
                              count(*) FILTER (WHERE state = 'idle in transaction')
                         FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()""")
        lt, it = cur.fetchone()
        print(f"  სხვა სესიები: long_tx(>30s)={lt} idle_in_tx={it}" + ("  ⚠ lock-ის რისკი — სცადეთ მოგვიანებით"
                                                                     if lt or it else ""))
        conn.rollback()
    return True


def apply():
    if not status():
        sys.exit(1)
    with P._connect(read_only=False, statement_ms=60000) as conn:
        with conn.cursor() as cur:
            cur.execute("SET lock_timeout = '5s'")
        with conn.transaction():                        # ერთი ტრანზაქცია: ან ორივე, ან არცერთი
            with conn.cursor() as cur:
                for s in SQL:
                    cur.execute(s)
                    print("  ok:", s[:80])
    print("შემდეგ:")
    status()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="decision change: allow close_no_fix (read-only by default)")
    ap.add_argument("--apply", action="store_true", help="replace the CHECK (owner approval required)")
    ap.add_argument("--print-sql", action="store_true", help="print the SQL, no database connection")
    a = ap.parse_args()
    if a.print_sql:
        for s in SQL:
            print(s + ";")
    elif a.apply:
        apply()
    else:
        status()
