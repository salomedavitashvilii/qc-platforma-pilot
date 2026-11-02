# -*- coding: utf-8 -*-
"""
QC Pilot-ის ცალკე database + role საერთო PostgreSQL სერვერზე (Render, `preqc-postgres`).

    $env:QCP_PG_ADMIN_URL    = "<ადმინისტრატორის External URL — ეკრანზე არ იბეჭდება>"
    $env:QCP_PG_APP_PASSWORD = "<ახალი role-ის პაროლი, მინ. 24 სიმბოლო — ეკრანზე არ იბეჭდება>"
    python scripts\\pg_create_qc_db.py            # მხოლოდ შემოწმება (ნაგულისხმევი) — არაფერი იცვლება
    python scripts\\pg_create_qc_db.py --apply    # შექმნა (განმეორებით გაშვება უსაფრთხოა)

🔐 რას აკეთებს --apply (მეტს არაფერს):
  1. CREATE ROLE qcp_pilot_app  — LOGIN, არა superuser / createdb / createrole, კავშირების ლიმიტი 10.
     პაროლი სერვერზე მიდის მხოლოდ SCRAM-SHA-256 ჰეშად (ღია ტექსტი ქსელში და ლოგში არ ხვდება).
  2. CREATE DATABASE qcp_pilot OWNER qcp_pilot_app (template0, UTF8).
     PostgreSQL 16-ს ამისთვის ადმინისტრატორის SET უფლება სჭირდება ახალ role-ზე — თუ არ აქვს,
     დროებით ემატება და მაშინვე ბრუნდება.
  3. REVOKE ALL ON DATABASE qcp_pilot FROM PUBLIC — სხვა პროექტის მომხმარებლები ვერ დაუკავშირდებიან.
🔐 რას არასოდეს აკეთებს: სხვა database-ის, role-ის, უფლების ან პაროლის შეცვლა; DROP; ცხრილის შექმნა.
   სახელები ფიქსირებულია კოდში. მუშაობამდე და მერე იღებს სერვერის ანაბეჭდს (database-ები, role-ები,
   წევრობები, უფლებები) და ადარებს — ახალი ობიექტების გარდა სხვაობა = შეცდომა და ხმამაღალი შეტყობინება.
🔐 AI აგენტი (CLAUDECODE=1 / QCP_AGENT=1) ამ სკრიპტს მხოლოდ ლოკალურ სერვერზე უშვებს.
"""
import argparse
import base64
import hashlib
import hmac
import os
import secrets
import sys

DB_NAME = "qcp_pilot"
ROLE = "qcp_pilot_app"
CONN_LIMIT = 10
MIN_PASSWORD = 24
SCRAM_ITERATIONS = 4096


def scram_verifier(password: str, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS) -> str:
    """PostgreSQL-ის SCRAM-SHA-256 ჩანაწერი (RFC 5802/7677) — სერვერი ღია პაროლს ვერ ხედავს."""
    salt = salt or secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD or not password.isascii() or not password.isprintable() or " " in password:
        raise SystemExit(f"QCP_PG_APP_PASSWORD: at least {MIN_PASSWORD} printable ASCII characters, no spaces")


def agent_allowed(url: str) -> bool:
    if os.environ.get("CLAUDECODE") != "1" and os.environ.get("QCP_AGENT") != "1":
        return True
    from sqlalchemy.engine import make_url
    try:
        return make_url(url).host in ("localhost", "127.0.0.1", "::1")
    except Exception:  # noqa: BLE001
        return False


def snapshot(cur) -> dict:
    """სერვერის უსაფრთხოების ანაბეჭდი — მხოლოდ სახელები, ატრიბუტები და ACL (მონაცემი არა)."""
    q = {
        "databases": "SELECT datname, pg_get_userbyid(datdba), coalesce(datacl::text, ''), datconnlimit, "
                     "datallowconn FROM pg_database ORDER BY 1",
        "roles": "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolinherit, "
                 "rolreplication, rolbypassrls, rolconnlimit, coalesce(rolvaliduntil::text, '') "
                 "FROM pg_roles WHERE rolname NOT LIKE 'pg\\_%' ORDER BY 1",
        "members": "SELECT r.rolname, m.rolname, a.admin_option FROM pg_auth_members a "
                   "JOIN pg_roles r ON r.oid = a.roleid JOIN pg_roles m ON m.oid = a.member ORDER BY 1, 2",
        "role_settings": "SELECT coalesce(d.datname, ''), coalesce(r.rolname, ''), s.setconfig::text "
                         "FROM pg_db_role_setting s LEFT JOIN pg_database d ON d.oid = s.setdatabase "
                         "LEFT JOIN pg_roles r ON r.oid = s.setrole ORDER BY 1, 2",
    }
    return {k: [tuple(r) for r in cur.execute(sql).fetchall()] for k, sql in q.items()}


def foreign_changes(before: dict, after: dict) -> list[str]:
    """სხვაობები, რომლებიც ახალ database-ს / role-ს არ ეხება."""
    out = []
    for key in before:
        old = {r for r in before[key] if DB_NAME not in r and ROLE not in r}
        new = {r for r in after[key] if DB_NAME not in r and ROLE not in r}
        out += [f"{key}: removed/changed {r[:2]}" for r in sorted(old - new, key=str)]
        out += [f"{key}: added/changed {r[:2]}" for r in sorted(new - old, key=str)]
    return out


def preflight(cur) -> dict:
    version = cur.execute("SHOW server_version_num").fetchone()[0]
    me, createdb, createrole, superuser = cur.execute(
        "SELECT current_user, rolcreatedb, rolcreaterole, rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
    role = cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolreplication, rolbypassrls "
                       "FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone()
    db = cur.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (DB_NAME,)).fetchone()
    others = [r[0] for r in cur.execute("SELECT datname FROM pg_database WHERE NOT datistemplate "
                                        "AND datname <> %s ORDER BY 1", (DB_NAME,)).fetchall()]
    # PostgreSQL 16: CREATEROLE-ის მქონე შემქმნელი ახალ role-ზე ავტომატურად იღებს ADMIN-ს; ეს პარამეტრი
    # ამატებს SET/INHERIT-საც — მაშინ preqc_app ახალი role-ის მონაცემზე წვდომას მიიღებდა
    self_grant = cur.execute("SHOW createrole_self_grant").fetchone()[0]
    return {"version": int(version), "me": me, "createdb": createdb, "createrole": createrole,
            "superuser": superuser, "role": role, "db_owner": db[0] if db else None, "others": others,
            "self_grant": self_grant}


def report(p: dict) -> list[str]:
    """ეკრანზე — მხოლოდ სახელები და დიახ/არა. პრობლემების სია (ცარიელი = შეიძლება --apply)."""
    print(f"  PostgreSQL: {p['version'] // 10000}  · ადმინისტრატორი: {p['me']}  "
          f"(CREATEDB={p['createdb']}, CREATEROLE={p['createrole']}, superuser={p['superuser']})")
    print(f"  სხვა database-ები (არ შეიცვლება): {', '.join(p['others']) or '—'}")
    print(f"  role {ROLE}: {'უკვე არსებობს' if p['role'] else 'შეიქმნება'}  · "
          f"database {DB_NAME}: {'არსებობს, მფლობელი ' + p['db_owner'] if p['db_owner'] else 'შეიქმნება'}")
    problems = []
    if p["version"] < 160000:
        problems.append("PostgreSQL 16+ is expected")
    if not p["role"] and not p["createrole"]:
        problems.append("administrator has no CREATEROLE")
    if not p["db_owner"] and not p["createdb"]:
        problems.append("administrator has no CREATEDB")
    if p["role"] and any(p["role"][i] for i in (0, 1, 2, 4, 5)):
        problems.append(f"existing {ROLE} has elevated attributes")
    if p["role"] and not p["role"][3]:
        problems.append(f"existing {ROLE} cannot log in")
    if p["db_owner"] and p["db_owner"] != ROLE:
        problems.append(f"existing {DB_NAME} is owned by another role")
    if p["db_owner"] and not p["role"]:
        problems.append(f"{DB_NAME} exists without {ROLE}")
    if (p.get("self_grant") or "").strip():
        problems.append("createrole_self_grant is not empty — the administrator would inherit the new role")
    return problems


MEMBERSHIP_SQL = ("SELECT r.rolname, m.rolname, a.admin_option, a.inherit_option, a.set_option "
                  "FROM pg_auth_members a JOIN pg_roles r ON r.oid = a.roleid JOIN pg_roles m ON m.oid = a.member "
                  "WHERE r.rolname = %s OR m.rolname = %s ORDER BY 1, 2")


def membership_problems(rows, me: str) -> list[str]:
    """შექმნის შემდეგ: ახალი role სხვა role-ის წევრი არ არის; მისი უფლებების გამოყენება (SET/INHERIT)
    არავის შეუძლია; ერთადერთი დასაშვები ჩანაწერი — PostgreSQL 16-ის ავტომატური ADMIN შემქმნელზე."""
    out = []
    for role, member, admin, inherit, set_ in rows:
        if member == ROLE:
            out.append(f"{ROLE} is a member of {role}")
        elif inherit or set_:
            out.append(f"{member} can use the privileges of {ROLE}")
        elif member != me:
            out.append(f"unexpected member {member} of {ROLE}")
    return out


def post_check(cur, me: str) -> list[str]:
    out = membership_problems(cur.execute(MEMBERSHIP_SQL, (ROLE, ROLE)).fetchall(), me)
    owner = cur.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", (DB_NAME,)).fetchone()
    if not owner or owner[0] != ROLE:
        out.append(f"{DB_NAME} is not owned by {ROLE}")
    public = cur.execute("SELECT has_database_privilege('public', %s, 'CONNECT') OR "
                         "has_database_privilege('public', %s, 'CREATE') OR "
                         "has_database_privilege('public', %s, 'TEMP')", (DB_NAME,) * 3).fetchone()[0]
    if public:
        out.append(f"PUBLIC still has privileges on {DB_NAME}")
    return out


def apply(conn, cur, p: dict, password: str) -> None:
    from psycopg import sql
    if not p["role"]:
        cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
                            "NOBYPASSRLS INHERIT CONNECTION LIMIT {} PASSWORD {}").format(
            sql.Identifier(ROLE), sql.Literal(CONN_LIMIT), sql.Literal(scram_verifier(password))))
        print(f"  ✓ role {ROLE} შეიქმნა")
    if not p["db_owner"]:
        temp = not cur.execute("SELECT pg_has_role(current_user, %s, 'SET')", (ROLE,)).fetchone()[0]
        if temp:                                  # PostgreSQL 16: OWNER-ისთვის SET უფლება სჭირდება
            cur.execute(sql.SQL("GRANT {} TO CURRENT_USER WITH INHERIT FALSE, SET TRUE").format(sql.Identifier(ROLE)))
        try:
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'UTF8'").format(
                sql.Identifier(DB_NAME), sql.Identifier(ROLE)))
        finally:
            if temp:
                cur.execute(sql.SQL("REVOKE {} FROM CURRENT_USER").format(sql.Identifier(ROLE)))
        print(f"  ✓ database {DB_NAME} შეიქმნა (მფლობელი {ROLE})")
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(DB_NAME)))
    print(f"  ✓ {DB_NAME}: PUBLIC-ს უფლებები მოხსნილია")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="QC Pilot database/role on the shared PostgreSQL server")
    ap.add_argument("--apply", action="store_true", help="create (default: check only)")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    url = os.environ.get("QCP_PG_ADMIN_URL", "").strip()
    if not url:
        raise SystemExit("QCP_PG_ADMIN_URL is not set")
    if not agent_allowed(url):
        raise SystemExit("AI agent mode: only a local PostgreSQL server is allowed")
    password = os.environ.get("QCP_PG_APP_PASSWORD", "")
    if a.apply:
        check_password(password)
    import psycopg
    if url.startswith("postgresql+psycopg://"):
        url = "postgresql://" + url.split("://", 1)[1]
    with psycopg.connect(url, autocommit=True, application_name="qcp-pilot-setup", connect_timeout=15) as conn:
        cur = conn.cursor()
        p = preflight(cur)
        problems = report(p)
        if problems:
            print("  ✗ გაჩერება: " + "; ".join(problems))
            return 2
        if not a.apply:
            print("  შემოწმება დასრულდა — არაფერი შეცვლილა. შესაქმნელად: --apply")
            return 0
        before = snapshot(cur)
        apply(conn, cur, p, password)            # ჩავარდნისას: გაჩერება, DROP / rollback არ კეთდება
        changed = foreign_changes(before, snapshot(cur))
        problems = post_check(cur, p["me"])
        for line in changed:
            print("  ✗ შეიცვალა რამე, რაც ახალ ობიექტებს არ ეხება: " + line)
        for line in problems:
            print("  ✗ " + line)
        if changed or problems:
            print("  ✗ FAIL — ავტომატურად არაფერი იშლება; შედეგი ხელით განიხილეთ")
            return 3
        print("  ✓ სხვა database-ები, role-ები და უფლებები უცვლელია; წევრობა და PUBLIC — რიგზეა")
    return 0


if __name__ == "__main__":
    sys.exit(main())
