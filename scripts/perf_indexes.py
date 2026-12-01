# -*- coding: utf-8 -*-
"""
წარმადობის დიაგნოსტიკა და ინდექსები Production PostgreSQL-ზე (2026-11-17). **დამოუკიდებელი** — მხოლოდ psycopg;
`app`-ის კონფიგურაციას (session secret და სხვ.) არ კითხულობს. მისამართი — `QCP_PERF_DB_URL` (ეკრანზე არ იბეჭდება).

    python -I scripts\\perf_indexes.py                    # დიაგნოსტიკა — მხოლოდ კითხვა (ნაგულისხმევი)
    python -I scripts\\perf_indexes.py --print-sql        # რას შექმნიდა --apply (ბაზასთან კავშირის გარეშე)
    python -I scripts\\perf_indexes.py --apply <სახელი>   # 🔐 მფლობელის თანხმობით: ერთი ინდექსი, CONCURRENTLY
    python -I scripts\\perf_indexes.py --analyze          # 🔐 მფლობელის თანხმობით: ANALYZE ოთხ ცხრილზე

დიაგნოსტიკა: სესია `default_transaction_read_only=on` (ჩაწერა ბაზის დონეზე შეუძლებელია), connect 10 წმ, თითო
მოთხოვნა ≤ 15 წმ, lock-ის ლოდინი ≤ 2 წმ; EXPLAIN **ANALYZE-ის გარეშე** (მოთხოვნა არ სრულდება); ცხრილის სრული წაკითხვა
არა — მხოლოდ კატალოგი / სტატისტიკა და სამი `LIMIT 1` (გეგმისთვის ტიპური id; id არ იბეჭდება).
ეკრანზე: რაოდენობები, ზომები, პარამეტრები, გეგმები — სახელი, პირადი ნომერი, კომენტარი, URL ან პაროლი არა.
"""
import argparse
import os
import re
import sys
import time

for _s in (sys.stdout, sys.stderr):           # PowerShell 5.1: ფაილში გადამისამართებისას ქართული — UTF-8
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# ⚠️ tests/test_perf_hotfix.py ამოწმებს, რომ ეს ტექსტი app/models.py-ის ინდექსებს ემთხვევა (PostgreSQL dialect)
INDEXES = {
    "ix_event_action_item": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_event_action_item ON qc_events (action, item_id)",
    "ix_item_new_checked": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_new_checked ON qc_items (checked_at) "
                           "WHERE is_legacy IS NOT TRUE",
    "ix_item_state_updated": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_state_updated ON qc_items (state, updated_at)",
    "ix_item_protocol_like": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_protocol_like ON qc_items "
                             "(protocol_number varchar_pattern_ops)",
    "ix_item_cadcode_like": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_cadcode_like ON qc_items "
                            "(cadcode varchar_pattern_ops)",
    "ix_item_operator_sent": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_operator_sent ON qc_items "
                             "(operator_id, first_sent_at)",
    "ix_item_state_kind_draft": "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_item_state_kind_draft ON qc_items "
                                "(state, kind, draft_saved_at)",
}
TABLES = ("qc_items", "qc_events", "item_people", "qc_item_codes")

# ინდექსი → რომელი მოთხოვნისთვისაა (ახალი კოდის ფორმა) და რომელი ცხრილის სრული წაკითხვა უნდა აიცილოს
PLANS = {
    "ix_event_action_item": ("qc_events", "QC მენეჯერის გადაწყვეტილებები (ყოველი KPI / სტატისტიკა)",
                             "SELECT item_id, max(id) FROM qc_events WHERE action IN ('qcm_stand', 'qcm_field_right', "
                             "'qcm_both_right') GROUP BY item_id"),
    "ix_item_new_checked": ("qc_items", "მთავარი გვერდის KPI — ახალი ოქმები",
                            "SELECT count(id), sum(CASE WHEN verdict = 'negative' THEN 1 ELSE 0 END) FROM qc_items "
                            "WHERE checked_at IS NOT NULL AND is_legacy IS NOT true"),
    "ix_item_state_updated": ("qc_items", "„დასრულებული“ ჩანართი (QC მენეჯერი / ადმინი)",
                              "SELECT id FROM qc_items WHERE state = 'closed' ORDER BY updated_at DESC, id DESC LIMIT 50"),
    "ix_item_protocol_like": ("qc_items", "ოქმის ნომრით ძებნა",
                              "SELECT id FROM qc_items WHERE protocol_number LIKE '6100%'"),
    "ix_item_cadcode_like": ("qc_items", "საკადასტრო კოდით ძებნა",
                             "SELECT id FROM qc_items WHERE cadcode LIKE '01.%'"),
    "ix_item_operator_sent": ("qc_items", "ოპერატორის დღის რაოდენობა",
                              "SELECT count(id) FROM qc_items WHERE operator_id = {op} AND first_sent_at >= "
                              "now() - interval '1 day' AND first_sent_at < now()"),
    "ix_item_state_kind_draft": ("qc_items", "მთავარი გვერდის ფერები (QC მენეჯერი / ადმინი)",
                                 "SELECT state, kind, draft_saved_at IS NOT NULL, count(*) FROM qc_items "
                                 "GROUP BY 1, 2, 3"),
}
CONTROL = {      # ახალი კოდის მოთხოვნები, რომლებსაც ახალი ინდექსი არ სჭირდება — შემოწმებისთვის
    "ამზომველის ხილვადობა": "SELECT count(*) FROM qc_items WHERE id IN (SELECT q.id FROM qc_items q WHERE "
                           "q.protocol_creator_id = {sv} UNION SELECT ip.item_id FROM item_people ip WHERE "
                           "ip.kind = 'surveyor' AND ip.user_id = {sv})",
    "საველე მენეჯერის ხილვადობა": "SELECT count(*) FROM qc_items WHERE id IN (SELECT q.id FROM qc_items q WHERE "
                                 "q.field_manager_id = {mg} UNION SELECT ip.item_id FROM item_people ip WHERE "
                                 "ip.kind = 'manager' AND ip.user_id = {mg})",
    "„შემდეგი ოქმი“": "SELECT q.id FROM qc_items q WHERE q.operator_id = {op} AND q.state = 'pending' AND NOT EXISTS "
                     "(SELECT 1 FROM qc_events e WHERE e.item_id = q.id AND e.action = 'review_saved') "
                     "ORDER BY q.assigned_at ASC NULLS LAST, q.block_key, q.cadcode, q.id LIMIT 1",
}
SAFE_KINDS = ("SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "OTHER")
MAX_DB_BYTES = 800 * 1024 * 1024          # 1 GB დისკი — ამაზე დიდ ბაზაზე --apply არ ქმნის


def _url():
    u = os.environ.get("QCP_PERF_DB_URL", "").strip()
    if not u:
        sys.exit("QCP_PERF_DB_URL is not set (Render -> PostgreSQL -> External Database URL).")
    u = re.sub(r"^postgres(ql)?(\+psycopg)?://", "postgresql://", u)
    host = os.environ.get("QCP_PERF_DB_HOST", "").strip()
    if host:          # აპლიკაციის URL შიდა host-ით → გარე host (პაროლი ხელით არ რედაქტირდება და არ იბეჭდება)
        from urllib.parse import urlsplit, urlunsplit
        p = urlsplit(u)
        cred = p.netloc.rsplit("@", 1)[0] + "@" if "@" in p.netloc else ""
        port = f":{p.port}" if p.port else ""
        u = urlunsplit((p.scheme, cred + host + port, p.path, p.query, p.fragment))
    return u


def describe():
    """რომელ მომხმარებელს / ბაზას / host-ს დაუკავშირდება — პაროლის გარეშე (კავშირის გარეშე)."""
    from urllib.parse import urlsplit
    p = urlsplit(_url())
    print(f"user={p.username} database={p.path.lstrip('/')} host={p.hostname} port={p.port or 5432}")


def _connect(read_only=True, statement_ms=15000):
    import psycopg
    opts = f"-c statement_timeout={statement_ms} -c lock_timeout=2000 -c idle_in_transaction_session_timeout=60000"
    if read_only:
        opts += " -c default_transaction_read_only=on"
    try:
        return psycopg.connect(_url(), connect_timeout=10, application_name="qcp-perf-diag", options=opts,
                               autocommit=not read_only)
    except psycopg.Error as e:                  # 🔐 შეტყობინებაში შეიძლება იყოს ჰოსტი — არ იბეჭდება
        sys.exit(f"connection failed ({type(e).__name__}). Check the URL / Render access control.")


def _rows(cur, sql, args=None):
    cur.execute(sql, args)
    return cur.fetchall()


def _plan(cur, sql):
    try:
        return [r[0] for r in _rows(cur, "EXPLAIN " + sql)]
    except Exception as e:                      # noqa: BLE001 — დიაგნოსტიკა გრძელდება
        cur.connection.rollback()
        return [f"(EXPLAIN failed: {type(e).__name__})"]


def diag():
    with _connect() as conn, conn.cursor() as cur:
        print("== server ==")
        print("  ", _rows(cur, "SELECT split_part(version(), ' ', 2)")[0][0], "| db size:",
              _rows(cur, "SELECT pg_size_pretty(pg_database_size(current_database()))")[0][0])
        for k in ("shared_buffers", "work_mem", "maintenance_work_mem", "effective_cache_size", "max_connections",
                  "autovacuum", "random_page_cost"):
            print(f"   {k} = {_rows(cur, 'SHOW ' + k)[0][0]}")
        print("== tables: rows, dead, total/heap/toast size, seq_scan / rows read, idx_scan, analyze, vacuum ==")
        for r in _rows(cur, """
                SELECT s.relname, s.n_live_tup, s.n_dead_tup, pg_size_pretty(pg_total_relation_size(s.relid)),
                       pg_size_pretty(pg_relation_size(s.relid)),
                       pg_size_pretty(coalesce(pg_total_relation_size(c.reltoastrelid), 0)),
                       s.seq_scan, s.seq_tup_read, coalesce(s.idx_scan, 0),
                       greatest(s.last_analyze, s.last_autoanalyze)::timestamp(0), s.n_mod_since_analyze,
                       greatest(s.last_vacuum, s.last_autovacuum)::timestamp(0)
                FROM pg_stat_user_tables s JOIN pg_class c ON c.oid = s.relid
                WHERE s.relname = ANY(%s) ORDER BY 1""", (list(TABLES),)):
            print(f"  {r[0]:13s} rows={r[1]} dead={r[2]} total={r[3]} heap={r[4]} toast={r[5]} "
                  f"seq_scan={r[6]} seq_rows_read={r[7]} idx_scan={r[8]}")
            print(f"  {'':13s} analyzed={r[9]} modified_since_analyze={r[10]} vacuumed={r[11]}")
        hit = _rows(cur, "SELECT round(100.0 * sum(heap_blks_hit) / nullif(sum(heap_blks_hit) + sum(heap_blks_read), 0), 1) "
                         "FROM pg_statio_user_tables")[0][0]
        print(f"  cache hit ratio: {hit}%  (< 95% → ცხრილები მეხსიერებაში არ ეტევა)")
        print("== existing indexes (size, times used) ==")
        have = {}
        for name, tbl, size, used, valid, d in _rows(cur, """
                SELECT i.indexrelname, i.relname, pg_size_pretty(pg_relation_size(i.indexrelid)), i.idx_scan,
                       x.indisvalid, pg_get_indexdef(i.indexrelid)
                FROM pg_stat_user_indexes i JOIN pg_index x ON x.indexrelid = i.indexrelid
                WHERE i.relname = ANY(%s) ORDER BY 2, 1""", (list(TABLES),)):
            have[name] = valid
            cols = d[d.find("("):][:70]
            print(f"  {tbl:13s} {name:34s} {size:>8s} used={used:<8} {'' if valid else 'INVALID '}{cols}")
        print("== connections (this database) ==")
        for st, n, wait in _rows(cur, "SELECT coalesce(state, '?'), count(*), count(*) FILTER (WHERE wait_event_type = 'Lock') "
                                      "FROM pg_stat_activity WHERE datname = current_database() GROUP BY 1 ORDER BY 1"):
            print(f"  {st}: {n} (waiting on a lock: {wait})")
        longest = _rows(cur, "SELECT coalesce(max(extract(epoch FROM now() - query_start)), 0) FROM pg_stat_activity "
                             "WHERE datname = current_database() AND state = 'active' AND pid <> pg_backend_pid()")[0][0]
        print(f"  longest running query now: {float(longest):.1f} s")
        if _rows(cur, "SELECT count(*) FROM pg_extension WHERE extname = 'pg_stat_statements'")[0][0]:
            print("== slowest statements (pg_stat_statements: queryid, kind, calls, mean / total ms, rows) ==")
            # 🔐 Codex Q3 P1: SQL-ის ტექსტი საერთოდ არ იკითხება და არ იბეჭდება (კომენტარში / literal-ში / utility-ში
            #    შეიძლება საიდუმლო იყოს) — მხოლოდ მეტამონაცემი; ბრძანების ტიპი ბაზაშივე, ფიქსირებული სიიდან.
            try:
                for qid, kind, calls, mean, total, rows in _rows(
                        cur, "SELECT queryid, CASE WHEN query ~* '^\\s*select\\s' THEN 'SELECT' "
                             "WHEN query ~* '^\\s*with\\s' THEN 'WITH' WHEN query ~* '^\\s*insert\\s' THEN 'INSERT' "
                             "WHEN query ~* '^\\s*update\\s' THEN 'UPDATE' WHEN query ~* '^\\s*delete\\s' THEN 'DELETE' "
                             "ELSE 'OTHER' END, calls, round(mean_exec_time::numeric, 0), "
                             "round(total_exec_time::numeric, 0), rows FROM pg_stat_statements "
                             "WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                             "ORDER BY total_exec_time DESC LIMIT 10"):
                    kind = kind if kind in SAFE_KINDS else "OTHER"
                    print(f"  queryid={int(qid)} {kind:6s} {mean:>7} ms × {int(calls):<7} total={total} ms "
                          f"rows={int(rows)}")
            except Exception:                   # noqa: BLE001 — უფლება შეიძლება არ იყოს
                conn.rollback()
                print("  (not readable with this role)")
        else:
            print("== pg_stat_statements: not installed (fine) ==")
        ids = {"op": "SELECT operator_id FROM qc_items WHERE operator_id IS NOT NULL LIMIT 1",
               "sv": "SELECT user_id FROM item_people WHERE kind = 'surveyor' AND user_id IS NOT NULL LIMIT 1",
               "mg": "SELECT user_id FROM item_people WHERE kind = 'manager' AND user_id IS NOT NULL LIMIT 1"}
        ids = {k: (_rows(cur, q) or [[0]])[0][0] or 0 for k, q in ids.items()}
        print("== performance indexes: PostgreSQL plan of the query each one is for (EXPLAIN, not executed) ==")
        for name, (table, what, sql) in PLANS.items():
            plan = _plan(cur, sql.format(**ids))
            if name in have:
                verdict = "EXISTS" if have[name] else "INVALID — DROP INDEX CONCURRENTLY, then --apply"
            else:
                seq = any(f"Seq Scan on {table}" in line for line in plan)
                verdict = "NEEDED (full table read)" if seq else "probably not needed (plan already uses an index)"
            print(f"  [{name}] {what}: {verdict}")
            for line in plan[:7]:
                print("       ", line)
        print("== control: new-code queries that need no new index ==")
        for what, sql in CONTROL.items():
            print(f"  {what}")
            for line in _plan(cur, sql.format(**ids))[:7]:
                print("       ", line)
        conn.rollback()


SIZE_TABLES = ("qc_items", "qc_events", "item_people", "dist_pool_items")


def sizes():
    """T-061 (READ-ONLY): რა ქმნის ცხრილის მოცულობას. მხოლოდ კატალოგი და `pg_stats` (ANALYZE-ის ნიმუშის სტატისტიკა:
    avg_width / null_frac) — ცხრილი არ იკითხება, მნიშვნელობები (most_common_vals და სხვ.), id, PII არ იბეჭდება.
    live bytes = n_live_tup × (24 B header + null bitmap + Σ avg_width × (1 − null_frac) + 4 B line pointer) — შეფასება;
    heap − live ≈ ცარიელი ადგილი + padding + გვერდის header. pgstattuple_approx — მხოლოდ თუ extension უკვე არსებობს."""
    with _connect() as conn, conn.cursor() as cur:
        has_pgst = _rows(cur, "SELECT count(*) FROM pg_extension WHERE extname = 'pgstattuple'")[0][0] > 0
        print("== T-061 sizes (catalog + pg_stats only; no table scan, no values) ==")
        for t in SIZE_TABLES:
            meta = _rows(cur, """
                SELECT c.reltuples::bigint, pg_relation_size(c.oid), coalesce(pg_total_relation_size(c.reltoastrelid), 0),
                       pg_indexes_size(c.oid), coalesce(c.reloptions::text, ''),
                       (SELECT count(*) FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attisdropped)
                FROM pg_class c WHERE c.relname = %s AND c.relnamespace = 'public'::regnamespace""", (t,))
            if not meta:
                print(f"  {t}: (no table)")
                continue
            n, heap, toast, idx, opts, dropped = meta[0]
            cols = _rows(cur, """
                SELECT a.attname, s.avg_width, s.null_frac
                FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                LEFT JOIN pg_stats s ON s.schemaname = 'public' AND s.tablename = c.relname AND s.attname = a.attname
                WHERE c.relname = %s AND c.relnamespace = 'public'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum""", (t,))
            per = [(name, (w or 0) * (1 - float(nf or 0)), w, nf) for name, w, nf in cols]
            body = sum(p[1] for p in per)
            row = 24 + (len(cols) + 7) // 8 + body + 4
            live = max(0, n) * row
            mb = lambda b: f"{b / 2**20:.1f} MB"                                  # noqa: E731
            print(f"  {t}: rows≈{max(0, n)} heap={mb(heap)} toast={mb(toast)} indexes={mb(idx)} "
                  f"avg row≈{row:.0f} B live≈{mb(live)} heap−live≈{mb(max(0, heap - live))} "
                  f"({100 * max(0, heap - live) / heap:.0f}% of heap)" if heap else f"  {t}: empty")
            print(f"  {'':13s} dropped columns (space kept until rewrite)={dropped} reloptions={opts or '-'}"
                  + ("" if any(p[2] is not None for p in per) else "  ⚠ no pg_stats (run ANALYZE)"))
            for name, b, w, nf in sorted(per, key=lambda p: -p[1])[:12]:
                if w is None:
                    continue
                share = 100 * b / body if body else 0
                print(f"     {name:28s} avg_width={w:>5} B null={float(nf or 0):4.0%}  ≈{b:7.1f} B/row  {share:4.1f}%")
            if has_pgst and heap:
                try:
                    r = _rows(cur, "SELECT round(approx_free_percent::numeric, 1), round(dead_tuple_percent::numeric, 1) "
                                   "FROM pgstattuple_approx(%s::regclass)", (t,))[0]
                    print(f"  {'':13s} pgstattuple_approx: free={r[0]}% dead={r[1]}%")
                except Exception:               # noqa: BLE001 — უფლება შეიძლება არ იყოს
                    conn.rollback()
        if not has_pgst:
            print("  (pgstattuple not installed — free space is the heap−live estimate above)")
        conn.rollback()


def apply(name):
    if name not in INDEXES:
        sys.exit(f"unknown index; one of: {', '.join(INDEXES)}")
    with _connect(read_only=False, statement_ms=10 * 60 * 1000) as conn, conn.cursor() as cur:
        size = _rows(cur, "SELECT pg_database_size(current_database())")[0][0]
        if size > MAX_DB_BYTES:
            sys.exit(f"database is {size // 2**20} MB — over the safety limit for a 1 GB disk; not creating.")
        found = _rows(cur, "SELECT x.indisvalid FROM pg_class c JOIN pg_index x ON x.indexrelid = c.oid "
                           "WHERE c.relname = %s", (name,))
        if found:
            sys.exit(f"{name}: already exists" + ("" if found[0][0] else " but INVALID — DROP INDEX CONCURRENTLY first"))
        cur.execute("SET maintenance_work_mem = '32MB'")      # 256 MB RAM
        cur.execute("SET lock_timeout = 0")                    # CONCURRENTLY ელოდება ძველ ტრანზაქციებს — არ წყდება
        t = time.time()
        cur.execute(INDEXES[name])
        print(f"{name}: created in {time.time() - t:.1f} s")
        print(f"   size: {_rows(cur, 'SELECT pg_size_pretty(pg_relation_size(%s::regclass))', (name,))[0][0]}")


def analyze():
    with _connect(read_only=False, statement_ms=5 * 60 * 1000) as conn, conn.cursor() as cur:
        for t_ in TABLES:
            t = time.time()
            cur.execute(f"ANALYZE {t_}")
            print(f"ANALYZE {t_}: {time.time() - t:.1f} s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="QC Pilot performance diagnosis (read-only by default)")
    ap.add_argument("--apply", metavar="INDEX", help="create ONE index CONCURRENTLY (owner approval required)")
    ap.add_argument("--analyze", action="store_true", help="ANALYZE the four tables (owner approval required)")
    ap.add_argument("--print-sql", action="store_true", help="print the DDL, no database connection")
    ap.add_argument("--whoami", action="store_true", help="show user / database / host from the URL (no password, "
                                                          "no connection)")
    ap.add_argument("--sizes", action="store_true", help="T-061: what makes the tables big (read-only, catalog and "
                                                         "pg_stats only, no values)")
    a = ap.parse_args()
    if a.whoami:
        describe()
    elif a.sizes:
        sizes()
    elif a.print_sql:
        for ddl in INDEXES.values():
            print(ddl + ";")
    elif a.apply:
        apply(a.apply)
    elif a.analyze:
        analyze()
    else:
        diag()
