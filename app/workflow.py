# -*- coding: utf-8 -*-
"""
სამუშაო პროცესი — სტატუსების სქემა (state machine).

ყოველი მოქმედება:
  1. ამოწმებს უფლებას (როლი + საკუთრება) და მიმდინარე მდგომარეობას;
  2. ამოწმებს ვერსიას **ატომურად** (T-019): `UPDATE qc_items SET version = version + 1
     WHERE id = :id AND version = :v` — 0 მწკრივი → ConflictError, ე.ი. პირველი ითვლება.
     კომენტარი და QC მენეჯერის შეფასება ვერსიას არც ამოწმებს, არც ზრდის;
     კომენტარი ერთჯერადი `once` token-ით არის დაცული (FormToken — ორჯერ დაჭერა, ორი ჩანართი);
  3. ცვლის მდგომარეობას და **ყოველთვის** წერს ისტორიის ჩანაწერს (`QcEvent`).
  commit — გამომძახებლისაა (route); apply() თავად არ აკომიტებს.

სცენარები (მომხმარებლის აღწერა, 2026-10-19 / 2026-10-20):
  A  უარყოფითი/რეკომენდაცია → ველი „შესწორდა" / „გავითვალისწინებთ" → QC ადასტურებს (M)
  B  „არ ვეთანხმები" → **მხოლოდ** პასუხისმგებელი საველე მენეჯერის დადასტურებით → QC მენეჯერი:
       • ხარვეზი რჩება — დეტალური ახსნა; მონიშვნით წყდება, საჭიროა თუ არა მენეჯერის ჩართვა
       • ველი მართალია — სავალდებულოდ „დადებითი"; ოპერატორის შეცდომა (შეზღუდული სტატისტიკა)
       • ორივე მართალია — სავალდებულოდ „დადებითი"; არავის ეთვლება
  C  „შესწორდა", მაგრამ არ გასწორდა → QC აბრუნებს (მენეჯერის ჩართვა — მონიშვნით);
     აღირიცხება „ცრუ გასწორება"
  დაზუსტება — კითხვა და არა სტატუსი; პასუხის შემდეგ ოპერატორი საბოლოო სტატუსს ანიჭებს.
  გაგზავნის შემდეგ სტატუსს ცვლის QC მენეჯერი; ოპერატორი — მხოლოდ მოთხოვნით (დადასტურებით).
  კომენტარის, კოდებისა და ფოტოს შეცვლა თავისუფალია. ფოტოს ატვირთავს მხოლოდ კონტროლი.
"""
import contextlib
import datetime as dt
import mimetypes
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm.attributes import set_committed_value

from . import domain as D
from .config import ALLOWED_UPLOAD_TYPES, MAX_UPLOAD_MB, UPLOAD_DIR
from .models import (Attachment, AuditLog, FormToken, ItemPerson, QcEvent, QcItem, QcItemCode, QcReview,
                     Setting, User, VerdictRequest)
from .services.codes import classify


class WorkflowError(Exception):
    pass


class ConflictError(WorkflowError):
    pass


class DuplicateError(WorkflowError):
    """იგივე `once` token უკვე გამოყენებულია — კომენტარი უკვე დამატებულია (შეცდომა არ არის)."""


# ვერსიას არც ამოწმებს, არც ზრდის (B-12) — დანარჩენ ყველა მოქმედებაზე version სავალდებულოა
NEED_SURVEYOR = "ჯერ მიუთითეთ ამზომველი."
NO_VERSION = ("comment", "review", "operator_note_to_qcm")
# 🔐 ახალი ფაილების ატვირთვა დროებით გამორთულია: Render-ზე `data/uploads` დროებითი დისკია (deploy/გადატვირთვა შლის).
#    არსებული ფაილების ნახვა და ტექსტური ქმედებები უცვლელია. ჩართვა — მხოლოდ მუდმივი საცავის შემდეგ.
UPLOADS_ENABLED = False
# ⏸ „დაზუსტება“ დროებით გამორთულია (სალომე, 2026-11-11): ახალი არჩევა / ცვლილება / „დამატებითი კითხვა“ — არა.
#    არსებული ოქმები, მათი სტატუსი, ისტორია და ველის პასუხი უცვლელია; ოპერატორი ძველ დაზუსტებას
#    ჩვეულებრივ ასრულებს („სტატუსის მინიჭება“). დაბრუნება — True (ერთი ხაზი; სქემა / მონაცემი არ იცვლება).
CLARIFICATION_ENABLED = False


def verdict_choices() -> tuple:
    """ახლა არჩევადი ვერდიქტები (ფორმები, ფილტრები, სერვერის შემოწმება)."""
    return D.VERDICTS if CLARIFICATION_ENABLED else tuple(v for v in D.VERDICTS if v != D.CLARIFICATION)


@contextlib.contextmanager
def clarification_allowed():
    """მხოლოდ სინთეტიკური ისტორიისთვის (დემო ბაზა, ტესტები): „დამალვამდე გაგზავნილი“ დაზუსტების შექმნა."""
    global CLARIFICATION_ENABLED
    old, CLARIFICATION_ENABLED = CLARIFICATION_ENABLED, True
    try:
        yield
    finally:
        CLARIFICATION_ENABLED = old


VERDICT_CHOICES = verdict_choices()                       # შაბლონებისთვის (გაშვებისას ფიქსირებული)
CLARIFICATION_OFF = "„დაზუსტება“ დროებით გამორთულია — აირჩიეთ სხვა სტატუსი."
CONFLICT_MSG = "ჩანაწერი ამასობაში სხვამ შეცვალა — გადახედეთ განახლებულ ვერსიას."
REFRESH_MSG = "ფორმა მოძველებულია — განაახლეთ გვერდი."
DUPLICATE_MSG = "კომენტარი უკვე დამატებულია."
NEW_FILES = "qcp_new_files"                     # db.info-ში: ამ ტრანზაქციაში ჩაწერილი ფაილები

# QC მენეჯერის გადაწყვეტილება ხარვეზის კოდების მიხედვით (არ დათანხმებულზე). ფორმის ველი: `code__<კოდი>`.
#   stand       — ოპერატორი მართალია, ამზომველის ხარვეზი რჩება
#   field_right — ოპერატორი არ არის მართალი, ამზომველის ხარვეზი არ დასტურდება
# ინახება qcm_stand / qcm_field_right მოვლენის data["code_decisions"]-ში (მოვლენა არ იცვლება — ავტორი და დრო მასშია).
# ოქმის შედეგი ძველი ლოგიკითაა: ყველა field_right → qcm_field_right; სხვა შემთხვევაში (ერთიც stand) → qcm_stand.
CODE_STAND, CODE_FIELD_RIGHT = "stand", "field_right"
CODE_DECISIONS = (CODE_STAND, CODE_FIELD_RIGHT)


def _codes_decision(item, form):
    """ფორმიდან კოდების გადაწყვეტილება → (ოქმის მოქმედება, {კოდი: გადაწყვეტილება}). კოდები — ოქმზე ახლა მინიჭებული
    (ავტომატური/ხელით/ძველი), თითოეული ცალ-ცალკე; რიგითობას და ტექსტის ნაწილებს არ ვარაუდობთ."""
    codes = sorted(c.code for c in item.codes)
    if not codes:
        raise WorkflowError("ოქმს ხარვეზის კოდი არ აქვს — გამოიყენეთ ერთიანი გადაწყვეტილება.")
    dec = {c: form.get(f"code__{c}") for c in codes}
    if any(v not in CODE_DECISIONS for v in dec.values()):
        raise WorkflowError("აირჩიეთ გადაწყვეტილება ყველა კოდზე.")
    if all(v == CODE_FIELD_RIGHT for v in dec.values()):
        return "qcm_field_right", dec
    return "qcm_stand", dec


def allowed_responses(db, verdict):
    s = db.get(Setting, "allowed_responses")
    table = s.value if s else D.DEFAULT_ALLOWED_RESPONSES
    return list(table.get(verdict, []))


# ── ვინ ვისი ─────────────────────────────────────────────────────────
def is_item_operator(item, user):
    return item.operator_id == user.id


def is_item_surveyor(item, user):
    return item.protocol_creator_id == user.id or any(p.user_id == user.id for p in item.surveyors)


def is_primary_manager(item, user):
    """მოქმედებს მხოლოდ პასუხისმგებელი (ოქმის შემდგენის) მენეჯერი."""
    from .scope import manager_id
    return item.field_manager_id == manager_id(user)          # მონაცვლე — ჩანაცვლებული მენეჯრის სახელით


def is_field_manager(user) -> bool:
    """
    დასაშვები საველე მენეჯერი (T-030): აქტიური მომხმარებელი საველე მენეჯერის როლით. ორმაგი როლი
    (+ QC / ადმინი) დასაშვებია. ერთი წესი — მენეჯერის მიწერისთვისაც და წერილის ადრესატისთვისაც.
    """
    return user is not None and bool(user.active) and user.has_role(D.FIELD_MANAGER)


def is_item_manager(item, user):
    """მიკუთვნებული მენეჯერი (CC) — ხედავს, მაგრამ მოქმედება პასუხისმგებელისაა."""
    from .scope import manager_id
    return is_primary_manager(item, user) or any(p.user_id == manager_id(user) for p in item.managers)


def pending_request(db, item):
    return db.scalar(select(VerdictRequest).where(VerdictRequest.item_id == item.id,
                                                  VerdictRequest.status == "pending"))


def _qc_side(item, user, role):
    return role in (D.QC_MANAGER, D.ADMIN) or (role == D.QC_OPERATOR and is_item_operator(item, user))


def _field_responder(item, user, role):
    return role == D.ADMIN or (role == D.SURVEYOR and is_item_surveyor(item, user)) or \
        (role == D.FIELD_MANAGER and is_primary_manager(item, user))


def _primary_manager_side(item, user, role):
    return role == D.ADMIN or (role == D.FIELD_MANAGER and is_primary_manager(item, user))


RETURN_NOTE_EVENTS = ("qc_returned", "operator_returned_to_field")
FIELD_ANSWER_EVENTS = ("field_responded", "manager_responded", "manager_approved", "manager_rejected")
RETURN_NOTE_MAX = 2000


def _note_from_platform(db, item, last) -> bool:
    """T-047b: ისტორიული ოქმი — მიმდინარე returned_comment მოდის პლატფორმის ბოლო დაბრუნებიდან (`last`) ან მასზე მიბმული
    ბოლო `return_note_edited`-იდან (განმეორებითი რედაქტირება), და მას შემდეგ ტექსტი სხვა გზით არ შეცვლილა
    (იმპორტი, გადაწყვეტილების შეცვლა). ტექსტის დამთხვევა — მხოლოდ დამატებითი შემოწმება."""
    from .services import legacy_privacy
    if last.actor_id is None or legacy_privacy.is_legacy_event(last):
        return False                                     # დაბრუნება პლატფორმაში, მომხმარებლის მიერ
    later = list(db.scalars(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.id > last.id)
                            .order_by(QcEvent.id)))
    text = last.comment
    for e in later:
        if e.action == "return_note_edited":
            d = e.data if isinstance(e.data, dict) else {}
            after = d.get("after") if isinstance(d.get("after"), dict) else {}
            if d.get("return_event_id") != last.id or "comment" not in after:
                return False
            text = after["comment"]
        elif legacy_privacy.is_legacy_event(e) or e.action in ("decision_changed", "clarify_again"):
            return False                                 # ტექსტი შესაძლოა სხვა გზით გადაიწერა
    return (text or "").strip() == (item.returned_comment or "").strip() and bool(text)


def return_note_event(db, item, user, role):
    """T-047: ბოლო დაბრუნების მოვლენა, თუ მისი ტექსტის რედაქტირება ახლა დასაშვებია, სხვაგვარად None.
    ველზე / მენეჯერთან, ველს ბოლო დაბრუნებაზე ჯერ არ უპასუხია; ოპერატორი — მხოლოდ საკუთარი დაბრუნება."""
    if item.state not in (D.AWAITING_FIELD, D.RETURNED_TO_MANAGER) or item.field_response is not None:
        return None
    if not _qc_side(item, user, role):
        return None
    last = db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action.in_(RETURN_NOTE_EVENTS))
                     .order_by(QcEvent.id.desc()).limit(1))
    if last is None:
        return None
    if item.is_legacy and not _note_from_platform(db, item, last):   # 🔐 Excel-ის ძველი ტექსტი — დაცული რჩება
        return None
    answered = db.scalar(select(QcEvent.id).where(QcEvent.item_id == item.id, QcEvent.id > last.id,
                                                   QcEvent.action.in_(FIELD_ANSWER_EVENTS)).limit(1))
    if answered is not None:
        return None
    if role == D.QC_OPERATOR and last.actor_id != user.id:
        return None
    return last


def available_actions(db, item, user, role) -> list[str]:
    """რა ღილაკები უნდა გამოჩნდეს ამ მომხმარებლისთვის ამ მდგომარეობაში."""
    s = item.state
    if s == D.ARCHIVED:                                  # არქივი — მხოლოდ ნახვა (კომენტარიც არა)
        # ლუკა, 2026-12-01: QC მენეჯერი / ადმინი ამზომველს ცვლის ნებისმიერ მდგომარეობაში, არქივშიც (მხოლოდ ამზომველები)
        return ["set_surveyors"] if role in (D.QC_MANAGER, D.ADMIN) else []
    acts = []
    qcm = role in (D.QC_MANAGER, D.ADMIN)
    # „არ დათანხმებული“ → QC ოპერატორთან დაბრუნებული (services/operator_return, 2026-11-20): მოვლენებით, ბაზის ცვლილების გარეშე
    from .services import operator_return as OR
    from .services import dispute_operator as DO
    returned = s == D.AWAITING_QCM and OR.is_returned(db, item)
    # T-063: ველის „არ ვეთანხმები“ ჯერ ოპერატორის გადასაწყვეტია (აქტიური ოპერატორი) — QC მენეჯერს გადაწყვეტილება ჯერ არა
    op_stage = s == D.AWAITING_QCM and DO.waiting(db, item)
    # Codex NO-GO (2026-11-20): ოპერატორთან აქტიურად დაბრუნებულზე QC მენეჯერს / ადმინს გადაწყვეტილების არცერთი გზა
    # (ვერდიქტი, შეფასება, რედაქტირება, მოთხოვნის დამტკიცება, გადანაწილება) ხელახალ წარდგენამდე; apply იგივეს ამოწმებს
    returned_locked = returned and OR.operator_problem(db, item) is None
    # T-064 (ლუკა, 2026-12-02): ოპერატორის საწყის ეტაპზე QC მენეჯერს / ადმინს **სრული უფლება** — შეუძლია ოპერატორამდე
    # გადაწყვიტოს (ოქმი AWAITING_QCM-ს ტოვებს → ოპერატორის ეტაპი იხურება); ერთდროულობა — version CAS (_bump_version).
    # დაბლოკილი რჩება მხოლოდ ძველი (in-flight) qcm_returned_to_operator, სანამ ოპერატორი უპასუხებს.
    locked = qcm and returned_locked
    if _qc_side(item, user, role):
        if s == D.PENDING:
            acts += ["save_review", "send"]
        else:
            # „არ ვეთანხმები“ QC მენეჯერთანაა (AWAITING_QCM): ოპერატორი ხედავს და წერს კომენტარს („comment“), მაგრამ
            # სადავო ხარვეზს / ვერდიქტს ვერ ცვლის — გადაწყვეტა მხოლოდ QC მენეჯერისაა (სალომე, 2026-11-17)
            in_dispute = role == D.QC_OPERATOR and s == D.AWAITING_QCM and not returned
            if not in_dispute and not locked:
                acts.append("edit")                     # კომენტარი, კოდები, ამზომველები, ფოტო
            if qcm and not locked:
                acts.append("change_verdict")
            elif s != D.AWAITING_QCM and pending_request(db, item) is None:
                acts.append("request_verdict_change")
            if in_dispute and op_stage:
                acts += list(DO.ACTIONS)                 # T-063: „ხარვეზი რჩება“ / „ველი მართალია“ (მხოლოდ საკუთარი)
            elif in_dispute:
                acts.append("operator_note_to_qcm")      # მხოლოდ საკუთარი ოქმი (_qc_side → is_item_operator)
            if returned and role == D.QC_OPERATOR and OR.operator_problem(db, item) is None:
                acts.append("operator_return_to_field")  # 2026-11-21: პირდაპირ ამზომველთან (QC მენეჯრის გარეშე)
        if return_note_event(db, item, user, role) is not None:
            acts.append("edit_return_note")              # T-047: ბოლო დაბრუნების ტექსტი, ველის პასუხამდე
        if s == D.AWAITING_QC:
            if item.verdict == D.CLARIFICATION:             # ძველი დაზუსტება — დასრულება ყოველთვის შეიძლება
                acts += ["resolve_clarification"] + (["clarify_again"] if CLARIFICATION_ENABLED else [])
            else:
                acts += ["qc_confirm", "qc_return", "save_returned"]   # save_returned — შუალედური შენახვა (2026-11-25)
                if can_close_no_fix(item):                 # მესამე შედეგი (2026-11-19) — მხოლოდ „გავითვალისწინებთ“-ზე
                    acts.append("qc_close_no_fix")
    if qcm:
        if s == D.AWAITING_QCM and not returned_locked:
            acts += ["qcm_stand", "qcm_field_right", "qcm_both_right", "qcm_submit"]
        # T-064: qcm_return_to_operator — აღარ არსებობს (მენეჯერი ოქმს ოპერატორს ხელახლა აღარ უბრუნებს)
        if pending_request(db, item) is not None and not locked:
            acts += ["approve_verdict_change", "reject_verdict_change"]
        if s != D.CLOSED:
            # იმავე ოპერატორთან რჩება; T-063: ოპერატორის ეტაპზე გადანაწილება დასაშვებია (ახალ ოპერატორთან გრძელდება)
            acts += (["assign_manager"] if qcm and returned_locked else ["reassign", "assign_manager"])
        # ლუკა, 2026-12-01: QC მენეჯერი / ადმინი ამზომველს ცვლის **ყოველთვის** — ნებისმიერ მდგომარეობაში (მოლოდინი,
        # დახურული, დაბლოკილი; არქივი — ზემოთ), მიზეზის გარეშე: „რედაქტირებით“ (თუ არის — იქაც ამზომველები იცვლება)
        # ან, სადაც ის არ არის, ცალკე „ამზომველების შეცვლით“ (დუბლი ფორმა არა). ორივე → _set_surveyors (+ შემდგენი).
        if "edit" not in acts:
            acts.append("set_surveyors")
        if item.checked_at is not None and not locked:
            acts.append("review")
    # საველე მენეჯრის ჩართულობით დაბრუნებაზე (manager_required) პასუხობს ამზომველი, მენეჯერი — მხოლოდ ადასტურებს / აბრუნებს
    # (სალომე, 2026-11-20): მენეჯერი ამზომველის ნაცვლად ვერ უპასუხებს (საკუთარ დადასტურებას ვერ გამოტოვებს)
    if s == D.AWAITING_FIELD and _field_responder(item, user, role) and             not (item.manager_required and role == D.FIELD_MANAGER):
        acts.append("field_respond")
    if _primary_manager_side(item, user, role):
        if s == D.AWAITING_MANAGER:
            acts += ["manager_approve", "manager_reject"]
        if s == D.RETURNED_TO_MANAGER:
            acts.append("manager_respond")
    if role not in (D.COORDINATOR, D.HEAD_OF_SERVICE):
        acts.append("comment")
    return acts


# ── დამხმარეები ──────────────────────────────────────────────────────
def _event(db, item, user, role, action, frm, to, comment=None, data=None):
    ev = QcEvent(item_id=item.id, at=dt.datetime.now(), actor_id=user.id, actor_role=role,
                 action=action, from_state=frm, to_state=to, comment=(comment or None), data=data)
    db.add(ev)
    db.flush()
    return ev


def _set_codes(db, item, codes, source):
    for c in list(item.codes):
        db.delete(c)
    db.flush()
    for code in dict.fromkeys(codes):
        db.add(QcItemCode(item_id=item.id, code=code, source=source))


def _codes_from_form(db, item, form, verdict, qc_comment):
    manual = [c.strip() for c in (form.get("codes") or "").split(",") if c.strip()]
    if verdict == D.POSITIVE:
        _set_codes(db, item, [], "manual")
    elif manual:
        src = form.get("codes_source") if form.get("codes_source") in ("auto", "manual", "legacy") \
            else "manual"
        _set_codes(db, item, manual, src)
    elif qc_comment:
        _set_codes(db, item, list(classify(qc_comment)), "auto")


MAX_SURVEYORS = 3                                  # 2026-11-25 (სალომე): 2 → 3


def _surveyor_snapshot(db, item):
    """ამზომველების სრული მდგომარეობა audit-ისთვის: user_id, სახელი (მიბმულზე — ანგარიშის, დაუკავშირებელზე — ნედლი
    იმპორტის სახელი), პოზიცია, შემდგენი, წყარო."""
    out = []
    for p in sorted(item.surveyors, key=lambda x: (x.position or 0, x.user_id or 0)):
        u = db.get(User, p.user_id) if p.user_id else None
        out.append({"user_id": p.user_id, "name": u.full_name if u else p.name, "linked": p.user_id is not None,
                    "position": p.position, "is_primary": bool(p.is_primary), "source": p.source})
    return out


def _set_surveyors(db, item, ids, user=None, role=None):
    """ოპერატორი ასწორებს ოქმის ამზომველებს (ყველა ხედავს შემთხვევას). 🔐 2026-11-20 (P1 data integrity): ცვლილება
    აღარ არის უკვალო — BEFORE / AFTER (user_id, სახელი, კავშირი) → მოვლენის data["surveyors"] + AuditLog
    „surveyors_changed“. დაბრუნდება {"before", "after"} ან None (არაფერი შეიცვალა)."""
    ids = [int(x) for x in ids if str(x).strip().isdigit()]
    ids = list(dict.fromkeys(ids))
    snap_before = _surveyor_snapshot(db, item)
    before = [p.user_id for p in item.surveyors if p.user_id]
    _apply_surveyors(db, item, ids)
    if _unresolved_sporadic(item) and ids and set(ids) - set(before):
        _assign_unresolved(db, item, ids, before, user, role)
    snap_after = _surveyor_snapshot(db, item)
    if snap_after == snap_before:
        return None
    change = {"before": snap_before, "after": snap_after,
              "removed_unlinked": [x["name"] for x in snap_before if not x["linked"]
                                   and x not in snap_after]}
    _move_to_new_surveyor(db, item, ids, change)
    if user is not None:
        db.add(AuditLog(actor_id=user.id, action="surveyors_changed", entity="qc_item", entity_id=item.id,
                        detail={"role": role, **change}))
    return change


def _move_to_new_surveyor(db, item, ids, change):
    """ლუკა, 2026-12-01: ამზომველის შეცვლისას (ნებისმიერი გზა — edit / set_surveyors / save_review, ნებისმიერი როლი)
    ოქმი ძველი ამზომველიდან ახალზე **გადადის** — ხილვადობა, სტატისტიკა, KPI, T-057 (scope: შემდგენი ან ამზომველი;
    საველე მენეჯერი — field_manager_id ან მენეჯერის მონაწილეობა):
      • შემდგენი (protocol_creator_id), თუ ის აღარ არის ამზომველებში → პირველი არჩეული (protocol_creator_name — წყაროს
        სახელი — უცვლელია);
      • საველე მენეჯერი: თუ ამჟამინდელი მენეჯერი არცერთი ახალი ამზომველის მენეჯერი არ არის (ამზომველი სხვა გუნდიდანაა)
        → პირველი არჩეულის მენეჯერი (_team_managers — user id-ით, მიმდინარე წევრობა, აქტიური გუნდი; ორაზროვანი → უცვლელი).
        ვერ დადგინდა → ძველი რჩება, შენიშვნა `field_manager_unresolved`. მენეჯერის მონაწილეობაც (item_people, kind=manager —
        scope.items_of ამასაც ითვლის) ძველიდან ახალზე გადადის, რომ ძველს ოქმი აღარ უჩანდეს;
    `change` (BEFORE / AFTER) — მოვლენის data["surveyors"]-სა და AuditLog-ში (_set_surveyors)."""
    if not ids:
        return
    if item.protocol_creator_id is not None and item.protocol_creator_id not in ids:
        change["creator"] = {"before": item.protocol_creator_id, "after": ids[0]}
        item.protocol_creator_id = ids[0]
    found = _team_managers(db, ids)
    managers = [found[i][0] for i in ids]
    if item.field_manager_id is not None and any(m is not None and m.id == item.field_manager_id for m in managers):
        return                                            # მენეჯერი ისევ ერთ-ერთი ამზომველის მენეჯერია — უცვლელი
    first, why = found[ids[0]]
    if first is None:
        change["field_manager_unresolved"] = {"kept": item.field_manager_id, "surveyor": ids[0], "reason": why}
    elif first.id != item.field_manager_id:
        old = item.field_manager_id
        change["field_manager"] = {"before": old, "after": first.id}
        item.field_manager_id = first.id
        rows = [p for p in item.people if p.kind == D.P_MANAGER]
        has_new = any(p.user_id == first.id for p in rows)
        moved = False
        for p in rows:
            if old is not None and p.user_id == old:
                if has_new or moved:
                    item.people.remove(p)                 # ახალი მენეჯერი უკვე მონაწილეა — დუბლი არა
                else:
                    p.user_id, p.name, moved = first.id, None, True
        if not has_new and not moved:
            item.people.append(ItemPerson(kind=D.P_MANAGER, user_id=first.id, position=len(rows),
                                          source="surveyor_change"))
        for p in item.people:                             # მთავარი მენეჯერი = field_manager_id (ერთადერთი)
            if p.kind == D.P_MANAGER:
                p.is_primary = p.user_id == first.id


def _team_managers(db, ids) -> dict:
    """Codex NO-GO (c0c79d7, P1): ამზომველის მენეჯერი — **user id**-ით, გუნდის მიმდინარე წევრობიდან (არა name_key:
    თანამოსახელეები ერთმანეთს არ ფარავენ). წესი იგივეა, რაც განაწილებაში (seed.manager_map): აქტიური საველე გუნდი,
    აქტიური მენეჯერი, წევრობა valid_to IS NULL; წევრობა არ აქვს და თავად მენეჯერია → საკუთარი გუნდი.
    {user_id: (მენეჯერი | None, None | "ambiguous" | "no_team")} — რამდენიმე სხვადასხვა მენეჯერი → None, "ambiguous"."""
    from .models import Team, TeamMember
    rows = db.execute(select(TeamMember.user_id, Team.manager_id).join(Team, Team.id == TeamMember.team_id)
                      .join(User, User.id == Team.manager_id)
                      .where(TeamMember.user_id.in_(ids), TeamMember.valid_to.is_(None), Team.kind == "field",
                             Team.active.is_(True), User.active.is_(True))).all()
    own = db.execute(select(Team.manager_id).join(User, User.id == Team.manager_id)
                     .where(Team.manager_id.in_(ids), Team.kind == "field", Team.active.is_(True),
                            User.active.is_(True))).scalars().all()
    by = {i: set() for i in ids}
    for uid, mid in rows:
        by[uid].add(mid)
    for mid in own:
        if not by[mid]:
            by[mid].add(mid)
    out = {}
    for i in ids:
        if len(by[i]) == 1:
            out[i] = (db.get(User, next(iter(by[i]))), None)
        else:
            out[i] = (None, "ambiguous" if by[i] else "no_team")
    return out


def _unresolved_sporadic(item) -> bool:
    return item.kind == D.SPORADIC and bool((item.sporadic_meta or {}).get("surveyor_unresolved"))


def _assign_unresolved(db, item, ids, before, user, role):
    """სპორადული ოქმი, რომლის ამზომველი იმპორტისას ვერ მოიძებნა (sporadic_meta.surveyor_unresolved): QC ოპერატორმა
    ხელით მიუთითა (სალომე, 2026-11-17). მენეჯერი — ამზომველის მიმდინარე გუნდიდან, **user id-ით** (`_team_managers`;
    Codex NO-GO 3a98470: არა name_key — თანამოსახელე სხვა გუნდიდან owner-ში / participant-ში არ უნდა მოხვდეს), მხოლოდ
    თუ ოქმს მენეჯერი ჯერ არ ჰყავს. პირველი არჩეულის მენეჯერი ორაზროვანია / გუნდი არ აქვს → მენეჯერი არ ენიჭება,
    data["manager_unresolved"] = მიზეზი. QC-ის შიდა მოვლენა (ვინ / როდის / რომელი) + audit. ახალი მომხმარებელი არ იქმნება."""
    found = _team_managers(db, ids)
    first, why = found[ids[0]] if ids else (None, "no_team")
    managers = []
    if first is not None:
        for uid in ids:
            m = found[uid][0]
            if m is not None and all(m.id != x.id for x in managers):
                managers.append(m)
    unresolved = why if item.field_manager_id is None and first is None else None
    if item.field_manager_id is None and managers:
        item.field_manager_id = managers[0].id
        have = {p.user_id for p in item.people if p.kind == D.P_MANAGER}
        for pos, m in enumerate(managers):
            if m.id not in have:
                item.people.append(ItemPerson(kind=D.P_MANAGER, user_id=m.id, position=pos, is_primary=pos == 0,
                                              source="manual"))
    data = {"surveyors": ids, "before": before, "file_surveyor": (item.sporadic_meta or {}).get("file_surveyor"),
            "manager_id": item.field_manager_id}
    if unresolved:
        data["manager_unresolved"] = unresolved
    if user is not None:
        _event(db, item, user, role, "surveyor_assigned", item.state, item.state, None, data)
        db.add(AuditLog(actor_id=user.id, action="sporadic_surveyor_assigned", entity="qc_item", entity_id=item.id,
                        detail=data))


def _apply_surveyors(db, item, ids):
    if not ids and item.surveyors:
        raise WorkflowError("ოქმს მინიმუმ ერთი ამზომველი უნდა ჰყავდეს.")
    # იგივე წესი, რაც ბარათის სიაში: მხოლოდ აქტიური ამზომველი ან საველე მენეჯერი
    current = {p.user_id for p in item.surveyors if p.user_id}
    # მაქსიმუმ MAX_SURVEYORS განსხვავებული ამზომველი (სალომე, 2026-11-17; 3 — 2026-11-25). უკვე შენახული (მაგ.
    # ისტორიული, მეტი) არ იკარგება:
    # ზღვარი მოქმედებს მხოლოდ ახლის დამატებისას.
    if len(ids) > MAX_SURVEYORS and set(ids) - current:
        raise WorkflowError(f"ოქმს მაქსიმუმ {MAX_SURVEYORS} ამზომველი შეიძლება ჰყავდეს.")
    for uid in set(ids) - current:
        u = db.get(User, uid)
        if u is None or not u.active or not (u.has_role(D.SURVEYOR) or u.has_role(D.FIELD_MANAGER)):
            raise WorkflowError("არჩეული მომხმარებელი აქტიური ამზომველი არ არის.")
    keep = {p.user_id: p for p in item.surveyors if p.user_id in ids}
    # 🔐 დაუკავშირებელი (ნედლი სახელი) ჩანაწერი — მხოლოდ მაშინ იცვლება, როცა მიბმული ამზომველების შემადგენლობა
    # იცვლება (ჩანაცვლება / დამატება); უბრალო რედაქტირებაზე (კომენტარი, კოდები) — ხელუხლებელი. წაშლილი — BEFORE-ში.
    linked_changed = set(ids) != current
    for p in list(item.surveyors):
        if p.user_id is None and not linked_changed:
            continue
        if p.user_id not in keep:
            item.people.remove(p)
    for pos, uid in enumerate(ids):
        p = keep.get(uid)
        if p is None:
            item.people.append(ItemPerson(kind=D.P_SURVEYOR, user_id=uid, position=pos,
                                          is_primary=pos == 0, source="manual"))
        else:
            p.position, p.is_primary = pos, pos == 0


def confirm_close_reason(item):
    """QC-ის „დადასტურება“: უარყოფითი → „გასწორდა“, რეკომენდაცია → „გათვალისწინებულია“ (როგორც ადრე). უარყოფითზე ველის
    პასუხი „გავითვალისწინებთ“ (2026-11-17, სალომე) → „გათვალისწინებულია“ — რეკომენდაციის იგივე დამუშავება."""
    if item.verdict == D.NEGATIVE and item.field_response != D.R_ACKNOWLEDGE:
        return D.CR_CORRECTED
    return D.CR_ACKNOWLEDGED


QCM_DECISIONS = ("qcm_stand", "qcm_field_right", "qcm_both_right")


def qcm_submit(db, item, user, role, form):
    """QC მენეჯერის ერთიანი ფორმა „არ დათანხმებულზე“ (2026-11-19, სალომე): ერთი „გაგზავნა“ → ერთ ტრანზაქციაში
    (route — ერთი commit / rollback): ① გადაწყვეტილება ამზომველისთვის (არსებული qcm_stand / qcm_field_right /
    qcm_both_right + „განმარტება ამზომველისთვის“) და ② QC ოპერატორის შეფასება (არსებული review + „შენიშვნა QC
    ოპერატორისთვის“). ჯერ ორივე ნაწილი მოწმდება — რომელიმე არასწორია → არაფერი ინახება. კოდების მიხედვით შეფასება
    აქ აღარ არის (ძველი code_decisions ისტორიაში რჩება). აბრუნებს ① მოვლენას (შეტყობინება / შემდეგი ოქმი — route)."""
    decision = form.get("decision")
    if decision not in QCM_DECISIONS:
        raise WorkflowError("აირჩიეთ გადაწყვეტილება ამზომველისთვის.")
    raw = form.get("marks") or []
    marks = [m for m in (raw if isinstance(raw, list) else [raw]) if m in D.REVIEW_MARKS]
    # 2026-11-21 (სალომე): შეფასება არასავალდებულოა — ცარიელზე QcReview არ იქმნება (ავტომატური „სწორია“ — არა)
    # T-063 §4: შენიშვნა ოპერატორისთვის ინახება შეფასების მონიშვნის გარეშეც (→ qcm_note_to_operator, QcReview-ის გარეშე)
    op_note = (form.get("operator_comment") or "").strip()
    if D.MARK_CORRECT in marks and len(marks) > 1:
        raise WorkflowError("„სწორია“ სხვა შენიშვნასთან ერთად ვერ მოინიშნება.")
    sv = (form.get("surveyor_comment") or "").strip()
    if decision == "qcm_stand" and not sv:
        raise WorkflowError("დეტალური ახსნა სავალდებულოა — რატომ არის ხარვეზი გასასწორებელი.")
    ev = apply(db, item, user, role, decision, {
        "version": form.get("version"), "comment": sv, "manager_required": form.get("manager_required"),
        "confirm_positive": "on"})                    # დადებითი — რადიოს არჩევანი + გაგზავნის დადასტურება (UI)
    if marks or op_note:
        apply(db, item, user, role, "review", {"marks": marks, "comment": op_note})
    return ev


def can_close_no_fix(item) -> bool:
    """„დაიხურა გამოსწორების გარეშე“ (სალომე, 2026-11-19): მხოლოდ დაბრუნებულ პასუხზე (AWAITING_QC), როცა QC-ის
    გადაწყვეტილება უარყოფითია და ველმა უპასუხა „გავითვალისწინებთ“ (გამოსწორება რეალურად შეუძლებელია)."""
    return item.state == D.AWAITING_QC and item.verdict == D.NEGATIVE and item.field_response == D.R_ACKNOWLEDGE


def _close(item, reason):
    item.state = D.CLOSED
    item.close_reason = reason
    item.closed_at = dt.datetime.now()


def _reopen_to_field(item):
    # 2026-11-20 (სალომე): ყოველი ახალი ველის ციკლი mr-ს თავიდან განსაზღვრავს; ამ გზებს (ვერდიქტის შეცვლა / მოთხოვნის
    # დამტკიცება / დაზუსტების დასრულება) მენეჯრის არჩევანი არ აქვს → False. qc_return / qcm_stand / decision_change —
    # საკუთარი არჩევანით (ცალკე). ბაზის არსებული მნიშვნელობები (მაგ. 987 მიგრირებული) არ იცვლება.
    item.manager_required = False
    item.state = D.AWAITING_FIELD
    item.close_reason = None
    item.closed_at = None
    item.field_response = None


def _apply_verdict(item, verdict, now):
    """ახალი სტატუსი გაგზავნის შემდეგ. D (checked_at) არ იცვლება — პირველი მინიჭებაა."""
    if verdict in D.FINAL_VERDICTS:
        item.checked_at = item.checked_at or now
        item.original_verdict = item.original_verdict or verdict
    item.verdict = verdict
    if verdict == D.POSITIVE:
        _close(item, D.CR_POSITIVE)
    else:
        _reopen_to_field(item)


def _flag(form, key):
    return str(form.get(key) or "").lower() in ("on", "1", "true", "yes")


def returned_draft(db, item) -> dict | None:
    """უკან მობრუნებულის (AWAITING_QC) შენახული სამუშაო ვერსია (save_returned, 2026-11-25): ბოლო `review_saved`
    მოვლენის data["returned_draft"], თუ ის ოქმის ბოლო ჩამოსვლის (→ AWAITING_QC) შემდეგაა. ძველი ციკლის დრაფტი — არა."""
    if item.state != D.AWAITING_QC:
        return None
    arrived = db.scalar(select(QcEvent.id).where(QcEvent.item_id == item.id, QcEvent.to_state == D.AWAITING_QC,
                                                 QcEvent.from_state != D.AWAITING_QC)
                        .order_by(QcEvent.id.desc()).limit(1)) or 0
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action == "review_saved",
                                          QcEvent.id > arrived).order_by(QcEvent.id.desc())).first()
    d = ev.data if ev is not None and isinstance(ev.data, dict) else {}
    return d.get("returned_draft") if isinstance(d.get("returned_draft"), dict) else None


def _form_version(form):
    """ფორმის version — მხოლოდ დადებითი მთელი; სხვა ყველაფერი (აკლია, ცარიელი, ტექსტი) → None."""
    v = str(form.get("version") or "").strip()
    return int(v) if v.isdigit() and int(v) > 0 else None


def _insert(db, model):
    """INSERT … ON CONFLICT-ის მხარდაჭერით — SQLite-ზეც და PostgreSQL-ზეც."""
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert(model)


def _bump_version(db, item, v):
    """
    ატომური CAS: ერთი UPDATE ბაზაში. ერთდროულ მოთხოვნებს შორის მეორე ელოდება პირველის
    commit-ს (SQLite — ჩაწერის ლოკი, PostgreSQL — მწკრივის ლოკი) და შემდეგ 0 მწკრივს ცვლის.
    """
    n = db.execute(update(QcItem).where(QcItem.id == item.id, QcItem.version == v)
                   .values(version=QcItem.version + 1)
                   .execution_options(synchronize_session=False)).rowcount
    if n != 1:
        raise ConflictError(CONFLICT_MSG)
    set_committed_value(item, "version", v + 1)     # ORM-მა ვერსია ხელმეორედ არ ჩაწეროს


def _use_token(db, user, once):
    """ერთჯერადი token — იმავე ტრანზაქციაში, რაც კომენტარი. უკვე არსებობს → DuplicateError."""
    once = str(once or "").strip()
    if not once or len(once) > 64:
        raise WorkflowError(REFRESH_MSG)
    # RETURNING და არა rowcount: PostgreSQL-ზე (psycopg 3) ON CONFLICT DO NOTHING-ის rowcount
    # ახალ ჩანაწერზეც 1 არ იყო — ყველა კომენტარი ჩუმად „დუბლიკატად“ ითვლებოდა
    inserted = db.execute(_insert(db, FormToken).values(token=once, user_id=user.id,
                                                        used_at=dt.datetime.now())
                          .on_conflict_do_nothing(index_elements=["token"])
                          .returning(FormToken.token)).first()
    if inserted is None:
        raise DuplicateError(DUPLICATE_MSG)


def _save_review(db, item, user, marks, comment, now):
    """მიმდინარე შეფასება — ბოლო ითვლება. ერთდროული პირველი შეფასება → განახლება (upsert), არა 500."""
    vals = {"marks": marks, "comment": comment or None, "reviewer_id": user.id, "at": now,
            "source": "manual"}
    db.execute(_insert(db, QcReview).values(item_id=item.id, **vals)
               .on_conflict_do_update(index_elements=["item_id"], set_=vals))
    old = db.identity_map.get(db.identity_key(QcReview, item.id))
    if old is not None:                             # სესიაში ძველი ასლი — ხელახლა წაიკითხოს
        db.expire(old)


def discard_new_files(db):
    """rollback-ის შემდეგ: ამ ტრანზაქციაში დისკზე ჩაწერილი ფაილები იშლება."""
    for p in db.info.pop(NEW_FILES, []):
        try:
            p.unlink()
        except OSError:
            pass


def keep_new_files(db):
    """commit-ის შემდეგ: ფაილები რჩება."""
    db.info.pop(NEW_FILES, None)


def save_files(db, item, event, user, files):
    """ფოტოს/ფაილის ატვირთვა — ტიპისა და ზომის შემოწმებით."""
    saved = []
    for f in files or []:
        if not f or not getattr(f, "filename", ""):
            continue
        content = f.file.read()
        if not content:
            continue
        if len(content) > MAX_UPLOAD_MB * 1024 * 1024:
            raise WorkflowError(f"ფაილი „{f.filename}“ {MAX_UPLOAD_MB} MB-ზე დიდია.")
        ctype = f.content_type or mimetypes.guess_type(f.filename)[0] or ""
        if ctype not in ALLOWED_UPLOAD_TYPES:
            raise WorkflowError(f"ფაილის ტიპი დაუშვებელია: {f.filename}")
        ext = mimetypes.guess_extension(ctype) or ""
        folder = UPLOAD_DIR / str(item.id)
        folder.mkdir(parents=True, exist_ok=True)
        stored = uuid.uuid4().hex + ext
        (folder / stored).write_bytes(content)
        db.info.setdefault(NEW_FILES, []).append(folder / stored)
        a = Attachment(item_id=item.id, event_id=event.id if event else None,
                       uploaded_by_id=user.id, filename=f.filename[:255], stored_name=stored,
                       content_type=ctype, size=len(content))
        db.add(a)
        saved.append(a)
    db.flush()
    return saved


# ── მოქმედებები ──────────────────────────────────────────────────────
def _verdict_request_notes(db, item, req):
    """(v2, surveyor_note): v2 — მოთხოვნა ორი განმარტებით შეიქმნა (verdict_change_requested-ის data-ში request_id);
    legacy — ასეთი მოვლენა არ არის (deploy-მდე შექმნილი მოთხოვნა)."""
    for ev in db.scalars(select(QcEvent).where(QcEvent.item_id == item.id,
                                               QcEvent.action == "verdict_change_requested")
                         .order_by(QcEvent.id.desc())):
        if (ev.data or {}).get("request_id") == req.id:
            return True, (ev.data or {}).get("surveyor_note")
    return False, None


def _verdict_surveyor_note(db, item, req):
    """მოთხოვნისას შენახული „განმარტება ამზომველისთვის“ (verdict_change_requested-ის data) ან None."""
    return _verdict_request_notes(db, item, req)[1]


def apply(db, item, user, role, action, form: dict, files=None) -> QcEvent:
    code_dec = None
    if action == "qcm_codes":                        # კოდების მიხედვით → ძველი მოქმედება + data["code_decisions"]
        if "qcm_stand" in available_actions(db, item, user, role):
            action, code_dec = _codes_decision(item, form)
        else:
            action = "qcm_stand"                     # ქვემოთ იგივე შემოწმება: მოძველებული ფორმა / უფლება არ აქვს
    versioned = action not in NO_VERSION
    v = _form_version(form) if versioned else None
    if action not in available_actions(db, item, user, role):
        if v is not None and v != item.version:      # ძველი ფორმა — მდგომარეობა სხვამ შეცვალა
            raise ConflictError(CONFLICT_MSG)
        raise WorkflowError("ეს მოქმედება ამ მდგომარეობაში ან ამ როლით დაშვებული არ არის.")
    if versioned and v is None:
        raise WorkflowError(REFRESH_MSG)
    if files and not UPLOADS_ENABLED:
        raise WorkflowError("ფაილის ატვირთვა დროებით გამორთულია — გაგზავნეთ მხოლოდ ტექსტი.")
    if files and role not in D.QC_ROLES:
        raise WorkflowError("ფოტოს ატვირთვა მხოლოდ კონტროლს შეუძლია.")
    # Codex NO-GO (c0c79d7, P2): set_surveyors (არქივშიც) — მხოლოდ ამზომველები; კომენტარი / ფაილი → უარი, არაფერი იწერება
    if action == "set_surveyors" and (files or (form.get("comment") or "").strip()):
        raise WorkflowError("აქ მხოლოდ ამზომველები იცვლება — კომენტარი და ფაილი არ მიიღება.")
    if versioned:
        _bump_version(db, item, v)                   # პირველი ჩაწერა ტრანზაქციაში
    elif action in ("comment", "operator_note_to_qcm"):
        _use_token(db, user, form.get("once"))

    frm = item.state
    comment = (form.get("comment") or "").strip()
    now = dt.datetime.now()
    data = {}

    if action in ("save_review", "send"):
        verdict = form.get("verdict") or None
        if verdict and verdict not in D.VERDICTS:
            raise WorkflowError("უცნობი ვერდიქტი.")
        if verdict and verdict not in verdict_choices():          # ძველი ფორმა / პირდაპირი მოთხოვნა
            raise WorkflowError(CLARIFICATION_OFF)
        qc_comment = (form.get("qc_comment") or "").strip()
        if action == "send":
            if not verdict:
                raise WorkflowError("აირჩიეთ ვერდიქტი.")
            if verdict != D.POSITIVE and not qc_comment:
                raise WorkflowError("უარყოფით, რეკომენდაციასა და დაზუსტებაზე კომენტარი სავალდებულოა.")
        item.verdict = verdict
        item.qc_comment = qc_comment or None
        _codes_from_form(db, item, form, verdict, qc_comment)
        sv_change = None
        if form.get("surveyors") is not None:
            sv_change = _set_surveyors(db, item, form.get("surveyors") or [], user, role)
        db.flush()
        db.refresh(item)
        data = {"verdict": verdict, "codes": item.code_list}
        if sv_change:
            data["surveyors"] = sv_change                      # 🔐 BEFORE / AFTER (P1, 2026-11-20)
        comment = comment or qc_comment
        if action == "save_review":
            item.draft_saved_at = now
            ev_action, to = "review_saved", frm
        else:
            item.first_sent_at = item.first_sent_at or now     # დღის რაოდენობა (დაზუსტებაც)
            item.sent_at = now
            item.draft_saved_at = None
            if verdict in D.FINAL_VERDICTS:                    # D — პირველი გაგზავნა
                item.checked_at = item.checked_at or now
                item.original_verdict = item.original_verdict or verdict
            if verdict == D.POSITIVE:
                _close(item, D.CR_POSITIVE)
            else:
                item.state = D.AWAITING_FIELD
            ev_action, to = "sent", item.state

    elif action == "edit":                                     # სტატუსის გარეშე
        qc_comment = (form.get("qc_comment") or "").strip()
        if item.verdict != D.POSITIVE and not qc_comment:
            raise WorkflowError("კომენტარი სავალდებულოა.")
        old = {"comment": item.qc_comment, "codes": item.code_list}
        old_fm = item.field_manager_id
        item.qc_comment = qc_comment or None
        _codes_from_form(db, item, form, item.verdict, qc_comment)
        sv_change = None
        if form.get("surveyors") is not None:
            sv_change = _set_surveyors(db, item, form.get("surveyors") or [], user, role)
        db.flush()
        db.refresh(item)
        data = {"before": old, "codes": item.code_list,
                "after": {"comment": item.qc_comment}}         # 2026-11-25: ისტორიაში „ძველი → ახალი“ (edit_changes)
        if sv_change:
            data["surveyors"] = sv_change                      # 🔐 BEFORE / AFTER (P1, 2026-11-20)
        if item.field_manager_id != old_fm:                    # სპორადული, ამზომველის გარეშე → მისი მენეჯერი
            data["field_manager"] = {"from": old_fm, "to": item.field_manager_id}
        ev_action, to = "edited", item.state

    elif action == "set_surveyors":                            # QC მენეჯერი / ადმინი — მხოლოდ ამზომველები
        if form.get("surveyors") is None:
            raise WorkflowError(REFRESH_MSG)
        sv_change = _set_surveyors(db, item, form.get("surveyors") or [], user, role)
        if sv_change is None:
            raise WorkflowError("ამზომველები არ შეცვლილა.")
        db.flush()
        db.refresh(item)
        data = {"surveyors": sv_change}                        # 🔐 BEFORE / AFTER + audit (_set_surveyors)
        ev_action, to = "edited", item.state

    elif action == "change_verdict":                           # QC მენეჯერი — პირდაპირ
        new = form.get("new_verdict")
        if new not in D.VERDICTS or new == item.verdict:
            raise WorkflowError("აირჩიეთ ახალი სტატუსი.")
        if new not in verdict_choices():
            raise WorkflowError(CLARIFICATION_OFF)
        if not comment:
            raise WorkflowError("მიუთითეთ შეცვლის მიზეზი.")
        data = {"before": item.verdict, "verdict": new}
        _apply_verdict(item, new, now)
        ev_action, to = "verdict_changed", item.state

    elif action == "request_verdict_change":                   # ოპერატორი — დადასტურებით
        new = form.get("new_verdict")
        if new not in D.VERDICTS or new == item.verdict:
            raise WorkflowError("აირჩიეთ ახალი სტატუსი.")
        if new not in verdict_choices():
            raise WorkflowError(CLARIFICATION_OFF)
        if not comment:
            raise WorkflowError("მიუთითეთ, რატომ უნდა შეიცვალოს სტატუსი.")
        # 2026-11-20: comment = „განმარტება QC მენეჯერისთვის“ (შიდა); surveyor_note = „განმარტება ამზომველისთვის“ —
        # ინახება შიდა მოვლენაში და ველს უჩანს მხოლოდ დამტკიცებისას (verdict_change_approved-ის კომენტარად)
        note = (form.get("surveyor_note") or "").strip()[:2000] or None
        req = VerdictRequest(item_id=item.id, requested_by_id=user.id, from_verdict=item.verdict,
                             to_verdict=new, comment=comment)
        db.add(req)
        db.flush()
        data = {"from": item.verdict, "to": new, "request_id": req.id, "surveyor_note": note}
        db.add(AuditLog(actor_id=user.id, action="verdict_change_requested", entity="qc_item", entity_id=item.id,
                        detail={"request_id": req.id, "from": item.verdict, "to": new, "qcm_note": comment,
                                "surveyor_note": note}))
        ev_action, to = "verdict_change_requested", frm

    elif action in ("approve_verdict_change", "reject_verdict_change"):
        req = pending_request(db, item)
        if action == "approve_verdict_change" and req.to_verdict not in verdict_choices():
            raise WorkflowError(CLARIFICATION_OFF)              # ადრე მოთხოვნილი „დაზუსტება“ — მხოლოდ უარყოფა
        req.decided_by_id, req.decided_at, req.decision_comment = user.id, now, comment or None
        data = {"from": req.from_verdict, "to": req.to_verdict, "request_id": req.id}
        db.add(AuditLog(actor_id=user.id, action=action, entity="qc_item", entity_id=item.id,
                        detail={"request_id": req.id, "from": req.from_verdict, "to": req.to_verdict,
                                "decision_comment": comment or None}))
        if action == "approve_verdict_change":
            req.status = "approved"
            _apply_verdict(item, req.to_verdict, now)
            ev_action, to = "verdict_change_approved", item.state
            # Codex NO-GO (2026-11-20): ველს ჩანს მოვლენის comment — v2-ზე მხოლოდ ამზომველის განმარტება (ან არაფერი);
            # QC მენეჯერის კომენტარი შიდაა (verdict_requests.decision_comment + audit). legacy — როგორც დღემდე.
            v2, note = _verdict_request_notes(db, item, req)
            if v2:
                comment = note
                if note:
                    data["surveyor_note"] = True
        else:
            if not comment:
                raise WorkflowError("მიუთითეთ უარის მიზეზი.")
            req.status = "rejected"
            ev_action, to = "verdict_change_rejected", frm

    elif action == "field_respond":
        resp = form.get("response")
        if resp not in allowed_responses(db, item.verdict):
            raise WorkflowError("ეს პასუხი ამ ვერდიქტზე დაშვებული არ არის.")
        if resp in (D.R_DISAGREE, D.R_ANSWER) and not comment:
            raise WorkflowError("ამ პასუხს კომენტარი სჭირდება.")
        item.field_response = resp
        item.field_comment = comment or None
        item.field_responded_at = now
        item.field_responder_id = user.id
        ev_action, data = "field_responded", {"response": resp}
        if item.manager_required and role == D.FIELD_MANAGER:
            # მენეჯერი თავად პასუხობს ამზომველის ნაცვლად (2026-11-19) — თვითდადასტურების გარეშე, არსებული QC მარშრუტით
            # (როგორც ძველი manager_respond); ავტორი — რეალური მომხმარებელი (field_responder_id / მოვლენა)
            if resp == D.R_DISAGREE:
                item.dispute_count += 1
                item.state = D.AWAITING_QCM
            else:
                item.state = D.AWAITING_QC
            ev_action = "manager_responded"
        elif item.manager_required:
            item.state = D.AWAITING_MANAGER                     # ნებისმიერი პასუხი → მენეჯრის დადასტურება
        else:
            item.state = D.AWAITING_MANAGER if resp == D.R_DISAGREE else D.AWAITING_QC      # უცვლელი
        to = item.state

    elif action == "manager_approve":                          # მენეჯრის დადასტურება (ამზომველის პასუხის შემდეგ)
        if item.field_response is None:
            raise WorkflowError("ამზომველის პასუხი ჯერ არ არის — დასადასტურებელი არაფერია.")
        item.manager_visa_comment = comment or None
        if item.field_response == D.R_DISAGREE:                 # „არ ვეთანხმები“ → QC მენეჯერი
            item.dispute_count += 1
            item.state = D.AWAITING_QCM
        else:                                                   # სხვა პასუხი (manager_required) → QC
            item.state = D.AWAITING_QC
        ev_action, to = "manager_approved", item.state

    elif action == "manager_reject":
        if not comment:
            raise WorkflowError("მიუთითეთ, რატომ უბრუნებთ ამზომველს.")
        item.state = D.AWAITING_FIELD
        item.field_response = None
        ev_action, to = "manager_rejected", item.state

    elif action == "manager_respond":
        resp = form.get("response")
        if resp not in allowed_responses(db, item.verdict):
            raise WorkflowError("აირჩიეთ პასუხი.")
        if resp in (D.R_DISAGREE, D.R_ANSWER) and not comment:
            raise WorkflowError("ამ პასუხს კომენტარი სჭირდება.")
        item.field_response = resp
        item.field_comment = comment or None
        item.field_responded_at = now
        item.field_responder_id = user.id
        if resp == D.R_DISAGREE:                                # იშვიათად — ისევ არ ეთანხმება
            item.dispute_count += 1
            item.state = D.AWAITING_QCM
        else:
            item.state = D.AWAITING_QC
        ev_action, to, data = "manager_responded", item.state, {"response": resp}

    elif action == "qcm_stand":                                # ხარვეზი რჩება
        if not comment:
            raise WorkflowError("დეტალური ახსნა სავალდებულოა — რატომ არის ხარვეზი გასასწორებელი.")
        item.qcm_explanation = comment
        item.qcm_decision = D.QCM_STAND
        item.manager_required = _flag(form, "manager_required")
        item.field_response = None
        item.state = D.AWAITING_FIELD                          # manager_required → ველი პასუხობს, მენეჯერი ადასტურებს (2026-11-19)
        item.manager_visa_comment = None                   # ახალი ციკლი — წინა დადასტურება მხოლოდ ისტორიაში
        ev_action, to = "qcm_stand", item.state
        data = {"manager_required": item.manager_required}
        if code_dec:
            data["code_decisions"] = code_dec

    elif action in ("qcm_field_right", "qcm_both_right"):
        key = "confirm_field_right" if action == "qcm_field_right" else "confirm_both_right"
        if not (_flag(form, "confirm_positive") or _flag(form, key)):
            raise WorkflowError("მონიშნეთ „დადებითი“ — ამის გარეშე გადაწყვეტილება ვერ შეინახება.")
        data = {"before": item.verdict}
        if code_dec:
            data["code_decisions"] = code_dec
        item.verdict = D.POSITIVE
        item.checked_at = item.checked_at or now
        item.qcm_explanation = comment or item.qcm_explanation
        if action == "qcm_field_right":
            item.qc_error = True
            item.qcm_decision = D.QCM_FIELD_RIGHT
            _close(item, D.CR_QC_ERROR)
        else:
            item.both_right = True
            item.qcm_decision = D.QCM_BOTH_RIGHT
            _close(item, D.CR_BOTH_RIGHT)
        ev_action, to = action, item.state

    elif action == "save_returned":
        # უკან მობრუნებულის შუალედური შენახვა (სალომე, 2026-11-25) — გასავლელის save_review-ის ანალოგი: იგივე
        # `review_saved` მოვლენა (QC-ის შიდა, ველს არ უჩანს), სტატუსი / ველის პასუხი / ოქმის ველები — უცვლელი.
        # შენახული: გადამოწმების კომენტარი და დროშები (returned_draft → ფორმა ხელახლა გახსნისას).
        if files:
            raise WorkflowError("ფაილი შუალედურ შენახვაზე არ ინახება — მიამაგრეთ დადასტურებისას ან დაბრუნებისას.")
        data = {"returned_draft": {"comment": comment, "manager_required": _flag(form, "manager_required"),
                                   "notify": _flag(form, "notify")}}
        comment = None                                         # ისტორიაში ტექსტი არ ჩანს — მხოლოდ ფორმაში აღდგება
        ev_action, to = "review_saved", frm

    elif action == "qc_confirm":
        item.corrected_confirmed = True
        item.confirmed_at = now
        _close(item, confirm_close_reason(item))
        ev_action, to = "qc_confirmed", item.state

    elif action == "qc_close_no_fix":
        # ოქმი იხურება როგორც საბოლოოდ განხილული: ვერდიქტი (უარყოფითი), ხარვეზის კოდები და ისტორია უცვლელია;
        # „გასწორდა“ არ ითვლება (corrected_confirmed / CR_CORRECTED — არა). საფუძველი სავალდებულოა → მოვლენის comment.
        if not can_close_no_fix(item):
            raise WorkflowError("„დაიხურა გამოსწორების გარეშე“ მხოლოდ უარყოფითზე, ველის პასუხით „გავითვალისწინებთ“.")
        if not comment:
            raise WorkflowError("მიუთითეთ, რატომ იხურება გამოსწორების გარეშე.")
        _close(item, D.CR_CLOSED_NO_FIX)
        ev_action, to = "qc_closed_no_fix", item.state
        data = {"verdict": item.verdict, "codes": item.code_list, "field_response": item.field_response}
        db.add(AuditLog(actor_id=user.id, action="qc_closed_no_fix", entity="qc_item", entity_id=item.id,
                        detail={"reason": comment, "role": role, **data}))

    elif action == "qc_return":
        if not comment:
            raise WorkflowError("დაწერეთ, რა დარჩა გასასწორებელი.")
        # წინა მდგომარეობა — გადაწყვეტილების შეცვლისთვის (services/decision_change): გაუქმება ისტორიით, გამოგონების გარეშე
        prev = {"field_response": item.field_response, "returned_comment": item.returned_comment,
                "manager_required": item.manager_required, "manager_visa_comment": item.manager_visa_comment}
        item.returned_comment = comment
        item.return_count += 1
        if item.field_response == D.R_CORRECTED:
            item.false_fix_count += 1                          # „შესწორდა" — მაგრამ არ გასწორდა
        item.manager_required = _flag(form, "manager_required")
        item.field_response = None
        item.state = D.AWAITING_FIELD                          # manager_required → ველი პასუხობს, მენეჯერი ადასტურებს (2026-11-19)
        item.manager_visa_comment = None                   # ახალი ციკლი — წინა დადასტურება მხოლოდ ისტორიაში
        ev_action, to = "qc_returned", item.state
        data = {"manager_required": item.manager_required, "prev": prev}

    elif action == "resolve_clarification":                    # დაზუსტდა → საბოლოო სტატუსი
        new = form.get("new_verdict")
        if new not in D.FINAL_VERDICTS:
            raise WorkflowError("აირჩიეთ საბოლოო სტატუსი.")
        qc_comment = (form.get("qc_comment") or "").strip() or item.qc_comment or ""
        if new != D.POSITIVE and not qc_comment:
            raise WorkflowError("უარყოფითსა და რეკომენდაციაზე კომენტარი სავალდებულოა.")
        item.qc_comment = qc_comment or None
        item.clarified = True
        _codes_from_form(db, item, form, new, qc_comment)
        _apply_verdict(item, new, now)
        item.sent_at = now
        db.flush()
        db.refresh(item)
        data = {"verdict": new, "codes": item.code_list}
        ev_action, to = "clarification_resolved", item.state

    elif action == "clarify_again":                            # დამატებითი კითხვა
        if not CLARIFICATION_ENABLED:
            raise WorkflowError(CLARIFICATION_OFF)
        if not comment:
            raise WorkflowError("დაწერეთ კითხვა.")
        item.returned_comment = comment
        item.field_response = None
        item.manager_required = False                          # ახალი ციკლი, მენეჯრის არჩევანის გარეშე (2026-11-20)
        item.state = D.AWAITING_FIELD
        ev_action, to = "clarify_again", item.state

    elif action == "reassign":
        new_op = form.get("operator_id")
        if not new_op:
            raise WorkflowError("აირჩიეთ ოპერატორი.")
        data = {"from": item.operator_id, "to": int(new_op)}
        item.operator_id = int(new_op)
        from .services import pool as _pool                    # T-044 P2-3: assigned_to_id — იმავე ტრანზაქციაში
        _pool.on_reassign(db, item.id, int(new_op))
        ev_action, to = "reassigned", frm

    elif action == "assign_manager":                           # QC მენეჯერი — ხელით
        mid = form.get("manager_id")
        if not str(mid or "").isdigit():
            raise WorkflowError("აირჩიეთ მენეჯერი.")
        mid = int(mid)
        if not is_field_manager(db.get(User, mid)):
            raise WorkflowError("აირჩიეთ საველე მენეჯერი.")
        data = {"from": item.field_manager_id, "to": mid}
        item.field_manager_id = mid
        for p in item.managers:
            p.is_primary = p.user_id == mid
        if all(p.user_id != mid for p in item.managers):
            item.people.append(ItemPerson(kind=D.P_MANAGER, user_id=mid, is_primary=True,
                                          position=0, source="manual"))
        ev_action, to = "manager_assigned", frm

    elif action == "review":                                   # QC მენეჯერის შეფასება
        marks = [m for m in (form.get("marks") or []) if m in D.REVIEW_MARKS]
        if not marks and not comment:
            raise WorkflowError("მონიშნეთ შეფასება ან დაწერეთ შენიშვნა ოპერატორისთვის.")
        if D.MARK_CORRECT in marks and len(marks) > 1:
            raise WorkflowError("„სწორია“ სხვა შენიშვნასთან ერთად ვერ მოინიშნება.")
        if marks:
            _save_review(db, item, user, marks, comment, now)
            data = {"marks": marks}
            ev_action, to = "qc_reviewed", frm
        else:
            # T-063 §4: შენიშვნა შეფასების გარეშე — QcReview არ იქმნება / არ იცვლება; QC-ის შიდა მოვლენა (ველს არ უჩანს)
            comment = comment[:RETURN_NOTE_MAX]
            data = {"note_only": True}
            ev_action, to = "qcm_note_to_operator", frm

    elif action == "comment":
        if not comment and not any(getattr(f, "filename", "") for f in (files or [])):
            raise WorkflowError("დაწერეთ კომენტარი ან მიამაგრეთ ფაილი.")
        ev_action, to = "comment", frm
    elif action == "qcm_return_to_operator":                   # T-064: მოხსნილია — available_actions-ში აღარ არის
        from .services import operator_return as OR
        if not comment:
            raise WorkflowError("მიუთითეთ დაბრუნების მიზეზი.")
        why = OR.block_reason(db, item, role)
        if why:
            raise WorkflowError(why)
        comment = comment[:OR.REASON_MAX]
        data = {"operator_id": item.operator_id}
        db.add(AuditLog(actor_id=user.id, action=OR.RETURN_EV, entity="qc_item", entity_id=item.id,
                        detail={"operator_id": item.operator_id, "reason": comment}))
        ev_action, to = OR.RETURN_EV, frm
    elif action == "operator_return_to_field":                 # ოპერატორი → პირდაპირ ამზომველს (2026-11-21)
        from .services import operator_return as OR
        if not comment:
            raise WorkflowError("დაწერეთ შენიშვნა ამზომველისთვის.")
        comment = comment[:OR.REASON_MAX]                       # ველს უჩანს მხოლოდ ეს (QC მენეჯრის მიზეზი — შიდა)
        last = OR.last_return(db, item)
        data = {"return_event_id": last.id if last else None,
                "prev": {"returned_comment": item.returned_comment, "field_response": item.field_response,
                         "manager_required": item.manager_required}}
        item.returned_comment = comment
        item.field_response = None
        item.manager_required = False
        item.state = D.AWAITING_FIELD                           # ამზომველის სამუშაო — QC მენეჯრის რიგში აღარ ბრუნდება
        db.add(AuditLog(actor_id=user.id, action=OR.RETURN_FIELD_EV, entity="qc_item", entity_id=item.id,
                        detail={"return_event_id": data["return_event_id"], "note": comment,
                                "operator_id": item.operator_id}))
        ev_action, to = OR.RETURN_FIELD_EV, item.state
    elif action == "edit_return_note":                         # T-047 — მხოლოდ returned_comment (+ version)
        last = return_note_event(db, item, user, role)
        if last is None:
            raise WorkflowError("ეს მოქმედება ამ მდგომარეობაში ან ამ როლით დაშვებული არ არის.")
        if files:
            raise WorkflowError("ამ ცვლილებას ფაილი არ ერთვის.")
        if not comment:
            raise WorkflowError("დაწერეთ დაბრუნების შენიშვნა.")
        if len(comment) > RETURN_NOTE_MAX:
            raise WorkflowError(f"შენიშვნა {RETURN_NOTE_MAX} სიმბოლოზე გრძელია.")
        before = item.returned_comment
        if comment == (before or "").strip():
            raise WorkflowError("ტექსტი არ შეცვლილა.")
        item.returned_comment = comment
        data = {"return_event_id": last.id, "before": {"comment": before}, "after": {"comment": comment}}
        db.add(AuditLog(actor_id=user.id, action="return_note_edited", entity="qc_item", entity_id=item.id,
                        detail={**data, "role": role}))
        ev_action, to = "return_note_edited", frm
    elif action == "operator_dispute_stand":                   # T-063: ოპერატორი — „ხარვეზი რჩება“ → QC მენეჯერი
        from .services import dispute_operator as DO
        if not comment:
            raise WorkflowError("დაწერეთ განმარტება — რატომ რჩება ხარვეზი (ჩანს მხოლოდ QC მენეჯერს).")
        if files:
            raise WorkflowError("ამ გადაწყვეტილებას ფაილი არ ერთვის.")
        comment = comment[:DO.REASON_MAX]
        route = DO.last_route(db, item)
        data = {"route_event_id": route.id if route else None}
        db.add(AuditLog(actor_id=user.id, action=DO.STAND_EV, entity="qc_item", entity_id=item.id,
                        detail={**data, "note": comment}))
        ev_action, to = DO.STAND_EV, frm                       # რჩება AWAITING_QCM-ში — ახლა QC მენეჯრის გადასაწყვეტია
    elif action == "operator_dispute_field_right":             # T-063: ოპერატორი — „ველი მართალია“ (= qcm_field_right)
        from .services import dispute_operator as DO
        if files:
            raise WorkflowError("ამ გადაწყვეტილებას ფაილი არ ერთვის.")
        comment = comment[:DO.REASON_MAX]
        route = DO.last_route(db, item)
        data = {"before": item.verdict, "route_event_id": route.id if route else None}
        item.verdict = D.POSITIVE
        item.checked_at = item.checked_at or now
        item.qc_error = True
        item.qcm_decision = D.QCM_FIELD_RIGHT
        _close(item, D.CR_QC_ERROR)
        db.add(AuditLog(actor_id=user.id, action=DO.FIELD_RIGHT_EV, entity="qc_item", entity_id=item.id,
                        detail={**data, "note": comment or None}))
        # 🔐 Codex NO-GO (6af16b1, P1): ოპერატორის განმარტება — მხოლოდ QC-ში (ორივე არჩევანზე). საჯარო დახურვის მოვლენა
        # ველს ანონიმურ შედეგს აჩვენებს ტექსტის გარეშე (ისტორია / API / წერილი); განმარტება — ცალკე QC-ის შიდა მოვლენაში
        if comment:
            _event(db, item, user, role, DO.NOTE_EV, frm, frm, comment, {"decision": DO.FIELD_RIGHT_EV})
        comment = None
        ev_action, to = DO.FIELD_RIGHT_EV, item.state
    elif action == "operator_note_to_qcm":
        # „არ ვეთანხმები“: ოპერატორის კომენტარი QC მენეჯერს — QC-ის შიდა მოვლენა (ველს არ ჩანს, scope.QC_INTERNAL_EVENTS);
        # მდგომარეობა / ვერდიქტი / კოდები / რიგი უცვლელია (სალომე, 2026-11-17)
        if not comment:
            raise WorkflowError("დაწერეთ კომენტარი QC მენეჯერისთვის.")
        if files:
            raise WorkflowError("ამ კომენტარს ფაილი არ ერთვის.")
        ev_action, to = "operator_note_to_qcm", frm
    else:
        raise WorkflowError("უცნობი მოქმედება.")

    # 🔒 სპორადული ოქმი, რომლის ამზომველი იმპორტისას ვერ მოიძებნა: ველზე (ამზომველის პასუხზე) ამზომველის გარეშე ვერ
    #    გადავა — ერთი შემოწმება ყველა გზისთვის (გაგზავნა, ვერდიქტის შეცვლა, დაბრუნება, დავა / დაზუსტება). შენახვა,
    #    დადებითით დახურვა და სხვა ოქმები — უცვლელი (სალომე, 2026-11-17). ცვლილებები rollback-ით უქმდება (route).
    if item.state == D.AWAITING_FIELD and frm != D.AWAITING_FIELD and _unresolved_sporadic(item) and not item.surveyors:
        raise WorkflowError(NEED_SURVEYOR)

    ev = _event(db, item, user, role, ev_action, frm, to, comment, data or None)
    if item.state == D.AWAITING_QCM and frm != D.AWAITING_QCM:
        # T-063: „არ ვეთანხმები“ → ჯერ QC ოპერატორთან (შესაფერისი ოპერატორი); სხვაგვარად — QC მენეჯერთან, როგორც დღემდე
        from .services import dispute_operator as DO
        DO.route_on_arrival(db, item, lambda a, d: _event(db, item, user, role, a, item.state, item.state, None, d))
    if files:
        save_files(db, item, ev, user, files)
    item.updated_at = now                            # version უკვე გაიზარდა (_bump_version) ან არ იზრდება
    db.flush()
    if frm != item.state or ev_action in ("field_responded", "manager_approved", "manager_rejected",
                                          "manager_responded"):
        # QC გადაწყვეტილების შეცვლის ღია მოთხოვნა, რომელიც ოქმს აღარ შეესაბამება (მაგ. ველმა ახალი პასუხი გაგზავნა) →
        # ბათილი, ისტორიით (services/decision_change). ველის პასუხი არ იბლოკება. ფუნქცია გამორთულია → არაფერი.
        from .services import decision_change
        decision_change.void_stale(db, item, user, role)
    return ev
