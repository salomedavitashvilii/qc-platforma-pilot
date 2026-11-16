# -*- coding: utf-8 -*-
"""ისტორიული QC Excel → პლატფორმა. ნაგულისხმევად DRY-RUN (**read-only** ტრანზაქცია), HTTP timeout-ის გარეშე.

    python scripts/legacy_import_xlsx.py "<QC სამუშაო.xlsx>" [--review "<შევსებული წიგნი>.xlsx"] [--report "<გარეთ>.xlsx"]
    python scripts/legacy_import_xlsx.py "<QC სამუშაო.xlsx>" --review "<წიგნი>.xlsx" --apply --expect-created N

  --review PATH        შევსებული გადასამოწმებელი წიგნი (legacy_book) — უსტატუსო / დუბლიკატები / სხვა საკითხები.
  --report PATH        დეტალური ანგარიში: რა შეიქმნება ეტაპების მიხედვით, რა გამოტოვდება, რა რჩება გადასაწყვეტი.
  --apply              ერთი ტრანზაქცია (`legacy_write.run_import`); ბლოკირებულია, სანამ `IMPORT_ENABLED=False`,
                       ერთი პრობლემაც გადაუწყვეტელია, ან `--expect-created` Dry Run-ის რიცხვს არ ემთხვევა.

🔐 ნაწილობრივი იმპორტი შეუძლებელია: commit მხოლოდ ბოლოს; ნებისმიერი შეცდომა / შეწყვეტა → rollback.
🔐 პლატფორმის არსებული ოქმი არასოდეს იცვლება (`exists_*` → გამოტოვება ან ცალკე ისტორიის შენიშვნა).
🔐 ბაზა — `QCP_DATABASE_URL` (+ `QCP_DATABASE_EXPECT`). ეკრანზე მხოლოდ რაოდენობები. ანგარიში — რეპოს გარეთ.
"""
import argparse
import hashlib
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import domain as D  # noqa: E402
from app.db import SessionLocal, verify_database  # noqa: E402
from app.services import legacy_book as LB  # noqa: E402
from app.services import legacy_review as LR  # noqa: E402
from app.services import legacy_write as W  # noqa: E402


def read_only(db):
    """PostgreSQL: ტრანზაქციის დონეზე (rollback-ით სრულდება). SQLite: კავშირის დონეზე — `release()` აბრუნებს."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION READ ONLY"))
    else:
        db.execute(text("PRAGMA query_only = ON"))


def release(db):
    db.rollback()
    if db.get_bind().dialect.name != "postgresql":
        db.execute(text("PRAGMA query_only = OFF"))
        db.commit()


def dry_run(db, content, review):
    """→ (result, data, plan | None, ანგარიშის რიცხვები). ბაზაში არაფერი იწერება."""
    res = LR.analyze(db, content, LR.team_sheets(content))
    data = LR.load_decisions(db)
    answers, errors = ({}, [])
    if review is not None:
        answers, errors = LB.read(review, res)
        data = LB.with_answers(data, answers)
    rv = LR.review(res, data)
    pl, plan_error = None, None
    if not errors and rv["ready"]:
        try:
            pl = W.plan(res, data)
        except W.PlanError as e:
            plan_error = str(e)
    rep = {"records": res["records"], "keys": len(res["groups"]), "pending": rv["pending"], "blocking": rv["blocking"],
           "review_answers": len(answers), "review_errors": len(errors), "plan_error": plan_error,
           "pending_by_cat": {c: v["pending"] for c, v in rv["cats"].items() if v["pending"]},
           "blocking_by_cat": {c: v["blocking"] for c, v in rv["cats"].items() if v["blocking"]}}
    if pl is not None:
        states = Counter(L_state(c) for c in pl["creates"])
        rep.update(created=len(pl["creates"]), history_rows=sum(len(c["history"]) for c in pl["creates"]),
                   notes_on_existing=len(pl["notes"]), excluded=len(pl["excluded"]), created_by_state=dict(states))
    return res, data, pl, rep, errors


def L_state(c):
    from app.services import legacy_import as L
    return L.derive_state(W._effective(c["current"], c["opts"]))[0]


def write_report(path, rep, errors):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "შეჯამება"
    for k, v in rep.items():
        ws.append([k, str(v)])
    es = wb.create_sheet("წიგნის შეცდომები")
    es.append(["შეცდომა"])
    for e in errors:
        es.append([e])
    wb.save(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Historical QC Excel import (read-only dry-run by default)")
    ap.add_argument("file")
    ap.add_argument("--review")
    ap.add_argument("--report")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect-created", type=int)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    for p in (a.report,):
        if p and ROOT in Path(p).resolve().parents:
            print("ანგარიში რეპოს გარეთ შეინახეთ (რეალური მონაცემია).")
            return 2
    if a.apply and (a.expect_created is None or not a.review):
        print("--apply-სთან სავალდებულოა --review და --expect-created N (Dry Run-ის „created“).")
        return 2
    content = Path(a.file).read_bytes()
    review = Path(a.review).read_bytes() if a.review else None
    try:
        verify_database()
        with SessionLocal() as db:
            read_only(db)
            try:
                _res, _data, pl, rep, errors = dry_run(db, content, review)
            finally:
                release(db)
        print("DRY-RUN (read-only) — ბაზაში არაფერი ჩაწერილა")
        for k, v in rep.items():
            print(f"  {k}: {v}")
        if a.report:
            write_report(a.report, rep, errors)
            print("ანგარიში:", a.report)
        if not a.apply:
            return 0 if pl is not None else 1
        if pl is None:
            print("შეჩერდა: იმპორტი მზად არ არის (გადასაწყვეტი / ბლოკირებული / წიგნის შეცდომა).")
            return 1
        if rep["created"] != a.expect_created:
            print(f"შეჩერდა: მოსალოდნელი {a.expect_created}, გეგმაშია {rep['created']} — ჩაწერა არ მოხდა.")
            return 1
        with SessionLocal() as db:
            from sqlalchemy import select
            from app.models import User, UserRole
            admin = db.scalar(select(User).where(User.active.is_(True), User.roles.any(UserRole.role == D.ADMIN))
                              .order_by(User.id).limit(1))           # აუდიტის ავტორი
            run = W.run_import(db, content, LR.team_sheets(content), admin,
                               expected_sha=hashlib.sha256(content).hexdigest(), filename=Path(a.file).name,
                               review_content=review, expected_review_sha=hashlib.sha256(review).hexdigest())
            print(f"ჩაიწერა: იმპორტი #{run.id}, ოქმები {run.item_count}. გაუქმება — rollback_plan({run.id}).")
    except PermissionError as exc:
        print(f"შეჩერდა: {exc}")
        return 1
    except W.PlanError as exc:
        print(f"შეჩერდა: {exc}")
        return 1
    except Exception as exc:                                                 # noqa: BLE001
        print(f"ბაზის შეცდომა ({type(exc).__name__}) — ჩაწერა არ მოხდა, ცვლილებები უკან დაბრუნდა.")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
