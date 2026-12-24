# -*- coding: utf-8 -*-
"""
T-073 „შეტყობინებები“ (D-017; სპეციფიკაცია — 08_WORKSPACES/desktop/PLAN-20261207-combined-demo.md §2–§3).
`QCP_MAIL=1` (ნაგულისხმევად გამორთული): გამორთულზე კონვერტი არ ჩანს, /mail/* → 404.

**წყაროები (ერთი ახალი ცხრილი — `mail_letters`, დანარჩენი გამოითვლება):**

| id | kind | ვის | საიდან | ფერი |
|---|---|---|---|---|
| `e<event>` | `sv_rejected` | ამზომველს | `manager_rejected` (მენეჯერის კომენტარი) | ლურჯი |
| `e<event>` | `fm_update` | საველე მენეჯერს (პასუხისმგებელს) | `manager_rejected`-ის შემდეგ ამზომველის `field_responded` / `comment` | ლურჯი |
| `e<event>` | `sv_needs` | ამზომველს | მისი სპორადული ველზე გაიგზავნა (QC-ის ხილული მოვლენა → `awaiting_field`) | წითელი |
| `e<event>` | `op_returned` | QC ოპერატორს | მის სპორადულზე ველმა უპასუხა (→ `awaiting_qc`) | წითელი |
| `s<import>` | `sporadic_assigned` | QC ოპერატორს, რომელმაც ამ იმპორტით ოქმი მიიღო | `sporadic_imports` — თითო სპორადული სიის იმპორტი: „გაგინაწილდათ N სპორადული ოქმი“ (N — მისი) | წითელი |
| `n<note>` | `feedback` | ადმინს | ახალი `feedback_notes` (სხვისი) | წითელი |
| `m<row>` | `fm_stats` | საველე მენეჯერს | `mail_letters` — 09:00 / 19:00 | წითელი |
| `m<row>` | `qcm_stats` | QC მენეჯერს (წითელი), ადმინს (ლურჯი) | `mail_letters` — 09:00 / 13:00 / 18:00 | |
| `m<row>` | `broadcast` | ადმინის არჩეულ ადრესატებს (ყველა როლში) | `mail_letters` | წითელი |

კოორდინატორს და სამსახურის უფროსს — მხოლოდ `broadcast`.
FIX2 P2-4 (ლუკა): `dist_pool_uploads` (Desktop-ის სისტემატური ატვირთვები) წერილს **არ** ქმნის.

**კონფიდენციალურობა**
- ოქმის წერილი — მხოლოდ `scope.item_filter(ctx)`-ის ოქმებზე (ველს — `field_visible`), არქივის გარეშე.
- ველს — მხოლოდ ის მოვლენები, რომლებსაც ოქმის გვერდი აჩვენებს (`scope.event_filter`).
- QC ოპერატორის / ადმინის სახელი ველს არასოდეს: ავტორი `anon.actor_label`-ით (QC მენეჯერის როლით შესრულებული
  მოქმედება — „სახელი · QC მენეჯერი“, სალომე 2026-12-24); ადმინის შეტყობინებაზე — „ადმინისტრაცია“.
- T-072-ის დამალული მოვლენა არასოდეს ჩანს (ცენტრალური ფილტრი, flag-ისგან დამოუკიდებლად).

**წაკითხული / ★ — `users.prefs["mail"]`** (ახალი ცხრილის გარეშე):
`{"read": {id: at}, "unread": {id: at}, "star": {id: at}, "all": iso}`.
- `read` / `unread` — 31 დღეზე ძველი იშლება;
- ★ რჩება, სანამ არ მოიხსნება;
- `all` — „ყველას წაკითხულად“ მონიშვნის დრო.

ჩაწერა ხდება მომხმარებლის მწკრივის საკეტით (`FOR UPDATE`), ყოველთვის ახალი dict-ით. View As-ში ჩაწერა არ ხდება.

**სტატისტიკის წერილები (თბილისის დრო, ყოველდღე)**
- `ensure_slots()` იძახება `/mail/badge`-დან (ყოველ გვერდზე) და ფონური ნაკადიდან. თითო დროზე წერილი იქმნება ზუსტად ერთხელ:
  - უნიკალურია `(user_id, slot)`;
  - პროცესის მეხსიერებაში ინახება შესრულებული slot-ები.
- თუ სერვერს ეძინა, ბოლო გამოტოვებული დროის წერილი პირველივე მოთხოვნისას იქმნება, ნამდვილი დროით.
- რიცხვები გაგზავნის მომენტისაა და სიების იგივე პირობებით ითვლება (`routes.field`, `routes.qc.TABS`).
"""
import datetime as dt
import logging
import os
import threading
import time
import uuid

from sqlalchemy import case, exists, func, inspect as sa_inspect, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased, selectinload

from .. import domain as D
from .. import scope
from ..models import (AuditLog, FeedbackNote, MailLetter, QcEvent, QcItem, Team, TeamMember, User,
                      UserRole)
from . import anon, legacy_privacy

log = logging.getLogger("qcp.mail")

ENABLED = os.environ.get("QCP_MAIL", "0") == "1"
TABLES = ("mail_letters",)                      # main.create_all არ ქმნის — მხოლოდ migration (scripts/migrate_mail.py)
TBILISI = dt.timezone(dt.timedelta(hours=4))    # საქართველოში საათი არ გადადის
WINDOW_DAYS = 30
FM_SLOTS = (9, 19)
QCM_SLOTS = (9, 13, 18)
ADMIN_SIGN = "ადმინისტრაცია"
TITLE_MAX, TEXT_MAX = 120, 2000
BADGE_TTL = 20.0                                # წმ — badge-ის ქეში (ჩაწერისას იშლება)
FOLDERS = ("inbox", "important", "unread", "starred")
MAIL_ROLES = D.ROLES

TITLES = {
    "sv_rejected": "გაგზავნილი სტატუსი არ დავიზდა",
    "fm_update": "ინფორმაცია განახლდა არ დავიზებულ ოქმზე",
    "sv_needs": "სპორადული ოქმი შემოწმდა — საჭიროა თქვენი ჩართვა",
    "op_returned": "ველმა უპასუხა სპორადულ ოქმს",
    "feedback": "ახალი ჩანაწერი — „შენიშვნები და იდეები“",
}
FIELD_ANSWERS = ("field_responded", "manager_responded")
MANAGER_DECISIONS = ("manager_approved", "manager_rejected", "manager_responded")
OP_ANSWERS = ("field_responded", "manager_responded", "manager_approved")


class MailError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა (route — ფორმა შეცდომით)."""


def enabled() -> bool:
    return ENABLED


# ── ცხრილი (migration-only) ─────────────────────────────────────────────────────────────────────────
_has: set = set()


def present(db) -> bool:
    """mail_letters არსებობს? დადებითი — სამუდამოდ (url-ზე), უარყოფითი — არ ქეშირდება (migration-თან თავსებადი)."""
    conn = db.connection()
    key = str(conn.engine.url)
    if key in _has:
        return True
    ok = sa_inspect(conn).has_table(TABLES[0])
    if ok:
        _has.add(key)
    return ok


def reset_cache():
    _has.clear()
    _done.clear()
    _badge.clear()


def now_local():
    return dt.datetime.now()                     # ბაზის naive დრო — როგორც ყველა პლატფორმის ჩანაწერი (time_display.PLATFORM)


def since_of(now=None):
    return (now or now_local()) - dt.timedelta(days=WINDOW_DAYS)


# ── წერილები ────────────────────────────────────────────────────────────────────────────────────────
def _letter(id_, kind, important, title, at, **kw):
    d = {"id": id_, "kind": kind, "important": bool(important), "title": title, "at": at, "processed": False,
         "item_url": None, "cadcode": None, "link_url": None, "link_label": None, "comment": None, "stats": None,
         "author": ""}
    d.update(kw)
    return d


def _ids(star, prefix):
    out = []
    for k in star:
        if isinstance(k, str) and k.startswith(prefix) and k[len(prefix):].isdigit():
            out.append(int(k[len(prefix):]))
    return out


def _item_events(db, ctx, since, star, where, later=None):
    """ოქმის მოვლენები: scope + ველის ხილვადობა + არქივის გარეშე; ფანჯარა ან ★. later — „დამუშავდა“ (უფრო ახალი
    მოვლენის action-ები). ფილტრი: T-072-ის დამალული — ცენტრალურად (aliased-იც)."""
    vis = scope.item_filter(ctx) & (QcItem.state != D.ARCHIVED)
    if ctx.role in D.FIELD_ROLES:
        vis = vis & scope.field_visible() & scope.event_filter(ctx)
    win = QcEvent.at >= since
    sids = _ids(star, "e")
    if sids:
        win = or_(win, QcEvent.id.in_(sids))
    cols = [QcEvent, QcItem.cadcode]
    if later:
        e2 = aliased(QcEvent)
        cols.append(exists().where(e2.item_id == QcEvent.item_id, e2.id > QcEvent.id, e2.action.in_(later)))
    q = (select(*cols).join(QcItem, QcItem.id == QcEvent.item_id).where(vis, win, *where)
         .options(selectinload(QcEvent.actor)).order_by(QcEvent.id.desc()).limit(500))
    return db.execute(q).all()


def _author(ctx, ev):
    return anon.actor_label(ctx.role, ev.actor, ev.actor_role) if ev.actor is not None else ""


def _ev_letter(ctx, kind, important, row, comment=True, mask_for=None):
    ev, cad = row[0], row[1]
    text = (ev.comment or None) if comment else None
    if text and mask_for is not None:          # 🔐 Codex QA P1 (2026-12-24): ველს QC თანამშრომლის სახელი ტექსტში — ნიღბით
        text = mask_for(ev.item)(text)
    return _letter(f"e{ev.id}", kind, important, TITLES[kind], ev.at, processed=bool(row[2]) if len(row) > 2 else False,
                   item_url=f"/items/{ev.item_id}", cadcode=cad, comment=text,
                   author=_author(ctx, ev))


def surveyor_letters(db, ctx, since, star):
    out = []
    mask_for = legacy_privacy.item_masks(ctx.role, db)
    for row in _item_events(db, ctx, since, star, [QcEvent.action == "manager_rejected"], later=FIELD_ANSWERS):
        out.append(_ev_letter(ctx, "sv_rejected", False, row, mask_for=mask_for))
    # გ) მისი სპორადული ველზე გაიგზავნა: QC-ის (ველისთვის ხილული) მოვლენა → awaiting_field. QC-ის ტექსტი — ოქმის გვერდზე
    sent = [QcItem.kind == D.SPORADIC, QcEvent.to_state == D.AWAITING_FIELD, QcEvent.actor_role.in_(D.QC_ROLES)]
    for row in _item_events(db, ctx, since, star, sent, later=FIELD_ANSWERS):
        out.append(_ev_letter(ctx, "sv_needs", True, row, comment=False))
    return out


def field_manager_letters(db, ctx, since, star):
    mid = scope.manager_id(ctx.user)
    rej = aliased(QcEvent)
    where = [QcEvent.action.in_(("field_responded", "comment")), QcEvent.actor_role == D.SURVEYOR,
             QcItem.field_manager_id == mid,
             exists().where(rej.item_id == QcEvent.item_id, rej.id < QcEvent.id, rej.action == "manager_rejected")]
    mask_for = legacy_privacy.item_masks(ctx.role, db)
    return [_ev_letter(ctx, "fm_update", False, row, mask_for=mask_for)
            for row in _item_events(db, ctx, since, star, where, later=MANAGER_DECISIONS)]


def operator_letters(db, ctx, since, star):
    out = []
    where = [QcItem.kind == D.SPORADIC, QcEvent.action.in_(OP_ANSWERS), QcEvent.to_state == D.AWAITING_QC]
    e2 = aliased(QcEvent)
    later_qc = exists().where(e2.item_id == QcEvent.item_id, e2.id > QcEvent.id, e2.actor_role.in_(D.QC_ROLES))
    rows = db.execute(select(QcEvent, QcItem.cadcode, later_qc).join(QcItem, QcItem.id == QcEvent.item_id)
                      .where(scope.item_filter(ctx), QcItem.state != D.ARCHIVED, *where,
                             or_(QcEvent.at >= since, QcEvent.id.in_(_ids(star, "e") or [-1])))
                      .options(selectinload(QcEvent.actor)).order_by(QcEvent.id.desc()).limit(500)).all()
    out += [_ev_letter(ctx, "op_returned", True, r) for r in rows]
    out += sporadic_letters(db, ctx, since, star)
    return out


SPORADIC_ASSIGN_ACTIONS = ("assigned", "converted_to_sporadic")


def _import_recipient(data, names):
    """FIX3 P2-2: ძველი იმპორტის ოქმის მიმღები — მხოლოდ იმპორტის მომენტის მტკიცებულებით: მოვლენის data.operator_id, ან
    data.operator (სახელი) → იმავე იმპორტის summary.operators-ის ერთადერთი შესაბამისი operator_id. ვერ დგინდება → None
    (ოქმი არ ითვლება). ოქმის **დღევანდელი** operator_id — არასოდეს."""
    oid = data.get("operator_id")
    if isinstance(oid, int) and not isinstance(oid, bool):
        return oid
    ids = names.get(data.get("operator")) if isinstance(data.get("operator"), str) else None
    return next(iter(ids)) if ids and len(ids) == 1 else None


def _summary_names(summary) -> dict:
    """summary.operators → {სახელი: {operator_id, …}} (იმპორტის დადასტურების მომენტის სია)."""
    out = {}
    for o in (summary or {}).get("operators") or []:
        if isinstance(o, dict) and isinstance(o.get("operator_id"), int) and isinstance(o.get("operator"), str):
            out.setdefault(o["operator"], set()).add(o["operator_id"])
    return out


def sporadic_letters(db, ctx, since, star):
    """FIX2 P2-4: თითო სპორადული სიის იმპორტზე (sporadic_imports) — ოპერატორს, რომელმაც ოქმი მიიღო, ერთი წითელი წერილი
    „გაგინაწილდათ N სპორადული ოქმი“. N — იმპორტის დადასტურების მომენტის snapshot (summary.by_operator); ძველ იმპორტზე
    (by_operator-ის გარეშე) — მისი მოვლენებით (assigned / converted_to_sporadic, data.sporadic_import / data.import),
    მიმღები — მხოლოდ იმპორტის მომენტის მტკიცებულებით (_import_recipient; FIX3). N = 0 → წერილი არ არის."""
    from ..models import SporadicImport
    win = SporadicImport.at >= since
    sids = _ids(star, "s")
    if sids:
        win = or_(win, SporadicImport.id.in_(sids))
    imps = db.execute(select(SporadicImport.id, SporadicImport.at, SporadicImport.summary)
                      .where(win, SporadicImport.item_count > 0).order_by(SporadicImport.id.desc()).limit(200)).all()
    me, n_of, old = str(ctx.user.id), {}, {}
    for i, at, summary in imps:
        by_op = (summary or {}).get("by_operator")
        if isinstance(by_op, dict):
            n_of[i] = int(by_op.get(me) or 0)
        else:
            old[i] = (at, _summary_names(summary))
    if old:
        lo = min(at for at, _ in old.values()) - dt.timedelta(hours=1)
        # 🔐 ოქმის დღევანდელი ოპერატორით არ იფილტრება (FIX3): მიმღები — მხოლოდ მოვლენიდან / იმპორტის სიიდან
        seen = set()
        for item_id, data in db.execute(select(QcEvent.item_id, QcEvent.data)
                                        .where(QcEvent.action.in_(SPORADIC_ASSIGN_ACTIONS), QcEvent.at >= lo)
                                        .order_by(QcEvent.id)):
            d = data if isinstance(data, dict) else {}
            imp = d.get("sporadic_import") or d.get("import")
            if imp not in old or (imp, item_id) in seen:
                continue
            seen.add((imp, item_id))
            if _import_recipient(d, old[imp][1]) == ctx.user.id:
                n_of[imp] = n_of.get(imp, 0) + 1
    return [_letter(f"s{i}", "sporadic_assigned", True, f"გაგინაწილდათ {n_of[i]} სპორადული ოქმი", at,
                    link_url="/qc?tab=todo&kind=sporadic", link_label="გასავლელის სია")
            for i, at, _ in imps if n_of.get(i, 0) > 0]


def admin_letters(db, ctx, since, star):
    win = FeedbackNote.created_at >= since
    sids = _ids(star, "n")
    if sids:
        win = or_(win, FeedbackNote.id.in_(sids))
    rows = db.execute(select(FeedbackNote.id, FeedbackNote.created_at, FeedbackNote.text, User.full_name)
                      .join(User, User.id == FeedbackNote.author_id)
                      .where(win, FeedbackNote.author_id != ctx.user.id)
                      .order_by(FeedbackNote.id.desc()).limit(200)).all()
    return [_letter(f"n{i}", "feedback", True, TITLES["feedback"], at, comment=(text or "")[:500] or None,
                    author=name or "", link_url="/notes", link_label="ჩანაწერების სია") for i, at, text, name in rows]


def stored_letters(db, ctx, since, star):
    if not present(db):
        return []
    win = MailLetter.created_at >= since
    sids = _ids(star, "m")
    if sids:
        win = or_(win, MailLetter.id.in_(sids))
    rows = db.execute(select(MailLetter, User.full_name).outerjoin(User, User.id == MailLetter.author_id)
                      .where(MailLetter.user_id == ctx.user.id,
                             or_(MailLetter.role.is_(None), MailLetter.role == ctx.role), win)
                      .order_by(MailLetter.id.desc()).limit(300)).all()
    out = []
    for m, name in rows:
        if m.kind == "broadcast":
            author = ADMIN_SIGN if ctx.role in D.FIELD_ROLES or not name else name
            out.append(_letter(f"m{m.id}", m.kind, m.important, m.title, m.created_at, comment=m.body, author=author))
        else:
            out.append(_letter(f"m{m.id}", m.kind, m.important, m.title, m.created_at, stats=m.stats or []))
    return out


ROLE_SOURCES = {
    D.SURVEYOR: (surveyor_letters,),
    D.FIELD_MANAGER: (field_manager_letters,),
    D.QC_OPERATOR: (operator_letters,),
    D.QC_MANAGER: (),
    D.ADMIN: (admin_letters,),
    D.COORDINATOR: (),
    D.HEAD_OF_SERVICE: (),
}


def letters(db, ctx, now=None) -> list:
    """აქტიური როლის ყველა წერილი (ფანჯარა 30 დღე + ★), უახლესი პირველი; unread / starred — prefs-იდან."""
    now = now or now_local()
    since = since_of(now)
    st = state(ctx.user)
    out = []
    for fn in ROLE_SOURCES.get(ctx.role, ()):
        out += fn(db, ctx, since, st["star"])
    out += stored_letters(db, ctx, since, st["star"])
    for x in out:
        x["starred"] = x["id"] in st["star"]
        x["unread"] = is_unread(st, x)
    out = [x for x in out if x["at"] is not None and (x["at"] >= since or x["starred"])]
    out.sort(key=lambda x: (x["at"], x["id"]), reverse=True)
    return out


def folder(items, name):
    if name == "important":
        return [x for x in items if x["important"]]
    if name == "unread":
        return [x for x in items if x["unread"]]
    if name == "starred":
        return [x for x in items if x["starred"]]
    return list(items)


def counts(items) -> dict:
    return {f: len(folder(items, f)) for f in FOLDERS}


# ── წაკითხული / ★ (users.prefs) ──────────────────────────────────────────────────────────────────────
def _iso(v):
    return v.isoformat(timespec="seconds") if isinstance(v, dt.datetime) else v


def _parse(v):
    try:
        return dt.datetime.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def state(user) -> dict:
    m = ((user.prefs or {}) if isinstance(user.prefs, dict) else {}).get("mail") or {}
    d = lambda k: dict(m.get(k) or {}) if isinstance(m.get(k), dict) else {}   # noqa: E731
    return {"read": d("read"), "unread": d("unread"), "star": d("star"), "all": _parse(m.get("all"))}


def is_unread(st, x) -> bool:
    if x["id"] in st["unread"]:
        return True
    if x["id"] in st["read"]:
        return False
    return st["all"] is None or x["at"] > st["all"]


def _write(db, ctx, change):
    """users-ის მწკრივის საკეტი → ახალი dict → ჩაწერა. View As — არა (route-იც ბლოკავს)."""
    if ctx.viewer is not None:
        raise PermissionError("view-as")
    u = db.execute(select(User).where(User.id == ctx.user.id).with_for_update()
                   .execution_options(populate_existing=True)).scalar_one()
    prefs = dict(u.prefs) if isinstance(u.prefs, dict) else {}
    st = state(u)
    change(st)
    cut = now_local() - dt.timedelta(days=WINDOW_DAYS + 1)
    keep = lambda dd: {k: v for k, v in dd.items() if (_parse(v) or cut) >= cut}   # noqa: E731
    prefs["mail"] = {"read": keep(st["read"]), "unread": keep(st["unread"]), "star": dict(st["star"]),
                     "all": st["all"].isoformat() if st["all"] else None}   # მიკროწამებით (იმავე წამის წერილი)
    u.prefs = prefs                              # ახალი dict — JSON-ის ცვლილება ყოველთვის ჩანს
    invalidate(ctx.user.id)


def mark(db, ctx, letter_id, op) -> bool:
    """op: read | unread | star | unstar. წერილი უნდა ეკუთვნოდეს ამ როლს (ნებისმიერი id prefs-ში არ იწერება)."""
    if op not in ("read", "unread", "star", "unstar"):
        return False
    x = next((x for x in letters(db, ctx) if x["id"] == letter_id), None)
    if x is None:
        return False
    at = _iso(x["at"])

    def change(st):
        if op == "read":
            st["unread"].pop(letter_id, None)
            st["read"][letter_id] = at
        elif op == "unread":
            st["read"].pop(letter_id, None)
            st["unread"][letter_id] = at
        elif op == "star":
            st["star"][letter_id] = at
        else:
            st["star"].pop(letter_id, None)
    _write(db, ctx, change)
    return True


def read_all(db, ctx):
    def change(st):
        st["all"], st["read"], st["unread"] = now_local(), {}, {}
    _write(db, ctx, change)


# ── badge (ყოველ გვერდზე) ────────────────────────────────────────────────────────────────────────────
_badge: dict = {}
_badge_lock = threading.Lock()


def invalidate(user_id=None):
    with _badge_lock:
        if user_id is None:
            _badge.clear()
        else:
            for k in [k for k in _badge if k[0] == user_id]:
                _badge.pop(k, None)


def visibility_gen(db) -> int:
    """FIX2 P2-5 / FIX3: ხილვადობის თაობა — ბაზიდან, ყველა worker-ისთვის ერთი: settings[item_revert.GEN_KEY], რომელსაც
    ყოველი დაბრუნება (დამალვა ან დამალულის აღდგენა) საკუთარ ტრანზაქციაში, მწკრივის საკეტით ზრდის — commit-ების რიგით
    (max(item_reverts.id) commit-ის რიგს ვერ ასახავდა). მნიშვნელობა ყოველთვის **სიის გამოთვლამდე** იკითხება."""
    from . import item_revert as R
    return R.visibility_gen(db)


def badge(db, ctx) -> dict:
    """ქეში TTL-ით, ოღონდ მხოლოდ იმავე ხილვადობის თაობაზე (FIX2 P2-5: დაბრუნების შემდეგ ძველი რიცხვი არ ბრუნდება)."""
    key = (ctx.user.id, ctx.role, scope.manager_id(ctx.user))
    t = time.monotonic()
    gen = visibility_gen(db)
    with _badge_lock:
        hit = _badge.get(key)
    if hit is not None and t - hit[0] < BADGE_TTL and hit[1] == gen:
        return hit[2]
    items = letters(db, ctx)
    out = {"std_unread": sum(1 for x in items if x["unread"] and not x["important"]),
           "imp_unread": sum(1 for x in items if x["unread"] and x["important"])}
    with _badge_lock:
        _badge[key] = (t, gen, out)
    return out


# ── სტატისტიკის წერილები ────────────────────────────────────────────────────────────────────────────
_done: set = set()
_slot_lock = threading.Lock()


def due_stamp(now_tb, hours) -> str:
    """ბოლო დრო ≤ now (თბილისი): „YYYY-MM-DDTHH“."""
    today = [h for h in hours if h <= now_tb.hour]
    if today:
        d, h = now_tb.date(), max(today)
    else:
        d, h = now_tb.date() - dt.timedelta(days=1), max(hours)
    return f"{d.isoformat()}T{h:02d}"


def _active_with_role(db, role):
    return db.scalars(select(User).join(UserRole, UserRole.user_id == User.id)
                      .where(UserRole.role == role, User.active.is_(True)).order_by(User.id)).all()


def _sum(cond):
    return func.coalesce(func.sum(case((cond, 1), else_=0)), 0)


def fm_stats(db, user) -> list:
    """დ) საველე მენეჯერს: ის, რასაც ველის სია აჩვენებს (routes.field) — სპორადული. „პასუხგაუცემელი“ = ჩანართის
    „სპორადული“ პირობა (awaiting_field); „დასავიზებელი“ = SECTIONS["visa"] + პასუხისმგებელი. გუნდი (ლუკა, 11:10Z) —
    ოქმის შემდგენის (protocol_creator_id) მიმდინარე აქტიური გუნდი, scope._team_members-ის თარიღის წესით."""
    from ..routes.field import SECTIONS
    from ..security import Ctx
    ctx = Ctx(user, D.FIELD_MANAGER)
    own = scope.item_filter(ctx) & scope.field_visible() & (QcItem.state != D.ARCHIVED) & (QcItem.kind == D.SPORADIC)
    primary = QcItem.field_manager_id == scope.manager_id(user)
    unans = QcItem.state == D.AWAITING_FIELD
    visa = SECTIONS["visa"] & primary
    rows = db.execute(select(QcItem.id, unans, visa).where(own, or_(unans, visa))).all()
    tot = [sum(1 for r in rows if r[1]), sum(1 for r in rows if r[2])]
    ids = [r[0] for r in rows]
    team_of = _teams_of_items(db, ids)
    by = {}
    for iid, a, b in rows:
        t = team_of.get(iid, "გუნდის გარეშე")
        cur = by.setdefault(t, [0, 0])
        cur[0] += 1 if a else 0
        cur[1] += 1 if b else 0
    trows = [[t, v[0], v[1]] for t, v in sorted(by.items(), key=lambda kv: (kv[0] == "გუნდის გარეშე", kv[0]))]
    return [{"caption": "სულ", "cols": ["", "პასუხგაუცემელი", "დასავიზებელი"], "rows": [["სულ", *tot]], "total": None},
            {"caption": "გუნდების მიხედვით", "cols": ["გუნდი", "პასუხგაუცემელი", "დასავიზებელი"], "rows": trows,
             "total": ["სულ", *tot] if trows else None}]


def _member_now(today=None):
    """მოქმედი წევრობა დღევანდელი თარიღით + აქტიური გუნდი — scope._team_members-ის წესი (valid_from ≤ დღეს ≤ valid_to,
    NULL — შეზღუდვის გარეშე). მოთხოვნას Team-ის join უნდა ჰქონდეს."""
    today = today or dt.date.today()
    return (Team.active.is_(True),
            or_(TeamMember.valid_from.is_(None), TeamMember.valid_from <= today),
            or_(TeamMember.valid_to.is_(None), TeamMember.valid_to >= today))


def _teams_of_items(db, ids) -> dict:
    """ოქმი → შემდგენის (protocol_creator_id) გუნდის სახელი: აქტიური გუნდი, წევრობა დღევანდელი თარიღით (valid_from ≤ დღეს
    ≤ valid_to, NULL — შეზღუდვის გარეშე) — როგორც scope._team_members. რამდენიმე → პირველი სახელით; არცერთი → არ არის."""
    if not ids:
        return {}
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        q = (select(QcItem.id, func.min(Team.name))
             .join(TeamMember, TeamMember.user_id == QcItem.protocol_creator_id)
             .join(Team, Team.id == TeamMember.team_id)
             .where(QcItem.id.in_(chunk), *_member_now())
             .group_by(QcItem.id))
        out.update(dict(db.execute(q).all()))
    return out


def qcm_stats(db) -> list:
    """ე) QC მენეჯერს / ადმინს — სპორადული: საველე მენეჯერზე (ველის სიების პირობები) და QC ოპერატორზე (routes.qc.TABS:
    „გასავლელი“ = todo, „პასუხი მოვიდა — ჯერ არ გაუვლია“ = returned)."""
    from ..routes.field import SECTIONS
    from ..routes.qc import TABS
    base = (QcItem.kind == D.SPORADIC) & (QcItem.state != D.ARCHIVED)
    fvis = scope.field_visible()
    unans, visa = fvis & (QcItem.state == D.AWAITING_FIELD), fvis & SECTIONS["visa"]
    fm = db.execute(select(User.full_name, _sum(unans), _sum(visa)).join(User, User.id == QcItem.field_manager_id)
                    .where(base, or_(unans, visa)).group_by(User.id, User.full_name).order_by(User.full_name)).all()
    todo, ret = TABS["todo"][1](), TABS["returned"][1]()
    op = db.execute(select(User.full_name, _sum(todo), _sum(ret)).join(User, User.id == QcItem.operator_id)
                    .where(base, or_(todo, ret)).group_by(User.id, User.full_name).order_by(User.full_name)).all()
    fm_rows = [[n, int(a), int(b)] for n, a, b in fm]
    op_rows = [[n, int(a), int(b)] for n, a, b in op]
    tot = lambda rows: ["სულ", sum(r[1] for r in rows), sum(r[2] for r in rows)] if rows else None   # noqa: E731
    return [{"caption": "საველე მენეჯერები", "cols": ["საველე მენეჯერი", "პასუხგაუცემელი", "დასავიზებელი"],
             "rows": fm_rows, "total": tot(fm_rows)},
            {"caption": "QC ოპერატორები", "cols": ["ოპერატორი", "გასავლელი", "პასუხი მოვიდა — ჯერ არ გაუვლია"],
             "rows": op_rows, "total": tot(op_rows)}]


def _insert(db, row) -> bool:
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
        return True
    except IntegrityError:                         # სხვა პროცესმა უკვე შექმნა (user_id, slot) — ზუსტად ერთხელ
        return False


def ensure_slots(db, now_tb=None) -> int:
    """ბოლო ვადიანი დროის წერილები ყველა ადრესატს (თუ ჯერ არ არის). აბრუნებს შექმნილის რაოდენობას. commit — აქ."""
    if not ENABLED:
        return 0
    now_tb = now_tb or dt.datetime.now(TBILISI)
    plan = (("fm_stats", FM_SLOTS, ((D.FIELD_MANAGER, True),)),
            ("qcm_stats", QCM_SLOTS, ((D.QC_MANAGER, True), (D.ADMIN, False))))
    todo = [(k, hrs, roles, due_stamp(now_tb, hrs)) for k, hrs, roles in plan]
    todo = [t for t in todo if (t[0], t[3]) not in _done]
    if not todo or not present(db):
        return 0
    made = 0
    with _slot_lock:
        for kind, hrs, roles, stamp in todo:
            shared = None
            for role, important in roles:
                slot = f"{kind}:{role}:{stamp}"
                have = set(db.scalars(select(MailLetter.user_id).where(MailLetter.slot == slot)))
                for u in _active_with_role(db, role):
                    if u.id in have:
                        continue
                    if kind == "fm_stats":
                        stats = fm_stats(db, u)
                    else:
                        shared = shared if shared is not None else qcm_stats(db)
                        stats = shared
                    title = f"სპორადულების სტატისტიკა — {stamp[-2:]}:00"
                    if _insert(db, MailLetter(user_id=u.id, role=role, kind=kind, important=important, title=title,
                                              stats=stats, slot=slot, created_at=now_local())):
                        made += 1
            db.commit()
            _done.add((kind, stamp))
    if made:
        invalidate()
    return made


# ── ადმინის შეტყობინება ──────────────────────────────────────────────────────────────────────────────
def _int_list(vals):
    out = []
    for v in vals or []:
        s = str(v).strip()
        if s.isascii() and s.isdigit():
            out.append(int(s))
    return out


def recipients(db, audience, roles=(), teams=(), users=()) -> list:
    active = User.active.is_(True)
    if audience == "all":
        return list(db.scalars(select(User.id).where(active).order_by(User.id)))
    ids = set()
    roles = [r for r in roles or [] if r in MAIL_ROLES]
    if roles:
        ids |= set(db.scalars(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                              .where(UserRole.role.in_(roles), active)))
    tids = _int_list(teams)
    if tids:
        # FIX2 P2-3: გუნდის წევრები — მოქმედი წევრობა დღევანდელი თარიღით, მხოლოდ აქტიურ გუნდში (scope._team_members);
        # გუნდის მენეჯერი — მხოლოდ აქტიური გუნდისა
        ids |= set(db.scalars(select(TeamMember.user_id).join(Team, Team.id == TeamMember.team_id)
                              .join(User, User.id == TeamMember.user_id)
                              .where(TeamMember.team_id.in_(tids), *_member_now(), active)))
        ids |= {m for m in db.scalars(select(Team.manager_id).join(User, User.id == Team.manager_id)
                                      .where(Team.id.in_(tids), Team.active.is_(True), active)) if m}
    uids = _int_list(users)
    if uids:
        ids |= set(db.scalars(select(User.id).where(User.id.in_(uids), active)))
    return sorted(ids)


def broadcast(db, ctx, title, text, audience, roles=(), teams=(), users=()) -> int:
    """ADMIN: ერთი წერილი თითო ადრესატს (mail_letters, broadcast, მნიშვნელოვანი). route — commit."""
    if ctx.role != D.ADMIN or ctx.viewer is not None:
        raise MailError("შეტყობინების გაგზავნა მხოლოდ ადმინს შეუძლია.")
    if not present(db):
        raise MailError("შეტყობინებების ცხრილი ჯერ არ არის შექმნილი (migration).")
    title, text = (title or "").strip(), (text or "").strip()
    if not title or not text:
        raise MailError("შეავსეთ სათაური და ტექსტი.")
    if len(title) > TITLE_MAX or len(text) > TEXT_MAX:
        raise MailError(f"სათაური — მაქსიმუმ {TITLE_MAX}, ტექსტი — მაქსიმუმ {TEXT_MAX} სიმბოლო.")
    if audience not in ("all", "selected"):
        raise MailError("აირჩიეთ ადრესატები.")
    ids = recipients(db, audience, roles, teams, users)
    if not ids:
        raise MailError("აირჩიეთ ერთი ადრესატი მაინც.")
    batch, now = str(uuid.uuid4()), now_local()
    db.add_all(MailLetter(user_id=i, role=None, kind="broadcast", important=True, title=title, body=text,
                          author_id=ctx.user.id, batch=batch, created_at=now) for i in ids)
    db.add(AuditLog(actor_id=ctx.user.id, action="mail_broadcast", entity="mail", entity_id=None,
                    detail={"batch": batch, "recipients": len(ids), "audience": audience,
                            "roles": [r for r in roles or [] if r in MAIL_ROLES], "teams": _int_list(teams),
                            "users": len(_int_list(users)), "title": title}))
    db.flush()
    invalidate()
    return len(ids)


def compose_context(db) -> dict:
    labels = D.ROLE_LABELS
    teams = db.execute(select(Team.id, Team.name).where(Team.active.is_(True)).order_by(Team.name)).all()
    users = db.execute(select(User.id, User.full_name).where(User.active.is_(True)).order_by(User.full_name)).all()
    roles_of = {}
    for uid, r in db.execute(select(UserRole.user_id, UserRole.role)):
        roles_of.setdefault(uid, []).append(labels.get(r, r))
    return {"roles": [(r, labels.get(r, r)) for r in MAIL_ROLES], "teams": [(i, n) for i, n in teams],
            "users": [(i, n, ", ".join(sorted(roles_of.get(i, [])))) for i, n in users]}


# ── ფონური ნაკადი (stats_snapshots-ის lifespan-თან ერთად) ────────────────────────────────────────────
def tick(session_factory) -> int:
    if not ENABLED:
        return 0
    db = session_factory()
    try:
        return ensure_slots(db)
    except Exception:                                # noqa: BLE001 — ფონური; შემდეგ მოთხოვნაზე lazy fallback
        log.exception("mail.ensure_slots failed")
        db.rollback()
        return 0
    finally:
        db.close()
