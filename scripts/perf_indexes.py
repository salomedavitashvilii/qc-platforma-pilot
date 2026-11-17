# -*- coding: utf-8 -*-
"""
წარმადობის ინდექსები არსებულ ბაზაზე (2026-11-17, ისტორიული იმპორტის შემდეგ). `create_all` არსებულ ცხრილს ახალ
ინდექსს **არ** უმატებს — ეს სკრიპტი უმატებს. ნაგულისხმევად **მხოლოდ კითხვაა** (READ ONLY ტრანზაქცია).

    python scripts\\perf_indexes.py                 # დიაგნოსტიკა: ზომები, seq/idx scan, ANALYZE-ის დრო, კავშირები,
                                                   #   რომელი ინდექსი აკლია, EXPLAIN (შესრულების გარეშე)
    python scripts\\perf_indexes.py --apply         # 🔐 მხოლოდ მფლობელის თანხმობით: CREATE INDEX CONCURRENTLY
    python scripts\\perf_indexes.py --analyze       # 🔐 მხოლოდ მფლობელის თანხმობით: ANALYZE (planner-ის სტატისტიკა)

--apply: PostgreSQL-ზე `CREATE INDEX CONCURRENTLY IF NOT EXISTS` — ცხრილი ჩაწერისთვის არ იბლოკება, მონაცემი არ
იცვლება; თითო ინდექსი ცალკე (autocommit). შეწყვეტისას შეიძლება დარჩეს INVALID ინდექსი — დიაგნოსტიკა აჩვენებს;
მაშინ `DROP INDEX CONCURRENTLY <სახელი>` და თავიდან --apply. SQLite-ზე — ჩვეულებრივი CREATE INDEX IF NOT EXISTS.
--analyze: `ANALYZE` ოთხ ცხრილზე — მხოლოდ სტატისტიკას აახლებს (მონაცემს არ ცვლის, ჩაწერას არ ბლოკავს).
ეკრანზე: მხოლოდ რაოდენობები, ზომები და გეგმები — პირის მონაცემი, URL ან პაროლი არა.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.schema import CreateIndex  # noqa: E402

from app import domain as D  # noqa: E402
from app.db import Base, engine, verify_database  # noqa: E402
from app.models import QcEvent, QcItem  # noqa: E402
from app.services import code_decisions as CD  # noqa: E402

NEW = ("ix_item_new_checked", "ix_item_state_updated", "ix_item_state_kind_draft", "ix_item_operator_sent",
       "ix_item_protocol_like",
       "ix_item_cadcode_like", "ix_event_action_item")
TABLES = ("qc_items", "qc_events", "item_people", "qc_item_codes")
PG = engine.dialect.name == "postgresql"


def _indexes():
    out = []
    for t in Base.metadata.sorted_tables:
        for ix in t.indexes:
            if ix.name in NEW and (PG or ix.name not in ("ix_item_protocol_like", "ix_item_cadcode_like")):
                out.append(ix)
    return sorted(out, key=lambda i: NEW.index(i.name))


def _ddl(ix):
    sql = str(CreateIndex(ix, if_not_exists=True).compile(dialect=engine.dialect))
    return sql.replace("CREATE INDEX IF NOT EXISTS", "CREATE INDEX CONCURRENTLY IF NOT EXISTS", 1) if PG else sql


def _existing(conn):
    if PG:
        return {n: v for n, v in conn.execute(text(
            "SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema()"))}
    return {n: True for (n,) in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'"))}


def _plans():
    """წარმომადგენლობითი მოთხოვნები (მომხმარებლის id = -1 — არარსებული, მხოლოდ გეგმისთვის)."""
    from app.scope import items_of
    new_checked = (QcItem.checked_at.is_not(None)) & QcItem.is_legacy.is_not(True)
    return {
        "dashboard KPI (new)": select(QcItem.verdict, QcItem.state).where(new_checked),
        "surveyor scope": select(QcItem.id).where(items_of("protocol_creator_id", D.P_SURVEYOR, -1)),
        "QC manager decisions": select(QcEvent.item_id).where(QcEvent.action.in_(CD.QCM_ACTIONS)),
        "closed tab order": select(QcItem.id).where(QcItem.state == D.CLOSED)
        .order_by(QcItem.updated_at.desc(), QcItem.id.desc()).limit(50),
        "protocol search": select(QcItem.id).where(QcItem.protocol_number.like("0000000%")),
    }


def diag():
    with engine.connect() as conn:
        if PG:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = '15s'"))
            print("== tables (rows ≈, size, seq_scan, idx_scan, last analyze) ==")
            for r in conn.execute(text(
                    "SELECT relname, n_live_tup, pg_size_pretty(pg_total_relation_size(relid)), seq_scan, "
                    "coalesce(idx_scan, 0), greatest(last_analyze, last_autoanalyze), n_mod_since_analyze "
                    "FROM pg_stat_user_tables WHERE relname = ANY(:t) ORDER BY 1"), {"t": list(TABLES)}):
                print(f"  {r[0]:14s} rows≈{r[1]:>8} size={r[2]:>8} seq_scan={r[3]:>8} idx_scan={r[4]:>10} "
                      f"analyzed={r[5]} modified_since={r[6]}")
            hit = conn.execute(text("SELECT round(100.0 * sum(heap_blks_hit) / nullif(sum(heap_blks_hit) + "
                                    "sum(heap_blks_read), 0), 1) FROM pg_statio_user_tables")).scalar()
            print(f"  cache hit ratio: {hit}%")
            print("== connections (this database) ==")
            for st, n in conn.execute(text("SELECT coalesce(state, '?'), count(*) FROM pg_stat_activity "
                                           "WHERE datname = current_database() GROUP BY 1 ORDER BY 1")):
                print(f"  {st}: {n}")
            print("  max_connections:", conn.execute(text("SHOW max_connections")).scalar(),
                  "| app pool:", os.environ.get("QCP_DB_POOL_SIZE", "3"), "+", os.environ.get("QCP_DB_MAX_OVERFLOW", "2"))
            slow = conn.execute(text("SELECT count(*), coalesce(max(extract(epoch FROM now() - query_start)), 0) "
                                     "FROM pg_stat_activity WHERE datname = current_database() AND state = 'active' "
                                     "AND pid <> pg_backend_pid()")).one()
            print(f"  active queries now: {slow[0]}, longest running: {round(slow[1], 1)} s")
        have = _existing(conn)
        print("== performance indexes ==")
        for ix in _indexes():
            st = "missing" if ix.name not in have else ("INVALID — DROP INDEX CONCURRENTLY, then --apply" if not have[ix.name]
                                                        else "ok")
            print(f"  {ix.name:26s} {st}")
        print("== plans (EXPLAIN without ANALYZE — nothing is executed) ==")
        for name, q in _plans().items():
            sql = str(q.compile(dialect=engine.dialect, compile_kwargs={"literal_binds": True}))
            rows = conn.execute(text(("EXPLAIN " if PG else "EXPLAIN QUERY PLAN ") + sql)).all()
            print(f"  -- {name}")
            for r in rows[:8]:
                print("     ", r[0] if PG else r[-1])
        conn.rollback()


def apply():
    verify_database()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        have = _existing(conn)
        for ix in _indexes():
            if ix.name in have:
                print(f"  {ix.name}: {'exists' if have[ix.name] else 'INVALID — drop it first (see diag)'}")
                continue
            t = time.time()
            conn.execute(text(_ddl(ix)))
            print(f"  {ix.name}: created in {time.time() - t:.1f} s")


def analyze():
    verify_database()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for t_ in TABLES:
            t = time.time()
            conn.execute(text(f"ANALYZE {t_}"))
            print(f"  ANALYZE {t_}: {time.time() - t:.1f} s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--apply", action="store_true", help="CREATE INDEX CONCURRENTLY (owner approval required)")
    ap.add_argument("--analyze", action="store_true", help="ANALYZE the four tables (owner approval required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL that --apply would run")
    a = ap.parse_args()
    if a.print_sql:
        for ix in _indexes():
            print(_ddl(ix) + ";")
    elif a.apply or a.analyze:
        if a.apply:
            apply()
        if a.analyze:
            analyze()
    else:
        diag()
