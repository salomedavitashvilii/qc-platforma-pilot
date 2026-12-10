"""Prepare isolated statistics schemas. Default mode only checks prerequisites."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.stats_snapshot_store import FACTS, migration_sql  # noqa: E402

import perf_indexes as P  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-db")
    parser.add_argument("--print-sql", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.print_sql:
        if args.apply:
            parser.error("--print-sql cannot be combined with --apply")
        print(";\n".join(migration_sql()) + ";")
        return
    if not args.expect_db:
        parser.error("--expect-db is required")
    try:
        with P._connect(read_only=not args.apply, statement_ms=30_000) as conn, conn.transaction():
            db, superuser, can_create = conn.execute(
                "SELECT current_database(), rolsuper, has_database_privilege(current_database(), 'CREATE') "
                "FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
            if db != args.expect_db or superuser or not can_create:
                raise ValueError("Unexpected database or role privileges")
            if conn.execute("SHOW transaction_read_only").fetchone()[0] != ("off" if args.apply else "on"):
                raise ValueError("Unexpected transaction mode")
            for table, (columns, _, _) in FACTS.items():
                conn.execute(f"SELECT {columns} FROM public.{table} WHERE false")
            if args.apply:
                for statement in migration_sql():
                    conn.execute(statement)
    except ValueError as exc:
        raise SystemExit(f"STOP: {exc}") from None
    except Exception as exc:
        raise SystemExit(f"STOP: {type(exc).__name__} SQLSTATE={getattr(exc, 'sqlstate', None) or 'unknown'}") from None
    print("APPLIED" if args.apply else "READ-ONLY PREFLIGHT PASS")


if __name__ == "__main__":
    main()
