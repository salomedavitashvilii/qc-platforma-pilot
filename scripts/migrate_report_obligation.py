# -*- coding: utf-8 -*-
"""Add nullable obligations to report_adjustments. Default is a read-only preflight.

Run --print-sql without a database; --expect-db names the intended database.
Apply before deploying the backend. Old code works with the new schema, so
rollback the application without dropping the new column or stored corrections.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import perf_indexes as P  # noqa: E402

SQL = (
    "ALTER TABLE report_adjustments ADD COLUMN IF NOT EXISTS obligation_pct INTEGER "
    "CONSTRAINT ck_report_adj_obligation_pct CHECK (obligation_pct BETWEEN 0 AND 100)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_report_adj_active_day ON report_adjustments (operator_id, day) "
    "WHERE revoked_at IS NULL AND kind <> 'count'",
)


def migrate(conn, name, apply):
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT current_database(), rolsuper FROM pg_roles WHERE rolname = current_user")
        if cur.fetchone() != (name, False):
            raise ValueError("Unexpected database or privileged login.")
        if apply:
            cur.execute("LOCK TABLE report_adjustments IN SHARE ROW EXCLUSIVE MODE")
        cur.execute(
            "SELECT count(*) FROM (SELECT operator_id, day FROM report_adjustments "
            "WHERE revoked_at IS NULL AND kind <> 'count' GROUP BY operator_id, day HAVING count(*) > 1) AS duplicates"
        )
        duplicates = cur.fetchone()[0]
        print(f"duplicate_active_operator_days={duplicates}")
        if duplicates:
            raise ValueError("Existing duplicate active statuses require an explicit decision.")
        if apply:
            for sql in SQL:
                cur.execute(sql)
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_index WHERE indexrelid = to_regclass('uq_report_adj_active_day') "
                "AND indrelid = 'report_adjustments'::regclass AND indisunique AND indisvalid AND indisready), "
                "EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'report_adjustments'::regclass "
                "AND conname = 'ck_report_adj_obligation_pct' AND convalidated)"
            )
            if cur.fetchone() != (True, True):
                raise ValueError("Obligation constraints could not be verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print-sql", action="store_true")
    parser.add_argument("--expect-db")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.print_sql:
        for sql in SQL:
            print(sql + ";")
        return
    if not args.expect_db:
        parser.error("--expect-db is required for a connection")
    try:
        with P._connect(read_only=not args.apply, statement_ms=30_000) as conn:
            migrate(conn, args.expect_db, args.apply)
    except ValueError as exc:
        raise SystemExit(f"STOP: {exc}") from None
    except Exception as exc:
        raise SystemExit(f"STOP: {type(exc).__name__} SQLSTATE={getattr(exc, 'sqlstate', None) or 'unknown'}") from None
    print("APPLIED" if args.apply else "READ-ONLY PREFLIGHT PASS")


if __name__ == "__main__":
    main()
