# -*- coding: utf-8 -*-
"""
ოქმის წაშლის მოთხოვნა და უსაფრთხო არქივირება (2026-11-17, სალომე). **ფიზიკური DELETE არ არის** — ოქმი, მისი კოდები,
ადამიანები, კომენტარები და ისტორია ბაზაში რჩება; ოქმი გადადის `state = archived` მდგომარეობაში და აქტიური სიებიდან,
რიგებიდან, სტატისტიკიდან და ექსპორტიდან ქრება (ისინი კონკრეტულ მდგომარეობებს / გაგზავნის თარიღს ფილტრავს).

  • ნებისმიერი მდგომარეობა, გარდა უკვე არქივირებულისა (2026-11-18): გასავლელი, გაგზავნილი, ველზე / მენეჯერთან / QC-სთან,
    დასრულებული, ისტორიული. close_reason, გადაწყვეტილებები და მოვლენები არ იცვლება — მხოლოდ state (previous_state ინახება).
  • QC ოპერატორი — მხოლოდ საკუთარ ოქმზე: წაშლის მოთხოვნა, მიზეზი სავალდებულოა.
  • QC მენეჯერი / ადმინი — მოთხოვნის დამტკიცება ან უარყოფა (საკუთარი მიზეზით) ან პირდაპირი არქივირება (მიზეზით).
  • ერთ ოქმზე ერთი აქტიური მოთხოვნა (ბაზის unique). არქივირებისას ოქმის სხვა ღია მოთხოვნები იხურება ისტორიით
    (სტატუსის მოთხოვნა → rejected, გადაწყვეტილების შეცვლა → void).
  • დამტკიცება ატომურია: `UPDATE … WHERE state <> 'archived'` — ერთდროული არქივირება → შეცდომა (rollback).
  • აუდიტი: QC-ის შიდა მოვლენა ოქმის ისტორიაში (delete_requested / delete_rejected / archived / restored) + audit_log.
  • ადმინს მიზეზი არ სჭირდება — არც პირდაპირ არქივირებას, არც აღდგენას (T-071, ლუკა 2026-12-04 14:14Z); ცარიელი →
    item_archive.reason = '' (სვეტი NOT NULL, migration-ის გარეშე), მოვლენა / აუდიტი — მიზეზის გარეშე. QC მენეჯრის
    პირდაპირი არქივირება და ოპერატორის მოთხოვნა — მიზეზი სავალდებულოა (უცვლელი).
  • აღდგენა (T-071, ლუკა 2026-12-04): **მხოლოდ ადმინი**; ოქმი ბრუნდება previous_state-ში, სხვა
    არაფერი იცვლება. ატომურია: `UPDATE … WHERE state = 'archived'`. item_archive-ის PK = item_id, ამიტომ აღდგენისას
    არქივის ჩანაწერი ისტორიაში გადადის (QcEvent „restored“ + audit_log, data.archive = სრული ასლი) და item_archive-დან
    იშლება — ხელახალი არქივირება ახალ ჩანაწერს წერს (migration არ სჭირდება; კვალი — qc_events / audit_log-ში).
    არქივირებისას დახურული მოთხოვნები (სტატუსი, გადაწყვეტილების შეცვლა, წაშლა) დახურული რჩება.
ფუნქცია ჩართულია მხოლოდ `QCP_ARCHIVE=1`-ით და migration-ის (scripts/migrate_archive.py) შემდეგ.
"""
import datetime as dt

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from .. import config
from .. import domain as D
from ..models import AuditLog, ItemArchive, ItemDeleteRequest, QcEvent, QcItem

TABLES = ("item_delete_requests", "item_archive")      # main.create_all მათ არ ქმნის — მხოლოდ migration
REASON_MAX = 2000
MANAGERS = (D.QC_MANAGER, D.ADMIN)


class ArchiveError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა (route — rollback + შეტყობინება)."""


def enabled() -> bool:
    return config.ARCHIVE_ENABLED


def archivable(item) -> bool:
    """ნებისმიერი მდგომარეობა, გარდა უკვე არქივირებულისა (სალომე, 2026-11-18): გასავლელი, გაგზავნილი, ველზე / მენეჯერთან /
    QC-სთან, დასრულებული, ისტორიული. ოქმის ისტორია, გადაწყვეტილებები და close_reason არ იცვლება — მხოლოდ state."""
    return item.state != D.ARCHIVED


def can_restore(role) -> bool:
    return enabled() and role == D.ADMIN


def can_request(item, user, role) -> bool:
    return enabled() and role == D.QC_OPERATOR and item.operator_id == user.id and archivable(item)


def can_archive(item, role) -> bool:
    return enabled() and role in MANAGERS and archivable(item)


def pending_request(db, item_id):
    return db.scalar(select(ItemDeleteRequest).where(ItemDeleteRequest.item_id == item_id,
                                                     ItemDeleteRequest.status == "pending"))


def pending_count(db) -> int:
    return db.scalar(select(func.count(ItemDeleteRequest.id)).where(ItemDeleteRequest.status == "pending")) or 0


def _reason(text):
    r = (text or "").strip()
    if not r:
        raise ArchiveError("მიუთითეთ მიზეზი.")
    return r[:REASON_MAX]


def _optional(text):
    """წაშლის მოთხოვნის დამტკიცება / უარყოფა (2026-11-18): მიზეზი არასავალდებულოა; შეყვანილი — ინახება."""
    r = (text or "").strip()
    return r[:REASON_MAX] or None


def _log(db, item, user, role, action, frm, to, reason, data):
    db.add(QcEvent(item_id=item.id, at=dt.datetime.now(), actor_id=user.id, actor_role=role, action=action,
                   from_state=frm, to_state=to, comment=reason, data=data))
    db.add(AuditLog(actor_id=user.id, action=action, entity="qc_item", entity_id=item.id,
                    detail={"reason": reason, **(data or {})}))


def request(db, item, user, role, reason) -> ItemDeleteRequest:
    """QC ოპერატორი → QC მენეჯერი. ოქმის მდგომარეობა არ იცვლება."""
    if not enabled():
        raise ArchiveError("ფუნქცია გამორთულია.")
    reason = _reason(reason)
    from . import item_lock
    # T-072 FIX1 P2-4 / FIX2 P2-2: საკეტი პირველი, ოქმი თავიდან — უფლება და guard-ები მის ქვეშ (ეტაპზე დაბრუნებასთან)
    item = item_lock.lock_item(db, item.id) or item
    if not can_request(item, user, role):
        raise ArchiveError("წაშლის მოთხოვნა შესაძლებელია მხოლოდ საკუთარ (არაარქივირებულ) ოქმზე.")
    if pending_request(db, item.id) is not None:
        raise ArchiveError("ამ ოქმზე წაშლის მოთხოვნა უკვე განხილვის მოლოდინშია.")
    req = ItemDeleteRequest(item_id=item.id, requested_by_id=user.id, reason=reason, status="pending")
    db.add(req)
    try:
        db.flush()                                     # ერთდროული მოთხოვნა → unique (item_id, status=pending)
    except IntegrityError:
        db.rollback()
        raise ArchiveError("ამ ოქმზე წაშლის მოთხოვნა უკვე განხილვის მოლოდინშია.") from None
    _log(db, item, user, role, "delete_requested", item.state, item.state, reason, {"request_id": req.id})
    return req


def _decide(db, req_id, user, status, reason):
    """მოთხოვნის სტატუსი pending → status, მხოლოდ ერთხელ (ერთდროული განხილვისგან დაცვა)."""
    n = db.execute(update(ItemDeleteRequest)
                   .where(ItemDeleteRequest.id == req_id, ItemDeleteRequest.status == "pending")
                   .values(status=status, decided_by_id=user.id, decided_at=dt.datetime.now(),
                           decision_reason=reason)).rowcount
    if n != 1:
        raise ArchiveError("მოთხოვნა უკვე განხილულია ან ვერ მოიძებნა.")
    return db.get(ItemDeleteRequest, req_id)


def reject(db, req_id, user, role, reason) -> ItemDeleteRequest:
    """უარყოფა — ოქმი არ იცვლება."""
    if not enabled() or role not in MANAGERS:
        raise ArchiveError("მოთხოვნის განხილვა მხოლოდ QC მენეჯერსა და ადმინს შეუძლია.")
    reason = _optional(reason)                     # 2026-11-18: განხილვის მიზეზი არასავალდებულოა
    req = _decide(db, req_id, user, "rejected", reason)
    item = db.get(QcItem, req.item_id)
    _log(db, item, user, role, "delete_rejected", item.state, item.state, reason, {"request_id": req.id})
    return req


def _close_open_requests(db, item, user, role, now):
    """არქივირებულ ოქმზე სხვა ღია მოთხოვნები აღარ განიხილება — იხურება ისტორიით (წაშლა არა):
    სტატუსის შეცვლის მოთხოვნა → rejected, გადაწყვეტილების შეცვლის მოთხოვნა → void (services/decision_change)."""
    from ..models import VerdictRequest
    from . import decision_change
    why = "ოქმი არქივირებულია."
    for vr in db.scalars(select(VerdictRequest).where(VerdictRequest.item_id == item.id,
                                                      VerdictRequest.status == "pending")):
        vr.status, vr.decided_by_id, vr.decided_at, vr.decision_comment = "rejected", user.id, now, why
    decision_change.void_for_archive(db, item, user, role, why)      # flag-ისგან დამოუკიდებლად (ცხრილი თუ არის)


def _archive(db, item, user, role, reason, req=None):
    prev = db.scalar(select(QcItem.state).where(QcItem.id == item.id))
    now = dt.datetime.now()
    from . import item_undo
    item_undo.note(db, item.id, {"state": prev})       # T-072: core UPDATE — წინა მდგომარეობა undo-log-ისთვის
    n = db.execute(update(QcItem)
                   .where(QcItem.id == item.id, QcItem.state != D.ARCHIVED)
                   .values(state=D.ARCHIVED, version=QcItem.version + 1, updated_at=now)).rowcount
    if n != 1:
        raise ArchiveError("ოქმი უკვე არქივირებულია.")
    db.expire(item)
    db.add(ItemArchive(item_id=item.id, archived_by_id=user.id, archived_by_role=role, reason=reason or "",
                       previous_state=prev, request_id=req.id if req is not None else None))
    _log(db, item, user, role, "archived", prev, D.ARCHIVED, reason or None,
         {"request_id": req.id if req is not None else None,
          "requested_by_id": req.requested_by_id if req is not None else None, "previous_state": prev})
    _close_open_requests(db, item, user, role, now)


def approve(db, req_id, user, role, reason) -> ItemDeleteRequest:
    """დამტკიცება — მოთხოვნა + არქივირება ერთ ტრანზაქციაში; ოქმი აღარ არის გასავლელი → შეცდომა (route-ის rollback)."""
    if not enabled() or role not in MANAGERS:
        raise ArchiveError("მოთხოვნის განხილვა მხოლოდ QC მენეჯერსა და ადმინს შეუძლია.")
    reason = _optional(reason)                     # 2026-11-18: განხილვის მიზეზი არასავალდებულოა
    req = _decide(db, req_id, user, "approved", reason)
    # არქივის ჩანაწერს მიზეზი სჭირდება (ItemArchive.reason NOT NULL): განხილვის მიზეზი, მის გარეშე — მოთხოვნის მიზეზი
    _archive(db, db.get(QcItem, req.item_id), user, role, reason or req.reason, req)
    return req


def archive_direct(db, item, user, role, reason):
    """QC მენეჯერი / ადმინი — პირდაპირ. აქტიური მოთხოვნა თუ არსებობს — იმავე გადაწყვეტილებით იხურება.
    მიზეზი: QC მენეჯერს — სავალდებულო; ადმინს — არა (T-071, ლუკა 2026-12-04 14:14Z)."""
    if not enabled() or role not in MANAGERS:
        raise ArchiveError("პირდაპირი არქივირება მხოლოდ QC მენეჯერსა და ადმინს შეუძლია.")
    reason = _optional(reason) if role == D.ADMIN else _reason(reason)
    req = pending_request(db, item.id)
    if req is not None:
        req = _decide(db, req.id, user, "approved", reason)
    _archive(db, item, user, role, reason, req)


def restore(db, item_id, user, role, reason) -> str:
    """T-071: ადმინი — არქივირებული ოქმი → previous_state. აბრუნებს აღდგენილ მდგომარეობას. ორმაგი აღდგენა /
    აღდგენა vs ხელახალი არქივირება → ArchiveError (route — rollback). მიზეზი არასავალდებულოა (ლუკა 14:14Z)."""
    if not can_restore(role):
        raise ArchiveError("აღდგენა მხოლოდ ადმინს შეუძლია.")
    reason = _optional(reason)
    arch = db.get(ItemArchive, item_id)
    item = db.get(QcItem, item_id)
    if item is None or arch is None or item.state != D.ARCHIVED:
        raise ArchiveError("ოქმი არქივში არ არის (უკვე აღდგენილია?).")
    prev = arch.previous_state
    if prev not in D.STATES:
        raise ArchiveError("წინა მდგომარეობა უცნობია — აღდგენა შეუძლებელია.")
    now = dt.datetime.now()
    from . import item_undo
    item_undo.note(db, item_id, {"state": D.ARCHIVED})  # T-071 + T-072: core UPDATE — წინა მდგომარეობა undo-log-ისთვის
    n = db.execute(update(QcItem)
                   .where(QcItem.id == item_id, QcItem.state == D.ARCHIVED)
                   .values(state=prev, version=QcItem.version + 1, updated_at=now)).rowcount
    if n != 1:
        raise ArchiveError("ოქმი არქივში არ არის (უკვე აღდგენილია?).")
    snap = {"archived_at": arch.archived_at.isoformat(timespec="seconds") if arch.archived_at else None,
            "archived_by_id": arch.archived_by_id, "archived_by_role": arch.archived_by_role,
            "reason": arch.reason or None, "previous_state": prev, "request_id": arch.request_id}
    # PK = item_id: ერთდროული აღდგენა უკვე UPDATE-მა დაბლოკა; DELETE-იც მხოლოდ ერთხელ (rowcount)
    if db.execute(delete(ItemArchive).where(ItemArchive.item_id == item_id)).rowcount != 1:
        raise ArchiveError("ოქმი არქივში არ არის (უკვე აღდგენილია?).")
    db.expire(item)
    _log(db, item, user, role, "restored", D.ARCHIVED, prev, reason, {"previous_state": prev, "archive": snap})
    return prev


def _iso(row, *keys):
    return {**row, **{k: row[k].isoformat(timespec="minutes") if row[k] else None for k in keys}}


def request_row(r) -> dict:
    """მოთხოვნის სტრიქონი (HTML — თარიღები datetime-ად, `|dt` ფილტრისთვის)."""
    it = r.item
    return {"id": r.id, "item_id": r.item_id, "protocol": it.protocol_number, "cadcode": it.cadcode,
            "kind": it.kind, "item_state": it.state, "operator": it.operator.full_name if it.operator else None,
            "requested_by": r.requested_by.full_name if r.requested_by else None, "reason": r.reason,
            "requested_at": r.requested_at, "status": r.status,
            "decided_by": r.decided_by.full_name if r.decided_by else None, "decided_at": r.decided_at,
            "decision_reason": r.decision_reason}


def request_json(r) -> dict:
    return _iso(request_row(r), "requested_at", "decided_at")


def archive_row(a) -> dict:
    """არქივის სტრიქონი (HTML — archived_at datetime-ად)."""
    it, req = a.item, a.request
    return {"item_id": a.item_id, "protocol": it.protocol_number, "cadcode": it.cadcode, "kind": it.kind,
            "requested_by": req.requested_by.full_name if req is not None and req.requested_by else None,
            "request_reason": req.reason if req is not None else None,
            "archived_by": a.archived_by.full_name if a.archived_by else None, "archived_by_role": a.archived_by_role,
            "reason": a.reason, "archived_at": a.archived_at, "direct": req is None}


def archive_json(a) -> dict:
    return _iso(archive_row(a), "archived_at")
