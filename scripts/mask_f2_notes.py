# -*- coding: utf-8 -*-
r"""ძველი F2 შენიშვნების ნიღბვა (`preqc_f2_notes`) არსებული `preqc_text.mask`-ით. ნაგულისხმევად მხოლოდ კითხვა.

    python -I scripts\mask_f2_notes.py                                      # dry-run: რაოდენობები და ვალიდაციის ID-ები
    python -I scripts\mask_f2_notes.py --apply --expect 24 --expect-left 0  # 🔐 Production-ზე მხოლოდ სალომეს ცალკე თანხმობით

--expect      რამდენი შენიშვნა უნდა შეიცვალოს (dry-run-ის „to change“); --expect-left — რამდენ შენიშვნაში რჩება
              11-ნიშნა რიცხვი, რომელიც ადამიანმა უნდა ნახოს. ნებისმიერი სხვაობა → არაფერი იწერება (exit 2).
იცვლება მხოლოდ text_json, char_count, nul_count, surrogate_count, text_sha256 — ერთ ტრანზაქციაში, სტრიქონების დაბლოკვით,
ჩაწერის შემდეგ ხელახალი შემოწმებით. ვალიდაცია, payload_digest, state და received_at უცვლელია. audit_log: რაოდენობები და ID-ები.
🔐 ტექსტი, ნომერი და hash არ იბეჭდება. ძველი hash არსად ინახება: ნიღბიან ტექსტთან ერთად ის პირადი ნომრის აღდგენას
   გაადვილებდა. უკან დაბრუნება მხოლოდ backup-ით. იდემპოტენტური: მეორე გაშვება — 0 ცვლილება."""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ACTION = "preqc_f2_mask"
CAD = re.compile(r"(?<!\d)\d{2,3}(?:\.\d{2,3}){3,}(?!\d)")
# mask()-ზე ფართო: 11 ციფრი ნებისმიერი ჰარით / ტაბით / ტირეთი / ხაზებით — მხოლოდ დასათვლელად, ადამიანის გადასაწყვეტია
WIDE = re.compile(r"(?<!\d)(?<!\d\.)\d(?:[\s\-\u00ad\u2010-\u2015\u2212]{0,8}\d){10}(?!\d|\.\d)")


class Refused(Exception):
    """არაფერი ჩაწერილა. ტექსტი ამ შეტყობინებაში არასოდეს შედის."""


def masked(row):
    """(ახალი სვეტები | None, ნიღბების რაოდენობა, რჩება თუ არა ადამიანის სანახავი ნომერი). შეუსაბამო სტრიქონი → Refused."""
    from app.services import preqc_f2 as F2, preqc_text as T
    old = json.loads(row.text_json)
    if len(old) != row.char_count or F2.digest(old) != row.text_sha256:
        raise Refused(f"{row.validation_id}: stored text does not match its char_count / sha256")
    new = T.mask(old)
    kinds = {"pid": T.PID_MASK, "phone": T.PHONE_MASK, "number": T.NUMBER_MASK, "email": T.EMAIL_MASK}
    hits = Counter({k: new.count(m) - old.count(m) for k, m in kinds.items()})
    left = any(not T._WORK_ONLY.search(T._before(m)) and (T._PERSON_LABEL.search(T._before(m)) or not T._separate(m))
               for m in WIDE.finditer(new))
    if new == old:
        return None, hits, left
    parts = re.split("|".join(re.escape(m) for m in kinds.values()), new)
    if T.mask(new) != new or CAD.findall(new) != CAD.findall(old) \
            or not re.fullmatch("(?:.+?)".join(map(re.escape, parts)), old, re.S):
        raise Refused(f"{row.validation_id}: masking would change more than the personal value")
    return {"text_json": json.dumps(new, ensure_ascii=True), "char_count": len(new), "nul_count": new.count("\x00"),
            "surrogate_count": F2._surrogates(new), "text_sha256": F2.digest(new)}, hits, left


def plan(db, lock=False):
    from sqlalchemy import select
    from app.models import PreqcF2Note
    q = select(PreqcF2Note).where(PreqcF2Note.text_json.is_not(None)).order_by(PreqcF2Note.validation_id)
    rows = db.scalars(q.with_for_update() if lock else q).all()
    changes, hits, left = [], Counter(), []
    for r in rows:
        new, h, open_number = masked(r)
        hits += h
        if new:
            changes.append((r, new))
        if open_number:
            left.append(r.validation_id)
    return {"notes": len(rows), "changes": changes, "hits": dict(hits), "left": left}


def apply(db, expect, expect_left):
    """ერთი ტრანზაქცია; commit მხოლოდ მაშინ, თუ ორივე რაოდენობა და ჩაწერის შემდეგ შემოწმება ემთხვევა."""
    from app.security import audit
    try:
        p = plan(db, lock=True)
        if (len(p["changes"]), len(p["left"])) != (expect, expect_left):
            raise Refused(f"expected {expect} to change / {expect_left} left, found {len(p['changes'])} / {len(p['left'])}")
        ids = [r.validation_id for r, _ in p["changes"]]
        for row, new in p["changes"]:
            for k, v in new.items():
                setattr(row, k, v)
        if ids:
            audit(db, None, ACTION, entity="preqc_f2", detail={"changed": len(ids), "masks": p["hits"],
                                                               "left": len(p["left"]), "validation_ids": ids})
        db.flush()
        db.expire_all()
        after = plan(db)
        if after["changes"] or after["notes"] != p["notes"] or len(after["left"]) != expect_left:
            raise Refused("the check after writing failed")
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mask personal values in stored F2 notes (read-only by default)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--expect", type=int)
    ap.add_argument("--expect-left", type=int)
    a = ap.parse_args(argv)
    if a.apply and (a.expect is None or a.expect_left is None):
        ap.error("--apply needs --expect and --expect-left from a dry-run")
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from app.db import SessionLocal, engine
    print(f"database: {engine.dialect.name} · mode: {'APPLY' if a.apply else 'dry-run'}")
    try:
        with SessionLocal() as db:
            if engine.dialect.name == "postgresql":
                if not a.apply:
                    db.execute(text("SET TRANSACTION READ ONLY"))
                db.execute(text("SET LOCAL lock_timeout = '5s'"))
                db.execute(text("SET LOCAL statement_timeout = '60s'"))
            p = apply(db, a.expect, a.expect_left) if a.apply else plan(db)
            ids = [] if a.apply else [r.validation_id for r, _ in p["changes"]]
            if not a.apply:
                db.rollback()
    except Refused as e:
        print(f"REFUSED, nothing written: {e}")
        return 2
    except SQLAlchemyError as e:                     # 🔐 შეცდომის ტექსტს პარამეტრები (შენიშვნა) ახლავს — იბეჭდება მხოლოდ ტიპი
        print(f"DATABASE ERROR, nothing written: {type(e).__name__}")
        return 3
    print(f"notes with text: {p['notes']}\n{'changed' if a.apply else 'to change'}: {len(p['changes'])}\nmasks: {p['hits']}")
    for v in ids:
        print(f"  {v}")
    print(f"left for a human (11-digit number still open): {len(p['left'])}")
    for v in p["left"]:
        print(f"  {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
