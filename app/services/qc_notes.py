# -*- coding: utf-8 -*-
"""QC ოპერატორის „ბოლო შენიშვნები“ — საკუთარი გაგზავნილი უარყოფითი / რეკომენდაციის ტექსტები, სწრაფი კოპირებისთვის.

წყარო: `qc_events` (action = "sent") — გაგზავნის მომენტის ტექსტი (`comment`) და ვერდიქტი (`data.verdict`);
მოგვიანებით რედაქტირება ამ ჩანაწერს არ ცვლის. 🔐 მხოლოდ ავტორიზებული ოპერატორის საკუთარი ჩანაწერები და მხოლოდ
იმ ოქმებიდან, რომლებიც მას ახლაც ეკუთვნის (`scope.item_filter`). გვერდზე მიდის მხოლოდ ტექსტი და ვერდიქტი —
ოქმის ნომერი, საკადასტრო კოდი და პირები არა. ბაზაში არაფერი იწერება.
"""
from sqlalchemy import select

from .. import domain as D
from .. import scope
from ..models import QcEvent, QcItem

LIMIT = 5
SCAN = 60                     # ერთნაირი ტექსტი ერთხელ ჩანს — ამიტომ ცოტა მეტს ვკითხულობთ
VERDICTS = (D.NEGATIVE, D.RECOMMENDATION)


def recent_notes(db, ctx, exclude_item_id=None, limit=LIMIT) -> list[dict]:
    """[{"text", "verdict"}] — უახლესიდან უძველესისკენ (გაგზავნის დრო), ერთნაირი ტექსტი ერთხელ."""
    if ctx.role != D.QC_OPERATOR:
        return []
    q = (select(QcEvent.comment, QcEvent.data)
         .join(QcItem, QcItem.id == QcEvent.item_id)
         .where(QcEvent.action == "sent", QcEvent.actor_id == ctx.user.id, QcEvent.actor_role == D.QC_OPERATOR,
                QcEvent.comment.is_not(None), scope.item_filter(ctx))
         .order_by(QcEvent.at.desc(), QcEvent.id.desc()).limit(SCAN))
    if exclude_item_id is not None:
        q = q.where(QcEvent.item_id != exclude_item_id)
    out, seen = [], set()
    for text, data in db.execute(q):
        verdict = (data or {}).get("verdict")
        text = (text or "").strip()
        if verdict not in VERDICTS or not text or text in seen:
            continue
        seen.add(text)
        out.append({"text": text, "verdict": verdict})
        if len(out) >= limit:
            break
    return out
