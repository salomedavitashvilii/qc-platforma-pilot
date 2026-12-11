# -*- coding: utf-8 -*-
"""Daily obligation corrections in the same ledger as report statuses."""
import datetime as dt
import hashlib
import json

from sqlalchemy import select

from .. import domain as D
from ..models import AuditLog, ReportAdjustment, User
from . import report_adjustments as RA

NO_ADJUST = "no_adjust"           # „კორექტირება არ ეკუთვნის“ (plan_shortfall): მხოლოდ შემთხვევიდან, ვალდებულება 100%
LABELS = {**{kind: D.REPORT_ADJ_KINDS[kind] for kind in RA.KINDS}, "field": "საველე სამუშაო",
          NO_ADJUST: "კორექტირება არ ეკუთვნის"}
ACTIONS = ("plan_adjustment_added", "plan_adjustment_edited", "plan_adjustment_revoked")


class Conflict(RA.AdjustmentError):
    pass


def _require(role):
    if role not in RA.MANAGERS:
        raise RA.AdjustmentError("წვდომა აქვს QC მენეჯერსა და ადმინისტრატორს.")


def _entry(r, names):
    return {"id": r.id, "group": r.delta or r.id, "operator_id": r.operator_id, "day": r.day.isoformat(),
            "reason": r.kind, "pct": r.obligation_pct, "comment": r.note,
            "created_by_id": r.created_by_id, "created_by": names.get(r.created_by_id),
            "created_at": r.created_at.isoformat(), "revoked_by": names.get(r.revoked_by_id),
            "revoked_at": r.revoked_at.isoformat() if r.revoked_at is not None else None}


def state(db, role):
    _require(role)
    rows = db.scalars(select(ReportAdjustment).where(ReportAdjustment.kind.in_(LABELS))
                      .order_by(ReportAdjustment.day, ReportAdjustment.id)).all()
    log = db.scalars(select(AuditLog).where(AuditLog.action.in_(ACTIONS))
                     .order_by(AuditLog.id.desc()).limit(300)).all()
    ids = {uid for r in rows for uid in (r.created_by_id, r.revoked_by_id) if uid is not None}
    ids.update(r.actor_id for r in log if r.actor_id is not None)
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all())
    return {
        "demo": False, "can_edit": True, "standard_per_day": None,
        # შვებულება / ბიულეტენი / დეიოფი — ვალდებულება ყოველთვის 0% (PF.obligations-ის წესი; ფორმაშიც და Preview-შიც)
        "reasons": [{"code": k, "label": v, "default_pct": 0 if k in D.PLAN_ZERO_KINDS else None,
                     "zero": k in D.PLAN_ZERO_KINDS} for k, v in LABELS.items() if k != NO_ADJUST],
        "quick": [0, 25, 50, 75, 100],
        "operators": [{"id": i, "name": n, "active": a} for i, n, a in RA.operators(db)],
        "entries": [_entry(r, names) for r in rows],
        "log": [{"action": r.action, "at": r.at.isoformat(), "actor": names.get(r.actor_id),
                 "group": r.entity_id, "detail": r.detail} for r in reversed(log)],
    }


def _payload(db, body):
    ops = body.get("operators")
    names = {i: n for i, n, _ in RA.operators(db)}
    if not isinstance(ops, list) or not ops or any(type(i) is not int or i not in names for i in ops):
        raise RA.AdjustmentError("აირჩიეთ ერთი ან რამდენიმე QC ოპერატორი.")
    try:
        start = dt.date.fromisoformat(body.get("date_from"))
        end = dt.date.fromisoformat(body.get("date_to") or body["date_from"])
    except (TypeError, ValueError):
        raise RA.AdjustmentError("მიუთითეთ სწორი თარიღები.") from None
    if not 0 <= (end - start).days < RA.MAX_DAYS:
        raise RA.AdjustmentError(f"აირჩიეთ თანმიმდევრული პერიოდი, მაქსიმუმ {RA.MAX_DAYS} დღე.")
    case = _shortfall(db, body, ops, start, end)
    days = [start] if case is not None else RA._workdays(start, end)   # შემთხვევა — ზუსტად ის დღე (შაბათ-კვირაც, თუ იმუშავა)
    if not days:
        raise RA.AdjustmentError("არჩეულ პერიოდში სამუშაო დღე (ორშ–პარ) არ არის.")
    kind, pct, comment = body.get("reason"), body.get("pct"), body.get("comment", "")
    if not isinstance(kind, str) or kind not in LABELS:
        raise RA.AdjustmentError("აირჩიეთ კორექტირების მიზეზი.")
    if kind == NO_ADJUST:
        if case is None:
            raise RA.AdjustmentError("„კორექტირება არ ეკუთვნის“ — მხოლოდ გეგმის ვერშესრულების შემთხვევიდან.")
        pct = 100                                                     # სტანდარტული გეგმა არ მცირდება
    elif kind in D.PLAN_ZERO_KINDS:
        pct = 0                                                       # შვებულება / ბიულეტენი / დეიოფი — ყოველთვის 0%
    if type(pct) is not int or not 0 <= pct <= 100:
        raise RA.AdjustmentError("ვალდებულება უნდა იყოს მთელი რიცხვი 0–100.")
    if not isinstance(comment, str) or len(comment.strip()) > RA.NOTE_MAX:
        raise RA.AdjustmentError(f"შენიშვნა მაქსიმუმ {RA.NOTE_MAX} სიმბოლოა.")
    edit_group = body.get("edit_group")
    if edit_group is not None and (type(edit_group) is not int or edit_group <= 0):
        raise RA.AdjustmentError("არასწორი ჯგუფი.")
    if case is not None and edit_group is not None:
        # 🔐 შემთხვევა = ერთი თანამშრომელი × ერთი დღე: ჯგუფის რედაქტირება (მთელი ჯგუფის გაუქმება) აქ აკრძალულია —
        # არსებული კორექტირება მხოლოდ ამ დღისთვის ჩანაცვლდება (conflict → replace), ჯგუფის სხვა წევრები უცვლელია
        raise RA.AdjustmentError("შემთხვევის კორექტირება ჯგუფის რედაქტირებასთან ერთად შეუძლებელია.")
    return sorted(set(ops)), days, start, end, kind, pct, comment.strip() or None, edit_group, names, case


def _shortfall(db, body, ops, start, end):
    """body.shortfall — გეგმის ვერშესრულების შემთხვევა (plan_shortfall): ერთი ოპერატორი, ზუსტად მისი დღე."""
    sid = body.get("shortfall")
    if sid is None:
        return None
    from ..models import PlanShortfall
    from . import plan_shortfall as SF
    if type(sid) is not int or not SF.present(db):
        raise RA.AdjustmentError("შემთხვევა ვერ მოიძებნა.")
    case = db.get(PlanShortfall, sid, populate_existing=True)
    if case is None:                                      # ფონურმა დამუშავებამ მოხსნა (გეგმა შესრულდა)
        raise Conflict("შემთხვევა შეიცვალა: გეგმა უკვე შესრულებულია ან მონაცემი განახლდა. განაახლეთ სია.")
    if ops != [case.operator_id] or start != case.day or end != case.day:
        raise RA.AdjustmentError("შემთხვევა ვერ მოიძებნა ან შეიცვალა. განაახლეთ გვერდი.")
    return case


def _group(db, group):
    return db.scalars(RA.active_rows().where(RA.group_id() == group)
                      .execution_options(populate_existing=True)).all() if group is not None else []


def _prepare(db, role, body, *, lock=False):
    _require(role)
    ops, days, start, end, kind, pct, comment, edit, names, case = _payload(db, body)
    old = _group(db, edit)
    if lock:
        RA.lock_operators(db, set(ops) | {r.operator_id for r in old})
        old = _group(db, edit)
        # შემთხვევის სტრიქონები — იგივე საკეტი, რასაც ფონური დამუშავება იღებს (plan_shortfall.lock_cases): ფაქტის
        # შემოწმება და შენახვა ერთ ტრანზაქციაში, საკეტის ქვეშ. წაკითხვის შემდეგ შეიცვალა / მოიხსნა → 409.
        from . import plan_shortfall as SF
        locked = {r.id: r for r in SF.lock_cases(db, ops, start, end)}
        if case is not None:
            case = locked.get(case.id)
            if case is None:
                raise Conflict("შემთხვევა შეიცვალა: გეგმა უკვე შესრულებულია ან მონაცემი განახლდა. განაახლეთ სია.")
    if edit is not None and not old:
        raise Conflict("კორექტირება შეიცვალა ან უკვე გაუქმებულია.")
    slots = [(op, day) for op in ops for day in days]
    old_ids = {r.id for r in old}
    current = db.scalars(RA.active_rows().where(ReportAdjustment.operator_id.in_(ops),
                                                 ReportAdjustment.day.between(start, end))
                         .execution_options(populate_existing=True)).all()
    conflicts = {(r.operator_id, r.day): r for r in current if r.id not in old_ids}
    overlaps = [conflicts[s] for s in slots if s in conflicts]
    version = hashlib.sha256(json.dumps(
        [ops, start.isoformat(), end.isoformat(), kind, pct, comment, edit, sorted(old_ids),
         [r.id for r in overlaps],
         # შემთხვევის ფაქტი Preview-ის ვერსიაშია: რაოდენობა შეიცვალა → ძველი Preview-ით შენახვა 409
         [case.id, case.checked, case.norm] if case is not None else None], ensure_ascii=False).encode("utf-8")).hexdigest()
    preview = {
        "version": version, "operators": len(ops), "work_days": len(days),
        "weekend_skipped": (end - start).days + 1 - len(days), "entries": len(slots),
        "reason": kind, "reason_label": LABELS[kind], "pct": pct, "comment": comment,
        "date_from": days[0].isoformat(), "date_to": days[-1].isoformat(),
        "standard_per_day": None, "edit_group": edit, "shortfall": case.id if case is not None else None,
        "conflicts": [{"operator_id": r.operator_id, "operator": names.get(r.operator_id),
                       "day": r.day.isoformat(), "existing": _entry(r, {}),
                       "existing_label": LABELS.get(r.kind, r.kind)} for r in overlaps],
    }
    return preview, slots, conflicts, old


def preview(db, role, body):
    return _prepare(db, role, body)[0]


def _revoke(rows, user, now):
    for row in rows:
        row.revoked_at, row.revoked_by_id = now, user.id


def apply(db, user, role, body):
    pv, slots, conflicts, old = _prepare(db, role, body, lock=True)
    if body.get("version") != pv["version"]:
        raise Conflict("მონაცემები შეიცვალა. თავიდან იხილეთ გადაფარვა.")
    mode = body.get("mode")
    if mode not in (None, "replace", "skip") or (pv["conflicts"] and mode is None):
        raise Conflict("აირჩიეთ ჩანაცვლება ან მხოლოდ თავისუფალი დღეები.")
    targets = [s for s in slots if mode != "skip" or s not in conflicts]
    if not targets:
        raise Conflict("თავისუფალი დღეები არ მოიძებნა.")
    replaced = [conflicts[s] for s in targets if s in conflicts]
    now = dt.datetime.now()
    _revoke(old + replaced, user, now)
    db.flush()
    group = RA.create_group(db, user, targets, pv["reason"], pv["comment"], now, pv["pct"])
    summary = {"group": group, "created": len(targets), "replaced": len(replaced), "skipped": len(slots) - len(targets)}
    db.add(AuditLog(actor_id=user.id, at=now, action=ACTIONS[1] if old else ACTIONS[0],
                    entity="report_adjustment", entity_id=group,
                    detail={**summary, "reason": pv["reason"], "pct": pv["pct"], "edited_group": pv["edit_group"],
                            "shortfall": pv["shortfall"],
                            "revoked_ids": [r.id for r in old + replaced]}))
    db.flush()
    return summary


def revoke(db, user, role, body):
    _require(role)
    group, ids, expected = body.get("group"), body.get("ids"), body.get("active_ids")
    if group is not None and type(group) is int and group > 0 and ids is None:
        target = RA.group_id() == group
    elif group is None and ids is not None and expected is None:
        expected = ids
        target = None
    else:
        raise RA.AdjustmentError("მიუთითეთ ჯგუფი ან გასაუქმებელი ჩანაწერები.")
    if expected is not None and (not isinstance(expected, list) or not expected or any(
            type(i) is not int or i <= 0 for i in expected)):
        raise RA.AdjustmentError("მიუთითეთ აქტიური ჩანაწერები.")
    if target is None:
        target = ReportAdjustment.id.in_(expected)
    note = body.get("note") or ""
    if not isinstance(note, str) or len(note.strip()) > RA.NOTE_MAX:
        raise RA.AdjustmentError(f"შენიშვნა მაქსიმუმ {RA.NOTE_MAX} სიმბოლოა.")
    stmt = (RA.active_rows().where(target, ReportAdjustment.kind.in_(LABELS))
            .execution_options(populate_existing=True))
    rows = db.scalars(stmt).all()
    initial_ids = {r.id for r in rows}
    if not initial_ids or (expected is not None and initial_ids != set(expected)):
        raise Conflict("კორექტირება შეიცვალა ან უკვე გაუქმებულია.")
    RA.lock_operators(db, sorted({r.operator_id for r in rows}))
    rows = db.scalars(stmt).all()
    active_ids = {r.id for r in rows}
    if active_ids != initial_ids:
        raise Conflict("კორექტირება შეიცვალა ან უკვე გაუქმებულია.")
    now = dt.datetime.now()
    _revoke(rows, user, now)
    db.add(AuditLog(actor_id=user.id, at=now, action=ACTIONS[2], entity="report_adjustment", entity_id=group,
                    detail={"revoked_ids": sorted(active_ids), "note": note.strip() or None}))
    db.flush()
    return {"revoked": len(rows)}
