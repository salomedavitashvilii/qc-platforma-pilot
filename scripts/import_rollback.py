# -*- coding: utf-8 -*-
"""
Distributor-ის იმპორტის გაუქმება — ერთი `ImportRun`-ის ოქმების სრული წაშლა.

იშლება მხოლოდ ის ოქმები, რომლებიც ამ იმპორტმა **შექმნა** (`QcEvent` action=assigned,
data.source = Distributor, data.import_run = N). იმპორტამდე არსებული ოქმი, რომელიც ფაილში
`same` / `conflict_*` / `locked` იყო, არ ეხება.

ოქმთან ერთად იშლება: ისტორია (`qc_events`), მიკუთვნებები — ამზომველი / მენეჯერი (`item_people`),
ხარვეზის კოდები, QC შეფასებები, სტატუსის მოთხოვნები, „ახლა ხსნის“, წერილები, დანართები (ჩანაწერი
და, თუ ამ კომპიუტერზეა, ფაილიც). Pre-QC-ის შემოწმებები არ იშლება — მხოლოდ ოქმთან კავშირი ცარიელდება.
ბოლოს იშლება თავად `import_runs`-ის ჩანაწერი („ბოლო იმპორტები“) და აუდიტში იწერება
`distributor_import_rolled_back` (ოქმის ნომრები და რაოდენობა — სახელები არა).

ყველაფერი ერთ ტრანზაქციაშია: შეცდომისას არაფერი იცვლება.

  python scripts/import_rollback.py --run 1                          # მხოლოდ ჩვენება (არაფერი იწერება)
  python scripts/import_rollback.py --run 1 --apply --expect 43      # წაშლა; --expect = ნაჩვენები რაოდენობა

ბაზა — `QCP_DATABASE_URL` (Render-ის PostgreSQL: External Database URL). 🔐 რეალურ ბაზაზე უშვებს
ადამიანი; აგენტი — მხოლოდ დემოზე (`app/config.py` აგენტს რეალურ ბაზას არ აძლევს).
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
from app.models import (Attachment, AuditLog, EmailMessage, ImportRun, ItemPerson, PreqcCheck,  # noqa: E402
                        PreqcValidation, Presence, QcEvent, QcItem, QcItemCode, QcReview, VerdictRequest)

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


def summary(db, run, ids):
    items = []
    for chunk in _chunks(ids):
        items += db.execute(select(QcItem.id, QcItem.protocol_number, QcItem.state, QcItem.verdict)
                            .where(QcItem.id.in_(chunk))).all()
    items.sort(key=lambda r: r.protocol_number)
    touched = [r for r in items if r.state != D.PENDING or r.verdict]
    counts = {}
    for label, model, col in (("ისტორიის ჩანაწერი", QcEvent, QcEvent.item_id),
                              ("მიკუთვნება (ამზომველი/მენეჯერი)", ItemPerson, ItemPerson.item_id),
                              ("QC შეფასება", QcReview, QcReview.item_id),
                              ("სტატუსის მოთხოვნა", VerdictRequest, VerdictRequest.item_id),
                              ("ხარვეზის კოდი", QcItemCode, QcItemCode.item_id),
                              ("წერილი", EmailMessage, EmailMessage.item_id),
                              ("დანართი", Attachment, Attachment.item_id),
                              ("Pre-QC შემოწმება (კავშირი გაწყდება)", PreqcCheck, PreqcCheck.item_id),
                              ("Pre-QC ვალიდაცია (კავშირი გაწყდება)", PreqcValidation, PreqcValidation.item_id)):
        n = 0
        for chunk in _chunks(ids):
            n += len(db.scalars(select(col).where(col.in_(chunk))).all())
        counts[label] = n
    return items, touched, counts


def rollback(db, run, ids) -> list[str]:
    """წაშლა ერთ ტრანზაქციაში (commit — გამომძახებელი). აბრუნებს დანართის ფაილების სახელებს."""
    files = []
    for chunk in _chunks(ids):
        files += db.scalars(select(Attachment.stored_name).where(Attachment.item_id.in_(chunk))).all()
        for model in (EmailMessage, VerdictRequest, QcReview, Presence, Attachment, QcEvent,
                      ItemPerson, QcItemCode):
            db.execute(delete(model).where(model.item_id.in_(chunk)))
        for model in (PreqcCheck, PreqcValidation):
            db.execute(update(model).where(model.item_id.in_(chunk)).values(item_id=None))
        db.execute(delete(QcItem).where(QcItem.id.in_(chunk)))
    db.delete(run)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Distributor-ის იმპორტის გაუქმება (ოქმები + ისტორია)")
    ap.add_argument("--run", type=int, required=True, help="იმპორტის # („ბოლო იმპორტები“ ცხრილში)")
    ap.add_argument("--apply", action="store_true", help="წაშლა (მის გარეშე — მხოლოდ ჩვენება)")
    ap.add_argument("--expect", type=int, help="--apply-თან სავალდებულო: ნაჩვენები ოქმების რაოდენობა")
    a = ap.parse_args(argv)

    print(f"ბაზა: {_target(DATABASE_URL)}")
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
        items, touched, counts = summary(db, run, ids)
        print(f"\nწასაშლელი ოქმი: {len(items)}")
        for label, n in counts.items():
            print(f"  {label}: {n}")
        states = Counter(r.state for r in items)
        print("  სტატუსები: " + ", ".join(f"{D.STATE_LABELS.get(s, s)} — {n}"
                                         for s, n in states.most_common()))
        if touched:
            print(f"\n⚠ {len(touched)} ოქმზე მუშაობა უკვე დაწყებულია (სტატუსი ან შეფასება) — ისიც წაიშლება:")
            for r in touched:
                print(f"    {r.protocol_number}  ({r.state}{', ' + r.verdict if r.verdict else ''})")
        print("\nოქმის ნომრები: " + ", ".join(r.protocol_number for r in items))

        if not a.apply:
            print(f"\nარაფერი წაშლილა. წასაშლელად: --run {run.id} --apply --expect {len(items)}")
            return 0
        if a.expect != len(items):
            print(f"\n✗ --expect ({a.expect}) ≠ ნაპოვნი ოქმები ({len(items)}). არაფერი წაშლილა.")
            return 3

        protocols = [r.protocol_number for r in items]
        files = rollback(db, run, ids)
        db.add(AuditLog(actor_id=None, action="distributor_import_rolled_back", entity="import_run",
                        entity_id=a.run, detail={"items": len(protocols), "protocols": protocols,
                                                 "states": dict(states), "filename": src.get("filename"),
                                                 "sha256": src.get("sha256"), "by": "scripts/import_rollback.py"}))
        db.commit()
        print(f"\n✓ წაიშალა: {len(protocols)} ოქმი და იმპორტი #{a.run}.")
        left = 0
        for name in files:
            p = UPLOAD_DIR / name
            if p.is_file():
                p.unlink()
            else:
                left += 1
        if files:
            print(f"  დანართის ფაილი: {len(files) - left} წაიშალა; {left} ამ კომპიუტერზე არ არის "
                  f"(სერვერის დისკზე თუ დარჩა — ჩანაწერი აღარ მიუთითებს).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
