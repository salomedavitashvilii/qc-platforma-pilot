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


# ── QC მენეჯერის კომენტარების ისტორია „არ დათანხმებულ“ ოქმზე (2026-11-18) ───────────────────────────
# ადრესატი — მხოლოდ მოვლენის შენახული სახეობით (action), ტექსტით არაფერი იგულისხმება:
#   ამზომველისთვის — qcm_stand / qcm_field_right / qcm_both_right (ფორმის ველი „განმარტება ამზომველისთვის“);
#   QC ოპერატორისთვის — qc_reviewed (QC მენეჯერის შეფასება ოპერატორის მუშაობაზე, QC-ის შიდა მოვლენა).
# ჩვეულებრივი „კომენტარი“ (comment) ადრესატს არ ინახავს — ყველას უჩანს, ამიტომ აქ არ შედის.
QCM_HISTORY_LIMIT = 7
QCM_TO_SURVEYOR = ("qcm_stand", "qcm_field_right", "qcm_both_right")
QCM_TO_OPERATOR = ("qc_reviewed",)
QCM_CATS = {"surveyor": "ამზომველისთვის", "operator": "QC ოპერატორისთვის"}


def qcm_history(events, user_id, limit=QCM_HISTORY_LIMIT) -> list[dict]:
    """[{"text", "at", "cat", "cat_label", "action"}] — ამ ოქმის უკვე ჩატვირთული მოვლენებიდან (ახალი მოთხოვნა არ არის):
    **მხოლოდ `user_id`-ის** (შესული QC მენეჯრის) ბოლო `limit` კომენტარი, უახლესი თავში. ავტორის ფილტრი — დალაგებამდე და
    ლიმიტამდე; ავტორის გარეშე (actor_id = NULL) ჩანაწერი არასოდეს მიეწერება მიმდინარე მომხმარებელს."""
    out = []
    if user_id is None:
        return out
    for e in events:
        if e.actor_id is None or e.actor_id != user_id or e.actor_role not in (D.QC_MANAGER, D.ADMIN) \
                or not (e.comment or "").strip():
            continue
        cat = "surveyor" if e.action in QCM_TO_SURVEYOR else "operator" if e.action in QCM_TO_OPERATOR else None
        if cat:
            out.append({"text": e.comment, "at": e.at, "cat": cat, "cat_label": QCM_CATS[cat], "action": e.action,
                        "_k": (e.at, e.id)})
    out.sort(key=lambda x: x["_k"], reverse=True)
    return [{k: v for k, v in x.items() if k != "_k"} for x in out[:limit]]


def qcm_recent_notes(db, ctx, limit=LIMIT) -> list[dict]:
    """QC მენეჯერი, „არ დათანხმებული“ ოქმი (2026-11-18): იგივე პრინციპი, რაც ოპერატორის `recent_notes` — საკუთარი ბოლო
    `limit` (5) კომენტარი **ყველა ოქმიდან**, უახლესი თავში, ერთნაირი ტექსტი ერთხელ, სწრაფი კოპირებისთვის. წყარო —
    qcm_history-ის იგივე მოვლენები (ადრესატი — მხოლოდ action-ით). 🔐 მხოლოდ შესული QC მენეჯრის ჩანაწერები (actor_id),
    scope.item_filter-ით; გვერდზე — მხოლოდ ტექსტი და ადრესატი. ბაზაში არაფერი იწერება."""
    if ctx.role != D.QC_MANAGER or ctx.user is None:
        return []
    q = (select(QcEvent.comment, QcEvent.action)
         .join(QcItem, QcItem.id == QcEvent.item_id)
         .where(QcEvent.action.in_(QCM_TO_SURVEYOR + QCM_TO_OPERATOR), QcEvent.actor_id == ctx.user.id,
                QcEvent.actor_role.in_((D.QC_MANAGER, D.ADMIN)), QcEvent.comment.is_not(None), scope.item_filter(ctx))
         .order_by(QcEvent.at.desc(), QcEvent.id.desc()))
    out, seen = [], set()
    with db.execute(q.execution_options(yield_per=64)) as rows:
        for text, action in rows:
            text = (text or "").strip()
            if not text or text in seen:
                continue
            seen.add(text)
            cat = "surveyor" if action in QCM_TO_SURVEYOR else "operator"
            out.append({"text": text, "cat": cat, "cat_label": QCM_CATS[cat]})
            if len(out) >= limit:
                break
    return out
