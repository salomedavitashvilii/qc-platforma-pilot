# -*- coding: utf-8 -*-
"""T-042 — Desktop-ის განაწილების API-ს მანქანური ტოკენები (docs/api/distribution-v1.md §3.1, §13).

    python scripts\\dist_token.py --issue <label> --user <email>   # secret იბეჭდება ერთხელ (არსად ინახება)
    python scripts\\dist_token.py --revoke <id>
    python scripts\\dist_token.py --list                            # id, label, ელფოსტა, revoked (secret / digest — არა)
    python scripts\\dist_token.py --users                           # 🔐 მხოლოდ დემო: აქტიური admin / qc_manager
    python scripts\\dist_token.py --demo-participants               # 🔐 მხოლოდ დემო: მონაწილეები context-ისთვის

🔐 Production-ზე მხოლოდ მფლობელის (ლუკა / სალომე) თანხმობით. ცხრილებს არ ქმნის (migrate_dist_api.py).
🔐 --users / --demo-participants: მხოლოდ დემო ბაზა — ოთხივე პირობა (SQLite და RENDER≠true; ფაილი = DATA_DIR/platform.db;
   build_demo_db-ის მარკერი სწორი generator / version-ით; მხოლოდ is_demo მომხმარებლები). დარღვევა → უარი, ჩაწერის გარეშე.
   გადაფარვის flag არ არსებობს. პირადი ნომერი და ტელეფონი არ იბეჭდება."""
import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(1, str(HERE))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def demo_guard(db_url=None, render=None, data_dir=None) -> str | None:
    """None — დემო ბაზაა; სხვა შემთხვევაში უარის მიზეზი (ტექსტი, მნიშვნელობების გარეშე)."""
    from app import config
    import build_demo_db as B
    db_url = config.DATABASE_URL if db_url is None else db_url
    render = os.environ.get("RENDER", "") if render is None else render
    data_dir = Path(config.DATA_DIR if data_dir is None else data_dir)
    if not db_url.startswith("sqlite:///"):
        return "refused: not a SQLite database (server database)"
    if str(render).strip().lower() == "true":
        return "refused: RENDER=true"
    path = Path(db_url[len("sqlite:///"):])
    try:
        if path.resolve() != (data_dir / "platform.db").resolve():
            return "refused: database file is not DATA_DIR/platform.db"
    except OSError:
        return "refused: database path cannot be resolved"
    if not path.is_file():
        return "refused: database file does not exist"
    m = B.read_marker(path)
    if not m or m.get("generator") != B.GENERATOR or m.get("version") != B.MARKER_VERSION:
        return "refused: demo marker (build_demo_db) is missing or does not match"
    return None


def _tables_or_exit():
    from app.services.distribution_api import present
    if not present():
        sys.exit("tables are missing - run scripts/migrate_dist_api.py --apply first")


def demo_users(db):
    """აქტიური is_demo admin / qc_manager — (id, სახელი, ელფოსტა, როლები)."""
    from sqlalchemy import select
    from app import domain as D
    from app.models import User
    out = []
    for u in db.scalars(select(User).where(User.active.is_(True), User.is_demo.is_(True)).order_by(User.id)):
        roles = sorted(r for r in u.role_set if r in (D.ADMIN, D.QC_MANAGER))
        if roles:
            out.append((u.id, u.full_name, u.email or "", ",".join(roles)))
    return out


def demo_participants(db) -> dict:
    """მონაწილეები = ყველა აქტიური is_demo QC ოპერატორი და საველე მენეჯერი. → {"before", "after"}."""
    from sqlalchemy import select
    from app import domain as D
    from app.models import User, UserRole
    from app.services import distributor_import as imp

    def ids(role):
        return [u for (u,) in db.execute(select(User.id).join(UserRole).where(
            User.active.is_(True), User.is_demo.is_(True), UserRole.role == role))]
    before = imp.participants(db)
    imp.save_participants(db, ids(D.QC_OPERATOR), ids(D.FIELD_MANAGER))
    db.commit()
    return {"before": before, "after": imp.participants(db)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Desktop distribution API tokens (T-042)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--issue", metavar="LABEL")
    g.add_argument("--revoke", type=int, metavar="TOKEN_ID")
    g.add_argument("--list", action="store_true")
    g.add_argument("--users", action="store_true")
    g.add_argument("--demo-participants", action="store_true")
    ap.add_argument("--user", metavar="EMAIL", help="token owner (with --issue)")
    a = ap.parse_args(argv)
    if a.users or a.demo_participants:
        why = demo_guard()
        if why:
            sys.exit(why)
    from sqlalchemy import func, select
    from app.db import SessionLocal
    from app.models import DistApiToken, User
    with SessionLocal() as db:
        if a.users:
            for uid, name, email, roles in demo_users(db):
                print(f"{uid}\t{name}\t{email}\t{roles}")
            return 0
        if a.demo_participants:
            r = demo_participants(db)
            for k in ("operators", "managers"):
                b, n = dict(r["before"][k]), dict(r["after"][k])
                print(f"{k}: {len(b)} -> {len(n)}")
                for i in sorted(set(n) - set(b)):
                    print(f"  + {i}\t{n[i]}")
                for i in sorted(set(b) - set(n)):
                    print(f"  - {i}\t{b[i]}")
            return 0
        _tables_or_exit()
        if a.list:
            for t in db.scalars(select(DistApiToken).order_by(DistApiToken.id)):
                u = db.get(User, t.user_id)
                print(f"{t.id}\t{t.label}\t{u.email if u else '-'}\t{'revoked' if t.revoked else 'active'}")
            return 0
        if a.revoke is not None:
            t = db.get(DistApiToken, a.revoke)
            if t is None:
                ap.error("unknown token id")
            t.revoked = True
            db.commit()
            print("token revoked")
            return 0
        if not a.user:
            ap.error("--issue requires --user <email>")
        u = db.scalar(select(User).where(func.lower(User.email) == a.user.strip().lower()))
        if u is None:
            ap.error("user not found")
        from app.services.distribution_api import issue_token
        try:
            ident, raw = issue_token(db, a.issue, u)
        except ValueError as e:
            ap.error(str(e))
        print(f"Token ID: {ident} (owner {u.email}); store the secret below securely, it is shown once and never logged:")
        print(raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
