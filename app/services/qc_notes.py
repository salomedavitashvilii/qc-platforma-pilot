# -*- coding: utf-8 -*-
"""QC ოპერატორის „ბოლო შენიშვნები“ — საკუთარი გაგზავნილი უარყოფითი / რეკომენდაციის ტექსტები, სწრაფი კოპირებისთვის.

წყარო: `qc_events` (action = "sent") — გაგზავნის მომენტის ტექსტი (`comment`) და ვერდიქტი (`data.verdict`);
მოგვიანებით რედაქტირება ამ ჩანაწერს არ ცვლის. ბოლო 5 — ყველა თარიღიდან (2026-11-16; ადრე — მხოლოდ დღევანდელი). 🔐 მხოლოდ ავტორიზებული ოპერატორის საკუთარი ჩანაწერები და მხოლოდ
იმ ოქმებიდან, რომლებიც მას ახლაც ეკუთვნის (`scope.item_filter`). გვერდზე მიდის მხოლოდ ტექსტი და ვერდიქტი —
ოქმის ნომერი, საკადასტრო კოდი და პირები არა. ბაზაში არაფერი იწერება.
"""
import datetime as dt

from sqlalchemy import select

from .. import domain as D
from .. import scope
from ..models import QcEvent, QcItem

LIMIT = 5
VERDICTS = (D.NEGATIVE, D.RECOMMENDATION)
TBILISI = dt.timezone(dt.timedelta(hours=4))    # Asia/Tbilisi — საათი არ გადადის


def tbilisi_day(now=None) -> tuple[dt.datetime, dt.datetime]:
    """მიმდინარე დღე თბილისის დროით [00:00, შემდეგი 00:00) — სერვერის ლოკალურ naive დროში, რადგან
    `qc_events.at` ასე ინახება (`dt.datetime.now()`). ასე სწორია სერვერის ნებისმიერი დროის ზონით."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(TBILISI)
    start = dt.datetime.combine(now.date(), dt.time.min, tzinfo=TBILISI)
    return (start.astimezone().replace(tzinfo=None),
            (start + dt.timedelta(days=1)).astimezone().replace(tzinfo=None))


def recent_notes(db, ctx, limit=LIMIT, now=None) -> list[dict]:
    """[{"text", "verdict"}] — ბოლო `limit` ყველა თარიღიდან, უახლესიდან უძველესისკენ, ერთნაირი ტექსტი ერთხელ.
    `now` — თავსებადობისთვის (აღარ გამოიყენება)."""
    if ctx.role != D.QC_OPERATOR:
        return []
    q = (select(QcEvent.comment, QcEvent.data)
         .join(QcItem, QcItem.id == QcEvent.item_id)
         .where(QcEvent.action == "sent", QcEvent.actor_id == ctx.user.id, QcEvent.actor_role == D.QC_OPERATOR,
                QcEvent.comment.is_not(None), QcEvent.data["verdict"].as_string().in_(VERDICTS), scope.item_filter(ctx))
         .order_by(QcEvent.at.desc(), QcEvent.id.desc()))
    out, seen = [], set()
    # Stream bounded batches, without capping the history searched. Closing the
    # result on early exit also releases PostgreSQL's server-side cursor.
    with db.execute(q.execution_options(yield_per=64)) as rows:
        for text, data in rows:
            verdict = (data or {}).get("verdict")
            text = (text or "").strip()
            if verdict not in VERDICTS or not text or text in seen:
                continue
            seen.add(text)
            out.append({"text": text, "verdict": verdict})
            if len(out) >= limit:
                break
    return out
