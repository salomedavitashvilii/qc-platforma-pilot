# -*- coding: utf-8 -*-
"""T-045 D — users.personal_id-ის დაშიფვრა (services/pid_vault). ნაგულისხმევად მხოლოდ კითხვა. 🔐 Production — მხოლოდ მფლობელის თანხმობით.

    python -I scripts\\migrate_user_pid.py              # მდგომარეობა: სვეტები, რამდენი ღია / დაშიფრული / არასწორი (მხოლოდ რაოდენობები)
    python -I scripts\\migrate_user_pid.py --dry-run    # DDL + რამდენი დაიშიფრება — ბაზაში არაფერი იწერება
    python -I scripts\\migrate_user_pid.py --schema     # მხოლოდ სვეტები (nullable, ძველ კოდთან თავსებადი) — deploy-მდე
    python -I scripts\\migrate_user_pid.py --apply      # სვეტები + დაშიფვრა + შემოწმება + personal_id = NULL — ერთი ტრანზაქცია
    python -I scripts\\migrate_user_pid.py --restore    # უკან დაბრუნება: decrypt → personal_id, დაშიფრული ველები = NULL

🔐 fail-closed: საცავი მზად არ არის → არაფერი იცვლება. ერთი ტრანზაქცია (ან ყველა, ან არცერთი), საერთო საკეტი 420042,
PostgreSQL-ზე lock_timeout 5 წმ. ღია ტექსტი იშლება მხოლოდ იმ რიგში, რომლის დაშიფვრაც decrypt-ით შემოწმდა; ერთი შეცდომაც →
rollback. არასწორი (არა 9–11 ციფრი) personal_id → --apply უარს ამბობს (რაოდენობით, მნიშვნელობის გარეშე).
იდემპოტენტური: დაშიფრული რიგი გამოტოვდება. PID, ანაბეჭდი და გასაღები არასოდეს იბეჭდება.
ბაზა — აპლიკაციის კონფიგურაციით (QCP_DATABASE_URL / QCP_DATA_DIR); PostgreSQL-ზე ჯერ db.verify_database()."""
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

COLUMNS = (("pid_idx", "VARCHAR(80)"), ("idx_key_id", "VARCHAR(16)"), ("pid_enc", "TEXT"), ("enc_key_id", "VARCHAR(16)"))
INDEX = "CREATE INDEX IF NOT EXISTS ix_users_pid_idx ON users (pid_idx)"


class MigrationError(RuntimeError):
    """კოდი (`args[0]`) და რაოდენობა — მნიშვნელობის გარეშე."""


def _existing(conn) -> set:
    from sqlalchemy import inspect
    return {c["name"] for c in inspect(conn).get_columns("users")}


def ddl(conn) -> list[str]:
    have = _existing(conn)
    return [f"ALTER TABLE users ADD COLUMN {n} {t}" for n, t in COLUMNS if n not in have] + [INDEX]


def status(conn) -> dict:
    from sqlalchemy import text
    from app.services import pid_vault
    have = _existing(conn)
    out = {"columns": all(n in have for n, _ in COLUMNS), "plain": 0, "invalid": 0, "sealed": 0}
    rows = conn.execute(text("SELECT personal_id FROM users WHERE personal_id IS NOT NULL")).all()
    for (p,) in rows:
        out["plain" if pid_vault.normalize(p) else "invalid"] += 1
    if out["columns"]:
        out["sealed"] = conn.execute(text("SELECT count(*) FROM users WHERE pid_enc IS NOT NULL")).scalar()
    return out


def _lock(conn):
    from sqlalchemy import text
    if conn.dialect.name == "postgresql":
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        conn.execute(text("SELECT pg_advisory_xact_lock(420042)"))


def schema(engine) -> None:
    from sqlalchemy import text
    with engine.begin() as conn:
        _lock(conn)
        for s in ddl(conn):
            conn.execute(text(s))


def apply(engine, keys=None) -> dict:
    """→ {"sealed": n, "skipped": n}. საცავი არ არის → VaultNotReady; არასწორი / შემოწმება ვერ გავიდა → MigrationError."""
    from sqlalchemy import text
    from app.services import pid_vault
    k = keys or pid_vault.load_keys()                         # 🔐 fail-closed — ჯერ გასაღებები, მერე ბაზა
    with engine.begin() as conn:                              # ერთი ტრანზაქცია
        _lock(conn)
        for s in ddl(conn):
            conn.execute(text(s))
        rows = conn.execute(text("SELECT id, personal_id FROM users WHERE personal_id IS NOT NULL AND pid_enc IS NULL")).all()
        bad = sum(1 for _, p in rows if pid_vault.normalize(p) is None)
        if bad:
            raise MigrationError("invalid_personal_id", bad)
        n = 0
        for uid, p in rows:
            pid = pid_vault.normalize(p)
            s = pid_vault.seal(pid, k, pid_vault.user_context(uid))
            if pid_vault.decrypt(s["pid_idx"], s["pid_enc"], s["enc_key_id"], k, pid_vault.user_context(uid)) != pid:
                raise MigrationError("verify_failed", uid)
            conn.execute(text("UPDATE users SET pid_idx = :a, idx_key_id = :b, pid_enc = :c, enc_key_id = :d, "
                              "personal_id = NULL WHERE id = :id AND pid_enc IS NULL"),
                         {"a": s["pid_idx"], "b": s["idx_key_id"], "c": s["pid_enc"], "d": s["enc_key_id"], "id": uid})
            n += 1
        # შემოწმება იმავე ტრანზაქციაში: ღია ტექსტი აღარ დარჩა და ყოველი დაშიფრული რიგი იშიფრება
        left = conn.execute(text("SELECT count(*) FROM users WHERE personal_id IS NOT NULL")).scalar()
        if left:
            raise MigrationError("plaintext_left", left)
        for uid, a, c, d in conn.execute(text("SELECT id, pid_idx, pid_enc, enc_key_id FROM users WHERE pid_enc IS NOT NULL")):
            if pid_vault.decrypt(a, c, d, k, pid_vault.user_context(uid)) is None:
                raise MigrationError("verify_failed", uid)
    return {"sealed": n, "skipped": 0}


def restore(engine, keys=None) -> dict:
    """უკან დაბრუნება (მფლობელის თანხმობით): decrypt → personal_id; ერთი ვერ გაიშიფრა → rollback, არაფერი იცვლება."""
    from sqlalchemy import text
    from app.services import pid_vault
    k = keys or pid_vault.load_keys()
    with engine.begin() as conn:
        _lock(conn)
        if "pid_enc" not in _existing(conn):
            return {"restored": 0}
        n = 0
        for uid, a, c, d in conn.execute(text("SELECT id, pid_idx, pid_enc, enc_key_id FROM users WHERE pid_enc IS NOT NULL")).all():
            pid = pid_vault.decrypt(a, c, d, k, pid_vault.user_context(uid))
            if pid is None:
                raise MigrationError("decrypt_failed", uid)
            conn.execute(text("UPDATE users SET personal_id = :p, pid_idx = NULL, idx_key_id = NULL, pid_enc = NULL, "
                              "enc_key_id = NULL WHERE id = :id"), {"p": pid, "id": uid})
            n += 1
    return {"restored": n}


def main(argv=None):
    ap = argparse.ArgumentParser(description="T-045 D: encrypt users.personal_id (read-only by default)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--schema", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--restore", action="store_true")
    a = ap.parse_args(argv)
    from app.db import engine, verify_database
    from app.services import pid_vault
    print(f"database: {engine.dialect.name} · vault: {pid_vault.status() or 'ready'}")
    try:
        if a.dry_run:
            with engine.connect() as conn:
                for s in ddl(conn):
                    print(s + ";")
                st = status(conn)
            print(f"would seal: {st['plain']} · invalid (blocks --apply): {st['invalid']}")
            return 0
        if a.schema or a.apply or a.restore:
            verify_database()
        if a.schema:
            schema(engine)
            print("schema applied")
        elif a.apply:
            print(apply(engine))
        elif a.restore:
            print(restore(engine))
    except pid_vault.VaultNotReady as e:
        sys.exit(f"vault not ready: {e.args[0]} — nothing changed")
    except MigrationError as e:
        sys.exit(f"refused: {e.args[0]} ({e.args[1]}) — rolled back, nothing changed")
    with engine.connect() as conn:
        print(status(conn))
    return 0


if __name__ == "__main__":
    sys.exit(main())
