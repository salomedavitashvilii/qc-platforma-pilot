# -*- coding: utf-8 -*-
"""ისტორიული QC Excel → გადასამოწმებელი წიგნი (უსტატუსო · ორაზროვანი დუბლიკატები · სხვა საკითხები).

  python scripts/legacy_review_book.py "<QC სამუშაო.xlsx>" "<გამოსატანი.xlsx>"

🔐 Dry Run: ბაზაში არაფერი იწერება (მხოლოდ კითხვა, ტრანზაქცია უკან ბრუნდება). წყარო არ იცვლება.
   ეკრანზე მხოლოდ რაოდენობები იბეჭდება — არც სახელი, არც ოქმი, არც კომენტარი.
   გამოსატანი ფაილი რეალურ მონაცემს შეიცავს: შეინახეთ მხოლოდ თქვენს კომპიუტერში, არა რეპოში.
"""
import hashlib
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal  # noqa: E402
from app.services import legacy_book as LB  # noqa: E402
from app.services import legacy_review as LR  # noqa: E402


def main(src: str, out: str) -> int:
    src_p, out_p = Path(src), Path(out)
    if out_p.resolve() == src_p.resolve():
        print("გამოსატანი ფაილი წყაროს არ უნდა დაემთხვეს.")
        return 2
    if ROOT in out_p.resolve().parents:
        print("გამოსატანი ფაილი რეპოს გარეთ შეინახეთ (რეალური მონაცემია).")
        return 2
    content = src_p.read_bytes()
    teams = LR.team_sheets(content)
    db = SessionLocal()
    try:
        res = LR.analyze(db, content, teams)
        data = LR.load_decisions(db)
        body = LB.build(res, data)
        db.rollback()
    finally:
        db.close()
    out_p.write_bytes(body)
    cats = Counter(i["cat"] for i in res["issues"])
    print("წყარო sha256:", hashlib.sha256(content).hexdigest()[:12], "| ფურცლები:", len(teams), "+ სპორადული")
    print("ჩანაწერები:", res["records"], "| დასრულებული:", res["closed"], "| დაუსრულებელი:", res["open"])
    print("წიგნში — უსტატუსო:", cats["status_unknown"], "| დუბლიკატები:", cats["dup_in_file"],
          "| სხვა საკითხები:", sum(cats[c] for c in LB.OTHER_CATS))
    print("შენახულია:", out_p)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
