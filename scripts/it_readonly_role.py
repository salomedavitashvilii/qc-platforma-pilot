# -*- coding: utf-8 -*-
"""
T-065r: IT-ის **read-only** მომხმარებელი Production PostgreSQL-ზე (`it_readonly`). მხოლოდ კითხვის უფლება.

    python -I scripts\\it_readonly_role.py --whoami     # user / database / host (კავშირის გარეშე)
    python -I scripts\\it_readonly_role.py --check      # READ-ONLY: შეგვიძლია თუ არა შექმნა; არსებობს თუ არა it_readonly
    python -I scripts\\it_readonly_role.py --create     # 🔐 ავტორიზაციით: პაროლს სალომე შეიყვანს (Read-Host, ≥ 20)
    python -I scripts\\it_readonly_role.py --revoke     # 🔐 გაუქმება: სესიები → უფლებები → DROP ROLE

კავშირი — perf_indexes.py-ის წესით (QCP_PERF_DB_URL [+ QCP_PERF_DB_HOST]); ბაზა უნდა იყოს qcp_pilot.
IT-ის პაროლი: `QCP_IT_RO_PASSWORD` გარემოს ცვლადიდან (PowerShell: Read-Host -AsSecureString) — სკრიპტი პაროლს არ
აგენერირებს, არ ბეჭდავს, არ ლოგავს. სერვერზე **ღია პაროლი არ იგზავნება**: იგზავნება SCRAM-SHA-256 verifier
(კლიენტზე გამოთვლილი), ამიტომ სერვერის ლოგში (log_statement) პაროლი ვერ მოხვდება.

it_readonly (idempotent — მეორე გაშვება იგივე მდგომარეობას ტოვებს, პაროლს ანახლებს):
  LOGIN, CONNECTION LIMIT 3, NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  ALTER ROLE … SET default_transaction_read_only = on, statement_timeout = 10min, idle_in_transaction = 5min;
  GRANT CONNECT (ბაზა), USAGE (schema), SELECT ON ALL TABLES / SEQUENCES; ALTER DEFAULT PRIVILEGES FOR ROLE <ცხრილების
  მფლობელი> … GRANT SELECT (ახალი ცხრილებიც). INSERT / UPDATE / DELETE / TRUNCATE / CREATE — **არა**.
  🔐 დაცვის საფუძველი — უფლებების არქონა: default_transaction_read_only მომხმარებელს შეუძლია თავად გამორთოს
  (`SET … = off` / `BEGIN READ WRITE`), მაგრამ ჩაწერის უფლება მაინც არ აქვს.
"""
import argparse
import base64
import hashlib
import hmac
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROLE = "it_readonly"
MIN_PASSWORD = 20
CONN_LIMIT = 3
SETTINGS = (("default_transaction_read_only", "on"), ("statement_timeout", "10min"),
            ("idle_in_transaction_session_timeout", "5min"))


def scram_verifier(password: str, iterations: int = 4096, salt: bytes | None = None) -> str:
    """PostgreSQL-ის SCRAM-SHA-256 verifier (RFC 5802 / 7677) — სერვერი მას პირდაპირ ინახავს, ღია პაროლი არ მიდის."""
    salt = salt or os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def check(cur, schema="public", role=ROLE) -> dict:
    """READ-ONLY: მიმდინარე როლის უფლებები და it_readonly-ის მდგომარეობა (სახელები / რაოდენობები — მონაცემი არა)."""
    cur.execute("SELECT current_user, current_database(), rolsuper, rolcreaterole FROM pg_roles "
                "WHERE rolname = current_user")
    user, db, sup, createrole = cur.fetchone()
    cur.execute("SELECT count(*), array_agg(DISTINCT pg_get_userbyid(c.relowner)) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relkind IN ('r','p','v','m')",
                [schema])
    n_tables, owners = cur.fetchone()
    owners = sorted(o for o in (owners or []) if o)
    cur.execute("SELECT rolcanlogin, rolconnlimit, rolconfig FROM pg_roles WHERE rolname = %s", [role])
    row = cur.fetchone()
    cur.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s", [role])
    sessions = cur.fetchone()[0]
    owns_all = owners == [user]
    return {"user": user, "database": db, "superuser": sup, "createrole": createrole, "tables": n_tables,
            "owners": owners, "owns_all_tables": owns_all, "can_create": bool(sup or createrole),
            "can_grant": bool(sup or owns_all), "role_exists": row is not None,
            "role": ({"login": row[0], "connection_limit": row[1], "config": row[2] or []} if row else None),
            "role_sessions": sessions}


def print_check(c):
    print(f"მიმდინარე როლი: {c['user']}  ბაზა: {c['database']}  superuser: {c['superuser']}  CREATEROLE: {c['createrole']}")
    print(f"ცხრილები schema-ში: {c['tables']}  მფლობელ(ებ)ი: {', '.join(c['owners']) or '—'}")
    print(f"შექმნა შესაძლებელია (CREATEROLE): {'კი' if c['can_create'] else 'არა'}")
    print(f"SELECT-ის მინიჭება შესაძლებელია (ცხრილების მფლობელი): {'კი' if c['can_grant'] else 'არა'}")
    if c["role_exists"]:
        r = c["role"]
        print(f"{ROLE}: არსებობს (login={r['login']}, limit={r['connection_limit']}, აქტიური სესიები={c['role_sessions']})")
    else:
        print(f"{ROLE}: არ არსებობს")
    if not c["can_create"]:
        print("⚠ მიმდინარე მომხმარებელს CREATEROLE არ აქვს — როლის შექმნა ამ გზით შეუძლებელია (Render-ის dashboard-ის გზა).")


def create(conn, password: str, schema="public", role=ROLE):
    """it_readonly-ის შექმნა / განახლება — ერთ ტრანზაქციაში; idempotent."""
    from psycopg import sql
    if not password or len(password) < MIN_PASSWORD:
        raise SystemExit(f"STOP: პაროლი მინიმუმ {MIN_PASSWORD} სიმბოლო უნდა იყოს.")
    cur = conn.cursor()
    c = check(cur, schema, role)
    if not c["can_create"]:
        raise SystemExit("STOP: მიმდინარე მომხმარებელს CREATEROLE არ აქვს — არაფერი შეცვლილა.")
    if not c["can_grant"]:
        raise SystemExit("STOP: ცხრილების მფლობელი სხვა როლია — SELECT-ის მინიჭება ვერ მოხერხდება; არაფერი შეცვლილა.")
    r, s = sql.Identifier(role), sql.Identifier(schema)
    attrs = sql.SQL("LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT "
                    "CONNECTION LIMIT {} PASSWORD {}").format(sql.Literal(CONN_LIMIT),
                                                              sql.Literal(scram_verifier(password)))
    cur.execute(sql.SQL("{} ROLE {} ").format(sql.SQL("ALTER" if c["role_exists"] else "CREATE"), r) + attrs)
    for k, v in SETTINGS:
        cur.execute(sql.SQL("ALTER ROLE {} SET {} = {}").format(r, sql.Identifier(k), sql.Literal(v)))
    db = sql.Identifier(c["database"])
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(db, r))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(s, r))
    cur.execute(sql.SQL("REVOKE CREATE ON SCHEMA {} FROM {}").format(s, r))
    cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(s, r))
    cur.execute(sql.SQL("GRANT SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(s, r))
    owner = sql.Identifier(c["user"])
    cur.execute(sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT SELECT ON TABLES TO {}")
                .format(owner, s, r))
    cur.execute(sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} GRANT SELECT ON SEQUENCES TO {}")
                .format(owner, s, r))
    conn.commit()
    return check(conn.cursor(), schema, role)


def revoke(conn, schema="public", role=ROLE) -> dict:
    """გაუქმება: აქტიური სესიების დასრულება → უფლებების ჩამორთმევა → DROP ROLE. DROP OWNED BY — **არა**: ის როლის
    ყველა ობიექტს წაშლიდა / უფლებებს ჩამოართმევდა მიმდინარე ბაზაში; it_readonly-ს ობიექტები არ უნდა ჰქონდეს — ამიტომ
    უფლებებს ცალ-ცალკე ვართმევთ და, თუ DROP ROLE მაინც ჩავარდა (დარჩენილი დამოკიდებულება), STOP — ხელით შესამოწმებლად."""
    from psycopg import sql
    cur = conn.cursor()
    c = check(cur, schema, role)
    if not c["role_exists"]:
        conn.rollback()
        return {"dropped": False, "terminated": 0}
    r, s = sql.Identifier(role), sql.Identifier(schema)
    cur.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(r))                    # ახალი სესია აღარ
    conn.commit()
    try:                                   # Render: CREATEROLE-ს შეიძლება სხვის სესიის დასრულების უფლება არ ჰქონდეს
        cur.execute("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = %s", [role])
        terminated = cur.fetchone()[0]
        conn.commit()
    except Exception:                      # noqa: BLE001 — NOLOGIN უკვე მოქმედებს; ღია სესია DROP-ს შეაჩერებს (STOP ქვემოთ)
        conn.rollback()
        terminated = None
    cur = conn.cursor()
    owner = sql.Identifier(c["user"])
    for stmt in (sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} REVOKE ALL ON TABLES FROM {}"),
                 sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA {} REVOKE ALL ON SEQUENCES FROM {}")):
        cur.execute(stmt.format(owner, s, r))
    cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(s, r))
    cur.execute(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}").format(s, r))
    cur.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(s, r))
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(sql.Identifier(c["database"]), r))
    try:
        cur.execute(sql.SQL("DROP ROLE {}").format(r))
    except Exception as e:                                                      # noqa: BLE001
        conn.rollback()
        raise SystemExit(f"STOP: DROP ROLE ვერ შესრულდა ({type(e).__name__}) — როლი NOLOGIN-ია (შესვლა შეუძლებელია); "
                         "დარჩენილი დამოკიდებულება ხელით შესამოწმებელია.")
    conn.commit()
    return {"dropped": True, "terminated": terminated}


def _connect(write):
    import perf_indexes as P
    conn = P._connect(read_only=not write, statement_ms=60000)
    conn.autocommit = False
    cur = conn.cursor()
    cur.execute("SELECT current_database()")
    if cur.fetchone()[0] != "qcp_pilot":
        conn.close()
        raise SystemExit("STOP: ბაზა არ არის qcp_pilot")
    conn.rollback()
    return conn


def main(argv=None):
    ap = argparse.ArgumentParser(description="IT read-only PostgreSQL role (it_readonly)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--whoami", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--create", action="store_true")
    g.add_argument("--revoke", action="store_true")
    a = ap.parse_args(argv)
    if a.whoami:
        import perf_indexes as P
        P.describe()
        return
    conn = _connect(write=a.create or a.revoke)
    try:
        if a.check:
            print_check(check(conn.cursor()))
            conn.rollback()
        elif a.create:
            pw = os.environ.get("QCP_IT_RO_PASSWORD", "")
            c = create(conn, pw)
            print(f"{ROLE}: მზადაა (login={c['role']['login']}, limit={c['role']['connection_limit']}). "
                  "პაროლი არ დაბეჭდილა — IT-ს ცალკე, უსაფრთხო არხით გადაეცით.")
        else:
            r = revoke(conn)
            print(f"{ROLE}: {'წაიშალა' if r['dropped'] else 'არ არსებობდა'}; დასრულებული სესიები: {r['terminated']}")
    finally:
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
