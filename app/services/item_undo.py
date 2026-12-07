# -*- coding: utf-8 -*-
"""
T-072 (ლუკა, 2026-12-04): ეტაპის undo-log — ყოველი ტრანზაქცია, რომელიც ოქმს ცვლის და მოვლენას (QcEvent) წერს, ინახავს
**მხოლოდ შეცვლილი ველების წინა მნიშვნელობებს** (`qc_event_undo`, ერთი ჩანაწერი ოქმზე, ამ ტრანზაქციის ბოლო მოვლენაზე).
სრული ასლი არა. ადმინის „დაბრუნება ეტაპზე“ (services/item_revert) ამ მნიშვნელობებს უკუღმა ასრულებს.

  • ცენტრალური SQLAlchemy hook-ი (before_flush / after_flush / before_commit) — workflow-ის და სერვისების ცვლილება არ სჭირდება.
    ტრანზაქციაში ველის **პირველი** წინა მნიშვნელობა ითვლება (რამდენიმე flush-იც რომ იყოს).
  • კოდები / ადამიანები — ცვლილებისას მთელი წინა სია (`k` / `p`), მცირეა.
  • `version`, `updated_at` — არ იწერება (დაბრუნება version-ს ზრდის, არ აბრუნებს).
  • ცხრილი მხოლოდ migration-ით იქმნება (scripts/migrate_item_revert.py); მის გარეშე hook-ი არაფერს აკეთებს.
  • Core `UPDATE qc_items` (ORM-ის გვერდის ავლით) — წერს `note()`-ით (services/archive). დაურეგისტრირებელი →
    `GAPS` (ტესტი ამოწმებს); ცვლილება მოვლენის გარეშე → `ORPHANS` + warning (დაბრუნება ამ ეტაპამდე — არაზუსტი იქნებოდა,
    ამიტომ ტესტი ამოწმებს, რომ ასეთი გზა არ არსებობს).
  • qc_events არასოდეს იცვლება.
"""
import datetime as dt
import logging

from sqlalchemy import event, exists, inspect as sa_inspect, literal, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.dml import Update

from ..models import ItemPerson, ItemPersonPid, QcEvent, QcEventUndo, QcItem, QcItemCode
from . import list_cache  # მოდულის დონეზე: მისი listener-ები handler-ის შიგნით არ რეგისტრირდება (deque mutated)

log = logging.getLogger("qcp.item_undo")

TABLE = "qc_event_undo"
SKIP = frozenset({"id", "version", "updated_at", "created_at"})
# მოკლე კოდები (ზომა ~35%-ით ნაკლები); უცნობი სვეტი — სრული სახელით (ახალი სვეტი არ იკარგება)
CODES = {
    "state": "s", "verdict": "v", "original_verdict": "ov", "clarified": "cl", "qc_comment": "qc", "draft_saved_at": "ds",
    "checked_at": "ch", "first_sent_at": "fs", "sent_at": "sa", "close_reason": "cr", "closed_at": "ca",
    "field_response": "fr", "field_comment": "fc", "field_responded_at": "fa", "field_responder_id": "fi",
    "corrected_confirmed": "cc", "confirmed_at": "cf", "returned_comment": "rc", "false_fix_count": "ff",
    "return_count": "rn", "dispute_count": "dc", "manager_visa_comment": "mv", "qcm_explanation": "qe",
    "qcm_decision": "qd", "qc_error": "qr", "both_right": "br", "manager_required": "mr", "operator_id": "op",
    "assigned_at": "aa", "field_manager_id": "fm", "protocol_creator_id": "pc", "protocol_creator_name": "pn",
    "distribution_run_id": "dr", "kind": "k_", "sporadic_meta": "sm", "field_status": "fz",
}
NAMES = {v: k for k, v in CODES.items()}
# T-072 FIX1 (P1-2): source ზუსტად ინახება; მე-7 ელემენტი — მხოლოდ ნიშანი „PID-ით მიბმულია“ (bool). 🔐 PID — არასოდეს.
PERSON_COLS = ("kind", "user_id", "name", "position", "is_primary", "source")
PID_TABLE = "item_person_pids"

GAPS: list = []          # core UPDATE qc_items, რომელიც note()-ით არ დარეგისტრირდა (ტესტისთვის)
ORPHANS: list = []       # ოქმის ცვლილება ტრანზაქციაში მოვლენის გარეშე (ტესტისთვის)
_has: set = set()        # bind url-ები, სადაც ცხრილი უკვე არსებობს (დადებითი პასუხი — სამუდამოდ; უარყოფითი — არ ქეშირდება)
_pid: set = set()        # იგივე item_person_pids-ისთვის


def code(name):
    return CODES.get(name, name)


def name(c):
    return NAMES.get(c, c)


def ser(v):
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v


def deser(col, v):
    """JSON → სვეტის ტიპი (DateTime / Date)."""
    if v is None or not isinstance(v, str):
        return v
    t = QcItem.__table__.c[col].type.python_type if col in QcItem.__table__.c else str
    if t is dt.datetime:
        return dt.datetime.fromisoformat(v)
    if t is dt.date:
        return dt.date.fromisoformat(v)
    return v


def reset_cache():
    _has.clear()
    _pid.clear()


def active(session) -> bool:
    """ცხრილი არსებობს? migration-მდე — ყოველ ტრანზაქციაში ერთხელ (კატალოგი, იაფი); შემდეგ — ქეშიდან."""
    conn = session.connection()
    key = str(conn.engine.url)
    if key in _has:
        return True
    ok = sa_inspect(conn).has_table(TABLE)
    if ok:
        _has.add(key)
    return ok


def _tx_active(session) -> bool:
    """ტრანზაქციის პირველ flush-ზე ერთხელ: იწერება თუ არა ამ ტრანზაქციის ცვლილებები. migration ამ დროს ბლოკავს
    qc_items / qc_events-ს (SHARE), ამიტომ შუალედური ტრანზაქცია before_commit-ში „x“ ნიშანს იღებს (დაბრუნების ზღვარი)."""
    if "undo_tx" not in session.info:
        session.info["undo_tx"] = active(session)
    return session.info["undo_tx"]


def codes_of(session, item_id) -> list:
    with session.no_autoflush:
        return [list(r) for r in session.execute(
            select(QcItemCode.code, QcItemCode.source).where(QcItemCode.item_id == item_id)
            .order_by(QcItemCode.code))]


def _pid_table(session) -> bool:
    conn = session.connection()
    key = str(conn.engine.url)
    if key in _pid:
        return True
    ok = sa_inspect(conn).has_table(PID_TABLE)
    if ok:
        _pid.add(key)
    return ok


def people_of(session, item_id) -> list:
    """[kind, user_id, name, position, is_primary, source, pid_bound]. 🔐 pid_bound — მხოლოდ bool (EXISTS), PID არ იკითხება."""
    with session.no_autoflush:
        bound = (exists().where(ItemPersonPid.item_person_id == ItemPerson.id) if _pid_table(session)
                 else literal(False))
        return [[r[0], r[1], r[2], r[3], bool(r[4]), r[5], bool(r[6])] for r in session.execute(
            select(*(getattr(ItemPerson, c) for c in PERSON_COLS), bound).where(ItemPerson.item_id == item_id)
            .order_by(ItemPerson.kind, ItemPerson.position, ItemPerson.id))]


def _where():
    """ვინ შეცვალა ოქმი მოვლენის გარეშე — app / scripts / tests ჩარჩოები (დიაგნოსტიკა, მხოლოდ ასეთ იშვიათ შემთხვევაში)."""
    import traceback
    return [f"{f.filename.replace(chr(92), '/').split('/')[-2]}/{f.filename.replace(chr(92), '/').split('/')[-1]}:{f.lineno}"
            for f in traceback.extract_stack()[:-3]
            if ("/app/" in f.filename.replace(chr(92), "/") or "/tests/" in f.filename.replace(chr(92), "/")
                or "/scripts/" in f.filename.replace(chr(92), "/")) and "item_undo" not in f.filename][-4:]


def _acc(session):
    return session.info.setdefault("undo_acc", {})


def note(session, item_id, prev: dict):
    """Core UPDATE-ის წინ: სვეტების წინა მნიშვნელობები (ORM-ის history ამას ვერ ხედავს)."""
    a = _acc(session).setdefault(item_id, {"c": {}})
    for k, v in prev.items():
        a["c"].setdefault(code(k), ser(v))
    session.info.setdefault("undo_noted", set()).update(prev)


def _item_id(o):
    iid = getattr(o, "item_id", None)
    if iid is None and getattr(o, "item", None) is not None:
        iid = o.item.id
    return iid


@event.listens_for(Session, "before_flush")
def _before_flush(session, _ctx, _instances):
    if not session.info.get("undo_skip") and (session.dirty or session.new or session.deleted) and _tx_active(session):
        acc = _acc(session)
        new_items = {id(o) for o in session.new if isinstance(o, QcItem)}
        for o in list(session.dirty):
            if not isinstance(o, QcItem) or not session.is_modified(o, include_collections=False):
                continue
            st = sa_inspect(o)
            for attr in st.mapper.column_attrs:
                key = attr.key
                if key in SKIP:
                    continue
                h = st.attrs[key].history
                if not h.has_changes():
                    continue
                a = acc.setdefault(o.id, {"c": {}})
                if code(key) in a["c"]:
                    continue
                if h.deleted:
                    prev = h.deleted[0]
                else:                                  # მნიშვნელობა არ იყო ჩატვირთული — ბაზიდან (flush-მდე ჯერ ძველია)
                    with session.no_autoflush:
                        prev = session.execute(select(getattr(QcItem, key)).where(QcItem.id == o.id)).scalar()
                a["c"][code(key)] = ser(prev)
        for o in list(session.new) + list(session.deleted) + list(session.dirty):
            if not isinstance(o, (QcItemCode, ItemPerson)):
                continue
            if isinstance(o, ItemPerson) and o in session.dirty and not session.is_modified(o):
                continue
            parent = getattr(o, "item", None)
            if parent is not None and id(parent) in new_items:
                continue                               # ახალი ოქმი — წინა მდგომარეობა არ აქვს
            iid = _item_id(o)
            if iid is None:
                continue
            a = acc.setdefault(iid, {"c": {}})
            k = "k" if isinstance(o, QcItemCode) else "p"
            if k not in a:
                a[k] = codes_of(session, iid) if k == "k" else people_of(session, iid)


@event.listens_for(Session, "after_flush")
def _after_flush(session, _ctx):
    if session.info.get("undo_skip"):
        return
    evs = None
    for o in session.new:
        if isinstance(o, QcEvent):
            evs = evs if evs is not None else session.info.setdefault("undo_events", {})
            evs.setdefault(o.item_id, []).append(o.id)


@event.listens_for(Session, "before_commit")
def _before_commit(session):
    if session.info.get("undo_skip"):
        return
    if session.new or session.dirty or session.deleted:
        session.flush()                                # before_commit flush-მდე სრულდება — ჯერ დარჩენილი ცვლილებები
    acc = session.info.pop("undo_acc", None)
    evs = session.info.pop("undo_events", None) or {}
    session.info.pop("undo_noted", None)
    tx = session.info.pop("undo_tx", None)
    if session.info.get("undo_skip"):
        return
    if tx is False and evs and active(session):
        # ტრანზაქცია migration-მდე დაიწყო, მოვლენა — მის შემდეგ: ცვლილებები არ ჩაწერილა → ზღვარი (ამ ეტაპს მიღმა — არა)
        ids = sorted({e for v in evs.values() for e in v})
        alive = set(session.execute(select(QcEvent.id).where(QcEvent.id.in_(ids))).scalars())
        for iid, v in evs.items():
            mine = [e for e in v if e in alive]
            if mine:
                session.add(QcEventUndo(event_id=max(mine), item_id=iid, data={"f": min(mine), "x": 1}))
        session.flush()
        return
    if not acc:
        return
    acc = {i: a for i, a in acc.items() if a.get("c") or "k" in a or "p" in a}
    ids = sorted({e for i in acc for e in evs.get(i, ())})
    alive = set(session.execute(select(QcEvent.id).where(QcEvent.id.in_(ids))).scalars()) if ids else set()
    for iid, a in acc.items():
        mine = [e for e in evs.get(iid, ()) if e in alive]
        if not mine:
            ORPHANS.append((iid, sorted(a.get("c", {})), _where()))
            log.warning("item %s changed without an event — no undo row (T-072)", iid)
            continue
        session.add(QcEventUndo(event_id=max(mine), item_id=iid, data={"f": min(mine), **a}))
    session.flush()


@event.listens_for(Session, "after_transaction_end")
def _end(session, transaction):
    if transaction.parent is None:
        for k in ("undo_acc", "undo_events", "undo_noted", "undo_skip", "undo_tx"):
            session.info.pop(k, None)


@event.listens_for(Session, "do_orm_execute")
def _core_update(state):
    """Core `UPDATE qc_items SET <სვეტები>` — თუ version / updated_at-ის გარდა სხვა სვეტს ცვლის და note()-ით არ
    დარეგისტრირდა → GAPS (undo არ იქნებოდა სრული)."""
    stmt = state.statement
    if not isinstance(stmt, Update) or getattr(getattr(stmt, "table", None), "name", None) != "qc_items":
        return
    session = state.session
    if session.info.get("undo_skip"):
        return
    names = list_cache._bulk_names(stmt)
    names = None if names is None else set(names) - SKIP
    if names is None or (names - session.info.get("undo_noted", set())):
        GAPS.append(sorted(names) if names else "?")
