# -*- coding: utf-8 -*-
"""ადამიანის მიერ დადასტურებული ფსევდონიმი (ისტორიული Excel-ის დაწერილობა → არსებული მომხმარებელი). DRY-RUN ნაგულისხმევად.

    python scripts/legacy_alias.py --alias "<ისტორიული დაწერილობა>" --to "<არსებული მომხმარებლის სახელი>" --role field_manager
    ... --apply

🔐 მომხმარებელს არაფერი ეცვლება; მხოლოდ `person_aliases`-ში ემატება ერთი ჩანაწერი (უკვე არის → არაფერი).
🔐 Dry Run — read-only ტრანზაქცია. ბაზა — `QCP_DATABASE_URL` (+ `QCP_DATABASE_EXPECT`). ეკრანზე სახელი არ იბეჭდება.
"""
import argparse
import sys
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import domain as D  # noqa: E402
from app.db import SessionLocal, verify_database  # noqa: E402
from app.services import legacy_people as LP  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Confirmed alias for the historical import (dry-run by default)")
    ap.add_argument("--alias", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--role", required=True, choices=sorted(D.ROLES))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        verify_database()
        with SessionLocal() as db:
            sqlite = db.get_bind().dialect.name != "postgresql"
            if not a.apply:
                db.execute(text("PRAGMA query_only = ON" if sqlite else "SET TRANSACTION READ ONLY"))
            try:
                p = LP.alias_plan(db, a.alias, a.to, a.role)
                print(("DRY-RUN (read-only): " if not a.apply else "") +
                      {"add": "დაემატება ფსევდონიმი", "exists": "ფსევდონიმი უკვე არის — არაფერი იცვლება"}[p["action"]] +
                      f" → მომხმარებელი #{p['user_id']}")
                if a.apply:
                    LP.alias_apply(db, p)
                    print("ჩაიწერა." if p["action"] == "add" else "ცვლილება არ იყო.")
            finally:
                if not a.apply:
                    if sqlite:                                  # იმავე კავშირზე, rollback-მდე
                        db.execute(text("PRAGMA query_only = OFF"))
                    db.rollback()
    except LP.AliasError as exc:
        print(f"შეჩერდა: {exc}")
        return 1
    except Exception as exc:                                                 # noqa: BLE001
        print(f"ბაზის შეცდომა ({type(exc).__name__}) — ჩაწერა არ მოხდა.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
