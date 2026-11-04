"""მომხმარებლების ერთჯერადი იმპორტი Excel-იდან — ნაგულისხმევად DRY-RUN (ბაზაში არაფერი იწერება).

    python scripts\\import_users_xlsx.py "<ფაილი 1>.xlsx" "<ფაილი 2>.xlsx"                       # dry-run
    python scripts\\import_users_xlsx.py "<ფაილი 1>.xlsx" "<ფაილი 2>.xlsx" --apply --expect-new 42  # ჩაწერა

  --apply            ჩაწერა ერთ ტრანზაქციაში (შეცდომისას — rollback). შეცდომიან ფაილებზე ან რიცხვის შეუსაბამობაზე არ იწერება.
  --expect-new N     dry-run-ში ნაჩვენები „ახალი"-ს რიცხვი — სავალდებულოა --apply-სთან.
  --attach-email     ელფოსტის მიბმა იმავე სახელის ერთადერთ მომხმარებელზე, რომელსაც ელფოსტა არ აქვს (ნაგულისხმევად — არა).

🔐 ბაზა — ჩვეულებრივი `QCP_DATABASE_URL` (+ PostgreSQL-ზე `QCP_DATABASE_EXPECT`, აპის იგივე დაცვა `verify_database`).
🔐 ეკრანზე სახელი და ელფოსტა მხოლოდ შენიღბულია. შეტყობინება არავის ეგზავნება.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import SessionLocal, verify_database  # noqa: E402
from app.services import user_import  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="One-time user import from Excel (dry-run by default)")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect-new", type=int)
    ap.add_argument("--attach-email", action="store_true")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.apply and a.expect_new is None:
        print("--apply-სთან სავალდებულოა --expect-new N (dry-run-ის „ახალი“-ს რიცხვი).")
        return 2
    try:
        return _run(a)
    except Exception as exc:                                                 # noqa: BLE001
        # 🔐 A database error carries the SQL and its bound parameters (names, e-mails) in its text and traceback —
        #    print only the error class; the transaction was rolled back by user_import.apply / the session.
        print(f"ბაზის შეცდომა ({type(exc).__name__}) — ჩაწერა არ მოხდა, ცვლილებები უკან დაბრუნდა.")
        return 3


def _run(a) -> int:
    verify_database()                    # read-only checks; NO create_all here — a dry-run must not write anything
    with SessionLocal() as db:
        p = user_import.plan(db, a.files, attach_email=a.attach_email)
        print("DRY-RUN — ბაზაში არაფერი ჩაწერილა" if not a.apply else "APPLY — გეგმა:")
        print("\n".join(user_import.summary_lines(p)))
        if not a.apply:
            return 0 if p.ok else 1
        try:
            result = user_import.apply(db, p, a.expect_new)
        except user_import.ImportAborted as exc:
            print(f"შეჩერდა: {exc}")
            return 1
    print(f"ჩაიწერა: ახალი {result['created']}, ელფოსტა მიება {result['attached']}. განმეორებით გაშვება ახალს აღარ შექმნის.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
