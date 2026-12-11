# -*- coding: utf-8 -*-
"""
რეპორტის სტატუსები (2026-11-18): „შვებულება“, „ბიულეტინი“, „სამსახურეობრივი დავალება“, „დეიოფი“, „ტექნიკური“ —
ოპერატორზე, თარიღების დიაპაზონით (report_adjustments, ახალი ცხრილი / migration არ სჭირდება). მხოლოდ რეპორტისთვის:
როლი, უფლება და სტატისტიკის დათვლა არ იცვლება.

  • უფლება: QC მენეჯერი და ადმინი („მომხმარებლის ხედში“ ჩაწერა ცენტრალურად იბლოკება — main.csrf_guard).
  • დიაპაზონი → თითო ჩანაწერი ყოველ სამუშაო დღეზე (ორშ–პარ; ≤ MAX_DAYS დღე). ერთი შენახვის ჩანაწერები ერთი ჯგუფია —
    ჯგუფის ნომერი = შენახვის პირველი ჩანაწერის id, ინახება `delta`-ში (სტატუსის სახეებზე delta სხვაგან არ გამოიყენება;
    რაოდენობის შესწორება ფორმაში არ არის). ასე ერთ წამში გაკეთებული ორი შენახვა არ ერევა; migration არ სჭირდება.
    ძველი ჩანაწერი (delta = 0, ჯგუფის ნომრის გარეშე) — ცალკე ჯგუფია და მხოლოდ თავად უქმდება.
  • გადაფარვა: დღე, რომელზეც ოპერატორს უკვე აქვს აქტიური სტატუსი (ნებისმიერი სახის), გამოტოვდება — დუბლიკატი არ
    იქმნება; რამდენი გამოტოვდა — შეტყობინებაში და audit-ში.
  • გაუქმება: ჩანაწერი არ იშლება — revoked_by / revoked_at; audit_log ორივე მოქმედებაზე.
  • „შესწორება“ (ADJ_COUNT, რაოდენობის +/−) ფორმაში არ არის: რეპორტი იყენებს /stats-ის დათვლას და მას არ ცვლის.
"""
import datetime as dt

from sqlalchemy import func, select

from .. import domain as D
from ..models import AuditLog, ReportAdjustment, User, UserRole

KINDS = D.ADJ_STATUS_KINDS
MANAGERS = (D.QC_MANAGER, D.ADMIN)
MAX_DAYS = 366
NOTE_MAX = 300


class AdjustmentError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა."""


def operators(db):
    """ოპერატორები ფორმისთვის: QC ოპერატორის როლით (აქტიურიც და არააქტიურიც — ძველი პერიოდისთვის)."""
    return db.execute(select(User.id, User.full_name, User.active).join(UserRole)
                      .where(UserRole.role == D.QC_OPERATOR).order_by(User.active.desc(), User.full_name)).all()


def _workdays(d1, d2):
    days = (d1 + dt.timedelta(days=i) for i in range((d2 - d1).days + 1))
    return [day for day in days if day.weekday() < 5]


def lock_operators(db, operator_ids):
    """Serialize updates by operator, with a common lock order for both status editors."""
    db.scalars(select(User.id).where(User.id.in_(operator_ids)).order_by(User.id).with_for_update()).all()
    # „დღიური გეგმის“ შემთხვევები — იგივე საკეტი, რასაც ფონური დამუშავება იღებს: სტატუსის ყველა გზა (რეპორტის
    # სტატუსები, დღიური გეგმა, გაუქმება) ამ ფუნქციას იძახებს, ამიტომ ფონური პროცესი განხილვას საკეტის შემდეგ ხედავს.
    from . import plan_shortfall as SF
    if SF.present(db):
        from ..models import PlanShortfall
        db.scalars(select(PlanShortfall.id).where(PlanShortfall.operator_id.in_(list(operator_ids)))
                   .order_by(PlanShortfall.id).with_for_update()).all()


def group_id():
    from sqlalchemy import case
    return case((ReportAdjustment.delta != 0, ReportAdjustment.delta), else_=ReportAdjustment.id)


def active_rows():
    return select(ReportAdjustment).where(ReportAdjustment.revoked_at.is_(None),
                                           ReportAdjustment.kind != D.ADJ_COUNT)


def create_group(db, user, slots, kind, note, now, obligation_pct=None):
    slots = iter(slots)
    args = {"kind": kind, "note": note, "created_by_id": user.id, "created_at": now,
            "obligation_pct": obligation_pct}
    op, day = next(slots)
    first = ReportAdjustment(operator_id=op, day=day, delta=0, **args)
    db.add(first)
    db.flush()
    first.delta = first.id
    db.add_all(ReportAdjustment(operator_id=op, day=day, delta=first.id, **args) for op, day in slots)
    return first.id


def add(db, user, role, operator_id, kind, d1, d2, note=None):
    """→ (შექმნილი, გამოტოვებული). ერთ ტრანზაქციაში (route — commit / rollback)."""
    if role not in MANAGERS:
        raise AdjustmentError("სტატუსის შეტანა შეუძლია QC მენეჯერს და ადმინს.")
    if kind not in KINDS:
        raise AdjustmentError("აირჩიეთ სტატუსი.")
    if not isinstance(d1, dt.date) or not isinstance(d2, dt.date):
        raise AdjustmentError("მიუთითეთ თარიღები.")
    if d2 < d1:
        raise AdjustmentError("„მდე“ თარიღი „დან“-ზე ადრეა.")
    if (d2 - d1).days >= MAX_DAYS:
        raise AdjustmentError(f"დიაპაზონი {MAX_DAYS} დღეზე მეტია.")
    if operator_id not in {o.id for o in operators(db)}:
        raise AdjustmentError("აირჩიეთ QC ოპერატორი.")
    days = _workdays(d1, d2)
    if not days:
        raise AdjustmentError("დიაპაზონში სამუშაო დღე (ორშ–პარ) არ არის.")
    lock_operators(db, [operator_id])
    taken = set(db.scalars(select(ReportAdjustment.day).where(
        ReportAdjustment.operator_id == operator_id, ReportAdjustment.revoked_at.is_(None),
        ReportAdjustment.kind != D.ADJ_COUNT, ReportAdjustment.day >= d1, ReportAdjustment.day <= d2)))
    new = [d for d in days if d not in taken]
    if not new:
        raise AdjustmentError("ამ დღეებზე ოპერატორს სტატუსი უკვე აქვს — ახალი ჩანაწერი არ შეიქმნა.")
    now = dt.datetime.now().replace(microsecond=0)
    note = (note or "").strip()[:NOTE_MAX] or None
    group = create_group(db, user, ((operator_id, d) for d in new), kind, note, now)
    db.add(AuditLog(actor_id=user.id, action="report_adjustment_added", entity="user", entity_id=operator_id,
                    detail={"kind": kind, "from": d1.isoformat(), "to": d2.isoformat(), "created": len(new),
                            "skipped": len(days) - len(new), "note": note, "group": group}))
    db.flush()
    return len(new), len(days) - len(new)


def revoke(db, user, role, anchor_id):
    """ჯგუფის (ერთი შენახვის) გაუქმება — წაშლის გარეშე. → გაუქმებული ჩანაწერების რაოდენობა."""
    if role not in MANAGERS:
        raise AdjustmentError("გაუქმება შეუძლია QC მენეჯერს და ადმინს.")
    a = db.get(ReportAdjustment, anchor_id)
    if a is None:
        raise AdjustmentError("ჩანაწერი ვერ მოიძებნა ან უკვე გაუქმებულია.")
    lock_operators(db, [a.operator_id])
    db.refresh(a)
    if a.revoked_at is not None or a.kind not in KINDS:
        raise AdjustmentError("ჩანაწერი ვერ მოიძებნა ან უკვე გაუქმებულია.")
    now = dt.datetime.now().replace(microsecond=0)
    if a.delta:                                           # ჯგუფი — მხოლოდ ამ შენახვის ჩანაწერები
        rows = db.scalars(select(ReportAdjustment).where(
            ReportAdjustment.delta == a.delta, ReportAdjustment.operator_id == a.operator_id,
            ReportAdjustment.kind == a.kind, ReportAdjustment.revoked_at.is_(None))).all()
    else:                                                 # ძველი, ჯგუფის ნომრის გარეშე — მხოლოდ თავად
        rows = [a]
    for r in rows:
        r.revoked_by_id, r.revoked_at = user.id, now
    db.add(AuditLog(actor_id=user.id, action="report_adjustment_revoked", entity="user", entity_id=a.operator_id,
                    detail={"kind": a.kind, "from": min(r.day for r in rows).isoformat(),
                            "to": max(r.day for r in rows).isoformat(), "count": len(rows), "group": a.delta or a.id}))
    db.flush()
    return len(rows)


def groups(db, limit=200):
    """სიისთვის: ჯგუფი = ერთი შენახვა (delta = ჯგუფის id; ძველი delta = 0 — თითო ჩანაწერი). აქტიური ჯერ, ახალი თავში.
    `id` — ჯგუფის ჩანაწერი, რომლითაც გაუქმება ხდება (ჯგუფის ნომერი ან ძველი ჩანაწერის id)."""
    gid = group_id()
    act = ReportAdjustment.revoked_at.is_(None)
    q = (select(ReportAdjustment.operator_id, ReportAdjustment.kind, func.max(ReportAdjustment.created_at),
                func.max(ReportAdjustment.created_by_id), act.label("active"), gid.label("gid"),
                func.min(ReportAdjustment.day), func.max(ReportAdjustment.day), func.count(ReportAdjustment.id),
                func.max(ReportAdjustment.note), func.max(ReportAdjustment.revoked_at),
                func.max(ReportAdjustment.revoked_by_id), func.min(ReportAdjustment.id))
         .where(ReportAdjustment.kind.in_(KINDS))
         .group_by(ReportAdjustment.operator_id, ReportAdjustment.kind, gid, act)
         .order_by(act.desc(), func.max(ReportAdjustment.created_at).desc(), gid.desc()).limit(limit))
    rows = db.execute(q).all()
    ids = {r[0] for r in rows} | {r[3] for r in rows if r[3]} | {r[11] for r in rows if r[11]}
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids or {-1}))).all())
    out = []
    for r in rows:
        anchor = r[12]
        if r[4]:                                          # აქტიური ჯგუფი — გასაუქმებელი ჩანაწერი აქტიური უნდა იყოს
            anchor = db.scalar(select(func.min(ReportAdjustment.id)).where(
                gid == r[5], ReportAdjustment.operator_id == r[0], ReportAdjustment.kind == r[1], act))
        out.append({"id": anchor, "group": r[5], "operator": names.get(r[0], "—"), "kind": r[1],
                    "label": D.REPORT_ADJ_KINDS.get(r[1], r[1]), "from": r[6], "to": r[7], "days": r[8], "note": r[9],
                    "created_at": r[2], "created_by": names.get(r[3], "—"), "active": bool(r[4]), "revoked_at": r[10],
                    "revoked_by": names.get(r[11], "—") if r[11] else None})
    return out
