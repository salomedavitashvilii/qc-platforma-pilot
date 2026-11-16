"""თანამშრომლების მასობრივი რეგისტრაცია ერთი Excel-იდან (ბევრი ფურცელი) — ნაგულისხმევად DRY-RUN, **read-only**.

    python scripts\\import_staff_xlsx.py "<ფაილი>.xlsx" --book "<რეპოს გარეთ>.xlsx"        # შედარება (read-only)
    python scripts\\import_staff_xlsx.py "<ფაილი>.xlsx" --apply --expect-new N --expect-no-email M [--leave-unresolved]

  --book PATH          ანგარიში ადამიანისთვის (დაემატება · ელფოსტის გარეშე · უკვე არსებობს · ორაზროვანი · განსახილველი).
  --apply              მხოლოდ ახალი ჩანაწერები (INSERT), ერთ ტრანზაქციაში; არსებულ მომხმარებელს არაფერი ეცვლება.
  --leave-unresolved   ორაზროვანი / განსახილველი გამოტოვდეს (ნაგულისხმევად — ერთიც კი ჩაწერას ბლოკავს).

🔐 Dry Run: PostgreSQL-ზე `SET TRANSACTION READ ONLY`, SQLite-ზე `PRAGMA query_only` — ბაზა ჩაწერას თავად უარყოფს.
🔐 ბაზა — `QCP_DATABASE_URL` (+ `QCP_DATABASE_EXPECT`). ეკრანზე მხოლოდ რაოდენობები. პირადი ნომრის სვეტი არ იკითხება.
"""
import argparse
import sys
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal, verify_database  # noqa: E402
from app.services import staff_import as S  # noqa: E402


def read_only(db):
    """ბაზის დონეზე read-only ტრანზაქცია — Dry Run-ში შემთხვევითი ჩაწერაც შეუძლებელია."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))
    else:
        db.execute(text("PRAGMA query_only = ON"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Staff import from one multi-sheet workbook (read-only dry-run by default)")
    ap.add_argument("file")
    ap.add_argument("--book")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect-new", type=int)
    ap.add_argument("--expect-no-email", type=int)
    ap.add_argument("--leave-unresolved", action="store_true")
    ap.add_argument("--skip-team", action="append", default=[], metavar="MANAGER",
                    help="მენეჯერი, რომლის გუნდს ადამიანი ხელით ავსებს — არაფერი ემატება")
    ap.add_argument("--expect-teams", type=int)
    ap.add_argument("--expect-members", type=int)
    ap.add_argument("--fix-email", action="append", default=[], metavar="OLD=NEW",
                    help="ადამიანის მიერ დადასტურებული შესწორება; მხოლოდ ერთ უჯრაზე")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.apply and (a.expect_new is None or a.expect_no_email is None):
        print("--apply-სთან სავალდებულოა --expect-new N და --expect-no-email M (Dry Run-ის რიცხვები).")
        return 2
    if a.book and ROOT in Path(a.book).resolve().parents:
        print("--book რეპოს გარეთ შეინახეთ (რეალური მონაცემია).")
        return 2
    content = Path(a.file).read_bytes()
    try:
        verify_database()
        with SessionLocal() as db:
            if not a.apply:
                read_only(db)
            fixes = dict(x.split("=", 1) for x in a.fix_email if "=" in x)
            sp = S.plan(db, content, email_fixes=fixes, skip_teams=a.skip_team)
            print("DRY-RUN (read-only) — ბაზაში არაფერი ჩაწერილა" if not a.apply else "APPLY — გეგმა:")
            print("\n".join(S.summary_lines(sp)))
            if a.book:
                Path(a.book).write_bytes(S.book(sp))
                print("Excel:", a.book)
            if not a.apply:
                if db.get_bind().dialect.name != "postgresql":  # იმავე კავშირზე, rollback-მდე
                    db.execute(text("PRAGMA query_only = OFF"))
                db.rollback()
                return 0 if not sp.unresolved and not sp.errors else 1
            try:
                r = S.apply(db, sp, a.expect_new, a.expect_no_email, leave_unresolved=a.leave_unresolved,
                            expect_teams=a.expect_teams, expect_members=a.expect_members)
            except S.StaffImportAborted as exc:
                print(f"შეჩერდა: {exc}")
                return 1
    except Exception as exc:                                                 # noqa: BLE001
        print(f"ბაზის შეცდომა ({type(exc).__name__}) — ჩაწერა არ მოხდა, ცვლილებები უკან დაბრუნდა.")
        return 3
    print(f"ჩაიწერა: ახალი {r['created']}, ელფოსტის გარეშე {r['created_no_email']}, "
          f"გამოტოვდა არსებული {r['skipped_existing']}, გაურკვეველი დარჩა {r['left_unresolved']}, "
          f"გუნდი შეიქმნა {r['teams_created']}, TeamMember დაემატა {r['members_added']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
