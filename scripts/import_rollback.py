# -*- coding: utf-8 -*-
"""
Distributor-ის იმპორტის გაუქმება — ერთი `ImportRun`-ის ოქმების სრული წაშლა.

იშლება მხოლოდ ის ოქმები, რომლებიც ამ იმპორტმა **შექმნა** (`QcEvent` action=assigned,
data.source = Distributor, data.import_run = N). იმპორტამდე არსებული ოქმი, რომელიც ფაილში
`same` / `conflict_*` / `locked` იყო, არ ეხება.

ოქმთან ერთად იშლება: ისტორია (`qc_events`), მიკუთვნებები — ამზომველი / მენეჯერი (`item_people`),
ხარვეზის კოდები, QC შეფასებები, სტატუსის მოთხოვნები, „ახლა ხსნის“, წერილები, დანართები (ჩანაწერი
და, თუ ამ კომპიუტერზეა, ფაილიც). Pre-QC-ის შემოწმებები არ იშლება — მხოლოდ ოქმთან კავშირი ცარიელდება.
შენიშვნები (`feedback_notes`) რჩება — მხოლოდ ოქმის ბმული ცარიელდება.
🔐 ოქმი, რომელზეც პლატფორმაში უკვე იმუშავეს (სტატუსი / შეფასება / ახალი მოვლენა / ფაილი / წერილი / მოთხოვნა /
   შენიშვნა), ნაგულისხმევად **არ** იშლება — მხოლოდ ცხადი `--include-touched`-ით. „ახლა ხსნის“ (ნახვა) არ ითვლება.
`import_runs`-ის ჩანაწერი („ბოლო იმპორტები“) იშლება მხოლოდ მაშინ, თუ იმპორტის ყველა ოქმი წაიშალა; აუდიტში
იწერება `distributor_import_rolled_back` (ოქმის ნომრები და რაოდენობა — სახელები არა).

ყველაფერი ერთ ტრანზაქციაშია: შეცდომისას არაფერი იცვლება.

  python scripts/import_rollback.py --run 1                          # მხოლოდ ჩვენება (არაფერი იწერება)
  python scripts/import_rollback.py --run 1 --apply --expect 43      # წაშლა; --expect = ნაჩვენები რაოდენობა

ბაზა — `QCP_DATABASE_URL` (Render-ის Shell-ში უკვე დაყენებულია; PostgreSQL-ზე მოწმდება QCP_DATABASE_EXPECT).
🔐 რეალურ ბაზაზე უშვებს ადამიანი; აგენტი — მხოლოდ დემოზე (`app/config.py` აგენტს რეალურ ბაზას არ აძლევს).
"""
import argparse
import os
import secrets
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
# სესიებს სკრიპტი არ იყენებს; config.py კი სერვერის ბაზასთან გასაღებს ითხოვს — ერთჯერადი, არსად ინახება.
os.environ.setdefault("QCP_SESSION_SECRET", secrets.token_urlsafe(48))

from sqlalchemy import create_engine, delete, select, update  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import domain as D  # noqa: E402
from app.config import DATABASE_URL, UPLOAD_DIR  # noqa: E402
from app.models import (Attachment, AuditLog, EmailMessage, FeedbackNote, ImportRun, ItemPerson,  # noqa: E402
                        PreqcCheck, PreqcValidation, Presence, QcEvent, QcItem, QcItemCode, QcReview,
                        VerdictRequest)

CHUNK = 500


def _chunks(ids):
    ids = list(ids)
    for i in range(0, len(ids), CHUNK):
        yield ids[i:i + CHUNK]


def _target(url: str) -> str:
    u = make_url(url)
    if u.drivername.startswith("sqlite"):
        return f"SQLite: {u.database}"
    return f"{u.drivername}: {u.host or ''}/{u.database or ''}"


def run_item_ids(db, run_id: int) -> list[int]:
    """ამ იმპორტის მიერ შექმნილი ოქმები — „assigned“ მოვლენით, რომელიც ამ run-ს ასახელებს."""
    ids = set()
    for item_id, data in db.execute(select(QcEvent.item_id, QcEvent.data).where(QcEvent.action == "assigned")):
        if isinstance(data, dict) and data.get("source") == D.IMPORT_SOURCE_DISTRIBUTOR \
                and str(data.get("import_run")) == str(run_id):
            ids.add(item_id)
    return sorted(ids)


def _count_by_item(db, col, ids) -> Counter:
    c = Counter()
    for chunk in _chunks(ids):
        for (iid,) in db.execute(select(col).where(col.in_(chunk))):
            c[iid] += 1
    return c


def worked(db, ids) -> dict:
    """{item_id: [მიზეზები]} — ოქმები, რომლებზეც პლატფორმაში უკვე იმუშავეს. „ახლა ხსნის“ (ნახვა) არ ითვლება."""
    out = {}
    items = {}
    for chunk in _chunks(ids):
        for r in db.execute(select(QcItem.id, QcItem.state, QcItem.verdict, QcItem.draft_saved_at)
                            .where(QcItem.id.in_(chunk))):
            items[r.id] = r
    events = _count_by_item(db, QcEvent.item_id, ids)                 # 1 = მხოლოდ იმპორტის „assigned“
    extra = [(QcReview.item_id, "QC შეფასება"), (Attachment.item_id, "ფაილი"), (EmailMessage.item_id, "წერილი"),
             (VerdictRequest.item_id, "სტატუსის მოთხოვნა"), (FeedbackNote.item_id, "შენიშვნა")]
    counts = {label: _count_by_item(db, col, ids) for col, label in extra}
    for iid, r in items.items():
        why = []
        if r.state != D.PENDING:
            why.append(f"სტატუსი: {D.STATE_LABELS.get(r.state, r.state)}")
        if r.verdict:
            why.append(f"შეფასება: {r.verdict}")
        if r.draft_saved_at:
            why.append("შენახული სამუშაო ვერსია")
        if events.get(iid, 0) > 1:
            why.append(f"ისტორიაში {events[iid] - 1} ახალი ჩანაწერი")
        why += [label for label, c in counts.items() if c.get(iid)]
        if why:
            out[iid] = why
    return out


def summary(db, ids):
    items = []
    for chunk in _chunks(ids):
        items += db.execute(select(QcItem.id, QcItem.protocol_number, QcItem.state, QcItem.verdict)
                            .where(QcItem.id.in_(chunk))).all()
    items.sort(key=lambda r: r.protocol_number)
    counts = {}
    for label, col in (("ისტორიის ჩანაწერი", QcEvent.item_id), ("მიკუთვნება (ამზომველი/მენეჯერი)", ItemPerson.item_id),
                       ("QC შეფასება", QcReview.item_id), ("სტატუსის მოთხოვნა", VerdictRequest.item_id),
                       ("ხარვეზის კოდი", QcItemCode.item_id), ("წერილი", EmailMessage.item_id),
                       ("დანართი", Attachment.item_id), ("შენიშვნა (ბმული გასუფთავდება)", FeedbackNote.item_id),
                       ("Pre-QC შემოწმება (კავშირი გაწყდება)", PreqcCheck.item_id),
                       ("Pre-QC ვალიდაცია (კავშირი გაწყდება)", PreqcValidation.item_id)):
        counts[label] = sum(_count_by_item(db, col, ids).values())
    return items, counts


def rollback(db, run, ids, drop_run: bool) -> list[str]:
    """წაშლა ერთ ტრანზაქციაში (commit — გამომძახებელი). აბრუნებს დანართის ფაილების სახელებს."""
    files = []
    for chunk in _chunks(ids):
        files += db.scalars(select(Attachment.stored_name).where(Attachment.item_id.in_(chunk))).all()
        for model in (EmailMessage, VerdictRequest, QcReview, Presence, Attachment, QcEvent,
                      ItemPerson, QcItemCode):
            db.execute(delete(model).where(model.item_id.in_(chunk)))
        for model in (PreqcCheck, PreqcValidation, FeedbackNote):        # ჩანაწერი რჩება, ბმული ცარიელდება
            db.execute(update(model).where(model.item_id.in_(chunk)).values(item_id=None))
        db.execute(delete(QcItem).where(QcItem.id.in_(chunk)))
    if drop_run:
        db.delete(run)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Distributor-ის იმპორტის გაუქმება (ოქმები + ისტორია)")
    ap.add_argument("--run", type=int, required=True, help="იმპორტის # („ბოლო იმპორტები“ ცხრილში)")
    ap.add_argument("--apply", action="store_true", help="წაშლა (მის გარეშე — მხოლოდ ჩვენება)")
    ap.add_argument("--expect", type=int, help="--apply-თან სავალდებულო: წასაშლელი ოქმების ნაჩვენები რაოდენობა")
    ap.add_argument("--include-touched", action="store_true",
                    help="ის ოქმებიც წაიშალოს, რომლებზეც პლატფორმაში უკვე იმუშავეს (ცხადი გადაწყვეტილება)")
    a = ap.parse_args(argv)

    print(f"ბაზა: {_target(DATABASE_URL)}")
    from app.db import verify_database                                   # PostgreSQL: მხოლოდ QCP_DATABASE_EXPECT ბაზა
    verify_database()
    engine = create_engine(DATABASE_URL, future=True)
    with Session(engine) as db:
        run = db.get(ImportRun, a.run)
        if run is None or run.kind != D.IMPORT_KIND_DISTRIBUTOR:
            print(f"✗ Distributor-ის იმპორტი #{a.run} ვერ მოიძებნა.")
            return 2
        src = run.source or {}
        print(f"იმპორტი #{run.id}: {run.at:%d.%m.%Y %H:%M} · ფაილი {src.get('filename', '—')} · "
              f"ჩაწერილი {run.item_count}")
        ids = run_item_ids(db, run.id)
        items, counts = summary(db, ids)
        busy = worked(db, ids)
        delete_ids = [r.id for r in items if a.include_touched or r.id not in busy]
        keep = [r for r in items if r.id not in delete_ids]
        print(f"\nიმპორტის ოქმი: {len(items)} · წაიშლება: {len(delete_ids)} · რჩება (იმუშავეს): {len(keep)}")
        for label, n in counts.items():
            print(f"  {label} (ყველა {len(items)} ოქმზე): {n}")
        states = Counter(r.state for r in items)
        print("  სტატუსები: " + ", ".join(f"{D.STATE_LABELS.get(s, s)} — {n}" for s, n in states.most_common()))
        if busy:
            print(f"\n⚠ {len(busy)} ოქმზე პლატფორმაში უკვე იმუშავეს"
                  + (" — --include-touched-ით ესენიც წაიშლება:" if a.include_touched else
                     " — ნაგულისხმევად **არ** წაიშლება (წასაშლელად საჭიროა --include-touched):"))
            for r in items:
                if r.id in busy:
                    print(f"    {r.protocol_number}: " + "; ".join(busy[r.id]))
        print("\nწასაშლელი ოქმის ნომრები: " + (", ".join(r.protocol_number for r in items if r.id in delete_ids) or "—"))
        drop_run = len(keep) == 0
        print("„ბოლო იმპორტების“ ჩანაწერი: " + ("წაიშლება" if drop_run else "რჩება (ზოგი ოქმი რჩება)"))

        if not a.apply:
            flag = " --include-touched" if a.include_touched else ""
            print(f"\nარაფერი წაშლილა. წასაშლელად: --run {run.id}{flag} --apply --expect {len(delete_ids)}")
            return 0
        if a.expect != len(delete_ids):
            print(f"\n✗ --expect ({a.expect}) ≠ წასაშლელი ოქმები ({len(delete_ids)}). არაფერი წაშლილა.")
            return 3
        if not delete_ids:
            print("\nწასაშლელი არაფერია.")
            return 0

        protocols = [r.protocol_number for r in items if r.id in delete_ids]
        files = rollback(db, run, delete_ids, drop_run)
        if not drop_run:
            report = dict(run.report or {})
            report["rolled_back_partial"] = {"deleted": len(protocols), "kept": [r.protocol_number for r in keep]}
            run.report = report
        db.add(AuditLog(actor_id=None, action="distributor_import_rolled_back", entity="import_run",
                        entity_id=a.run, detail={"items": len(protocols), "protocols": protocols,
                                                 "kept": [r.protocol_number for r in keep],
                                                 "include_touched": a.include_touched,
                                                 "filename": src.get("filename"), "sha256": src.get("sha256"),
                                                 "by": "scripts/import_rollback.py"}))
        db.commit()
        print(f"\n✓ წაიშალა: {len(protocols)} ოქმი" + (f" და იმპორტი #{a.run}." if drop_run else
                                                     f"; იმპორტი #{a.run} რჩება ({len(keep)} ოქმით)."))
        left = sum(1 for name in files if not (UPLOAD_DIR / name).is_file())
        for name in files:
            p = UPLOAD_DIR / name
            if p.is_file():
                p.unlink()
        if files:
            print(f"  დანართის ფაილი: {len(files) - left} წაიშალა; {left} ამ სერვერზე არ არის.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
