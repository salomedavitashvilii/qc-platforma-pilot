# -*- coding: utf-8 -*-
"""
T-072 (ლუკა, 2026-12-04): ადმინი — ოქმის დაბრუნება ისტორიის ეტაპზე. `QCP_ITEM_REVERT=1` (ნაგულისხმევად გამორთული).

  • მხოლოდ ADMIN, მიზეზის გარეშე; „მომხმარებლის ხედში“ — არა (main.csrf_guard). არქივში / ღია მოთხოვნისას — იბლოკება.
  • ოქმი ბრუნდება ზუსტად იმ ეტაპის მდგომარეობაში: ახლანდელ (ან ბაცი შტოს tip) მდგომარეობაზე უკუღმა სრულდება შემდგომი
    ეტაპების undo-log (services/item_undo) — ჩართვამდე მოვლენებზე მხოლოდ დამტკიცებადი წესები (OLD_RULES).
  • შემდგომი მოვლენები **იმალება** (qc_event_hidden), არ იშლება; დამალული მოვლენა და მისი ფაილები არავის უჩანს — ისტორია,
    სიები, მრიცხველები, სტატისტიკა, ექსპორტი (ცენტრალური loader criteria, `do_orm_execute`). გამონაკლისი — `include_hidden`
    (ადმინის ბაცი ისტორია, ეს სერვისი, განაწილების rollback-ის „შეხებულია“ შემოწმება).
  • დაბრუნება ოქმის ისტორიაში არ იწერება — მხოლოდ item_reverts + audit_log („item_reverted“).
  • FIX1 (Codex NO-GO 0dcb12b):
      P1-1 flag მხოლოდ მოქმედებას და მის UI-ს მართავს; დამალვა მოქმედებს ყოველთვის, როცა qc_event_hidden არსებობს.
      P1-2 ადამიანები ზუსტად (source-ით); PID-ით მიბმული ამზომველის შექმნა / წაშლა საჭიროა → ეტაპი არ ბრუნდება (PID_BLOCK).
      P2-3 operator_id-ის ცვლილებას აუზის assigned_to_id იმავე ტრანზაქციაში მიჰყვება (pool.on_reassign).
      P2-4 ოქმის საკეტი (SELECT … FOR UPDATE) → ვერსია → guard-ები და ისტორია საკეტის ქვეშ; წაშლის მოთხოვნის guard —
           ცხრილის არსებობით; ღია მოთხოვნის შემქმნელებიც იმავე საკეტს იღებენ (item_lock.lock). ვერსია: არასწორი 400, ძველი 409.
  • FIX2 (Codex NO-GO 24eb694, ლუკა):
      P1-1 ეტაპი, სადაც ოქმი არქივში იყო (state=ARCHIVED), სამიზნე არ არის — timeline-ში მიზეზით, POST-ში 409
           (ARCHIVED_BLOCK); არქივის ჩანაწერი არ აღდგება.
      P2-6 ადმინის UI და POST — მხოლოდ flag-ით **და** სქემით (TABLES); ცხრილების გარეშე — როგორც flag-ის გარეშე (ready).
  • FIX3 (Codex NO-GO 9d24a23): ხილვადობის თაობა — settings[GEN_KEY], იზრდება **დაბრუნების ტრანზაქციაში** მწკრივის
    საკეტით (bump_gen). დაბრუნებები ამ მწკრივზე სერიულდება, ამიტომ თაობა commit-ების რიგს მიჰყვება (mail.badge-ის გასაღები).
  • ბაცი ნაბიჯი (დამალული) ადმინს შეუძლია დააჭიროს — იგივე მექანიზმი ორივე მიმართულებით. path(X) — design §6.
"""
import datetime as dt
import os

from sqlalchemy import delete, exists, inspect as sa_inspect, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, with_loader_criteria
from sqlalchemy import event as sa_event

from .. import domain as D
from ..models import (Attachment, AuditLog, ItemDeleteRequest, ItemPerson, ItemRevert, QcEvent, QcEventHidden,
                      QcEventUndo, QcItem, QcItemCode, Setting, VerdictRequest)
from . import item_undo as U

ENABLED = os.environ.get("QCP_ITEM_REVERT", "0") == "1"
TABLES = ("qc_event_undo", "item_reverts", "qc_event_hidden")      # main.create_all არ ქმნის — მხოლოდ migration
SINCE_KEY = "item_undo_since_event_id"                             # migration --apply: ამ id-მდე — „ძველი“ მოვლენები
GEN_KEY = "item_visibility_gen"                                    # FIX3: ხილვადობის თაობა (ყოველი დაბრუნება +1)
STATE_COLS = tuple(c.name for c in QcItem.__table__.columns if c.name not in U.SKIP)
LEGACY_ACTIONS = frozenset({"legacy_import", "legacy_history", "legacy_note", "state_migrated",
                            "state_migration_reverted"})


class RevertError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა (route — rollback + შეტყობინება). status — კონტროლირებადი 4xx (ვერსია)."""

    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


PID_BLOCK = "ამ ეტაპზე დაბრუნება შეუძლებელია: ამზომველის დაცული მიბმა (განაწილებიდან) ზუსტად ვერ აღდგება."
INCOMPLETE = "ამ ეტაპზე ზუსტად დაბრუნება შეუძლებელია (ისტორია არასრულია)."
STALE = "ოქმი ამასობაში შეიცვალა — განაახლეთ გვერდი."
ARCHIVED_BLOCK = "ამ ეტაპზე დაბრუნება შეუძლებელია: ოქმი ამ ეტაპზე არქივში იყო."


def enabled() -> bool:
    return ENABLED


_ready: set = set()


def ready(db) -> bool:
    """FIX2 P2-6: flag **და** სქემა (TABLES). დადებითი — სამუდამოდ (url-ზე); უარყოფითი — ყოველ გამოძახებაზე თავიდან
    (migration-ის შემდეგ რესტარტის გარეშე ირთვება)."""
    if not ENABLED:
        return False
    conn = db.connection()
    key = str(conn.engine.url)
    if key in _ready:
        return True
    insp = sa_inspect(conn)
    if all(insp.has_table(t) for t in TABLES):
        _ready.add(key)
        return True
    return False


# ── დამალული მოვლენები — ყველა ORM SELECT-ში (ცენტრალურად) ──────────────────────────────────────────
# FIX1 P1-1: flag-ისგან დამოუკიდებლად. ცხრილის არსებობა: დადებითი — სამუდამოდ (url-ზე), უარყოფითი — მხოლოდ ტრანზაქციაში
# (migration-მდე ჩვეულებრივი ქცევა; migration-ის შემდეგ შემდეგივე ტრანზაქცია ხედავს).
_hid: set = set()


def reset_cache():
    _hid.clear()
    _ready.clear()


def hiding_active(session) -> bool:
    info = session.info
    if "hid_tx" in info:
        return info["hid_tx"]
    conn = session.connection()
    key = str(conn.engine.url)
    ok = key in _hid or sa_inspect(conn).has_table("qc_event_hidden")
    if ok:
        _hid.add(key)
    info["hid_tx"] = ok
    return ok


@sa_event.listens_for(Session, "after_transaction_end")
def _hid_end(session, transaction):
    if transaction.parent is None:
        session.info.pop("hid_tx", None)


@sa_event.listens_for(Session, "do_orm_execute")
def _hide(state):
    if not state.is_select or state.execution_options.get("include_hidden") or not hiding_active(state.session):
        return
    state.statement = state.statement.options(
        with_loader_criteria(QcEvent, lambda cls: ~exists().where(QcEventHidden.event_id == cls.id),
                             include_aliases=True),
        with_loader_criteria(Attachment, lambda cls: ~exists().where(QcEventHidden.event_id == cls.event_id),
                             include_aliases=True))


ALL = {"include_hidden": True}


# ── ძველი (ჩართვამდე) მოვლენები — მხოლოდ დამტკიცებადი წესები ─────────────────────────────────────────
# მოვლენა qc_items-ის სვეტებს არ ცვლის (მხოლოდ version / updated_at; მოთხოვნები / კომენტარი / მარშრუტი):
#   comment, operator_note_to_qcm — workflow.apply (ev_action, to = …, frm; სვეტი არ იცვლება);
#   decision_change_requested / _rejected / _void — services/decision_change (_log + მოთხოვნის სტატუსი);
#   delete_requested / delete_rejected — services/archive (მხოლოდ მოთხოვნა);
#   dispute_to_operator — services/dispute_operator.route_on_arrival (მხოლოდ მოვლენა).
NOOP_OLD = frozenset({"comment", "operator_note_to_qcm", "decision_change_requested", "decision_change_rejected",
                      "decision_change_void", "delete_requested", "delete_rejected", "dispute_to_operator"})
RESPONSES = ("field_responded", "manager_responded")


def _old_rule(ctx, e, S):
    """ჩართვამდე მოვლენის უკუქმედება S-ზე (in place). ვერ მტკიცდება → False."""
    if e.action in NOOP_OLD:
        return True
    if ctx["legacy"]:
        return False                                   # ისტორიული / სკრიპტით შეცვლილი — მრიცხველები / ველები ვერ მტკიცდება
    data = e.data or {}
    if e.action in RESPONSES:
        # ოქმის პირველი პასუხი: field_* მხოლოდ field_respond / manager_respond წერს (+ ისტორიული იმპორტი — გამორიცხულია)
        if any(p.action in RESPONSES for p in ctx["path"] if p.id < e.id):
            return False
        S.update(field_response=None, field_comment=None, field_responded_at=None, field_responder_id=None,
                 state=e.from_state)
        if e.action == "manager_responded" and data.get("response") == D.R_DISAGREE:
            S["dispute_count"] = (S.get("dispute_count") or 0) - 1
        return True
    if e.action == "qc_returned":
        prev = data.get("prev") or {}
        if not {"field_response", "returned_comment", "manager_required", "manager_visa_comment"} <= set(prev):
            return False
        S.update(state=e.from_state, field_response=prev["field_response"], returned_comment=prev["returned_comment"],
                 manager_required=bool(prev["manager_required"]), manager_visa_comment=prev["manager_visa_comment"])
        S["return_count"] = (S.get("return_count") or 0) - 1
        if prev["field_response"] == D.R_CORRECTED:
            S["false_fix_count"] = (S.get("false_fix_count") or 0) - 1
        return True
    if e.action == "operator_returned_to_field":
        prev = data.get("prev") or {}
        if not {"field_response", "returned_comment", "manager_required"} <= set(prev):
            return False
        S.update(state=e.from_state, field_response=prev["field_response"], returned_comment=prev["returned_comment"],
                 manager_required=bool(prev["manager_required"]))
        return True
    return False


OLD_WHITELIST = sorted(NOOP_OLD | set(RESPONSES) | {"qc_returned", "operator_returned_to_field"})


# ── მდგომარეობა ────────────────────────────────────────────────────────────────────────────────────
def since(db) -> int:
    s = db.get(Setting, SINCE_KEY)
    try:
        return int(s.value) if s is not None and s.value is not None else 0
    except (TypeError, ValueError):
        return 0


def visibility_gen(db) -> int:
    """FIX3: დადასტურებული (commit-ის შემდეგ ხილული) ხილვადობის თაობა. ჩანაწერი არ არის — 0."""
    v = db.scalar(select(Setting.value).where(Setting.key == GEN_KEY))
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _gen_row(db):
    return db.execute(select(Setting).where(Setting.key == GEN_KEY).with_for_update()
                      .execution_options(populate_existing=True)).scalar_one_or_none()


def bump_gen(db) -> None:
    """FIX3: თაობა +1 იმავე ტრანზაქციაში, მწკრივის საკეტით (FOR UPDATE — commit-მდე). პირველი ჩანაწერი — savepoint-ით
    (ერთდროული შექმნა → IntegrityError → არსებულის საკეტი და +1)."""
    row = _gen_row(db)
    if row is None:
        try:
            with db.begin_nested():
                db.add(Setting(key=GEN_KEY, value=1))
            return
        except IntegrityError:
            row = _gen_row(db)
    try:
        cur = int(row.value or 0)
    except (TypeError, ValueError):
        cur = 0
    row.value = cur + 1
    db.flush()


def current_state(db, item) -> dict:
    row = db.execute(select(*(getattr(QcItem, c) for c in STATE_COLS)).where(QcItem.id == item.id)).one()
    return {"cols": {c: U.ser(v) for c, v in zip(STATE_COLS, row)}, "codes": U.codes_of(db, item.id),
            "people": U.people_of(db, item.id)}


class History:
    """ოქმის სრული ისტორია (დამალულიც) + undo-log + დაბრუნებები — ერთი წაკითხვა."""

    def __init__(self, db, item):
        self.db, self.item = db, item
        self.events = db.scalars(select(QcEvent).where(QcEvent.item_id == item.id).order_by(QcEvent.id)
                                 .execution_options(**ALL)).all()
        self.by_id = {e.id: e for e in self.events}
        self.hidden = set(db.scalars(select(QcEventHidden.event_id).where(QcEventHidden.item_id == item.id)))
        self.undo = {u.event_id: u.data for u in db.scalars(select(QcEventUndo).where(QcEventUndo.item_id == item.id))}
        self.reverts = db.scalars(select(ItemRevert).where(ItemRevert.item_id == item.id).order_by(ItemRevert.id)).all()
        self.since = since(db)
        self.inner = set()                                # ტრანზაქციის შუა მოვლენები — ეტაპის საზღვარი არ არის
        for eid, d in self.undo.items():
            f = d.get("f", eid)
            self.inner.update(i for i in self.by_id if f <= i < eid)
        self.legacy = bool(item.is_legacy) or any(e.approx or e.action in LEGACY_ACTIONS for e in self.events)
        self.why = {}                                     # event_id → რატომ ვერ ბრუნდება (PID_BLOCK)
        self._now_people = None

    @property
    def visible(self):
        return [e.id for e in self.events if e.id not in self.hidden]

    def path(self, x) -> list:
        """design §6: X-ის ჩაწერის მომენტში ხილული მოვლენები."""
        r = next((r for r in reversed(self.reverts) if r.last_event_id < x), None)
        if r is None:
            return [i for i in self.by_id if i <= x]
        base = {i for i in r.visible_after if i <= x}
        return sorted(base | {i for i in self.by_id if r.last_event_id < i <= x})

    def _tip_for(self, x):
        """საწყისი (სრული) მდგომარეობა და მისი გზა, რომელიც X-ს შეიცავს: ახლანდელი ან ბაცი შტოს დაბრუნების tip."""
        vis = self.visible
        if x in vis:
            return current_state(self.db, self.item), vis
        r = next((r for r in self.reverts if r.last_event_id >= x and x in r.visible_before), None)
        return (r.tip, list(r.visible_before)) if r is not None else (None, None)

    def state_at(self, x):
        """X ეტაპის სრული მდგომარეობა ან None (ვერ დგინდება ზუსტად)."""
        e = self.by_id.get(x)
        if e is None or e.approx or e.action in LEGACY_ACTIONS or x in self.inner:
            return None
        tip, path = self._tip_for(x)
        if tip is None:
            return None
        S = dict(tip["cols"])
        codes, people = tip["codes"], tip["people"]
        ctx = {"legacy": self.legacy, "path": [self.by_id[i] for i in path if i in self.by_id]}
        for i in sorted((i for i in path if i > x), reverse=True):
            ev = self.by_id.get(i)
            if ev is None:
                return None
            if i > self.since:
                d = self.undo.get(i)
                if d is None:
                    continue                               # ცვლილების გარეშე ან ტრანზაქციის შუა მოვლენა
                if d.get("f", i) <= x or d.get("x"):
                    return None                            # ტრანზაქციის შუა ან ჩაუწერელი (migration-ის მომენტი)
                S.update({U.name(k): v for k, v in d.get("c", {}).items()})
                codes = d.get("k", codes)
                people = d.get("p", people)
            else:
                cols = {c: U.deser(c, v) for c, v in S.items()}
                if not _old_rule(ctx, ev, cols):
                    return None
                S = {c: U.ser(v) for c, v in cols.items()}
        if self._now_people is None:
            self._now_people = U.people_of(self.db, self.item.id)
        why = ARCHIVED_BLOCK if S.get("state") == D.ARCHIVED else _people_block(people, self._now_people)
        if why:
            self.why[x] = why
            return None
        return {"cols": S, "codes": codes, "people": people, "path": self.path(x)}

    def current(self):
        vis = self.visible
        return vis[-1] if vis else None


def timeline_flags(db, item) -> dict:
    """ადმინის ისტორიისთვის: {event_id: {"hidden": bool, "revertible": bool}} + დამალული მოვლენები (ბაცად)."""
    h = History(db, item)
    cur = h.current()
    out = {}
    for e in h.events:
        ok = e.id != cur and h.state_at(e.id) is not None
        out[e.id] = {"hidden": e.id in h.hidden, "revertible": ok, "reason": h.why.get(e.id)}
    return {"flags": out, "events": h.events}


def _guards(db, item):
    if item.state == D.ARCHIVED:
        raise RevertError("ოქმი არქივშია — ჯერ აღადგინეთ არქივიდან.")
    open_ = [db.scalar(select(VerdictRequest.id).where(VerdictRequest.item_id == item.id,
                                                       VerdictRequest.status == "pending").limit(1))]
    from .decision_change import table_present
    if sa_inspect(db.connection()).has_table(ItemDeleteRequest.__tablename__):   # FIX1 P2-4: ცხრილით, არა flag-ით
        open_.append(db.scalar(select(ItemDeleteRequest.id).where(ItemDeleteRequest.item_id == item.id,
                                                                  ItemDeleteRequest.status == "pending").limit(1)))
    if table_present(db):
        from ..models import DecisionChangeRequest
        open_.append(db.scalar(select(DecisionChangeRequest.id).where(DecisionChangeRequest.item_id == item.id,
                                                                      DecisionChangeRequest.status == "pending")
                               .limit(1)))
    if any(x is not None for x in open_):
        raise RevertError("ოქმზე ღია მოთხოვნაა — ჯერ დახურეთ.")


def revert(db, item, user, role, target_id, version=None) -> ItemRevert:
    """ADMIN: ოქმი → target_id ეტაპის მდგომარეობა; სხვა მოვლენები იმალება. ერთი ტრანზაქცია (route — commit)."""
    if role != D.ADMIN:
        raise RevertError("ეტაპზე დაბრუნება მხოლოდ ადმინს შეუძლია.")
    if not ready(db):                                      # FIX2 P2-6: flag ან სქემა არ არის — როგორც flag-ის გარეშე
        raise RevertError("Not Found", 404)
    try:
        target_id = int(target_id)
    except (TypeError, ValueError):
        raise RevertError("ეტაპი ვერ მოიძებნა.") from None
    v_form = _version(version)
    # FIX1 P2-4: ოქმის საკეტი პირველი — ვერსია, guard-ები და ისტორია მის ქვეშ (PG: FOR UPDATE; SQLite — ჩაწერა სერიულია)
    locked = db.execute(select(QcItem).where(QcItem.id == item.id).with_for_update()
                        .execution_options(populate_existing=True)).scalar_one_or_none()
    if locked is None:
        raise RevertError("ოქმი ვერ მოიძებნა.", 404)
    item = locked
    v_seen = item.version
    if v_form is not None and v_form != v_seen:
        raise RevertError(STALE, 409)
    _guards(db, item)
    h = History(db, item)
    if target_id not in h.by_id:
        raise RevertError("ეტაპი ვერ მოიძებნა.")
    if target_id == h.current():
        raise RevertError("ოქმი უკვე ამ ეტაპზეა.")
    st = h.state_at(target_id)
    if st is None:
        why = h.why.get(target_id)
        raise RevertError(why or INCOMPLETE, 409 if why == ARCHIVED_BLOCK else None)   # FIX2 P1-1: კონტროლირებადი 4xx
    tip = current_state(db, item)
    before = list(h.visible)
    db.info["undo_skip"] = True                            # დაბრუნება თავად undo-log-ში არ იწერება
    cols = {c: U.deser(c, v) for c, v in st["cols"].items() if st["cols"][c] != tip["cols"].get(c)}
    n = db.execute(update(QcItem).where(QcItem.id == item.id, QcItem.version == v_seen)
                   .values(version=QcItem.version + 1, updated_at=dt.datetime.now(), **cols)).rowcount
    if n != 1:
        raise RevertError(STALE, 409)
    if "operator_id" in cols:                              # FIX1 P2-3: აუზის assigned_to_id — იმავე ტრანზაქციაში
        from . import pool
        pool.on_reassign(db, item.id, cols["operator_id"])
    if st["codes"] != tip["codes"]:
        db.execute(delete(QcItemCode).where(QcItemCode.item_id == item.id))
        for c, src in st["codes"]:
            db.add(QcItemCode(item_id=item.id, code=c, source=src))
    if st["people"] != tip["people"]:
        _set_people(db, item.id, st["people"])
    path = st["path"]
    hidden = sorted(set(h.by_id) - set(path))
    rv = ItemRevert(item_id=item.id, target_event_id=target_id, last_event_id=max(h.by_id), by_id=user.id,
                    at=dt.datetime.now(), visible_before=before, visible_after=path, tip=tip)
    db.add(rv)
    db.flush()
    db.execute(delete(QcEventHidden).where(QcEventHidden.item_id == item.id))
    db.add_all(QcEventHidden(event_id=i, item_id=item.id, revert_id=rv.id) for i in hidden)
    db.add(AuditLog(actor_id=user.id, action="item_reverted", entity="qc_item", entity_id=item.id,
                    detail={"revert_id": rv.id, "target_event_id": target_id, "hidden_event_ids": hidden,
                            "unhidden_event_ids": sorted(h.hidden - set(hidden))}))
    db.flush()
    bump_gen(db)                                           # FIX3: ხილვადობის თაობა — იმავე ტრანზაქციაში, ბოლოს
    db.expire(item)
    from . import list_cache
    list_cache.invalidate()
    return rv


def _version(v):
    """ფორმის ვერსია: ცარიელი → None (ჩატვირთული ვერსია); მხოლოდ დადებითი მთელი, სხვა → 400."""
    s = "" if v is None else str(v).strip()
    if not s:
        return None
    if not (s.isascii() and s.isdigit()) or int(s) < 1:
        raise RevertError("გვერდის ვერსია არასწორია — განაახლეთ გვერდი.", 400)
    return int(s)


def _pkey(p):
    return p[0], p[1], p[2]


def _people_block(target, tip):
    """FIX1 P1-2: სამიზნე სიაზე გადასვლა ახალ სტრიქონს ქმნის ან არსებულს შლის — PID-ით მიბმული (ან ძველი ფორმატი, source
    უცნობია) ზუსტად ვერ აღდგება და PID-ი დაიკარგებოდა → PID_BLOCK. დამთხვევა — როგორც _set_people."""
    left = list(tip)
    for w in target:
        m = next((r for r in left if _pkey(r) == _pkey(w)), None)
        if m is None:
            if len(w) < 7 or w[6]:
                return PID_BLOCK
        else:
            left.remove(m)
    return PID_BLOCK if any(len(r) < 7 or r[6] for r in left) else None


def _set_people(db, item_id, people):
    """ადამიანები სამიზნე სიაზე — მინიმალური ცვლილებით (არსებული სტრიქონები, მათი id და მიბმული მონაცემი რჩება).
    source — ზუსტად (FIX1). PID-ით მიბმული სტრიქონი აქ არც იქმნება, არც იშლება (_people_block)."""
    rows = db.scalars(select(ItemPerson).where(ItemPerson.item_id == item_id)).all()
    want = [dict(zip(U.PERSON_COLS, p)) for p in people]
    left = list(rows)
    for w in want:
        m = next((r for r in left if (r.kind, r.user_id, r.name) == (w["kind"], w["user_id"], w["name"])), None)
        if m is None:
            db.add(ItemPerson(item_id=item_id, **w))
        else:
            left.remove(m)
            m.position, m.is_primary = w["position"], w["is_primary"]
            if "source" in w:
                m.source = w["source"]
    for r in left:
        db.delete(r)
