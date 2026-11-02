# -*- coding: utf-8 -*-
"""
QC Pilot-ის database-ის იზოლაციის შემოწმება — **მხოლოდ კითხვა** (READ ONLY ტრანზაქცია, მხოლოდ კატალოგი).
უკავშირდება QCP_DATABASE_URL-ით, ანუ იმავე მომხმარებლით, რომლითაც Pilot იმუშავებს.

    $env:QCP_DATABASE_URL    = "<qcp_pilot_app-ის URL — ეკრანზე არ იბეჭდება>"
    $env:QCP_DATABASE_EXPECT = "qcp_pilot"
    python scripts\\pg_check_qc_db.py                  # ახალი database და role
    python scripts\\pg_check_qc_db.py --probe-other    # + სხვა database-ებზე წვდომა (თუ CONNECT აქვს)

ახალი database: სწორი database/მომხმარებელი; არა superuser / createdb / createrole / replication / bypassrls;
კავშირების ლიმიტი; PUBLIC-ს უფლება არ აქვს; სხვისი ობიექტი არ არის; role არცერთი role-ის წევრი არ არის
და მისი უფლებების გამოყენება (SET/INHERIT) არავის შეუძლია.
--probe-other: სხვა database-ში (preqc, hotel_pp…) იმავე მომხმარებლით, READ ONLY — ცხრილის/სვეტის/
sequence-ის რომელიმე უფლება, schema-ში ან database-ში შექმნა, SECURITY DEFINER ფუნქციის გამოძახება.
მონაცემი არ იკითხება — მხოლოდ has_*_privilege() კატალოგზე.
გასვლის კოდი: 0 — PASS, 1 — PASS გაფრთხილებით, 2 — FAIL.
"""
import argparse
import os
import sys

CHECKS = {
    "who": "SELECT current_database(), current_user",
    "attrs": "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolconnlimit "
             "FROM pg_roles WHERE rolname = current_user",
    "public_acl": "SELECT has_database_privilege('public', current_database(), 'CONNECT') "
                  "OR has_database_privilege('public', current_database(), 'CREATE') "
                  "OR has_database_privilege('public', current_database(), 'TEMP')",
    "foreign_objects": "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%' "
                       "AND c.relowner <> (SELECT oid FROM pg_roles WHERE rolname = current_user)",
    "own_tables": "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'",
    "other_dbs": "SELECT datname, has_database_privilege(current_user, datname, 'CONNECT') FROM pg_database "
                 "WHERE NOT datistemplate AND datname <> current_database() ORDER BY 1",
    "member_of": "SELECT r.rolname FROM pg_auth_members a JOIN pg_roles r ON r.oid = a.roleid "
                 "WHERE a.member = (SELECT oid FROM pg_roles WHERE rolname = current_user) ORDER BY 1",
    "members": "SELECT m.rolname, a.admin_option, a.inherit_option, a.set_option FROM pg_auth_members a "
               "JOIN pg_roles m ON m.oid = a.member "
               "WHERE a.roleid = (SELECT oid FROM pg_roles WHERE rolname = current_user) ORDER BY 1",
    "version": "SHOW server_version_num",
}
LIST_KEYS = ("other_dbs", "member_of", "members")

_USER_NS = "n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%'"
# PostgreSQL WHERE-ის პირობებს რიგით არ ამოწმებს — has_*_privilege() მხოლოდ CASE-ში, შესაბამის ტიპზე
PROBE = {
    "tables": "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
              f"WHERE {_USER_NS} AND CASE WHEN c.relkind IN ('r', 'p', 'v', 'm', 'f') THEN "
              "has_table_privilege(c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') "
              "OR has_any_column_privilege(c.oid, 'SELECT,INSERT,UPDATE,REFERENCES') ELSE false END",
    "sequences": "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                 f"WHERE {_USER_NS} AND CASE WHEN c.relkind = 'S' THEN "
                 "has_sequence_privilege(c.oid, 'USAGE,SELECT,UPDATE') ELSE false END",
    "schema_create": "SELECT count(*) FROM pg_namespace n "
                     f"WHERE {_USER_NS} AND has_schema_privilege(n.oid, 'CREATE')",
    "db_create": "SELECT has_database_privilege(current_database(), 'CREATE')",
    "secdef_exec": "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                   f"WHERE {_USER_NS} AND p.prosecdef AND has_function_privilege(p.oid, 'EXECUTE')",
    "temp": "SELECT has_database_privilege(current_database(), 'TEMP')",
}


def evaluate(r: dict, expect: str) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    db, user = r["who"]
    if db != expect:
        errors.append("connected to a different database than QCP_DATABASE_EXPECT")
    names = ("superuser", "createdb", "createrole", "replication", "bypassrls")
    errors += [f"role has {n}" for n, v in zip(names, r["attrs"][:5]) if v]
    if r["attrs"][5] == -1 or r["attrs"][5] > 20:
        warnings.append("role has no small connection limit")
    if r["public_acl"]:
        errors.append("PUBLIC can still connect to / create in this database")
    if r["foreign_objects"]:
        errors.append("objects owned by other roles exist in this database")
    errors += [f"role is a member of {name}" for name in r.get("member_of", [])]
    for member, admin, inherit, set_ in r.get("members", []):
        if inherit or set_:
            errors.append(f"{member} can use this role's privileges (SET/INHERIT)")
        elif admin:
            warnings.append(f"{member} administers this role (PostgreSQL 16 creator ADMIN — no data access)")
    reach = [name for name, ok in r["other_dbs"] if ok]
    if reach:
        warnings.append("role may CONNECT to other databases (PostgreSQL default via PUBLIC): " + ", ".join(reach))
    if int(r["version"]) < 160000:
        warnings.append("PostgreSQL older than 16")
    return errors, warnings


def evaluate_other(name: str, r: dict) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    if r["tables"]:
        errors.append(f"{name}: role has privileges on {r['tables']} table(s)/view(s)")
    if r["sequences"]:
        errors.append(f"{name}: role has privileges on {r['sequences']} sequence(s)")
    if r["schema_create"]:
        errors.append(f"{name}: role can CREATE in {r['schema_create']} schema(s)")
    if r["db_create"]:
        errors.append(f"{name}: role can create schemas in the database")
    if r["secdef_exec"]:
        errors.append(f"{name}: role can execute {r['secdef_exec']} SECURITY DEFINER function(s)")
    if r["temp"]:
        warnings.append(f"{name}: role may create TEMP tables (PostgreSQL default; session-only, no access to data)")
    return errors, warnings


def _plain(url: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url.split("://", 1)[1]
    return url


def _query(conn, queries: dict, list_keys=()) -> dict:
    conn.read_only = True
    cur = conn.cursor()
    out = {}
    for key, sql in queries.items():
        rows = cur.execute(sql).fetchall()
        out[key] = rows if key in list_keys else (rows[0] if len(rows[0]) > 1 else rows[0][0])
    conn.rollback()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only isolation check for the QC Pilot database")
    ap.add_argument("--probe-other", action="store_true",
                    help="also connect read-only to other databases the role can CONNECT to")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    url, expect = os.environ.get("QCP_DATABASE_URL", "").strip(), os.environ.get("QCP_DATABASE_EXPECT", "").strip()
    if not url or not expect:
        raise SystemExit("QCP_DATABASE_URL and QCP_DATABASE_EXPECT are required")
    if os.environ.get("CLAUDECODE") == "1" or os.environ.get("QCP_AGENT") == "1":
        from sqlalchemy.engine import make_url
        if make_url(url).host not in ("localhost", "127.0.0.1", "::1"):
            raise SystemExit("AI agent mode: only a local PostgreSQL server is allowed")
    import psycopg
    url = _plain(url)
    with psycopg.connect(url, application_name="qcp-pilot-check", connect_timeout=15) as conn:
        r = _query(conn, CHECKS, LIST_KEYS)
        r["member_of"] = [x[0] for x in r["member_of"]]
    errors, warnings = evaluate(r, expect)
    print(f"  database: {r['who'][0]} · მომხმარებელი: {r['who'][1]} · ცხრილები public-ში: {r['own_tables']}")
    if a.probe_other:
        for name, ok in r["other_dbs"]:
            if not ok:
                print(f"  {name}: CONNECT არ აქვს ✓")
                continue
            with psycopg.connect(url, dbname=name, application_name="qcp-pilot-check", connect_timeout=15) as other:
                e, w = evaluate_other(name, _query(other, PROBE))
            errors += e
            warnings += w
            if not e:
                print(f"  {name}: მონაცემზე წვდომა არ აქვს ✓")
    for w in warnings:
        print("  ⚠ " + w)
    for e in errors:
        print("  ✗ " + e)
    print("  FAIL" if errors else ("  PASS (გაფრთხილებით)" if warnings else "  PASS"))
    return 2 if errors else (1 if warnings else 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 — შეცდომა PASS-ად არ უნდა ჩაითვალოს (exit 1 = გაფრთხილება)
        print(f"  FAIL — შემოწმება ვერ დასრულდა: {type(e).__name__}: {e}")
        sys.exit(2)
