# -*- coding: utf-8 -*-
r"""T-058 §4 — წყაროს ოქმების სიის ცხრილები `source_protocol_sets` + `source_protocol_numbers` (additive). ნაგულისხმევად მხოლოდ კითხვა.

    python -I scripts\migrate_t058_protocol_meta.py             # მდგომარეობა
    python -I scripts\migrate_t058_protocol_meta.py --dry-run   # DDL (CREATE TABLE / INDEX IF NOT EXISTS) — არაფერი იწერება
    python -I scripts\migrate_t058_protocol_meta.py --apply     # 🔐 Production-ზე მხოლოდ ლუკასა და სალომეს თანხმობით + backup

ორი ახალი ცხრილი; არსებული ცხრილი / მონაცემი არ იცვლება. იდემპოტენტური, ერთი ტრანზაქცია, lock_timeout 5 წმ.
წინაპირობა: არ არის (დამოუკიდებელი ცხრილები).
კოდი ცხრილების გარეშეც მუშაობს: v1.3 უცვლელია, v1.4 capability არ ცხადდება (protocol_meta.present()).
უკან დაბრუნება: კოდის revert საკმარისია. სრული: DROP TABLE source_protocol_numbers; DROP TABLE source_protocol_sets;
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

TABLES = ("source_protocol_sets", "source_protocol_numbers")


def _tables():
    from app.db import Base
    import app.models  # noqa: F401
    return [Base.metadata.tables[t] for t in TABLES]


def ddl(engine) -> list[str]:
    from sqlalchemy.schema import CreateIndex, CreateTable
    out = []
    for t in _tables():
        out.append(str(CreateTable(t, if_not_exists=True).compile(dialect=engine.dialect)).strip())
        for ix in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(ix, if_not_exists=True).compile(dialect=engine.dialect)).strip())
    return out


def status(engine):
    from sqlalchemy import inspect, text
    names = set(inspect(engine).get_table_names())
    out = {}
    with engine.connect() as conn:
        for t in TABLES:
            out[t] = conn.execute(text(f"SELECT count(*) FROM {t}")).scalar() if t in names else None
    return out


def apply(engine) -> None:
    from sqlalchemy import text
    with engine.begin() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        for s in ddl(engine):
            conn.execute(text(s))


def main(argv=None):
    ap = argparse.ArgumentParser(description="T-058 source protocol metadata tables (read-only by default)")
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
    for t, n in status(engine).items():
        print(f"  table {t}: {'missing' if n is None else f'exists, rows: {n}'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
