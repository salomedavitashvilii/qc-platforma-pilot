# -*- coding: utf-8 -*-
"""
T-063 (ლუკა, 2026-12-02): ველის „არ ვეთანხმები“ → **ჯერ QC ოპერატორთან**. **ბაზის სქემის ცვლილების გარეშე** — ეტაპი
მოვლენებიდან გამოითვლება (როგორც services/operator_return).

  • ოქმი AWAITING_QCM-ში შედის (ველის / მენეჯრის „არ ვეთანხმები“) და ოპერატორი შესაფერისია (operator_id აქვს,
    აქტიურია და QC ოპერატორის როლი აქვს; T-064 — legacy-ც) → იმავე ტრანზაქციაში მოვლენა `dispute_to_operator`
    (QC-ის შიდა). სხვა შემთხვევაში (უსაფრთხოების fallback) — QC მენეჯრის „გადასამოწმებელში“.
  • T-064: ოპერატორის ეტაპზე QC მენეჯერს / ადმინს სრული უფლება — გადაწყვეტილება ოქმს AWAITING_QCM-დან გაიყვანს და
    ეტაპი იხურება (ერთდროულობა — workflow-ის version CAS).
  • „ოპერატორთანაა“ = AWAITING_QCM, ბოლო `dispute_to_operator`-ის შემდეგ არ არის ოპერატორის გადაწყვეტილება
    (`operator_dispute_stand` / `operator_dispute_field_right`), გაუქმება (`dispute_operator_reverted`, სკრიპტის
    rollback) და ოქმი AWAITING_QCM-ში თავიდან არ შესულა.
  • ოპერატორი არააქტიური გახდა / როლი დაკარგა → QC მენეჯერთან (ოქმი არ „იჭედება“; operator_return-ის წესი).
  • ოპერატორის ორი არჩევანი (workflow.apply):
      „ხარვეზი რჩება“ (`operator_dispute_stand`, განმარტება სავალდებულო, QC-ის შიდა — ველს არ უჩანს) → ოქმი რჩება
        AWAITING_QCM-ში, ახლა QC მენეჯერის „გადასაწყვეტშია“ — დღევანდელი ნაკადით (stand / field_right / both_right);
      „ველი მართალია“ (`operator_dispute_field_right`, განმარტება არასავალდებულო) → დადებითით იხურება (CR_QC_ERROR)
        + ოპერატორის QC შეცდომა — იგივე, რაც QC მენეჯერის qcm_field_right.
  • ოპერატორი ვერდიქტს ამ ოქმზე ვერ ცვლის (edit / request_verdict_change — არა); მხოლოდ საკუთარი ოქმი.
"""
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from .. import domain as D
from ..models import QcEvent, QcItem, User, UserRole

ROUTE_EV = "dispute_to_operator"
STAND_EV = "operator_dispute_stand"
FIELD_RIGHT_EV = "operator_dispute_field_right"
REVERT_EV = "dispute_operator_reverted"
NOTE_EV = "operator_dispute_note"                 # „ველი მართალია“-ს განმარტება — QC-ის შიდა (Codex NO-GO 6af16b1, P1)           # scripts/migrate_t063_disputes_to_operator.py --rollback
END_EVS = (STAND_EV, FIELD_RIGHT_EV, REVERT_EV)
STAND_ACT, FIELD_RIGHT_ACT = "operator_dispute_stand", "operator_dispute_field_right"
ACTIONS = (STAND_ACT, FIELD_RIGHT_ACT)
REASON_MAX = 2000
MIGRATION_SOURCE = "T-063-redistribute"


def at_operator_clause():
    """SQL: ოქმი ოპერატორის ეტაპზეა (ოპერატორის აქტიურობის შემოწმების გარეშე)."""
    e, later = aliased(QcEvent), aliased(QcEvent)
    reentered = and_(later.to_state == D.AWAITING_QCM, func.coalesce(later.from_state, "") != D.AWAITING_QCM)
    # .correlate(QcItem) — ORDER BY-შიც (T-063b: CASE რიგისთვის) ოქმთან მიბმული დარჩეს
    return and_(QcItem.state == D.AWAITING_QCM,
                exists().where(e.item_id == QcItem.id, e.action == ROUTE_EV,
                               ~exists().where(later.item_id == QcItem.id, later.id > e.id,
                                               or_(later.action.in_(END_EVS), reentered)).correlate(QcItem, e)
                               ).correlate(QcItem))


def _operator_ok_clause():
    op_role = exists().where(UserRole.user_id == QcItem.operator_id, UserRole.role == D.QC_OPERATOR).correlate(QcItem)
    op_active = exists().where(User.id == QcItem.operator_id, User.active.is_(True)).correlate(QcItem)
    return and_(op_active, op_role)


def waiting_clause():
    """SQL: ოქმი ოპერატორთანაა და ოპერატორი შეძლებს გადაწყვეტას — QC მენეჯერის „გადასაწყვეტში“ არ ითვლება."""
    return and_(at_operator_clause(), _operator_ok_clause())


def disputed_clause():
    """SQL: „არ დათანხმებული“ სტრიქონის ნიშანი (row.disputed) — ოქმი ახლა AWAITING_QCM-შია."""
    return QcItem.state == D.AWAITING_QCM


def operator_problem(db, item) -> str | None:
    """None — ოქმი ოპერატორთან შეიძლება წავიდეს; სხვაგვარად მიზეზი (→ QC მენეჯრის „გადასამოწმებელი“, უსაფრთხოების
    fallback). T-064 (ლუკა): „ყველა ოქმს ჰყავს ოპერატორი“ — legacy ცალკე გამონაკლისი აღარ არის."""
    if item.operator_id is None:
        return "no_operator"
    u = db.get(User, item.operator_id)
    has_role = db.scalar(select(UserRole.user_id).where(UserRole.user_id == item.operator_id,
                                                        UserRole.role == D.QC_OPERATOR)) is not None
    if u is None or not u.active or not has_role:
        return "operator_inactive"
    return None


def waiting(db, item) -> bool:
    """ოქმი ახლა ოპერატორის გადასაწყვეტია (აქტიური ოპერატორი)."""
    if item.state != D.AWAITING_QCM:
        return False
    return db.scalar(select(QcItem.id).where(QcItem.id == item.id, waiting_clause())) is not None


def last_route(db, item):
    return db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action == ROUTE_EV)
                     .order_by(QcEvent.id.desc()).limit(1))


def last_arrival_id(db, item) -> int:
    """ბოლო შესვლა AWAITING_QCM-ში (ეპიზოდის საზღვარი — იგივე, რაც at_operator_clause-ის „reentered“) ან 0."""
    return db.scalar(select(QcEvent.id).where(QcEvent.item_id == item.id, QcEvent.to_state == D.AWAITING_QCM,
                                              func.coalesce(QcEvent.from_state, "") != D.AWAITING_QCM)
                     .order_by(QcEvent.id.desc()).limit(1)) or 0


def last_operator_decision(db, item):
    """ოპერატორის გადაწყვეტილება **მიმდინარე** დავაზე (QC მენეჯერის ხედისთვის — „ხარვეზი რჩება“ განმარტება) ან None.
    Codex NO-GO (6af16b1, P2): წინა ეპიზოდის გადაწყვეტილება (ველზე დაბრუნებამდე) ახალ დავაზე არ ჩანს."""
    route = last_route(db, item)
    if route is None or route.id < last_arrival_id(db, item):
        return None
    return db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.id > route.id,
                                           QcEvent.action.in_((STAND_EV, FIELD_RIGHT_EV)))
                     .order_by(QcEvent.id.desc()).limit(1))


def route_on_arrival(db, item, event_factory):
    """workflow.apply-დან: ოქმი ახლახან შევიდა AWAITING_QCM-ში. შესაფერისი ოპერატორი → `dispute_to_operator`
    მოვლენა (event_factory(action, data) — workflow._event-ის გარსი). აბრუნებს მოვლენას ან None (→ QC მენეჯერი)."""
    if item.state != D.AWAITING_QCM:
        return None
    why = operator_problem(db, item)
    if why is not None:
        return None
    return event_factory(ROUTE_EV, {"operator_id": item.operator_id})


def count_for_operator(db, user_id) -> int:
    """QC ოპერატორის „არ დათანხმებული“ გადასაწყვეტი (მენიუს badge / ჩანართის მრიცხველი)."""
    return db.scalar(select(func.count(QcItem.id)).where(QcItem.operator_id == user_id, at_operator_clause())) or 0


def detail_context(db, ctx, item):
    """ოქმის გვერდისთვის (UI კონტრაქტი, მხოლოდ QC როლები; ველს — None):
    at_operator — ოქმი ოპერატორის ეტაპზეა; can_decide — ამ მომხმარებელს შეუძლია ორი არჩევანი;
    stand_note / stand_at / stand_by_id — ოპერატორის „ხარვეზი რჩება“ განმარტება (QC მენეჯერს / ადმინს / ოპერატორს)."""
    if ctx.role not in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN) or item.state != D.AWAITING_QCM:
        return None
    at_op = waiting(db, item)
    dec = last_operator_decision(db, item)
    stand = dec if dec is not None and dec.action == STAND_EV else None
    return {"at_operator": at_op,
            "can_decide": at_op and ctx.role == D.QC_OPERATOR and item.operator_id == ctx.user.id,
            "stand_note": stand.comment if stand else None,
            "stand_at": stand.at if stand else None,
            "stand_by_id": stand.actor_id if stand else None,
            "actions": {"stand": STAND_ACT, "field_right": FIELD_RIGHT_ACT}}
