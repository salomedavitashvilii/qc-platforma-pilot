# -*- coding: utf-8 -*-
"""Pre-QC შედეგების ჩანაცვლება და საბოლოო წაშლა (სალომე, 2026-12-16).

• ჩანაცვლება: ახალი შედეგის მიღებისას იმავე ოქმის ძველი იშლება იმავე ტრანზაქციაში (preqc_ingest.receive).
• წაშლა: Admin — ერთი ოქმი, მონიშნული ჯგუფი ან ფილტრით ნაპოვნი ყველა (routes/preqc_delete.py).
• დაცვა: წაშლილ ოქმზე ინახება მხოლოდ ნომერი და ზღვრის დრო (`PreqcDeletion`). ზღვრამდე შემოწმებული შედეგი აღარ
  მიიღება; წაშლის შემდეგ ჩატარებული ახალი შემოწმება ჩვეულებრივ შედის.

🔐 რეალური QC (qc_items, ხარვეზები, სტატუსები, ისტორია, განაწილება) აქ არსად იცვლება: Pre-QC მასზე მიუთითებს
   და არა პირიქით. მომხმარებლის შენიშვნა რჩება — უქმდება მხოლოდ მისი ბმული წაშლილ შედეგზე."""
import datetime as dt
import hashlib

from sqlalchemy import delete, func, select, text, update

from ..models import (FeedbackNoteContext, PreqcDeletion, PreqcF2Note, PreqcMap, PreqcSurveyorLink, PreqcSurveyorName,
                      PreqcSurveyorRef, PreqcValidation)
from ..security import audit

LOCK_KEY = 420061                            # pg_advisory_xact_lock — მხოლოდ Pre-QC-ის ჩაწერები (cad_guard-ისგან ცალკე)
FUTURE_MAX = dt.timedelta(days=1)            # Desktop-ის საათის დასაშვები წინსწრება (დროის სარტყლის შეცდომაც ეტევა)
TBILISI = dt.timedelta(hours=4)
CHUNK = 500
AUDIT_ACTION = "preqc_results_deleted"
AUDIT_NUMBERS = 50
OLDER = "ამ ოქმზე უფრო ახალი Pre-QC შედეგი უკვე არსებობს — ძველი აღარ ინახება."
DELETED = "ამ ოქმის Pre-QC შედეგი ადმინისტრატორმა წაშალა — საჭიროა ახალი შემოწმება."
CHANGED = "სია შეიცვალა, სანამ ადასტურებდით. არაფერი წაშლილა — გადაამოწმეთ და ხელახლა დაადასტურეთ."


def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def write_lock(db):
    """ერთი საკეტი ტრანზაქციის ბოლომდე: მიღება (შედეგი, რუკა, F2) და წაშლა ერთმანეთს არ ერევა — ერთდროული ორი
    შედეგი ოქმზე ორს ვერ დატოვებს, წაშლისას მოსული რუკა / F2 ობლად ვერ დარჩება."""
    if db.new or db.dirty or db.deleted:
        raise RuntimeError("preqc_delete.write_lock: the session has pending changes")
    db.rollback()
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    else:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")


def _chunks(values):
    values = list(values)
    for start in range(0, len(values), CHUNK):
        yield values[start:start + CHUNK]


def _number():
    return PreqcValidation.payload["protocol"]["protocol_number"].as_string()


def older_results(db, number, validation_id, checked_at):
    """(ჩასანაცვლებელი ძველი შედეგების id-ები, უარის ტექსტი | None). რიგი იგივეა, რაც CURRENT_ORDER:
    შემოწმების დრო, ტოლობისას — უდიდესი validation_id."""
    gone = db.get(PreqcDeletion, number)
    if gone is not None and checked_at <= gone.checked_until:
        return [], DELETED
    rows = db.execute(select(PreqcValidation.checked_at, PreqcValidation.validation_id).where(_number() == number)).all()
    if any((at, vid) > (checked_at, validation_id) for at, vid in rows):
        return [], OLDER
    return [vid for _, vid in rows], None


def remove(db, ids) -> dict:
    """შედეგები და ყველაფერი, რაც მხოლოდ მათ ეკუთვნის. commit — გამომძახებელზე."""
    n = {"results": 0, "maps": 0, "f2": 0}
    for part in _chunks(ids):
        db.execute(update(FeedbackNoteContext).where(FeedbackNoteContext.validation_id.in_(part))
                   .values(validation_id=None).execution_options(synchronize_session=False))
        for model, key in ((PreqcMap, "maps"), (PreqcF2Note, "f2"), (PreqcSurveyorLink, None), (PreqcSurveyorRef, None),
                           (PreqcSurveyorName, None), (PreqcValidation, "results")):
            done = db.execute(delete(model).where(model.validation_id.in_(part))
                              .execution_options(synchronize_session=False)).rowcount
            if key:
                n[key] += done
    return n


# ── Admin ────────────────────────────────────────────────────────────────────────────────────
def filtered(q="", day_from=None, day_to=None):
    """ოქმების ფილტრი მიმდინარე (უახლესი) შედეგით: ნომრის დასაწყისი და შემოწმების დღე თბილისის დროით."""
    from .preqc_ingest import current_only
    stmt = select(PreqcValidation).where(current_only())
    if q:
        stmt = stmt.where(_number().like(f"{q}%"))
    if day_from:
        stmt = stmt.where(PreqcValidation.checked_at >= dt.datetime.combine(day_from, dt.time()) - TBILISI)
    if day_to:
        stmt = stmt.where(PreqcValidation.checked_at < dt.datetime.combine(day_to, dt.time()) + dt.timedelta(days=1) - TBILISI)
    return stmt


def numbers_of(db, stmt) -> list:
    return sorted(db.scalars(stmt.with_only_columns(_number())).all())


def counts_by_number(db, numbers) -> dict:
    out = {}
    for part in _chunks(numbers):
        hit = select(_number().label("number")).where(_number().in_(part)).subquery()
        out.update(db.execute(select(hit.c.number, func.count()).group_by(hit.c.number)).all())
    return out


def plan(db, numbers) -> dict:
    """რა წაიშლება ამ ოქმებზე — ყველა შენახული შედეგი (ძველიც). `token` იცვლება, თუ სია შეიცვალა."""
    rows = []
    for part in _chunks(sorted(set(numbers))):
        rows += db.execute(select(_number(), PreqcValidation.validation_id, PreqcValidation.checked_at)
                           .where(_number().in_(part))).all()
    ids = sorted(r[1] for r in rows)
    newest = {}
    for number, _, at in rows:
        newest[number] = max(at, newest.get(number, at))

    def having(model):
        return sum(db.scalar(select(func.count()).select_from(model).where(model.validation_id.in_(part))) for part in _chunks(ids))

    return {"numbers": sorted(newest), "newest": newest, "ids": ids, "maps": having(PreqcMap), "f2": having(PreqcF2Note),
            "token": hashlib.sha256("\n".join(ids).encode()).hexdigest()}


def delete_protocols(db, user, numbers, token, mode, request=None) -> dict:
    """საბოლოო წაშლა ერთ ტრანზაქციაში, write_lock-ის ქვეშ. `numbers` — callable: სია საკეტის შემდეგ თავიდან ითვლება.
    თუ დადასტურების შემდეგ რამე შეიცვალა (ახალი შედეგი მოვიდა) → ValueError და არაფერი იშლება."""
    write_lock(db)
    p = plan(db, numbers())
    if not p["ids"] or p["token"] != token:
        db.rollback()
        raise ValueError(CHANGED)
    now = now_utc()
    for part in _chunks(p["numbers"]):
        db.execute(delete(PreqcDeletion).where(PreqcDeletion.protocol_number.in_(part))
                   .execution_options(synchronize_session=False))
    # ზღვარი = წაშლის დრო; მომავლის თარიღით შენახული შედეგიც იფარება (FUTURE_MAX-ის ზემოთ მიღება ისედაც აკრძალულია)
    db.add_all(PreqcDeletion(protocol_number=n, checked_until=max(now, min(p["newest"][n], now + FUTURE_MAX)))
               for n in p["numbers"])
    done = dict(remove(db, p["ids"]), protocols=len(p["numbers"]))
    audit(db, user, AUDIT_ACTION, "preqc_results", None,
          dict(done, mode=mode, numbers=p["numbers"][:AUDIT_NUMBERS]), request)
    db.commit()
    return done
