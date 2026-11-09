# -*- coding: utf-8 -*-
"""„შენიშვნები და იდეები“ — მომხმარებლის უკუკავშირი პლატფორმაზე, სურვილისამებრ კონკრეტულ ოქმთან დაკავშირებით.

🔐 წვდომა მხოლოდ სერვერზე წყდება (`visible_q`, `can_see`, `can_set_status`):
   ამზომველი / QC ოპერატორი — საკუთარი · საველე მენეჯერი — საკუთარი + მისი აქტიური გუნდის წევრების ·
   QC მენეჯერი / ადმინი — ყველა. დაკავშირებული ოქმი ჩანს მხოლოდ მას, ვისაც ოქმის ნახვა თავად შეუძლია
   (`scope.can_view`) — შენიშვნის ნახვის უფლება ოქმზე წვდომას არ იძლევა.
🔐 შენიშვნა ოქმს არ ცვლის (არც სტატუსს, არც QC/Pre-QC შედეგს). ავტორის ტექსტი არ იცვლება.
"""
import datetime as dt

from sqlalchemy import or_, select

from .. import domain as D
from .. import scope
from ..models import FeedbackNote, QcItem

SECTIONS = {"preqc": "Pre-QC", "qc": "ხარისხის კონტროლი", "stats": "სტატისტიკა",
            "workflow": "სამუშაო პროცესი", "other": "სხვა"}
KINDS = {"bug": "შეცდომა", "wrong_check": "არასწორი ხარვეზი / შემოწმების ლოგიკა",
         "idea": "გაუმჯობესების იდეა", "other": "სხვა"}
STATUSES = {"new": "ახალი", "in_review": "განხილვაშია", "done": "გათვალისწინებულია", "declined": "არ მიიღება"}
WRITERS = (D.SURVEYOR, D.QC_OPERATOR, D.FIELD_MANAGER, D.QC_MANAGER, D.ADMIN)
ALL_VIEW = (D.QC_MANAGER, D.ADMIN)
TEXT_MAX = 4000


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


def search_items(db, ctx, q: str, limit: int = 8):
    """ოქმის ძებნა ნომრით ან საკადასტრო კოდით — მხოლოდ ხელმისაწვდომ ოქმებში."""
    q = "".join((q or "").split())[:64]
    if len(q) < 3 or not any(ch.isdigit() for ch in q):
        return []
    stmt = scope.items_query(ctx).where(or_(QcItem.protocol_number.like(f"{q}%"), QcItem.cadcode.like(f"{q}%")))
    return [{"id": it.id, "protocol": it.protocol_number, "cadcode": it.cadcode}
            for it in db.scalars(stmt.order_by(QcItem.id.desc()).limit(limit))]


def create(db, ctx, section, kind, text, item_id=None) -> FeedbackNote:
    if not can_use(ctx):
        raise PermissionError("შენიშვნის დატოვება ამ როლით შეუძლებელია.")
    text = (text or "").strip()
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
    note = FeedbackNote(author_id=ctx.user.id, author_role=ctx.role, section=section, kind=kind, text=text,
                        item_id=item.id if item else None, status="new")
    db.add(note)
    return note


def set_status(db, ctx, note, status) -> None:
    if status not in STATUSES:
        raise ValueError("უცნობი სტატუსი.")
    if not can_set_status(db, ctx, note):
        raise PermissionError("სტატუსის შეცვლა თქვენ არ შეგიძლიათ.")
    note.status, note.status_by_id, note.status_at = status, ctx.user.id, dt.datetime.now()


def listing(db, ctx, f: dict, limit: int = 200):
    q = visible_q(ctx)
    for key, col, allowed in (("status", FeedbackNote.status, STATUSES), ("section", FeedbackNote.section, SECTIONS),
                              ("kind", FeedbackNote.kind, KINDS)):
        if f.get(key) in allowed:
            q = q.where(col == f[key])
    if f.get("mine"):
        q = q.where(FeedbackNote.author_id == ctx.user.id)
    notes = db.scalars(q.order_by(FeedbackNote.id.desc()).limit(limit)).all()
    out = []
    for n in notes:
        it = n.item if n.item_id else None
        out.append({"note": n, "item_ok": bool(it and scope.can_view(ctx, it)), "item_linked": n.item_id is not None,
                    "can_status": can_set_status(db, ctx, n)})
    return out
