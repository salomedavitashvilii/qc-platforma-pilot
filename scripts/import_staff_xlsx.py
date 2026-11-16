"""თანამშრომლების მასობრივი რეგისტრაცია ერთი Excel-იდან (ბევრი ფურცელი) — ნაგულისხმევად DRY-RUN.

    python scripts\\import_staff_xlsx.py "<ფაილი>.xlsx" --book "<რეპოს გარეთ>.xlsx"            # dry-run + Excel
    python scripts\\import_staff_xlsx.py "<ფაილი>.xlsx" --apply --expect-new N [--add-roles --expect-roles M]

  --book PATH        გეგმა + გასარკვევი ჩანაწერები ადამიანისთვის (სრული სახელი/ელფოსტა; პირადი ნომრის გარეშე).
  --add-roles        არსებულ მომხმარებელს (ელფოსტით) აკლია როლი → დაემატოს (ნაგულისხმევად — ხელით).
  --attach-email     ელფოსტის მიბმა იმავე სახელის ერთადერთ მომხმარებელზე ელფოსტის გარეშე (ნაგულისხმევად — ხელით).
  --apply            ჩაწერა ერთ ტრანზაქციაში; მხოლოდ თუ ხელით გადასაწყვეტი არაფერია და რიცხვები ემთხვევა.

🔐 ბაზა — `QCP_DATABASE_URL` (+ `QCP_DATABASE_EXPECT`). ეკრანზე — რაოდენობები და შენიღბული მნიშვნელობები.
🔐 პირადი ნომრის სვეტი არ იკითხება.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal, verify_database  # noqa: E402
from app.services import staff_import as S  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Staff import from one multi-sheet workbook (dry-run by default)")
    ap.add_argument("file")
    ap.add_argument("--book")
    ap.add_argument("--add-roles", action="store_true")
    ap.add_argument("--attach-email", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect-new", type=int)
    ap.add_argument("--expect-roles", type=int, default=0)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.apply and a.expect_new is None:
        print("--apply-სთან სავალდებულოა --expect-new N (dry-run-ის „ახალი ანგარიში“-ს რიცხვი).")
        return 2
    if a.book and ROOT in Path(a.book).resolve().parents:
        print("--book რეპოს გარეთ შეინახეთ (რეალური მონაცემია).")
        return 2
    try:
        verify_database()
        with SessionLocal() as db:
            sp = S.plan(db, Path(a.file).read_bytes(), add_roles=a.add_roles, attach_email=a.attach_email)
            print("DRY-RUN — ბაზაში არაფერი ჩაწერილა" if not a.apply else "APPLY — გეგმა:")
            print("\n".join(S.summary_lines(sp)))
            if a.book:
                Path(a.book).write_bytes(S.book(sp))
                print("Excel:", a.book)
            if not a.apply:
                db.rollback()
                return 0 if sp.ready else 1
            try:
                r = S.apply(db, sp, a.expect_new, a.expect_roles)
            except S.StaffImportAborted as exc:
                print(f"შეჩერდა: {exc}")
                return 1
    except Exception as exc:                                                 # noqa: BLE001
        print(f"ბაზის შეცდომა ({type(exc).__name__}) — ჩაწერა არ მოხდა, ცვლილებები უკან დაბრუნდა.")
        return 3
    print(f"ჩაიწერა: ახალი {r['created']}, როლი დაემატა {r['roles_added']}, ელფოსტა მიება {r['attached']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
