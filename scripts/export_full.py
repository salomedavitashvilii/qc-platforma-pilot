# -*- coding: utf-8 -*-
"""
T-065: ბაზის სრული ექსპორტი IT-სთვის (Oracle-ზე გადასატანად) — **READ-ONLY**, ვერსია-ნეიტრალური პაკეტი.

    python -I scripts\\export_full.py --whoami                          # user / database / host (კავშირის გარეშე)
    python -I scripts\\export_full.py --out D:\\qcp-export-20261202      # 🔐 სრული ექსპორტი (PII!) — მხოლოდ ავტორიზაციით
    python -I scripts\\export_full.py --schema-only --out D:\\qcp-schema  # მხოლოდ სტრუქტურა (PII-ის გარეშე)
    python -I scripts\\export_full.py --oracle-from <schema.json> --out <dir>   # Oracle DDL + SQL*Loader (ოფლაინ)

კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL [+ QCP_PERF_DB_HOST]); ბაზა უნდა იყოს qcp_pilot.
სრული ექსპორტი — ერთი `REPEATABLE READ READ ONLY` ტრანზაქცია (თანმიმდევრული snapshot; ჩაწერა შეუძლებელია).

პაკეტი (`--out`, ახალი ან ცარიელი საქაღალდე; Y:\\, რეპო და OneDrive — უარი):
  data/<ცხრილი>.csv   UTF-8 (BOM-ის გარეშე), header, RFC 4180 ციტირება (`"`; ველში `"` → `""`), ხაზის დასასრული LF.
                      NULL = ცარიელი, **ბრჭყალების გარეშე** ველი; ცარიელი სტრიქონი = `""`.
                      timestamp (ზონის გარეშე) → `YYYY-MM-DDTHH:MM:SS.ffffff` — ბაზაში შენახული მნიშვნელობა უცვლელად
                      (აპლიკაცია წერს სერვერის საათით; Render — UTC); timestamptz → UTC, `…Z`; date → `YYYY-MM-DD`;
                      boolean → 0 / 1; JSON → ტექსტი (JSON სტრიქონი); სხვა — PostgreSQL-ის ტექსტური ფორმა.
  schema.json         ავტორიტეტული სტრუქტურა კატალოგიდან: ცხრილები, სვეტები, ტიპები, PK / FK / UNIQUE / CHECK,
                      ინდექსები (perf ინდექსების ჩათვლით). მონაცემი / PII — არა.
  manifest.json       ცხრილი → სტრიქონები, sha256, სვეტები (+ ტექსტის მაქს. სიგრძე / ცარიელი სტრიქონების რაოდენობა —
                      Oracle-ის ტიპებისთვის), snapshot-ის დრო (UTC), ბაზა, სერვერის ვერსია, კოდის SHA, ფორმატის წესები.
  oracle/ddl.sql      Oracle 19c-თავსებადი DDL (ცხრილები → ჩატვირთვის შემდეგ PK/UNIQUE/FK/ინდექსები → IDENTITY).
  oracle/ctl/*.ctl    SQL*Loader-ის control ფაილი თითო ცხრილზე.
🔐 კონსოლში მხოლოდ ცხრილის სახელი და რაოდენობა — მონაცემი, PII, URL / პაროლი არ იბეჭდება.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

FORMAT = {
    "encoding": "UTF-8 (no BOM)", "delimiter": ",", "quote": '"', "escape": 'doubled quote ("")', "header": True,
    "line_end": "LF", "null": "empty unquoted field", "empty_string": 'quoted empty field ("")',
    "timestamp": "YYYY-MM-DDTHH:MM:SS.ffffff (stored value, no zone; app writes server time — Render: UTC)",
    "timestamptz": "UTC, YYYY-MM-DDTHH:MM:SS.ffffffZ", "date": "YYYY-MM-DD", "boolean": "0 / 1",
    "json": "JSON text", "other": "PostgreSQL text representation",
}
TEXT_TYPES = ("varchar", "text", "bpchar")


# ── საქაღალდის დაცვა ─────────────────────────────────────────────────────────────────────────────────
def check_out(raw) -> Path:
    """--out: ახალი ან ცარიელი საქაღალდე. 🔐 უარი: Y:\\ (საერთო ფაილ-სერვერი), რეპოს შიგნით, OneDrive."""
    if not raw:
        raise SystemExit("STOP: --out სავალდებულოა.")
    p = Path(raw).expanduser().resolve()
    s = str(p).replace("\\", "/").lower()
    if s.startswith(("y:", "//", "/y/")):
        raise SystemExit("STOP: --out არ შეიძლება იყოს Y:\\-ზე ან ქსელურ საქაღალდეში.")
    if p == REPO or REPO in p.parents:
        raise SystemExit("STOP: --out არ შეიძლება იყოს რეპოს შიგნით.")
    od = [os.environ.get(k) for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")]
    if "onedrive" in s or any(o and (p == Path(o).resolve() or Path(o).resolve() in p.parents) for o in od):
        raise SystemExit("STOP: --out არ შეიძლება იყოს OneDrive-ში.")
    if p.exists() and (not p.is_dir() or any(p.iterdir())):
        raise SystemExit("STOP: --out უნდა იყოს ახალი ან ცარიელი საქაღალდე.")
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── კატალოგი → schema.json ───────────────────────────────────────────────────────────────────────────
def read_schema(cur) -> dict:
    cur.execute("SELECT current_database(), current_schema(), current_setting('server_version')")
    db, sch, ver = cur.fetchone()
    cur.execute("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p') ORDER BY 1")
    tables = {r[0]: {"columns": [], "constraints": [], "indexes": []} for r in cur.fetchall()}
    cur.execute("SELECT table_name, column_name, data_type, udt_name, character_maximum_length, numeric_precision, "
                "numeric_scale, is_nullable, column_default, is_identity FROM information_schema.columns "
                "WHERE table_schema = current_schema() ORDER BY table_name, ordinal_position")
    for t, c, dtp, udt, clen, prec, scale, nul, default, ident in cur.fetchall():
        if t in tables:
            tables[t]["columns"].append({
                "name": c, "data_type": dtp, "udt": udt, "length": clen, "precision": prec, "scale": scale,
                "nullable": nul == "YES", "default": default,
                "identity": ident == "YES" or bool(default and str(default).startswith("nextval("))})
    cur.execute("""
        SELECT cl.relname, con.conname, con.contype, pg_get_constraintdef(con.oid),
               ARRAY(SELECT a.attname::text FROM unnest(con.conkey) WITH ORDINALITY k(n, o)
                     JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.n ORDER BY k.o),
               fcl.relname,
               ARRAY(SELECT a.attname::text FROM unnest(con.confkey) WITH ORDINALITY k(n, o)
                     JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.n ORDER BY k.o),
               con.confdeltype
        FROM pg_constraint con JOIN pg_class cl ON cl.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace LEFT JOIN pg_class fcl ON fcl.oid = con.confrelid
        WHERE n.nspname = current_schema() AND con.contype IN ('p', 'u', 'f', 'c') ORDER BY 1, 2""")
    kinds = {"p": "primary_key", "u": "unique", "f": "foreign_key", "c": "check"}
    for t, name, kind, definition, cols, ftable, fcols, ondel in cur.fetchall():
        if t in tables:
            c = {"name": name, "type": kinds[kind], "columns": list(cols or []), "definition": definition}
            if kind == "f":
                c.update({"ref_table": ftable, "ref_columns": list(fcols or []),
                          "on_delete": {"c": "CASCADE", "n": "SET NULL", "d": "SET DEFAULT"}.get(ondel)})
            tables[t]["constraints"].append(c)
    cur.execute("""
        SELECT t.relname, i.relname, ix.indisunique, ix.indisprimary, pg_get_indexdef(ix.indexrelid),
               pg_get_expr(ix.indpred, ix.indrelid),
               ARRAY(SELECT CASE WHEN k.n = 0 THEN NULL ELSE a.attname::text END
                     FROM unnest(ix.indkey::int2[]) WITH ORDINALITY k(n, o)
                     LEFT JOIN pg_attribute a ON a.attrelid = ix.indrelid AND a.attnum = k.n ORDER BY k.o),
               EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = ix.indexrelid AND c.contype IN ('p','u'))
        FROM pg_index ix JOIN pg_class i ON i.oid = ix.indexrelid JOIN pg_class t ON t.oid = ix.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = current_schema() ORDER BY 1, 2""")
    for t, name, uniq, prim, definition, pred, cols, by_con in cur.fetchall():
        if t in tables:
            tables[t]["indexes"].append({"name": name, "unique": uniq, "primary": prim, "definition": definition,
                                         "predicate": pred, "columns": list(cols or []), "constraint": by_con})
    return {"database": db, "schema": sch, "server_version": ver, "tables": tables}


# ── მონაცემი → CSV ───────────────────────────────────────────────────────────────────────────────────
def _select(table, cols):
    from psycopg import sql
    parts = []
    for c in cols:
        i = sql.Identifier(c["name"])
        u = c["udt"]
        if u == "bool":
            e = sql.SQL("CASE WHEN {0} THEN 1 WHEN NOT {0} THEN 0 END").format(i)
        elif u == "timestamp":
            e = sql.SQL("""to_char({0}, 'YYYY-MM-DD"T"HH24:MI:SS.US')""").format(i)
        elif u == "timestamptz":
            e = sql.SQL("""to_char({0} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')""").format(i)
        elif u == "date":
            e = sql.SQL("to_char({0}, 'YYYY-MM-DD')").format(i)
        elif u in ("json", "jsonb"):
            e = sql.SQL("{0}::text").format(i)
        else:
            e = i
        parts.append(sql.SQL("{} AS {}").format(e, i))
    return sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(parts), sql.Identifier(table))


def _text_stats(cur, table, cols):
    """Oracle-ის ტიპებისთვის (მონაცემის გარეშე): ტექსტის მაქს. სიგრძე (სიმბოლოებით) და ცარიელი სტრიქონების რაოდენობა."""
    from psycopg import sql
    txt = [c for c in cols if c["udt"] in TEXT_TYPES + ("json", "jsonb")]
    if not txt:
        return {}
    exprs = []
    for c in txt:
        i = sql.Identifier(c["name"])
        cast = sql.SQL("{}::text").format(i) if c["udt"] in ("json", "jsonb") else i
        exprs.append(sql.SQL("max(char_length({}))").format(cast))
        exprs.append(sql.SQL("count(*) FILTER (WHERE {} = '')").format(cast))
    cur.execute(sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(exprs), sql.Identifier(table)))
    row = cur.fetchone()
    return {c["name"]: {"max_len": row[2 * k] or 0, "empty_strings": row[2 * k + 1] or 0} for k, c in enumerate(txt)}


def code_sha():
    v = os.environ.get("QCP_CODE_SHA", "").strip()
    if v:
        return v
    try:
        return subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except Exception:                                    # noqa: BLE001 — git არ არის: SHA ხელით (QCP_CODE_SHA)
        return None


def export_data(conn, out: Path, exclude=(), log=print) -> dict:
    """სრული ექსპორტი ერთ REPEATABLE READ READ ONLY ტრანზაქციაში. აბრუნებს manifest-ს. conn — autocommit=False."""
    from psycopg import sql
    conn.rollback()
    cur = conn.cursor()
    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    cur.execute("SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"')")
    snapshot = cur.fetchone()[0]
    schema = read_schema(cur)
    (out / "data").mkdir(exist_ok=True)
    tables = {}
    for t, meta in schema["tables"].items():
        if t in exclude:
            log(f"{t}: გამოტოვებულია (--exclude)")
            continue
        cols = meta["columns"]
        cur.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t)))
        n = cur.fetchone()[0]
        h = hashlib.sha256()
        path = out / "data" / f"{t}.csv"
        with open(path, "wb") as f, cur.copy(sql.SQL("COPY ({}) TO STDOUT WITH (FORMAT csv, HEADER true, "
                                                     "ENCODING 'UTF8')").format(_select(t, cols))) as cp:
            for chunk in cp:
                b = bytes(chunk)
                f.write(b)
                h.update(b)
        stats = _text_stats(cur, t, cols)
        tables[t] = {"file": f"data/{t}.csv", "rows": n, "sha256": h.hexdigest(),
                     "columns": [{"name": c["name"], "type": c["udt"], "nullable": c["nullable"],
                                  **stats.get(c["name"], {})} for c in cols]}
        log(f"{t}: {n}")
    conn.rollback()                                                  # READ ONLY — არაფერი შეცვლილა
    manifest = {"created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                "snapshot_utc": snapshot, "database": schema["database"], "schema": schema["schema"],
                "server_version": schema["server_version"], "code_sha": code_sha(), "format": FORMAT,
                "excluded": sorted(exclude), "tables": tables}
    (out / "schema.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    write_oracle(schema, out, manifest)
    return manifest


def export_schema(conn, out: Path) -> dict:
    conn.rollback()
    cur = conn.cursor()
    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    schema = read_schema(cur)
    conn.rollback()
    (out / "schema.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    write_oracle(schema, out)
    return schema


# ── Oracle 19c DDL + SQL*Loader ─────────────────────────────────────────────────────────────────────
VARCHAR_MAX = 1333          # VARCHAR2(n CHAR) ≤ 4000 ბაიტი AL32UTF8-ში (ქართული — 3 ბაიტი სიმბოლოზე)
INDEXED_TEXT = 1000         # PK / UNIQUE / ინდექსში მონაწილე text (Oracle-ში CLOB ინდექსირდება არა)


def q(name):
    return '"' + name.upper().replace('"', '') + '"'


def ora_type(c, keyed=False, stats=None):
    """(Oracle ტიპი, შენიშვნა | None). keyed — სვეტი PK / UNIQUE / ინდექსშია."""
    u, n = c["udt"], c.get("length")
    mx = (stats or {}).get("max_len")
    if u == "int2":
        return "NUMBER(5)", None
    if u == "int4":
        return "NUMBER(10)", None
    if u == "int8":
        return "NUMBER(19)", None
    if u == "numeric":
        return (f"NUMBER({c['precision']},{c['scale'] or 0})" if c.get("precision") else "NUMBER"), None
    if u == "float4":
        return "BINARY_FLOAT", None
    if u == "float8":
        return "BINARY_DOUBLE", None
    if u == "bool":
        return "NUMBER(1)", None
    if u in ("varchar", "bpchar"):
        if n and n <= VARCHAR_MAX:
            return f"VARCHAR2({n} CHAR)", None
        if keyed:
            return f"VARCHAR2({VARCHAR_MAX} CHAR)", f"PG {u}({n}) ინდექსირებულია — Oracle-ში ≤ {VARCHAR_MAX} სიმბოლო"
        return "CLOB", f"PG {u}({n})"
    if u == "text":
        if not keyed:
            return "CLOB", None
        size = max(INDEXED_TEXT, mx or 0)
        if size > VARCHAR_MAX:
            return "CLOB", f"PG text ინდექსირებულია, მაგრამ მაქს. სიგრძე {mx} > {VARCHAR_MAX} — ინდექსი ხელით"
        return f"VARCHAR2({size} CHAR)", "PG text, ინდექსირებულია" + (f"; მაქს. სიგრძე ექსპორტში: {mx}" if mx else "")
    if u in ("json", "jsonb"):
        return "CLOB", "JSON (21c+: JSON ტიპი)"
    if u == "timestamp":
        return "TIMESTAMP(6)", None
    if u == "timestamptz":
        return "TIMESTAMP(6) WITH TIME ZONE", None
    if u == "date":
        return "DATE", None
    if u == "bytea":
        return "BLOB", None
    if u == "uuid":
        return "VARCHAR2(36 CHAR)", None
    return "CLOB", f"PG ტიპი {u} — ხელით შესამოწმებელი"


def oracle_ddl(schema, manifest=None) -> str:
    stats = {t: {c["name"]: c for c in m["columns"]} for t, m in ((manifest or {}).get("tables") or {}).items()}
    used = set()

    def cname(name):
        base, k = name.upper()[:120], 1
        while base in used:
            k += 1
            base = f"{name.upper()[:115]}_{k}"
        used.add(base)
        return q(base)

    out = ["-- QC პლატფორმა — Oracle DDL (19c-თავსებადი, უმცირესი საერთო). გენერირებულია scripts/export_full.py-ით.",
           f"-- წყარო: PostgreSQL {schema.get('server_version')} / {schema.get('database')}.{schema.get('schema')}",
           "-- რიგი: 1) ცხრილები → 2) SQL*Loader (oracle/ctl) → 3) PK / UNIQUE / FK / ინდექსები → 4) IDENTITY-ის გაგრძელება.",
           "-- შენიშვნები: Oracle-ში ცარიელი სტრიქონი = NULL ('' ≡ NULL) — CSV-ის \"\" ჩაიტვირთება NULL-ად.",
           "-- 21c/23ai: JSON → ნატიური JSON ტიპი, BOOLEAN (23ai) → ნატიური BOOLEAN — მხოლოდ რეკომენდაცია.",
           "-- PG-ის DEFAULT-ები (now(), …) არ გადმოდის — მნიშვნელობებს აპლიკაცია წერს.", ""]
    post, idx, ident = [], [], []
    for t, m in schema["tables"].items():
        keyed = set()
        for c in m["constraints"]:
            if c["type"] in ("primary_key", "unique"):
                keyed |= set(c["columns"])
        for i in m["indexes"]:
            keyed |= {x for x in i["columns"] if x}
        cols = []
        for c in m["columns"]:
            st = stats.get(t, {}).get(c["name"], {})
            typ, note = ora_type(c, c["name"] in keyed, st)
            line = f"  {q(c['name'])} {typ}"
            if c["identity"] and c["udt"] in ("int2", "int4", "int8"):
                line += " GENERATED BY DEFAULT ON NULL AS IDENTITY"
                ident.append(f"ALTER TABLE {q(t)} MODIFY ({q(c['name'])} GENERATED BY DEFAULT ON NULL AS IDENTITY "
                             f"(START WITH LIMIT VALUE));")
            nullable = c["nullable"]
            if not nullable and st.get("empty_strings"):
                nullable = True
                note = (note + "; " if note else "") + f"NOT NULL მოხსნილია — {st['empty_strings']} ცარიელი სტრიქონი"
            if not nullable:
                line += " NOT NULL"
            if c["udt"] == "bool":
                line += f" CHECK ({q(c['name'])} IN (0, 1))"
            if c["udt"] in ("json", "jsonb"):
                line += f" CHECK ({q(c['name'])} IS JSON)"
            cols.append((line, note))
        body = ",\n".join(ln for ln, _nt in cols)
        notes = [f"  -- {q(c['name'])}: {nt}" for c, (ln, nt) in zip(m["columns"], cols) if nt]
        out.append(f"CREATE TABLE {q(t)} (\n{body}\n);")
        out.extend(notes)
        out.append("")
        idx_cols = set()
        for c in m["constraints"]:
            if c["type"] == "primary_key":
                post.append(f"ALTER TABLE {q(t)} ADD CONSTRAINT {cname(c['name'])} PRIMARY KEY "
                            f"({', '.join(q(x) for x in c['columns'])});")
                idx_cols.add(tuple(c["columns"]))
            elif c["type"] == "unique":
                post.append(f"ALTER TABLE {q(t)} ADD CONSTRAINT {cname(c['name'])} UNIQUE "
                            f"({', '.join(q(x) for x in c['columns'])});")
                idx_cols.add(tuple(c["columns"]))
            elif c["type"] == "foreign_key":
                od = f" ON DELETE {c['on_delete']}" if c.get("on_delete") in ("CASCADE", "SET NULL") else ""
                post.append(f"ALTER TABLE {q(t)} ADD CONSTRAINT {cname(c['name'])} FOREIGN KEY "
                            f"({', '.join(q(x) for x in c['columns'])}) REFERENCES {q(c['ref_table'])} "
                            f"({', '.join(q(x) for x in c['ref_columns'])}){od};")
            elif c["type"] == "check":
                post.append(f"-- CHECK {t}.{c['name']} (PG, ხელით გადასათარგმნი): {c['definition']}")
        for i in m["indexes"]:
            if i["primary"] or i["constraint"]:
                continue
            simple = (all(i["columns"]) and not i["predicate"] and " USING btree " in i["definition"]
                      and "_ops" not in i["definition"] and " DESC" not in i["definition"])
            key = tuple(i["columns"])
            if not simple:
                idx.append(f"-- INDEX {i['name']} (PG, ხელით გადასათარგმნი — ნაწილობრივი / გამოსახულება / opclass): "
                           f"{i['definition']}" + (f" WHERE {i['predicate']}" if i["predicate"] else ""))
            elif key in idx_cols:
                idx.append(f"-- INDEX {i['name']}: იგივე სვეტები უკვე PK / UNIQUE-შია — გამოტოვებულია")
            else:
                idx_cols.add(key)
                idx.append(f"CREATE {'UNIQUE ' if i['unique'] else ''}INDEX {cname(i['name'])} ON {q(t)} "
                           f"({', '.join(q(x) for x in i['columns'])});")
    out += ["-- ── 3. ჩატვირთვის შემდეგ: PK / UNIQUE / FK / CHECK ──"] + post + [""]
    out += ["-- ── 3ბ. ინდექსები ──"] + idx + [""]
    out += ["-- ── 4. IDENTITY — მომდევნო მნიშვნელობა ჩატვირთულ მაქსიმუმზე მეტი ──"] + ident + [""]
    return "\n".join(out)


def sqlldr_ctl(table, meta, manifest=None) -> str:
    stats = {c["name"]: c for c in (((manifest or {}).get("tables") or {}).get(table) or {}).get("columns", [])}
    fields = []
    for c in meta["columns"]:
        u = c["udt"]
        typ, _ = ora_type(c, False, stats.get(c["name"]))
        if u == "timestamp":
            spec = 'TIMESTAMP "YYYY-MM-DD\\"T\\"HH24:MI:SS.FF6"'
        elif u == "timestamptz":
            spec = 'TIMESTAMP WITH TIME ZONE "YYYY-MM-DD\\"T\\"HH24:MI:SS.FF6\\"Z\\""'
        elif u == "date":
            spec = 'DATE "YYYY-MM-DD"'
        elif typ.startswith("VARCHAR2("):
            spec = f"CHAR({typ[9:].split()[0]})"
        elif typ in ("CLOB", "BLOB"):
            spec = "CHAR(1000000)"
        else:
            spec = "CHAR(64)"
        fields.append(f"  {q(c['name'])} {spec}")
    return "\n".join([
        f"-- {table}.ctl — SQL*Loader (Oracle 12.2+ / 19c). გაშვება: sqlldr userid=<user>@<db> control={table}.ctl",
        "-- CSV: data/<ცხრილი>.csv (UTF-8, header, RFC 4180). NULL / \"\" — ორივე NULL (Oracle-ის წესი).",
        "OPTIONS (SKIP=1, ERRORS=0, ROWS=64, READSIZE=20971520, BINDSIZE=20971520)",
        "LOAD DATA",
        "CHARACTERSET AL32UTF8",
        "LENGTH SEMANTICS CHAR",
        f"INFILE '../../data/{table}.csv' \"STR '\\n'\"",
        "APPEND",
        f"INTO TABLE {q(table)}",
        "FIELDS CSV WITH EMBEDDED TERMINATED BY ',' OPTIONALLY ENCLOSED BY '\"'",
        "TRAILING NULLCOLS",
        "(",
        ",\n".join(fields),
        ")", ""])


def write_oracle(schema, out: Path, manifest=None):
    (out / "oracle" / "ctl").mkdir(parents=True, exist_ok=True)
    (out / "oracle" / "ddl.sql").write_text(oracle_ddl(schema, manifest), encoding="utf-8")
    for t, m in schema["tables"].items():
        if manifest is not None and t not in manifest.get("tables", {}):
            continue
        (out / "oracle" / "ctl" / f"{t}.ctl").write_text(sqlldr_ctl(t, m, manifest), encoding="utf-8")


# ── CLI ───────────────────────────────────────────────────────────────────────────────────────────────
def _connect():
    import perf_indexes as P
    conn = P._connect(read_only=True, statement_ms=3600000)
    conn.autocommit = False
    cur = conn.cursor()
    cur.execute("SELECT current_database()")
    if cur.fetchone()[0] != "qcp_pilot":
        conn.close()
        raise SystemExit("STOP: ბაზა არ არის qcp_pilot")
    conn.rollback()
    return conn


def main(argv=None):
    ap = argparse.ArgumentParser(description="QC Pilot full READ-ONLY export for IT (Oracle-neutral package)")
    ap.add_argument("--out", help="new or empty folder (not Y:, not the repo, not OneDrive)")
    ap.add_argument("--schema-only", action="store_true", help="catalog only → schema.json + Oracle DDL (no data)")
    ap.add_argument("--oracle-from", metavar="SCHEMA_JSON", help="offline: schema.json → oracle/ddl.sql + ctl")
    ap.add_argument("--exclude", action="append", default=[], metavar="TABLE", help="skip a table (repeatable)")
    ap.add_argument("--whoami", action="store_true", help="user / database / host from the URL (no connection)")
    a = ap.parse_args(argv)
    if a.whoami:
        import perf_indexes as P
        P.describe()
        return
    out = check_out(a.out)
    if a.oracle_from:
        schema = json.loads(Path(a.oracle_from).read_text(encoding="utf-8"))
        mpath = Path(a.oracle_from).with_name("manifest.json")
        write_oracle(schema, out, json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else None)
        print(f"Oracle DDL: {len(schema['tables'])} ცხრილი → {out / 'oracle'}")
        return
    conn = _connect()
    try:
        if a.schema_only:
            schema = export_schema(conn, out)
            print(f"schema.json: {len(schema['tables'])} ცხრილი (მონაცემის გარეშე)")
        else:
            m = export_data(conn, out, set(a.exclude))
            print(f"დასრულდა: {len(m['tables'])} ცხრილი, {sum(t['rows'] for t in m['tables'].values())} სტრიქონი; "
                  f"snapshot {m['snapshot_utc']}; manifest.json")
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
