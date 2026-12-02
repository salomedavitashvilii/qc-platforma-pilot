# -*- coding: utf-8 -*-
"""
T-063 §4: QC მენეჯერის შენიშვნა QC ოპერატორისთვის — ოპერატორს უჩანს (ველს — არასოდეს). მხოლოდ კითხვა.

წყაროები (QcEvent, QC-ის შიდა — scope.QC_INTERNAL_EVENTS; ბოლო არაცარიელი ტექსტი ითვლება):
  • `qc_reviewed` — შეფასება + „შენიშვნა ოპერატორისთვის“ (QcReview.comment-ის ისტორია);
  • `qcm_note_to_operator` — შენიშვნა შეფასების მონიშვნის გარეშე (workflow „review“ მონიშვნების გარეშე);
  • `qcm_returned_to_operator` — „QC მენეჯერმა დაუბრუნა QC ოპერატორს ხელახლა განსახილველად“ (მიზეზი), რომელიც
    ოპერატორის ბარათზე დაბრუნების დასრულების შემდეგ აღარ ჩანდა (operator_return.detail_context — მხოლოდ AWAITING_QCM).
"""
from sqlalchemy import func, select

from .. import domain as D
from ..models import QcEvent

NOTE_EVENTS = ("qc_reviewed", "qcm_note_to_operator", "qcm_returned_to_operator")
KINDS = {"qc_reviewed": "review", "qcm_note_to_operator": "note", "qcm_returned_to_operator": "return"}
ROLES = (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN)


def _has_text():
    return func.length(func.trim(func.coalesce(QcEvent.comment, ""))) > 0


def latest(db, item_id):
    """{"text", "at", "kind" (review | note | return), "author_id", "marks"} ან None."""
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == item_id, QcEvent.action.in_(NOTE_EVENTS), _has_text())
                   .order_by(QcEvent.id.desc()).limit(1))
    if ev is None:
        return None
    d = ev.data if isinstance(ev.data, dict) else {}
    return {"text": ev.comment, "at": ev.at, "kind": KINDS[ev.action], "author_id": ev.actor_id,
            "marks": d.get("marks") or []}


def for_detail(db, ctx, item):
    """ოქმის გვერდის ზედა ჩარჩო „მენეჯერის შენიშვნა“: QC ოპერატორი (საკუთარი — can_view), QC მენეჯერი, ადმინი.
    ველის როლებს / კოორდინატორს / უფროსს — None."""
    if getattr(ctx, "role", None) not in ROLES:
        return None
    return latest(db, item.id)


def ids_with_note(db, ids) -> set:
    """სიის ნიშნისთვის (row.has_manager_note): რომელ ოქმებს აქვს მენეჯრის შენიშვნა ოპერატორისთვის."""
    ids = [i for i in ids if i is not None]
    if not ids:
        return set()
    return set(db.scalars(select(QcEvent.item_id).where(QcEvent.item_id.in_(ids), QcEvent.action.in_(NOTE_EVENTS),
                                                        _has_text()).distinct()))
