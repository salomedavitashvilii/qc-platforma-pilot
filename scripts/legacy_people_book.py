# -*- coding: utf-8 -*-
"""ისტორიული QC Excel → ადამიანების შედარება პლატფორმის მომხმარებლებთან (Dry Run).

  python scripts/legacy_people_book.py "<QC სამუშაო.xlsx>" "<გამოსატანი.xlsx>"

🔐 ბაზაში არაფერი იწერება, მომხმარებელი არ იქმნება. ეკრანზე მხოლოდ რაოდენობები.
   გამოსატანი ფაილი რეალურ სახელებს შეიცავს — მხოლოდ თქვენს კომპიუტერში, რეპოს გარეთ.
"""
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db import SessionLocal  # noqa: E402
from app.services import legacy_people as LP  # noqa: E402
from app.services import legacy_review as LR  # noqa: E402


def main(src: str, out: str) -> int:
    out_p = Path(out)
    if ROOT in out_p.resolve().parents or out_p.resolve() == Path(src).resolve():
        print("გამოსატანი ფაილი რეპოს გარეთ და წყაროსგან განსხვავებული უნდა იყოს.")
        return 2
    content = Path(src).read_bytes()
    db = SessionLocal()
    try:
        res = LR.analyze(db, content, LR.team_sheets(content))
        rows = LP.plan(db, res)
        db.rollback()
    finally:
        db.close()
    out_p.write_bytes(LP.book(rows))
    for role, c in LP.summary(rows).items():
        print(f"{LP.ROLE_TEXT[role]}: სულ {sum(c.values())} | " + " | ".join(f"{LP.STATUS_TEXT[k]}: {v}" for k, v in c.items()))
    print("შენახულია:", out_p)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
