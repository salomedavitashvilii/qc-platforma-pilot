# -*- coding: utf-8 -*-
"""„შენიშვნები და იდეები“ — კონტექსტური უკუკავშირი: ოქმი (QC) ან Pre-QC ვალიდაცია + კონკრეტული წესები.

🔐 წვდომა მხოლოდ სერვერზე წყდება (`visible_q`, `can_see`, `can_set_status`):
   ამზომველი / QC ოპერატორი — საკუთარი · საველე მენეჯერი — საკუთარი + მისი აქტიური გუნდის წევრების ·
   QC მენეჯერი / ადმინი — ყველა. დაკავშირებული ოქმი / ვალიდაცია ჩანს მხოლოდ მას, ვისაც ის თავად უჩანს.
🔐 Pre-QC კონტექსტი ველის როლებს იხსნება **მხოლოდ** სანდო იდენტიფიკაციით (QCP_PREQC_FIELD_VISIBLE=1 **და**
   QCP_PREQC_REQUIRE_SURVEYOR=1) — ოქმის ნომრით / სახელით ძველი დამთხვევა აქ არასოდეს გამოიყენება.
🔐 შენიშვნა ოქმს / Pre-QC შედეგს არ ცვლის. ავტორის ტექსტი არ იცვლება.
"""
import datetime as dt

from sqlalchemy import or_, select

from .. import domain as D
from .. import scope
from ..models import FeedbackNote, FeedbackNoteContext, PreqcValidation, QcItem
from . import preqc_ingest

SECTIONS = {"preqc": "Pre-QC", "qc": "ხარისხის კონტროლი", "stats": "სტატისტიკა",
            "workflow": "სამუშაო პროცესი", "other": "სხვა"}
KINDS = {"bug": "შეცდომა", "wrong_check": "არ ვეთანხმები შედეგს",
         "idea": "გაუმჯობესების იდეა", "other": "სხვა"}
INTENTS = {"disagree": "არ ვეთანხმები შედეგს", "idea": "გაუმჯობესების იდეა", "clarify": "განმარტება მჭირდება"}
INTENT_KIND = {"disagree": "wrong_check", "idea": "idea", "clarify": "other"}    # feedback_notes.kind (CHECK) უცვლელია
STATUSES = {"new": "ახალი", "in_review": "განხილვაშია", "done": "გათვალისწინებულია", "declined": "არ მიიღება"}
WRITERS = tuple(D.ROLES)                 # ზოგადი გვერდი — ყველა ავტორიზებული როლი (თითო — საკუთარი შენიშვნები)
ALL_VIEW = (D.QC_MANAGER, D.ADMIN)       # ყველა შენიშვნა (არსებული წესი; სტატუსის უფლებაც უცვლელია)
TEXT_MAX = 4000
RULES_MAX = 20


def can_use(ctx) -> bool:
    return ctx.role in WRITERS


def visible_q(ctx):
    """შენიშვნები, რომლებიც აქტიურ როლს უჩანს (SELECT)."""
    q = select(FeedbackNote)
    if ctx.role in ALL_VIEW:
        return q
    if ctx.role == D.FIELD_MANAGER:
        return q.where(or_(FeedbackNote.author_id == ctx.user.id,
                           FeedbackNote.author_id.in_(scope._team_members(ctx.user.id))))
    return q.where(FeedbackNote.author_id == ctx.user.id)


def can_see(db, ctx, note) -> bool:
    return note is not None and db.scalar(visible_q(ctx).where(FeedbackNote.id == note.id)) is not None


def can_set_status(db, ctx, note) -> bool:
    """QC მენეჯერი / ადმინი — ყველაზე; საველე მენეჯერი — გუნდის წევრის შენიშვნაზე (საკუთარზე არა)."""
    if ctx.role in ALL_VIEW:
        return True
    return ctx.role == D.FIELD_MANAGER and note.author_id != ctx.user.id and can_see(db, ctx, note)


def item_for(db, ctx, item_id):
    """ოქმი მხოლოდ მაშინ, თუ აქტიურ როლს მისი ნახვა თავად შეუძლია (სხვა შემთხვევაში None)."""
    try:
        it = db.get(QcItem, int(item_id)) if item_id not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return it if it is not None and scope.can_view(ctx, it) else None


PAGE = 10                                # კონტექსტის სიები — ბოლო 10, „მეტის ნახვა“ სერვერიდან


def _page(offset):
    try:
        return max(0, min(int(offset or 0), 10_000))
    except (TypeError, ValueError):
        return 0


def search_items(db, ctx, q: str = "", offset=0, limit: int = PAGE) -> dict:
    """ხელმისაწვდომი QC ოქმები (scope.items_query — არსებული წვდომა), უახლესი ზემოთ. ცარიელი q → ბოლო ოქმები;
    q → ძებნა ოქმის ნომრით ან საკადასტრო კოდით მთელ ხელმისაწვდომ ნაკრებზე."""
    q = "".join((q or "").split())[:64]
    stmt = scope.items_query(ctx)
    if q:
        stmt = stmt.where(or_(QcItem.protocol_number.like(f"{q}%"), QcItem.cadcode.like(f"{q}%")))
    off = _page(offset)
    rows = db.scalars(stmt.order_by(QcItem.id.desc()).offset(off).limit(limit + 1)).all()
    return {"items": [{"id": it.id, "protocol": it.protocol_number, "cadcode": it.cadcode,
                       "state": D.STATE_LABELS.get(it.state, it.state)} for it in rows[:limit]],
            "more": len(rows) > limit, "next": off + limit}


# ── Pre-QC კონტექსტი ─────────────────────────────────────────────────────
def preqc_allowed(ctx) -> bool:
    """Admin — ყოველთვის; ველის როლები — მხოლოდ ჩართული ხილვადობით და მკაცრი (სანდო) იდენტიფიკაციით."""
    if ctx.role == D.ADMIN:
        return True
    return (ctx.role in (D.SURVEYOR, D.FIELD_MANAGER) and preqc_ingest.PREQC_FIELD_VISIBLE
            and preqc_ingest.PREQC_REQUIRE_SURVEYOR)


def _validation(db, ctx, vid):
    """🔐 საველე ხედი: დამალული (REVIEW / უარყოფილი / გათიშული) ხარვეზი payload-ში აღარ არის (preqc_review)."""
    if not vid or not preqc_allowed(ctx):
        return None
    from . import preqc_review
    return preqc_review.one_for_ctx(db, ctx, db.scalar(
        preqc_ingest.visible_validations(ctx).where(PreqcValidation.validation_id == str(vid)[:45])))


def preqc_list(db, ctx, q: str = "", status: str = "", offset=0, limit: int = PAGE) -> dict:
    """ბოლო 10 ხელმისაწვდომი ვალიდაცია (უახლესი ზემოთ); ძებნა/სტატუსი — სერვერზე, მთელ ნებადართულ ნაკრებზე."""
    if not preqc_allowed(ctx):
        return {"items": [], "more": False, "next": 0}
    stmt = preqc_ingest.visible_validations(ctx).order_by(PreqcValidation.checked_at.desc(),
                                                          PreqcValidation.validation_id.desc())
    q = "".join((q or "").split())[:12]
    if q.isdigit():
        stmt = stmt.where(preqc_ingest.payload_protocol().like(f"{q}%"))
    from . import preqc_review
    off = _page(offset)
    if status in ("pass", "warn", "review", "fail"):
        # სტატუსი საველე ხედით (ხილული ხარვეზებით) — ფილტრი Python-ში, არა შენახულ სტატუსზე
        rows = [v for v in preqc_review.for_ctx(db, ctx, db.scalars(stmt).all())
                if v.payload["result"]["status"] == status][off:off + limit + 1]
    else:
        rows = preqc_review.for_ctx(db, ctx, db.scalars(stmt.offset(off).limit(limit + 1)).all())
    out = []
    for v in rows[:limit]:
        r = v.payload.get("result") or {}
        out.append({"id": v.validation_id, "protocol": v.payload["protocol"]["protocol_number"],
                    "checked_at": v.checked_at.strftime("%d.%m.%Y %H:%M"), "status": r.get("status"),
                    "score": r.get("score"), "counts": r.get("counts") or {}})
    return {"items": out, "more": len(rows) > limit, "next": off + limit}


def preqc_detail(db, ctx, vid):
    v = _validation(db, ctx, vid)
    if v is None:
        return None
    r = v.payload.get("result") or {}
    rules = [{"code": f.get("code"), "severity": f.get("severity"), "official_code": f.get("official_code"),
              "title": f.get("official_title") or f.get("code"), "critical": bool(f.get("critical")),
              "advisory": bool(f.get("advisory"))} for f in (v.payload.get("findings") or []) if f.get("code")]
    return {"id": v.validation_id, "protocol": v.payload["protocol"]["protocol_number"],
            "checked_at": v.checked_at.strftime("%d.%m.%Y %H:%M"), "status": r.get("status"), "score": r.get("score"),
            "counts": r.get("counts") or {}, "rules": rules}


# ── შექმნა / სტატუსი / სია ───────────────────────────────────────────────
def create(db, ctx, section, kind, text, item_id=None, intent=None, validation_id=None, rules=()) -> FeedbackNote:
    if not can_use(ctx):
        raise PermissionError("შენიშვნის დატოვება ამ როლით შეუძლებელია.")
    text = (text or "").strip()
    if intent:
        if intent not in INTENTS:
            raise ValueError("აირჩიეთ შენიშვნის ტიპი.")
        kind = INTENT_KIND[intent]
    if section not in SECTIONS or kind not in KINDS:
        raise ValueError("აირჩიეთ სექცია და ტიპი.")
    if not text:
        raise ValueError("დაწერეთ შენიშვნა.")
    if len(text) > TEXT_MAX:
        raise ValueError(f"შენიშვნა {TEXT_MAX} სიმბოლოზე გრძელია.")
    item = None
    if item_id not in (None, ""):
        item = item_for(db, ctx, item_id)
        if item is None:
            raise ValueError("ოქმი ვერ მოიძებნა ან მასზე წვდომა არ გაქვთ.")
    rules = [str(r)[:64] for r in (rules or []) if str(r).strip()]
    v = None
    if validation_id:
        v = _validation(db, ctx, validation_id)
        if v is None:
            raise ValueError("Pre-QC შემოწმება ვერ მოიძებნა ან მასზე წვდომა არ გაქვთ.")
        codes = {f.get("code") for f in (v.payload.get("findings") or [])}
        if len(rules) > RULES_MAX or not set(rules) <= codes:
            raise ValueError("მონიშნული წესი ამ შემოწმებაში არ არის.")
    elif rules:
        raise ValueError("წესის მოსანიშნად ჯერ აირჩიეთ Pre-QC შემოწმება.")
    note = FeedbackNote(author_id=ctx.user.id, author_role=ctx.role, section=section, kind=kind, text=text,
                        item_id=item.id if item else None, status="new")
    db.add(note)
    if intent or v is not None:
        db.flush()
        db.add(FeedbackNoteContext(note_id=note.id, intent=intent or None,
                                   validation_id=v.validation_id if v else None, rules=sorted(set(rules)) or None))
    return note


def set_status(db, ctx, note, status) -> None:
    if status not in STATUSES:
        raise ValueError("უცნობი სტატუსი.")
    if not can_set_status(db, ctx, note):
        raise PermissionError("სტატუსის შეცვლა თქვენ არ შეგიძლიათ.")
    note.status, note.status_by_id, note.status_at = status, ctx.user.id, dt.datetime.now()


def filter_options(db, ctx) -> dict:
    """ავტორები — მხოლოდ ხილვადი შენიშვნებიდან; სამენეჯეროები (აქტიური გუნდის მენეჯერები) — მხოლოდ ყველას მნახველს."""
    from ..models import Team, User
    if ctx.role not in (*ALL_VIEW, D.FIELD_MANAGER):
        return {"authors": [], "teams": []}
    vis = visible_q(ctx).with_only_columns(FeedbackNote.author_id).distinct()
    authors = db.execute(select(User.id, User.full_name).where(User.id.in_(vis)).order_by(User.full_name)).all()
    teams = db.execute(select(User.id, User.full_name).join(Team, Team.manager_id == User.id)
                       .where(Team.active.is_(True)).distinct().order_by(User.full_name)).all() \
        if ctx.role in ALL_VIEW else []
    return {"authors": authors, "teams": teams}


def _visible_rules(c, v) -> list:
    """🔐 შენიშვნის წესის კოდები — მხოლოდ ის, რაც ამ მომხმარებლის ხედში (Pre-QC REVIEW-ის ფილტრის შემდეგ) ამ ვალიდაციაში
    ჩანს. შემდეგ დამალული (უარყოფილი / გათიშული / განსახილველი) ხარვეზის კოდი შენიშვნის კონტექსტით არ ჩანს."""
    if not c or not c.rules or v is None:
        return []
    codes = {f.get("code") for f in (v.payload.get("findings") or [])}
    return [r for r in c.rules if r in codes]


def listing(db, ctx, f: dict, limit: int = 200):
    q = visible_q(ctx)
    for key, col, allowed in (("status", FeedbackNote.status, STATUSES), ("section", FeedbackNote.section, SECTIONS),
                              ("kind", FeedbackNote.kind, KINDS)):
        if f.get(key) in allowed:
            q = q.where(col == f[key])
    if f.get("mine"):
        q = q.where(FeedbackNote.author_id == ctx.user.id)
    # ავტორი / სამენეჯერო — მხოლოდ ხილვადის შიგნით (visible_q უკვე ზღუდავს; ფილტრი უფლებას ვერ აფართოებს)
    if str(f.get("author", "")).isdigit():
        q = q.where(FeedbackNote.author_id == int(f["author"]))
    if str(f.get("team", "")).isdigit() and ctx.role in ALL_VIEW:
        mid = int(f["team"])
        q = q.where(or_(FeedbackNote.author_id == mid, FeedbackNote.author_id.in_(scope._team_members(mid))))
    notes = db.scalars(q.order_by(FeedbackNote.id.desc()).limit(limit)).all()
    ctxs = {c.note_id: c for c in db.scalars(select(FeedbackNoteContext).where(
        FeedbackNoteContext.note_id.in_([n.id for n in notes])))} if notes else {}
    out = []
    for n in notes:
        it = n.item if n.item_id else None
        c = ctxs.get(n.id)
        v = _validation(db, ctx, c.validation_id) if c and c.validation_id else None
        out.append({"note": n, "item_ok": bool(it and scope.can_view(ctx, it)), "item_linked": n.item_id is not None,
                    "can_status": can_set_status(db, ctx, n),
                    "type_label": INTENTS[c.intent] if c and c.intent else KINDS.get(n.kind, n.kind),
                    "preqc_linked": bool(c and c.validation_id), "preqc_ok": v is not None,
                    "preqc_protocol": v.payload["protocol"]["protocol_number"] if v else None,
                    "preqc_id": c.validation_id if v else None, "rules": _visible_rules(c, v)})
    return out
