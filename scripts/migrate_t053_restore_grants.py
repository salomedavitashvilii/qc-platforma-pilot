# -*- coding: utf-8 -*-
r"""T-053 P2 — აუზის აღდგენის ერთჯერადი ავტორიზაციის ცხრილი `dist_pool_restore_grants` (additive). ნაგულისხმევად მხოლოდ კითხვა.

    python -I scripts\migrate_t053_restore_grants.py             # მდგომარეობა
    python -I scripts\migrate_t053_restore_grants.py --dry-run   # DDL (CREATE TABLE / INDEX IF NOT EXISTS) — არაფერი იწერება
    python -I scripts\migrate_t053_restore_grants.py --apply     # 🔐 Production-ზე მხოლოდ ლუკასა და სალომეს თანხმობით + backup

ერთი ახალი ცხრილი; არსებული ცხრილი / მონაცემი არ იცვლება. იდემპოტენტური, ერთი ტრანზაქცია, lock_timeout 5 წმ.
წინაპირობა: dist_api_tokens, users (T-042 / T-044).
კოდი ცხრილის გარეშეც მუშაობს: აკრძალვა მოქმედებს, აღდგენის ავტორიზაცია მიუწვდომელია (pool.grants_present()).
უკან დაბრუნება: კოდის revert საკმარისია (ცხრილს სხვა არავინ კითხულობს). სრული: DROP TABLE dist_pool_restore_grants;
(მხოლოდ თუ გამოუყენებელი ავტორიზაციები აღარ გვჭირდება). სკრიპტი ამას არ აკეთებს."""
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

TABLE = "dist_pool_restore_grants"


def _table():
    from app.db import Base
    import app.models  # noqa: F401
    return Base.metadata.tables[TABLE]


def ddl(engine) -> list[str]:
    from sqlalchemy.schema import CreateIndex, CreateTable
    t = _table()
    out = [str(CreateTable(t, if_not_exists=True).compile(dialect=engine.dialect)).strip()]
    for ix in sorted(t.indexes, key=lambda i: i.name):
        out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=engine.dialect)).strip())
    return out


def status(engine):
    from sqlalchemy import inspect, text
    if TABLE not in set(inspect(engine).get_table_names()):
        return None
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar()


def apply(engine) -> None:
    from sqlalchemy import text
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        for s in ddl(engine):
            conn.execute(text(s))


def main(argv=None):
    ap = argparse.ArgumentParser(description="T-053 pool restore grants table (read-only by default)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    from app.db import engine, verify_database
    print(f"database: {engine.dialect.name}")
    if a.dry_run:
        for s in ddl(engine):
            print(s + ";\n")
        return 0
    if a.apply:
        verify_database()
        apply(engine)
        print("applied")
    n = status(engine)
    print(f"  table {TABLE}: {'missing' if n is None else f'exists, rows: {n}'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
