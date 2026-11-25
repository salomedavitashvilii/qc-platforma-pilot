# -*- coding: utf-8 -*-
"""T-042 — Desktop-ის განაწილების API-ს ცხრილები (docs/api/distribution-v1.md §11, ვარიანტი A). ნაგულისხმევად მხოლოდ კითხვა.

    python -I scripts\\migrate_dist_api.py             # მდგომარეობა: რომელი ცხრილი არსებობს, რამდენი run / ტოკენი
    python -I scripts\\migrate_dist_api.py --dry-run   # DDL (CREATE TABLE IF NOT EXISTS …) — ბაზაში არაფერი იწერება
    python -I scripts\\migrate_dist_api.py --apply     # 🔐 Production-ზე მხოლოდ მფლობელის თანხმობით, deploy-ის შემდეგ

ბაზა — აპლიკაციის კონფიგურაციით (QCP_DATABASE_URL / QCP_DATA_DIR). PostgreSQL: ჯერ db.verify_database()
(QCP_DATABASE_EXPECT, არა superuser) — როგორც სერვერის გაშვებისას; URL და პაროლი არ იბეჭდება.
--apply — ერთი ტრანზაქცია, lock-ის ლოდინი ≤ 5 წმ, იდემპოტენტური (მეორედ — ცვლილების და შეცდომის გარეშე).
არსებული ცხრილი / მონაცემი არ იცვლება.

უკან დაბრუნება (მხოლოდ მანამ, სანამ dist_api_runs ცარიელია — ანუ არცერთი Desktop run არ არსებობს):
    DROP TABLE item_person_pids; DROP TABLE dist_api_runs; DROP TABLE dist_api_tokens;
სკრიპტი ამას არ აკეთებს."""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _tables():
    from app.db import Base
    import app.models  # noqa: F401
    from app.services.distribution_api import TABLES
    return [Base.metadata.tables[t] for t in TABLES]


def ddl(engine) -> list[str]:
    """DDL მოდელიდან, ბაზის dialect-ით — ზუსტად ის, რასაც აპლიკაცია ელოდება."""
    from sqlalchemy.schema import CreateIndex, CreateTable
    out = []
    for t in _tables():
        out.append(str(CreateTable(t, if_not_exists=True).compile(dialect=engine.dialect)).strip())
        for ix in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=engine.dialect)).strip())
    return out


def status(engine) -> dict:
    from sqlalchemy import inspect, text
    names = set(inspect(engine).get_table_names())
    out = {}
    with engine.connect() as conn:
        for t in _tables():
            out[t.name] = conn.execute(text(f"SELECT count(*) FROM {t.name}")).scalar() if t.name in names else None
    return out


def apply(engine) -> None:
    from sqlalchemy import text
    statements = ddl(engine)
    with engine.begin() as conn:                     # ერთი ტრანზაქცია: ან ყველაფერი, ან არაფერი
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        for s in statements:
            conn.execute(text(s))


def _print_status(engine):
    for name, n in status(engine).items():
        print(f"  table {name:20s} {'missing' if n is None else f'exists, rows: {n}'}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="T-042 distribution API tables (read-only by default)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="print the DDL, change nothing")
    g.add_argument("--apply", action="store_true", help="create the tables (owner approval on production)")
    a = ap.parse_args(argv)
    from app.db import engine, verify_database
    print(f"database: {engine.dialect.name}")
    if a.dry_run:
        for s in ddl(engine):
            print(s + ";\n")
        return 0
    if a.apply:
        verify_database()                           # PostgreSQL: QCP_DATABASE_EXPECT, არა superuser (SQLite — no-op)
        apply(engine)
        print("applied")
    _print_status(engine)
    return 0


if __name__ == "__main__":
    sys.exit(main())
