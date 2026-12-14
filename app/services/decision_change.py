# -*- coding: utf-8 -*-
"""
QC გადაწყვეტილების შეცვლა (2026-11-17, სალომე): „გასწორდა — დადასტურება“ (qc_confirmed) ⇄ „არ არის გასწორებული —
დაბრუნება“ (qc_returned).

  • მოთხოვნა — მხოლოდ QC ოპერატორი, საკუთარ ოქმზე (operator_id), მიზეზი სავალდებულოა.
  • განხილვა (დამტკიცება / უარყოფა) — QC მენეჯერი და ადმინი; უარყოფას მიზეზი სჭირდება.
  • QC მენეჯერი / ადმინი ბოლო გადაწყვეტილებას (ნებისმიერი ავტორის — ოპერატორისასაც, 2026-11-18) პირდაპირ ცვლის,
    მოთხოვნის გარეშე — მიზეზი სავალდებულოა, იმავე ჩანაწერით (direct).
  • „მომხმარებლის ხედი“ — მხოლოდ ნახვა (main.csrf_guard ყველა POST-ს ბლოკავს).
  • განხილვამდე ძველი გადაწყვეტილება ძალაშია — ოქმში არაფერი იცვლება; ველის პასუხი არ იბლოკება.
  • იცვლება მხოლოდ ბოლო გადაწყვეტილება და მხოლოდ შესაბამის მდგომარეობაში:
      დადასტურება → დაბრუნება: ოქმი დახურულია (გასწორდა / გათვალისწინებულია) და მას შემდეგ მდგომარეობა არ შეცვლილა;
      დაბრუნება → დადასტურება: ოქმი ისევ ველზე / მენეჯერთანაა და ველს ახალი პასუხი არ გაუგზავნია.
    სხვა შემთხვევაში (მათ შორის არქივი) — დაბლოკილია; ღია მოთხოვნა ბათილდება (void), მიზეზით ისტორიაში.
  • ერთ ოქმზე ერთი ღია მოთხოვნა — ბაზის unique (status = pending); განხილვა ატომურია (UPDATE … WHERE pending).
  • მთვლელები ასახავს მიმდინარე შედეგს: return_count / false_fix_count — იგივე წესით, რაც qc_return-ში; დაბრუნების
    გაუქმებისას ბრუნდება უკან მხოლოდ ისტორიით დადასტურებული წინა მდგომარეობით (გამოგონება — არა; ისტორია თუ
    არასრულია → დაბლოკილია). ისტორიის მოვლენები არ იშლება და არ იცვლება.
  • სტატისტიკა (services/stats.rechecks_by_operator): გადამოწმების რაოდენობა არ ორმაგდება; დადასტურება / დაბრუნება
    ითვლება მიმდინარე შედეგით, შეცვლილი გადაწყვეტილებები — ცალკე (`changed`).
  • დაბრუნების გაუქმებისას ველს ახალი შეტყობინება („დაბრუნება გაუქმდა“); დადასტურების შეცვლისას — „დაბრუნდა“.
  • იმპორტირებული (ძველი ცხრილიდან) გადაწყვეტილება (2026-12-14, სალომე) — მხოლოდ „დადასტურება → დაბრუნება“, იგივე
    უფლებებით (QC მენეჯერი / ადმინი პირდაპირ, ოქმის QC ოპერატორი — მოთხოვნით) და იგივე შემოწმებებით.
ფუნქცია ჩართულია მხოლოდ `QCP_DECISION_CHANGE=1`-ით და migration-ის (scripts/migrate_decision_change.py) შემდეგ.
"""
import datetime as dt

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .. import config
from .. import domain as D
from ..models import AuditLog, DecisionChangeRequest, QcEvent, QcItem

TABLES = ("decision_change_requests",)          # main.create_all მას არ ქმნის — მხოლოდ migration
REASON_MAX = 2000
MANAGERS = (D.QC_MANAGER, D.ADMIN)
CONFIRM, RETURN, NOFIX = "confirm", "return", "close_no_fix"
DECISION_EVENTS = ("qc_confirmed", "qc_returned", "decision_changed", "qc_closed_no_fix")
LEGACY_IMPORT = "legacy_import"                 # ძველი ცხრილიდან გადმოტანა (approx, ავტორის გარეშე)
LABELS = {CONFIRM: "გასწორდა — დადასტურება", RETURN: "არ არის გასწორებული — დაბრუნება",
          NOFIX: "დაიხურა გამოსწორების გარეშე"}
DECISIONS = (CONFIRM, RETURN, NOFIX)
# მესამე ვარიანტი (2026-11-19): ბაზის CHECK (ck_decision_change_values) უნდა იცნობდეს close_no_fix-ს —
# scripts/migrate_decision_change_nofix.py. მანამდე ვარიანტი არ ჩანს და არ მიიღება (deploy-ის რიგი არაფერს აფუჭებს).
_NOFIX_DB = {}
NOFIX_NOT_READY = "„დაიხურა გამოსწორების გარეშე“ ჯერ არ არის ჩართული (საჭიროა ბაზის განახლება)."


def _insert_failed(e):
    """IntegrityError → გასაგები შეცდომა: CHECK (მიგრაციამდე) ≠ „მოთხოვნა უკვე არსებობს“ (unique pending)."""
    if "ck_decision_change_values" in str(getattr(e, "orig", e)):
        return DecisionChangeError(NOFIX_NOT_READY)
    return DecisionChangeError("ამ ოქმზე გადაწყვეტილების შეცვლის მოთხოვნა უკვე განხილვის მოლოდინშია.")
CONFIRM_REASONS = (D.CR_CORRECTED, D.CR_ACKNOWLEDGED)
RETURN_STATES = (D.AWAITING_FIELD, D.RETURNED_TO_MANAGER)
# ველის მხარის ახალი პასუხი დაბრუნების შემდეგ — დაბრუნების გაუქმება აღარ შეიძლება
CANCELLED_TEXT = "დაბრუნება გაუქმდა — ოქმი დადასტურებულია (გასწორებულად ჩაითვალა)."
# რეკომენდაცია / ველის „გავითვალისწინებთ“ — „დადასტურება“ = „გათვალისწინებულია“ (2026-11-19; შენახული მნიშვნელობა
# ისევ confirm, close_reason — workflow.confirm_close_reason-ის იგივე წესით)
ACK_CONFIRM_LABEL = "გათვალისწინებულია — დადასტურება"
ACK_CANCELLED_TEXT = "დაბრუნება გაუქმდა — ოქმი დადასტურებულია (გათვალისწინებულად ჩაითვალა)."
_ITEM_RESP = object()
FIELD_ACTIONS = ("field_responded", "manager_approved", "manager_rejected", "manager_responded")


class DecisionChangeError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა (route — rollback + შეტყობინება)."""


def enabled() -> bool:
    return config.DECISION_CHANGE_ENABLED


def _decision_of(ev) -> str | None:
    if ev.action == "qc_confirmed":
        return CONFIRM
    if ev.action == "qc_returned":
        return RETURN
    if ev.action == "qc_closed_no_fix":
        return NOFIX
    if ev.action == LEGACY_IMPORT:                      # იმპორტირებული დახურული ოქმი (last_decision)
        return CONFIRM
    return (ev.data or {}).get("to")                    # decision_changed


def nofix_supported(db) -> bool:
    """ბაზა close_no_fix-ს იღებს? SQLite (ტესტები / დემო) — მოდელით, კი; PostgreSQL — CHECK-ის ტექსტით (ერთხელ)."""
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        return True
    key = str(bind.url)
    if key not in _NOFIX_DB:
        from sqlalchemy import text
        d = db.execute(text("SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                            "WHERE conname = 'ck_decision_change_values'")).scalar()
        _NOFIX_DB[key] = bool(d and "close_no_fix" in d)
    return _NOFIX_DB[key]


def _nofix_reason(db, item, ev, dec):
    """None — „დაიხურა გამოსწორების გარეშე“ შეიძლება; სხვაგვარად მიზეზი. პირობა = workflow.can_close_no_fix-ის
    (უარყოფითი + ველის „გავითვალისწინებთ“) — იმ ციკლისთვის, რომელსაც ეს გადაწყვეტილება ეხება."""
    if not nofix_supported(db):
        return NOFIX_NOT_READY
    if item.verdict != D.NEGATIVE:
        return "მხოლოდ უარყოფით შეფასებაზე."
    if dec == CONFIRM:
        resp = item.field_response
    elif dec == RETURN:
        prev = _prev_field_state(db, item, ev)
        resp = prev.get("field_response") if prev else None
    else:
        return None
    return None if resp == D.R_ACKNOWLEDGE else "მხოლოდ მაშინ, როცა ველმა უპასუხა „გავითვალისწინებთ“."


def _acknowledged(item, resp) -> bool:
    """„დადასტურება“ ამ ოქმზე = „გათვალისწინებულია“? (= workflow.confirm_close_reason → CR_ACKNOWLEDGED)"""
    return not (item.verdict == D.NEGATIVE and resp != D.R_ACKNOWLEDGE)


def label(item, key, resp=_ITEM_RESP) -> str:
    """გადაწყვეტილების წარწერა ოქმის რეალური ვერდიქტით (და ციკლის ველის პასუხით); მხოლოდ ჩვენება."""
    if key == CONFIRM and _acknowledged(item, item.field_response if resp is _ITEM_RESP else resp):
        return ACK_CONFIRM_LABEL
    return LABELS.get(key, key)


def cycle_response(db, item, ev, dec):
    """ველის პასუხი იმ ციკლში, რომელსაც გადაწყვეტილება ეხება: დაბრუნებისას — ისტორიიდან (item-ზე უკვე წაშლილია)."""
    if dec == RETURN and ev is not None:
        prev = _prev_field_state(db, item, ev)
        return prev.get("field_response") if prev else None
    return item.field_response


def targets(db, item, ev, dec) -> list:
    """ახალი გადაწყვეტილების ვარიანტები (მიმდინარის გარდა): [{"key", "label", "ok", "why"}]."""
    out = []
    for k in DECISIONS:
        if k == dec:
            continue
        why = _nofix_reason(db, item, ev, dec) if k == NOFIX else None
        if imported(ev) and k != RETURN:                 # იმპორტირებულზე — მხოლოდ დაბრუნება
            why = IMPORTED_RETURN_ONLY
        out.append({"key": k, "label": label(item, k, cycle_response(db, item, ev, dec)), "ok": why is None,
                    "why": why})
    return out


def _target(db, item, ev, dec, to):
    """მოთხოვნილი ვარიანტი; არ არის მითითებული → ძველი ქცევა (confirm ⇄ return; NOFIX-იდან — confirm)."""
    to = (to or "").strip() or (RETURN if dec == CONFIRM else CONFIRM)
    t = next((x for x in targets(db, item, ev, dec) if x["key"] == to), None)
    if t is None:
        raise DecisionChangeError("აირჩიეთ ახალი გადაწყვეტილება.")
    if not t["ok"]:
        raise DecisionChangeError("„" + t["label"] + "“ — " + t["why"])
    return to


def last_decision(db, item_id):
    """(ბოლო გადაწყვეტილების მოვლენა, confirm | return) ან (None, None)."""
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == item_id, QcEvent.action.in_(DECISION_EVENTS))
                   .order_by(QcEvent.id.desc()).limit(1))
    if ev is not None:
        return ev, _decision_of(ev)
    # ძველი ცხრილიდან გადმოტანილი ოქმი (2026-12-14, სალომე): გადაწყვეტილების ცალკე მოვლენა არ აქვს — მხოლოდ
    # legacy_import. ოქმი დახურულია „გასწორდა“ / „გათვალისწინებულია“ მიზეზით → ეს იმპორტირებული „დადასტურებაა“
    # (შეცვლა — მხოლოდ „დაბრუნებაზე“, blocked_reason / targets). სხვა შემთხვევაში — როგორც ადრე, გადაწყვეტილება არ არის.
    item = db.get(QcItem, item_id)
    if item is None or item.state != D.CLOSED or item.close_reason not in CONFIRM_REASONS:
        return None, None
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == item_id, QcEvent.action == LEGACY_IMPORT)
                   .order_by(QcEvent.id.desc()).limit(1))
    return (ev, CONFIRM) if ev is not None else (None, None)


def imported(ev) -> bool:
    """ძველი ცხრილიდან იმპორტირებული გადაწყვეტილება (ავტორი უცნობია / დრო გამოყვანილია)."""
    return ev is not None and (ev.actor_id is None or bool(ev.approx))


def _imported_origin(ev) -> bool:
    """იმპორტირებულის დაბრუნების გაუქმების მოვლენა (decision_changed, imported_origin) — ოქმი ისევ ისტორიული
    საწყისისაა: შემდეგი დაბრუნება / გაუქმება იგივე წესით (Codex P2, მეორე ციკლი)."""
    return ev is not None and ev.action == "decision_changed" and bool((ev.data or {}).get("imported_origin"))


def _field_accounts(item) -> bool:
    """ოქმს ველის მხარეს ანგარიშით მიბმული ადრესატი ჰყავს? (მხოლოდ სახელით შემოტანილი — user_id NULL — არა)"""
    return bool(item.protocol_creator_id or item.field_manager_id or any(p.user_id for p in item.surveyors)
                or any(p.user_id for p in item.managers))


IMPORTED_RETURN_ONLY = "იმპორტირებულ გადაწყვეტილებაზე შესაძლებელია მხოლოდ დაბრუნება."


def _later(db, item_id, ev_id):
    return db.scalars(select(QcEvent).where(QcEvent.item_id == item_id, QcEvent.id > ev_id)
                      .order_by(QcEvent.id)).all()


def blocked_reason(db, item, ev, decision) -> str | None:
    """None — გადაწყვეტილება შეიძლება შეიცვალოს; სხვა შემთხვევაში — მიზეზი (ქართულად)."""
    if item.state == D.ARCHIVED:
        return "ოქმი არქივირებულია."
    from . import operator_return as OR
    if OR.waiting_operator(db, item):                    # QC ოპერატორთან დაბრუნებული — ხელახალ წარდგენამდე არა
        return "ოქმი QC ოპერატორთან დაბრუნებულია — გადაწყვეტილება მის ხელახალ წარდგენამდე არ იცვლება."
    if ev is None or decision not in DECISIONS:
        return "ოქმზე QC-ის გადაწყვეტილება („დადასტურება“ / „დაბრუნება“) არ არის."
    if decision == NOFIX and not nofix_supported(db):    # „გამოსწორების გარეშე“-დან — მიგრაციამდე (CHECK) არა
        return NOFIX_NOT_READY
    # იმპორტირებული (ისტორიული) გადაწყვეტილება — მხოლოდ „დადასტურება → დაბრუნება“ (2026-12-14, სალომე: „შესწორდა“
    # აღმოჩნდა არასწორი, ოქმი ამზომველს უნდა დაუბრუნდეს); დანარჩენი შემოწმება — ქვემოთ, ჩვეულებრივად
    if imported(ev) and decision != CONFIRM:
        return "გადაწყვეტილება იმპორტირებულია (ძველი ცხრილიდან) — არ იცვლება."
    if (imported(ev) or _imported_origin(ev)) and not _field_accounts(item):
        return "ოქმზე ამზომველი / საველე მენეჯერი მიბმული არ არის — დასაბრუნებელი არავინაა."
    # ტექნიკური მიგრაცია (RETURNED_TO_MANAGER → AWAITING_FIELD, scripts/migrate_returned_to_manager.py) — ერთი
    # „დაბრუნებული“ მდგომარეობიდან მეორეში; workflow-ის რეალური ცვლილება საკუთარ მოვლენას წერს, ამიტომ მხოლოდ ეს
    # (ზუსტად ამ from / to-თი) არ ითვლება
    later = [e for e in _later(db, item.id, ev.id)
             if not (e.action == "state_migrated" and e.from_state in RETURN_STATES and e.to_state in RETURN_STATES)]
    if decision in (CONFIRM, NOFIX):
        reasons = CONFIRM_REASONS if decision == CONFIRM else (D.CR_CLOSED_NO_FIX,)
        if item.state != D.CLOSED or item.close_reason not in reasons or \
                any(e.from_state != e.to_state for e in later):
            return "დახურვის შემდეგ ოქმის მდგომარეობა შეიცვალა." if decision == NOFIX else \
                "დადასტურების შემდეგ ოქმის მდგომარეობა შეიცვალა."
    else:
        if any(e.action in FIELD_ACTIONS for e in later) or item.field_response is not None:
            return "დაბრუნების შემდეგ ველმა უკვე ახალი პასუხი გაგზავნა — დაბრუნების გაუქმება შეუძლებელია."
        if item.state not in RETURN_STATES or any(e.from_state != e.to_state for e in later):
            return "დაბრუნების შემდეგ ოქმის მდგომარეობა შეიცვალა."
    return None


def pending(db, item_id):
    return db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == item_id,
                                                         DecisionChangeRequest.status == "pending"))


def _reason(text, what="მიუთითეთ მიზეზი."):
    r = (text or "").strip()
    if not r:
        raise DecisionChangeError(what)
    return r[:REASON_MAX]


def _log(db, item, user, role, action, frm, to, comment, data):
    db.add(QcEvent(item_id=item.id, at=dt.datetime.now(), actor_id=user.id, actor_role=role, action=action,
                   from_state=frm, to_state=to, comment=comment, data=data))
    db.add(AuditLog(actor_id=user.id, action=action, entity="qc_item", entity_id=item.id,
                    detail={"comment": comment, **(data or {})}))


def _flag(v) -> bool:
    return str(v).lower() in ("1", "on", "true", "yes")


def _prev_field_state(db, item, ret_ev):
    """დაბრუნებამდე ველის პასუხი და წინა მნიშვნელობები — მხოლოდ ისტორიიდან. ახალი დაბრუნება მათ თავად ინახავს
    (workflow qc_return → data.prev); ძველზე — ბოლო field_responded მოვლენა დაბრუნებამდე. ვერ დგინდება → None."""
    data = ret_ev.data or {}
    if ret_ev.action == "qc_returned" and "prev" in data:
        return data["prev"]
    if ret_ev.action == "decision_changed" and "prev" in data:   # დადასტურება → დაბრუნება (ამ სერვისით)
        return data["prev"]
    if ret_ev.action != "qc_returned":
        return None
    fr = db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action == "field_responded",
                                         QcEvent.id < ret_ev.id).order_by(QcEvent.id.desc()).limit(1))
    resp = (fr.data or {}).get("response") if fr is not None else None
    if resp is None:
        return None
    return {"field_response": resp}                    # returned_comment / manager_required — უცნობია, არ იცვლება


def can_request(db, item, user, role) -> bool:
    if not enabled() or role != D.QC_OPERATOR or item.operator_id != user.id:
        return False
    ev, dec = last_decision(db, item.id)
    return blocked_reason(db, item, ev, dec) is None and pending(db, item.id) is None


def can_change_directly(db, item, user, role) -> bool:
    if not enabled() or role not in MANAGERS:
        return False
    ev, dec = last_decision(db, item.id)
    return ev is not None and blocked_reason(db, item, ev, dec) is None and pending(db, item.id) is None


def _sv_note(text):
    return (text or "").strip()[:REASON_MAX] or None


# Codex NO-GO (2026-11-20): ორი განმარტების მოთხოვნა (notes_v2) — ველს **მხოლოდ** surveyor_note უჩანს; ცარიელზე —
# ნეიტრალური წარწერა, შიდა reason / მენეჯერის კომენტარი არასოდეს. legacy = ჩანაწერი notes_v2 ნიშნის გარეშე (deploy-მდე
# შექმნილი): მხოლოდ მასზე რჩება ძველი წესი (reason → ველი), როგორც დღემდე.
NOTES_V2 = "notes_v2"


def is_legacy(req) -> bool:
    return not (req.data or {}).get(NOTES_V2)


def request(db, item, user, role, reason, manager_required=False, to=None, surveyor_note=None) -> DecisionChangeRequest:
    """QC ოპერატორი → QC მენეჯერი. ოქმი არ იცვლება. reason — „განმარტება QC მენეჯერისთვის“ (ველს არ უჩანს);
    surveyor_note — „განმარტება ამზომველისთვის“ (data-ში; ველს უჩანს მხოლოდ დამტკიცებისას)."""
    if not enabled():
        raise DecisionChangeError("ფუნქცია გამორთულია.")
    reason = _reason(reason, "მიუთითეთ, რატომ უნდა შეიცვალოს გადაწყვეტილება.")
    from . import item_lock
    # T-072 FIX1 P2-4 / FIX2 P2-2: საკეტი პირველი, ოქმი თავიდან — უფლება, ბოლო ხილული გადაწყვეტილება და guard-ები მის ქვეშ
    item = item_lock.lock_item(db, item.id) or item
    if role != D.QC_OPERATOR or item.operator_id != user.id:
        raise DecisionChangeError("გადაწყვეტილების შეცვლა შეუძლია მხოლოდ ოქმის QC ოპერატორს.")
    ev, dec = last_decision(db, item.id)
    why = blocked_reason(db, item, ev, dec)
    if why:
        raise DecisionChangeError(why)
    if pending(db, item.id) is not None:
        raise DecisionChangeError("ამ ოქმზე გადაწყვეტილების შეცვლის მოთხოვნა უკვე განხილვის მოლოდინშია.")
    to = _target(db, item, ev, dec, to)
    note = _sv_note(surveyor_note)
    # შენიშვნის გარეშე (ძველი ფორმა) — ქცევა უცვლელია: დაბრუნების ტექსტად reason (deploy-ის რიგი არაფერს აფუჭებს)
    data = {"manager_required": bool(manager_required)} if to == RETURN else {}
    data[NOTES_V2] = True
    if note:
        data["surveyor_note"] = note
    req = DecisionChangeRequest(item_id=item.id, decision_event_id=ev.id, from_decision=dec, to_decision=to,
                                requested_by_id=user.id, requested_by_role=role, reason=reason, status="pending",
                                data=data)
    db.add(req)
    try:
        db.flush()                                      # ერთდროული მოთხოვნა → unique (item_id, status=pending)
    except IntegrityError as e:
        db.rollback()
        raise _insert_failed(e) from None
    _log(db, item, user, role, "decision_change_requested", item.state, item.state, reason,
         {"request_id": req.id, "from": dec, "to": to, "decision_event_id": ev.id})
    return req


def _decide(db, req_id, user, role, status, comment):
    n = db.execute(update(DecisionChangeRequest)
                   .where(DecisionChangeRequest.id == req_id, DecisionChangeRequest.status == "pending")
                   .values(status=status, decided_by_id=user.id, decided_by_role=role, decided_at=dt.datetime.now(),
                           decision_comment=comment)).rowcount
    if n != 1:
        raise DecisionChangeError("მოთხოვნა უკვე განხილულია ან ვერ მოიძებნა.")
    req = db.get(DecisionChangeRequest, req_id)
    db.refresh(req)
    return req


def reject(db, req_id, user, role, comment) -> DecisionChangeRequest:
    if not enabled() or role not in MANAGERS:
        raise DecisionChangeError("მოთხოვნის განხილვა მხოლოდ QC მენეჯერსა და ადმინს შეუძლია.")
    comment = _reason(comment, "მიუთითეთ უარის მიზეზი.")
    req = _decide(db, req_id, user, role, "rejected", comment)
    item = db.get(QcItem, req.item_id)
    _log(db, item, user, role, "decision_change_rejected", item.state, item.state, comment,
         {"request_id": req.id, "from": req.from_decision, "to": req.to_decision,
          "requested_by_id": req.requested_by_id})
    return req


def void_stale(db, item, user, role, why=None):
    """ღია მოთხოვნა, რომელიც ოქმს აღარ შეესაბამება (მაგ. ველმა ახალი პასუხი გაგზავნა) → void, ისტორიით.
    workflow.apply იძახებს ველის მოქმედების შემდეგ; ფუნქცია გამორთულია / ცხრილი ჯერ არ არის → არაფერი."""
    if not enabled():
        return None
    req = pending(db, item.id)
    if req is None:
        return None
    if why is None:
        ev, dec = last_decision(db, item.id)
        why = blocked_reason(db, item, ev, dec) if ev is not None and ev.id == req.decision_event_id else \
            "ბოლო გადაწყვეტილება შეიცვალა."
        if why is None:
            return None
    req.status, req.decided_at, req.decision_comment = "void", dt.datetime.now(), why
    req.decided_by_id, req.decided_by_role = user.id, role
    _log(db, item, user, role, "decision_change_void", item.state, item.state, why,
         {"request_id": req.id, "from": req.from_decision, "to": req.to_decision})
    return req


def table_present(db) -> bool:
    """decision_change_requests არსებობს? (migration ჯერ შეიძლება არ იყოს გაშვებული). იმავე სესიის კავშირით —
    წარუმატებელი მოთხოვნა არ ხდება, ამიტომ PostgreSQL-ის ტრანზაქცია არ წყდება."""
    from sqlalchemy import inspect
    return inspect(db.connection()).has_table(TABLES[0])


def void_for_archive(db, item, user, role, why):
    """არქივირება: ოქმის ღია მოთხოვნა → void, **flag-ისგან დამოუკიდებლად** (QCP_DECISION_CHANGE=0-ზეც), რომ flag-ის
    ხელახლა ჩართვისას „მკვდარი“ მოთხოვნა მრიცხველში არ დაბრუნდეს. ცხრილი არ არის → არაფერი. იმავე ტრანზაქციაში,
    რაც არქივირება (შეცდომა → ყველაფერი უკან). მოვლენა + audit — როგორც void_stale-ში."""
    if not table_present(db):
        return None
    req = pending(db, item.id)
    if req is None:
        return None
    req.status, req.decided_at, req.decision_comment = "void", dt.datetime.now(), why
    req.decided_by_id, req.decided_by_role = user.id, role
    _log(db, item, user, role, "decision_change_void", item.state, item.state, why,
         {"request_id": req.id, "from": req.from_decision, "to": req.to_decision})
    return req


def _bump(db, item):
    """ოპტიმისტური ბლოკი — ღია ფორმები (სხვა ჩანართი) მოძველდება; ერთდროული ცვლილება → შეცდომა."""
    n = db.execute(update(QcItem).where(QcItem.id == item.id, QcItem.version == item.version)
                   .values(version=QcItem.version + 1)).rowcount
    if n != 1:
        raise DecisionChangeError("ოქმი ამასობაში შეიცვალა — განაახლეთ გვერდი.")
    db.refresh(item)


def _counters(item):
    return {"return_count": item.return_count, "false_fix_count": item.false_fix_count,
            "field_response": item.field_response, "state": item.state, "close_reason": item.close_reason}


def _undo_return(db, item, ev):
    """დაბრუნების გაუქმება — წინა მნიშვნელობები მხოლოდ ისტორიიდან (გამოგონება — არა)."""
    prev = _prev_field_state(db, item, ev)
    # იმპორტირებულის დაბრუნება (prev.imported) — წინა პასუხი ზუსტად ცნობილია, ცარიელიც (ძველ ცხრილში არ იყო)
    if not prev or (prev.get("field_response") is None and not prev.get("imported")):
        raise DecisionChangeError("ოქმის ისტორია არასრულია (დაბრუნებამდე ველის პასუხი ვერ დგინდება) — "
                                  "დაბრუნების გაუქმება ავტომატურად ვერ შესრულდება.")
    item.return_count = max(0, (item.return_count or 0) - 1)
    if prev["field_response"] == D.R_CORRECTED:
        item.false_fix_count = max(0, (item.false_fix_count or 0) - 1)
    item.field_response = prev["field_response"]
    if "returned_comment" in prev:
        item.returned_comment = prev["returned_comment"]
    if "manager_required" in prev:
        item.manager_required = bool(prev["manager_required"])
    if "manager_visa_comment" in prev:                   # დაბრუნების გაუქმება — წინა დადასტურება ბრუნდება
        item.manager_visa_comment = prev["manager_visa_comment"]


def _change(db, item, ev, frm_dec, to_dec, req, user, role, comment):
    """გადაწყვეტილების შეცვლა ოქმზე (ერთ ტრანზაქციაში მოთხოვნასთან ერთად). აბრუნებს decision_changed მოვლენას."""
    why = blocked_reason(db, item, ev, frm_dec)
    if why:
        raise DecisionChangeError(why)
    _bump(db, item)
    now, frm, before = dt.datetime.now(), item.state, _counters(item)
    # 🔐 decision_changed ველსაც უჩანს (მდგომარეობა იცვლება): მომთხოვნი / შიდა მიზეზი / განმხილველის კომენტარი —
    # მხოლოდ decision_change_requests-სა და audit_log-ში. ველს — დაბრუნების ტექსტი ან ნეიტრალური შეტყობინება.
    data = {"request_id": req.id, "from": frm_dec, "to": to_dec, "decision_event_id": ev.id, "direct": req.direct}
    if to_dec == NOFIX:                                 # → დაიხურა გამოსწორების გარეშე (= qc_close_no_fix)
        if frm_dec == RETURN:                           # დაბრუნების გაუქმება (ისტორიით), მერე დახურვა
            _undo_return(db, item, ev)
        item.corrected_confirmed, item.confirmed_at = False, None
        item.state, item.closed_at = D.CLOSED, now
        item.close_reason = D.CR_CLOSED_NO_FIX
    elif to_dec == RETURN:                              # დადასტურება / დახურვა → დაბრუნება (= qc_return)
        mr = bool((req.data or {}).get("manager_required"))
        sv = (req.data or {}).get("surveyor_note")
        data["prev"] = {"field_response": item.field_response, "returned_comment": item.returned_comment,
                        "manager_required": item.manager_required, "manager_visa_comment": item.manager_visa_comment}
        if imported(ev) or _imported_origin(ev):         # იმპორტირებული — გაუქმებისას ზუსტად აღსადგენად
            data["prev"].update({"imported": True, "close_reason": item.close_reason,
                                 "corrected_confirmed": bool(item.corrected_confirmed),
                                 "first_sent_at": item.first_sent_at.isoformat() if item.first_sent_at else None})
            # ძველ ოქმს „ველზე გაგზავნის“ თარიღი შეიძლება არ ჰქონდეს — მის გარეშე ველი ოქმს ვერ ხედავს (scope.can_view).
            # თარიღი — ოქმის სისტემაში შემოსვლის (იმპორტის) დრო, არა „ახლა“: დაბრუნება ოპერატორის დღევანდელ
            # გაგზავნად არ უნდა ჩაითვალოს (stats.operator_daily, Codex P2)
            if item.first_sent_at is None:
                item.first_sent_at = min(ev.at, now) if ev.at else now
        item.corrected_confirmed, item.confirmed_at = False, None
        item.close_reason, item.closed_at = None, None
        # ველს — მხოლოდ ამზომველის განმარტება; legacy (notes_v2-ის გარეშე) — ძველი წესით reason
        item.returned_comment = sv if not is_legacy(req) else (sv or req.reason)
        item.return_count += 1
        if item.field_response == D.R_CORRECTED:
            item.false_fix_count += 1
        item.manager_required = mr
        item.field_response = None
        item.state = D.AWAITING_FIELD                        # manager_required — ველი პასუხობს, მენეჯერი ადასტურებს
        item.manager_visa_comment = None                     # ახალი ციკლი — წინა დადასტურება prev-ში / ისტორიაში
        data["manager_required"] = mr
    else:                                               # დაბრუნება / დახურვა → დადასტურება
        if frm_dec == RETURN:
            _undo_return(db, item, ev)
        item.corrected_confirmed, item.confirmed_at = True, now
        item.state, item.closed_at = D.CLOSED, now
        from ..workflow import confirm_close_reason
        item.close_reason = confirm_close_reason(item)
        prev = _prev_field_state(db, item, ev) if frm_dec == RETURN else None
        if prev and prev.get("imported") and prev.get("close_reason") in CONFIRM_REASONS:
            # იმპორტირებულის დაბრუნების გაუქმება — თავდაპირველი (ძველი ცხრილის) დახურვის მიზეზი, ხელახალი გამოთვლა არა
            item.close_reason = prev["close_reason"]
            item.corrected_confirmed = bool(prev.get("corrected_confirmed"))
            data["imported_origin"] = True              # შემდეგ ციკლშიც — იგივე წესი (_imported_origin)
    data["before"], data["after"] = before, _counters(item)
    sv_note = (req.data or {}).get("surveyor_note")
    field_text = sv_note or ((req.reason if is_legacy(req) else label(item, to_dec) + ".") if to_dec == RETURN
                             else LABELS[NOFIX] + "." if to_dec == NOFIX
                  else (ACK_CANCELLED_TEXT if _acknowledged(item, item.field_response) else CANCELLED_TEXT)
                  if frm_dec == RETURN else label(item, to_dec) + ".")
    _log(db, item, user, role, "decision_changed", frm, item.state, field_text, data)
    db.add(AuditLog(actor_id=user.id, action="decision_change_applied", entity="qc_item", entity_id=item.id,
                    detail={"request_id": req.id, "reason": req.reason, "decision_comment": comment,
                            "surveyor_note": sv_note, "requested_by_id": req.requested_by_id}))
    db.flush()
    return db.scalar(select(QcEvent).where(QcEvent.item_id == item.id, QcEvent.action == "decision_changed")
                     .order_by(QcEvent.id.desc()).limit(1))


def approve(db, req_id, user, role, comment=None):
    """დამტკიცება → (მოთხოვნა, decision_changed მოვლენა). ოქმი აღარ შეესაბამება → void + შეცდომა არა (შედეგი void)."""
    if not enabled() or role not in MANAGERS:
        raise DecisionChangeError("მოთხოვნის განხილვა მხოლოდ QC მენეჯერსა და ადმინს შეუძლია.")
    comment = (comment or "").strip()[:REASON_MAX] or None
    req = db.get(DecisionChangeRequest, req_id)
    if req is None or req.status != "pending":
        raise DecisionChangeError("მოთხოვნა უკვე განხილულია ან ვერ მოიძებნა.")
    item = db.get(QcItem, req.item_id)
    ev, dec = last_decision(db, item.id)
    why = "ბოლო გადაწყვეტილება შეიცვალა." if ev is None or ev.id != req.decision_event_id else \
        blocked_reason(db, item, ev, dec) or (_nofix_reason(db, item, ev, dec) if req.to_decision == NOFIX else None) \
        or (IMPORTED_RETURN_ONLY if imported(ev) and req.to_decision != RETURN else None)
    if why:
        return void_stale(db, item, user, role, why), None
    req = _decide(db, req_id, user, role, "approved", comment)
    return req, _change(db, item, ev, dec, req.to_decision, req, user, role, comment)


def change_directly(db, item, user, role, reason, manager_required=False, to=None, surveyor_note=None):
    """QC მენეჯერი / ადმინი — საკუთარი ბოლო გადაწყვეტილება, მიზეზით. ჩანაწერი — იმავე ცხრილში (direct, approved)."""
    if not enabled() or role not in MANAGERS:
        raise DecisionChangeError("პირდაპირ შეცვლა შეუძლია მხოლოდ QC მენეჯერს / ადმინს.")
    reason = _reason(reason, "მიუთითეთ შეცვლის მიზეზი.")
    ev, dec = last_decision(db, item.id)
    why = blocked_reason(db, item, ev, dec)
    if why:
        raise DecisionChangeError(why)
    if pending(db, item.id) is not None:
        raise DecisionChangeError("ამ ოქმზე ღია მოთხოვნაა — ჯერ ის განიხილეთ.")
    to = _target(db, item, ev, dec, to)
    now = dt.datetime.now()
    req = DecisionChangeRequest(item_id=item.id, decision_event_id=ev.id, from_decision=dec, to_decision=to,
                                requested_by_id=user.id, requested_by_role=role, reason=reason, direct=True,
                                status="approved", decided_by_id=user.id, decided_by_role=role, decided_at=now,
                                data={**({"manager_required": bool(manager_required)} if to == RETURN else {}),
                                      NOTES_V2: True,
                                      **({"surveyor_note": _sv_note(surveyor_note)} if _sv_note(surveyor_note)
                                         else {})})
    db.add(req)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise _insert_failed(e) from None
    return req, _change(db, item, ev, dec, to, req, user, role, reason)


def detail_context(db, ctx, item):
    """ოქმის გვერდისთვის (UI): None — ფუნქცია გამორთულია; სხვა შემთხვევაში dict (UI კონტრაქტი)."""
    if not enabled() or ctx.role not in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN):
        return None
    ev, dec = last_decision(db, item.id)
    req = pending(db, item.id)
    history = db.scalars(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == item.id)
                         .order_by(DecisionChangeRequest.id)).all()
    resp = cycle_response(db, item, ev, dec) if ev else None
    return {"decision": dec, "decision_label": label(item, dec, resp) if dec else None,
            "decision_event_id": ev.id if ev else None,
            "targets": targets(db, item, ev, dec) if dec else [],
            "target": (RETURN if dec == CONFIRM else CONFIRM) if dec else None,
            "target_label": label(item, RETURN if dec == CONFIRM else CONFIRM, resp) if dec else None,
            "blocked": blocked_reason(db, item, ev, dec) if ev else None,
            "can_request": can_request(db, item, ctx.user, ctx.role),
            "can_change": can_change_directly(db, item, ctx.user, ctx.role),
            "can_decide": ctx.role in MANAGERS and req is not None,
            "pending": req, "history": history, "note": _note(db, ctx, item, ev, req)}


def _note(db, ctx, item, ev, req):
    """რატომ არ არის მოქმედება (ბარათი ცარიელი არ რჩება). უფლებებს არ ცვლის — მხოლოდ ახსნა."""
    if ev is None or req is not None:
        return None
    if ctx.role == D.QC_OPERATOR and item.operator_id != ctx.user.id:
        return "გადაწყვეტილების შეცვლის მოთხოვნა შეუძლია ოქმის QC ოპერატორს."
    return None


def changed_by_operator(db, item_cond=None, date_from=None, date_to=None) -> dict:
    """სტატისტიკისთვის: {ოპერატორის id: {"confirmed": Δ, "returned": Δ, "changed": n}} — QC ოპერატორის (როლით)
    თავდაპირველი qc_confirmed / qc_returned მოვლენის მიმდინარე შედეგი (შეცვლების ჯაჭვის ბოლო), ამ მოვლენის თარიღით.
    გადამოწმების რაოდენობა (rechecked) არ იცვლება — ერთი გადამოწმება ერთხელ ითვლება. გამორთულია → {}."""
    if not enabled():
        return {}
    reqs = db.execute(select(DecisionChangeRequest.id, DecisionChangeRequest.decision_event_id,
                             DecisionChangeRequest.to_decision, DecisionChangeRequest.item_id)
                      .where(DecisionChangeRequest.status == "approved")
                      .order_by(DecisionChangeRequest.id)).all()
    if not reqs:
        return {}
    ev_ids = {r.decision_event_id for r in reqs}
    evs = {e.id: e for e in db.scalars(select(QcEvent).where(QcEvent.id.in_(ev_ids)))}
    final, chain = {}, {}
    for r in reqs:                                       # ჯაჭვი: decision_changed → წინა გადაწყვეტილება → … → root
        root, seen = r.decision_event_id, set()
        while root in evs and evs[root].action == "decision_changed" and root not in seen:
            seen.add(root)
            root = (evs[root].data or {}).get("decision_event_id")
            if root not in evs:
                evs.update({e.id: e for e in db.scalars(select(QcEvent).where(QcEvent.id == root))})
        final[root] = r.to_decision
        chain[root] = chain.get(root, 0) + 1
    roots = [evs[k] for k in final if k in evs and evs[k].action in ("qc_confirmed", "qc_returned", "qc_closed_no_fix")
             and evs[k].actor_role == D.QC_OPERATOR and evs[k].actor_id is not None   # უცნობი ავტორი → არა
             and (not date_from or evs[k].at >= date_from) and (not date_to or evs[k].at <= date_to)]
    if item_cond is not None and roots:
        ok = set(db.scalars(select(QcItem.id).where(QcItem.id.in_({e.item_id for e in roots}), item_cond)))
        roots = [e for e in roots if e.item_id in ok]
    out = {}
    for e in roots:
        d = out.setdefault(e.actor_id, {"confirmed": 0, "returned": 0, "closed_no_fix": 0, "changed": 0})
        d["changed"] += chain[e.id]
        orig = _decision_of(e)
        bucket = {CONFIRM: "confirmed", RETURN: "returned", NOFIX: "closed_no_fix"}
        if final[e.id] != orig:
            d[bucket[orig]] -= 1
            d[bucket[final[e.id]]] += 1
    return out
