# -*- coding: utf-8 -*-
"""Distributor-ის ერთი იმპორტის გაუქმება — ბრაუზერიდან (ადმინი) და `scripts/import_rollback.py`-დან, ერთი ლოგიკით.

🔐 ეხება **მხოლოდ** არჩეული იმპორტის მიერ შექმნილ ოქმებს: `qc_events` action=assigned, data.source = Distributor,
   data.import_run = N. სხვა იმპორტის ოქმი ვერ მოხვდება:
   • თუ არჩეულ ოქმს სხვა იმპორტის „assigned“ ნიშანიც აქვს → გაუქმება იბლოკება;
   • სხვა იმპორტების ოქმების რაოდენობა ტრანზაქციის შიგნით მოწმდება წაშლამდე და შემდეგ — შეიცვალა → rollback.
🔐 ოქმი, რომელზეც პლატფორმაში უკვე იმუშავეს, ნაგულისხმევად რჩება (მხოლოდ ცხადი `include_touched`).
🔐 შესრულება — მხოლოდ იმავე გეგმით (hash), რაც ადამიანმა ნახა; ერთი ტრანზაქცია; აუდიტი.
"""
import hashlib
import json
from collections import Counter

from sqlalchemy import delete, select, update

from .. import domain as D
from ..models import (Attachment, AuditLog, EmailMessage, FeedbackNote, ImportRun, ItemPerson, PreqcCheck,
                      PreqcValidation, Presence, QcEvent, QcItem, QcItemCode, QcReview, VerdictRequest)

CHUNK = 500


class RollbackError(ValueError):
    pass


def _chunks(ids):
    ids = list(ids)
    for i in range(0, len(ids), CHUNK):
        yield ids[i:i + CHUNK]


def _runs_by_item(db) -> dict:
    """item_id → {Distributor-ის იმპორტის ნომრები, რომლებმაც ეს ოქმი „assigned“-ით შექმნეს}."""
    out = {}
    for item_id, data in db.execute(select(QcEvent.item_id, QcEvent.data).where(QcEvent.action == "assigned")
                                    .execution_options(include_hidden=True)):          # T-072: დამალულიც
        if isinstance(data, dict) and data.get("source") == D.IMPORT_SOURCE_DISTRIBUTOR and data.get("import_run"):
            out.setdefault(item_id, set()).add(str(data["import_run"]))
    return out


def run_item_ids(db, run_id: int) -> list[int]:
    return sorted(i for i, runs in _runs_by_item(db).items() if str(run_id) in runs)


def other_runs_counts(db, run_id: int) -> dict:
    """{სხვა იმპორტის ნომერი: ოქმების რაოდენობა ბაზაში} — დაცვის საკონტროლო."""
    c = Counter()
    existing = set()
    by_item = _runs_by_item(db)
    for chunk in _chunks(by_item):
        existing |= set(db.scalars(select(QcItem.id).where(QcItem.id.in_(chunk))))
    for iid, runs in by_item.items():
        if iid in existing:
            for r in runs - {str(run_id)}:
                c[r] += 1
    return dict(c)


def _count_by_item(db, col, ids) -> Counter:
    c = Counter()
    for chunk in _chunks(ids):
        for (iid,) in db.execute(select(col).where(col.in_(chunk)).execution_options(include_hidden=True)):
            c[iid] += 1
    return c


def worked(db, ids) -> dict:
    """{item_id: [მიზეზები]} — პლატფორმაში უკვე შესრულებული სამუშაო. „ახლა ხსნის“ (ნახვა) არ ითვლება."""
    items = {}
    for chunk in _chunks(ids):
        for r in db.execute(select(QcItem.id, QcItem.state, QcItem.verdict, QcItem.draft_saved_at)
                            .where(QcItem.id.in_(chunk))):
            items[r.id] = r
    events = _count_by_item(db, QcEvent.item_id, ids)
    counts = {label: _count_by_item(db, col, ids) for col, label in (
        (QcReview.item_id, "QC შეფასება"), (Attachment.item_id, "ფაილი"), (EmailMessage.item_id, "წერილი"),
        (VerdictRequest.item_id, "სტატუსის მოთხოვნა"), (FeedbackNote.item_id, "შენიშვნა"))}
    out = {}
    for iid, r in items.items():
        why = []
        if r.state != D.PENDING:
            why.append(f"სტატუსი: {D.STATE_LABELS.get(r.state, r.state)}")
        if r.verdict:
            why.append(f"შეფასება: {D.VERDICT_LABELS.get(r.verdict, r.verdict)}")
        if r.draft_saved_at:
            why.append("შენახული სამუშაო ვერსია")
        if events.get(iid, 0) > 1:
            why.append(f"ისტორიაში {events[iid] - 1} ახალი ჩანაწერი")
        why += [label for label, c in counts.items() if c.get(iid)]
        if why:
            out[iid] = why
    return out


def plan(db, run_id: int, include_touched: bool = False) -> dict:
    run = db.get(ImportRun, run_id)
    if run is None or run.kind != D.IMPORT_KIND_DISTRIBUTOR:
        raise RollbackError("Distributor-ის იმპორტი ამ ნომრით ვერ მოიძებნა.")
    by_item = _runs_by_item(db)
    ids = sorted(i for i, runs in by_item.items() if str(run_id) in runs)
    items = []
    for chunk in _chunks(ids):
        items += db.execute(select(QcItem.id, QcItem.protocol_number, QcItem.cadcode, QcItem.state)
                            .where(QcItem.id.in_(chunk))).all()
    items.sort(key=lambda r: r.protocol_number)
    shared = [r.protocol_number for r in items if len(by_item.get(r.id, set())) > 1]
    busy = worked(db, [r.id for r in items])
    delete_ids = [r.id for r in items if include_touched or r.id not in busy]
    keep = [r for r in items if r.id not in delete_ids]
    others = other_runs_counts(db, run_id)
    body = json.dumps({"run": run_id, "d": delete_ids, "k": [r.id for r in keep], "t": include_touched,
                       "o": others}, sort_keys=True)
    return {"run": run, "items": items, "delete_ids": delete_ids, "keep": keep, "busy": busy, "shared": shared,
            "others": others, "drop_run": not keep, "include_touched": include_touched,
            "states": dict(Counter(r.state for r in items)),
            "hash": hashlib.sha256(body.encode()).hexdigest()[:20]}


def execute(db, run_id: int, actor, *, include_touched: bool, expected_hash: str, expected_count: int,
            request=None) -> dict:
    """ერთი ტრანზაქცია. ნებისმიერი გაურკვევლობა → RollbackError და არაფერი იცვლება."""
    pl = plan(db, run_id, include_touched)
    if pl["shared"]:
        raise RollbackError("ზოგ ოქმს სხვა იმპორტის ნიშანიც აქვს — გაუქმება დაბლოკილია: " + ", ".join(pl["shared"][:10]))
    if pl["hash"] != expected_hash:
        raise RollbackError("მდგომარეობა შეიცვალა — გადაამოწმეთ გეგმა თავიდან.")
    if len(pl["delete_ids"]) != expected_count or not pl["delete_ids"]:
        raise RollbackError("წასაშლელი რაოდენობა არ ემთხვევა — არაფერი წაშლილა.")
    run = pl["run"]
    others_before = pl["others"]
    try:
        for chunk in _chunks(pl["delete_ids"]):
            for model in (EmailMessage, VerdictRequest, QcReview, Presence, Attachment, QcEvent, ItemPerson,
                          QcItemCode):
                db.execute(delete(model).where(model.item_id.in_(chunk)))
            for model in (PreqcCheck, PreqcValidation, FeedbackNote):        # ჩანაწერი რჩება, ბმული ცარიელდება
                db.execute(update(model).where(model.item_id.in_(chunk)).values(item_id=None))
            db.execute(delete(QcItem).where(QcItem.id.in_(chunk)))
        db.flush()
        if other_runs_counts(db, run_id) != others_before:                  # 🔐 სხვა იმპორტი უცვლელი უნდა იყოს
            raise RollbackError("სხვა იმპორტის ოქმები შეიცვლებოდა — ოპერაცია გაუქმდა, არაფერი წაშლილა.")
        protocols = [r.protocol_number for r in pl["items"] if r.id in pl["delete_ids"]]
        detail = {"items": len(protocols), "protocols": protocols, "kept": [r.protocol_number for r in pl["keep"]],
                  "include_touched": include_touched, "others_unchanged": others_before,
                  "filename": (run.source or {}).get("filename")}
        if pl["drop_run"]:
            db.delete(run)
        else:
            report = dict(run.report or {})
            report["rolled_back_partial"] = {"deleted": len(protocols), "kept": detail["kept"]}
            run.report = report
        db.add(AuditLog(actor_id=actor.id if actor else None, action="distributor_import_rolled_back",
                        entity="import_run", entity_id=run_id, detail=detail,
                        ip=request.client.host if request is not None and request.client else None))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"deleted": len(protocols), "kept": len(pl["keep"]), "run_removed": pl["drop_run"],
            "others": others_before}
