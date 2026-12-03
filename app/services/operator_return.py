# -*- coding: utf-8 -*-
"""
„არ დათანხმებული“ ოქმის QC ოპერატორთან დაბრუნება (2026-11-20, სალომე). **ბაზის ცვლილების გარეშე.**

  • QC მენეჯერი („არ დათანხმებულები“, AWAITING_QCM) → `qcm_return_to_operator` + სავალდებულო „დაბრუნების მიზეზი“.
    ოქმი რჩება AWAITING_QCM-ში და იმავე ოპერატორთან (operator_id არ იცვლება — გადანაწილება არ ხდება).
  • „დაბრუნებული“ = მოვლენებიდან გამოთვლილი მდგომარეობა: ბოლო `qcm_returned_to_operator`, რომლის შემდეგ არ არის
    `operator_resubmitted` და ოქმი AWAITING_QCM-ში თავიდან არ შესულა. ძველი არ დათანხმებულები → „დაბრუნებული“ არ არის
    (მათ ეს მოვლენა არ აქვთ) — მხოლოდ სანახავად რჩება, როგორც დღემდე.
  • ოპერატორი (მხოლოდ ოქმის საკუთარი, აქტიური, QC ოპერატორის როლით): `edit` (კომენტარი / კოდები / ამზომველები) და
    `operator_return_to_field` (სავალდებულო შენიშვნა ამზომველისთვის) → ოქმი პირდაპირ ველზე (AWAITING_FIELD), QC
    მენეჯერთან აღარ ბრუნდება (2026-11-21; ძველი `operator_resubmit` → QC მენეჯერთან — მხოლოდ ისტორიაში).
  • დაბრუნებისას QC მენეჯერის გადაწყვეტილება დაბლოკილია (ოპერატორი მუშაობს); თუ ოპერატორი ამასობაში გახდა
    არააქტიური / დაკარგა როლი — დაბლოკვა იხსნება (ოქმი არ „იჭედება“), გადანაწილება ავტომატურად არ ხდება.
  • ორივე მოვლენა QC-ის შიდაა (scope.QC_INTERNAL_EVENTS — ველს არ უჩანს) + audit_log.
  • ერთდროული / განმეორებითი მოქმედება: workflow.apply-ის version (UPDATE … WHERE version) + „უკვე დაბრუნებულია“.
"""
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from .. import domain as D
from ..models import QcEvent, QcItem, User, UserRole

RETURN_EV = "qcm_returned_to_operator"
RESUBMIT_EV = "operator_resubmitted"            # ძველი გზა (QC მენეჯერთან ხელახლა) — მხოლოდ ისტორიაში
# 2026-11-21 (სალომე): ოპერატორი დაბრუნებულ ოქმს **პირდაპირ ამზომველს** უბრუნებს, სავალდებულო შენიშვნით — QC მენეჯრის
# ხელახალი განხილვის გარეშე. ველს უჩანს მხოლოდ ეს შენიშვნა (returned_comment + მოვლენის comment); QC მენეჯრის
# დაბრუნების მიზეზი შიდა რჩება (RETURN_EV — scope.QC_INTERNAL_EVENTS).
RETURN_FIELD_EV = "operator_returned_to_field"
EVENTS = (RETURN_EV, RESUBMIT_EV, RETURN_FIELD_EV)
REASON_MAX = 2000


def returned_clause():
    """SQL პირობა: ოქმი ახლა დაბრუნებულია ოპერატორთან (სიები / მრიცხველი — ერთი წესი)."""
    e, later = aliased(QcEvent), aliased(QcEvent)
    reentered = and_(later.to_state == D.AWAITING_QCM, func.coalesce(later.from_state, "") != D.AWAITING_QCM)
    # T-067e (Codex NO-GO 0af6b22, P2): შიდა მოვლენა მიბმულია გარე დაბრუნების e.item_id-ზე და ცხადად correlate-ია —
    # სხვაგვარად PostgreSQL-ის კომპილაციაში შიდა FROM-ში qc_items თავიდან ჩნდებოდა და სხვა ოქმის reentry / resubmission
    # ამ ოქმის დაბრუნებას „აუქმებდა“ (dispute_operator.at_operator_clause-ის მსგავსად).
    return and_(QcItem.state == D.AWAITING_QCM,
                exists().where(e.item_id == QcItem.id, e.action == RETURN_EV,
                               ~exists().where(later.item_id == e.item_id, later.id > e.id,
                                               or_(later.action.in_((RESUBMIT_EV, RETURN_FIELD_EV)), reentered)
                                               ).correlate(e)
                               ).correlate(QcItem))


def waiting_operator_clause():
    """SQL პირობა `waiting_operator()`-ისთვის: ოქმი ოპერატორთანაა დაბრუნებული და ოპერატორი (აქტიური, QC ოპერატორის
    როლით) ისევ შეძლებს დამუშავებას. ასეთი ოქმი QC მენეჯერის „გადასაწყვეტში“ არ ითვლება (სალომე, 2026-12-01) —
    გადაწყვეტილება მისთვის ისედაც დაბლოკილია. ოპერატორი არააქტიურია → დაბლოკვა იხსნება და ოქმი ისევ „გადასაწყვეტშია“."""
    from . import dispute_operator as DO
    # T-063: ველის „არ ვეთანხმები“ ჯერ ოპერატორთანაა (services/dispute_operator) — QC მენეჯრის „გადასაწყვეტში“ ჯერ არა
    return or_(returned_waiting_clause(), DO.waiting_clause())


def returned_waiting_clause():
    """SQL: QC მენეჯერმა დაუბრუნა ოპერატორს (qcm_returned_to_operator) და აქტიური ოპერატორი ჯერ არ დაასრულა."""
    op_role = exists().where(UserRole.user_id == QcItem.operator_id, UserRole.role == D.QC_OPERATOR)
    op_active = exists().where(User.id == QcItem.operator_id, User.active.is_(True))
    return and_(returned_clause(), op_active, op_role)


def to_decide_clause():
    """QC მენეჯერის „გადასაწყვეტი არ დათანხმებული“: AWAITING_QCM, ოპერატორთან მოლოდინში მყოფის გარდა."""
    return and_(QcItem.state == D.AWAITING_QCM, ~waiting_operator_clause())


def is_returned(db, item) -> bool:
    if item.state != D.AWAITING_QCM:
        return False
    return db.scalar(select(QcItem.id).where(QcItem.id == item.id, returned_clause())) is not None


def last_return(db, item):
    """ბოლო დაბრუნების მოვლენა (QC მენეჯერის კომენტარი ოპერატორისთვის) ან None."""
    return db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action == RETURN_EV)
                     .order_by(QcEvent.id.desc()).limit(1))


def operator_problem(db, item) -> str | None:
    """None — თავდაპირველი ოპერატორი აქტიურია და QC ოპერატორის როლი აქვს; სხვაგვარად მიზეზი."""
    if item.operator_id is None:
        return "ოქმს QC ოპერატორი არ ჰყავს — დაბრუნება შეუძლებელია."
    u = db.get(User, item.operator_id)
    has_role = db.scalar(select(UserRole.user_id).where(UserRole.user_id == item.operator_id,
                                                        UserRole.role == D.QC_OPERATOR)) is not None
    if u is None or not u.active or not has_role:
        return ("თავდაპირველი QC ოპერატორი არააქტიურია ან აღარ აქვს QC ოპერატორის როლი — დაბრუნება შეუძლებელია. "
                "სხვა ოპერატორზე ავტომატურად არ გადანაწილდება.")
    return None


def block_reason(db, item, role) -> str | None:
    """None — QC მენეჯერს შეუძლია დაბრუნება; სხვაგვარად მიზეზი (UI-ში ჩვენებისთვის)."""
    if role != D.QC_MANAGER:
        return "ოპერატორთან დაბრუნება მხოლოდ QC მენეჯერს შეუძლია."
    if item.state != D.AWAITING_QCM:
        return "დაბრუნება შეიძლება მხოლოდ „არ დათანხმებულ“ ოქმზე."
    if is_returned(db, item):
        return "ოქმი უკვე დაბრუნებულია QC ოპერატორთან — ელოდება ხელახალ განხილვას."
    from . import dispute_operator as DO
    if DO.waiting(db, item):
        return "ოქმი ჯერ QC ოპერატორთანაა — ელოდება მის გადაწყვეტილებას „არ ვეთანხმები“-ზე."
    return operator_problem(db, item)


def waiting_operator(db, item) -> bool:
    """QC მენეჯერის გადაწყვეტილება ჯერ დაბლოკილია: ოქმი ოპერატორთანაა და ოპერატორი ჯერ ისევ შეძლებს დამუშავებას."""
    from . import dispute_operator as DO          # T-063: + „არ ვეთანხმები“ ოპერატორის ეტაპზე
    return (is_returned(db, item) and operator_problem(db, item) is None) or DO.waiting(db, item)


def returned_count(db, ctx) -> int:
    """QC ოპერატორის მენიუს badge: მისთვის დაბრუნებული და ჯერ დაუსრულებელი ოქმები (მიმდინარე მდგომარეობით)."""
    if ctx.role != D.QC_OPERATOR:
        return 0
    # Codex NO-GO (6af16b1, P2): მხოლოდ QC მენეჯრის დაბრუნება (endpoint / „ხელახლა გასავლელი“ / ?sub=returned).
    # ოპერატორის საწყისი „არ ვეთანხმები“ — ცალკე რიცხვი: dispute_operator.count_for_operator (UI_CONTRACT dispute_count)
    return db.scalar(select(func.count(QcItem.id)).where(QcItem.operator_id == ctx.user.id, returned_clause())) or 0


def detail_context(db, ctx, item):
    """ოქმის გვერდისთვის (UI კონტრაქტი); QC როლების გარდა — None."""
    if ctx.role not in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN) or item.state != D.AWAITING_QCM:
        return None
    ret = is_returned(db, item)
    ev = last_return(db, item) if ret else None
    return {"returned": ret,
            "return_comment": ev.comment if ev else None, "returned_at": ev.at if ev else None,
            "returned_by_id": ev.actor_id if ev else None,
            "can_return": False,                    # T-064: qcm_return_to_operator მოხსნილია
            "why_not": None,
            "waiting_operator": ret and operator_problem(db, item) is None,
            "operator_problem": operator_problem(db, item) if ret else None}
