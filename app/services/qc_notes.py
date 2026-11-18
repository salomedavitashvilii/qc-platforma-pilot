# -*- coding: utf-8 -*-
"""QC ოპერატორის „ბოლო შენიშვნები“ — საკუთარი გაგზავნილი უარყოფითი / რეკომენდაციის ტექსტები, სწრაფი კოპირებისთვის.

წყარო: `qc_events` (action = "sent") — გაგზავნის მომენტის ტექსტი (`comment`) და ვერდიქტი (`data.verdict`);
მოგვიანებით რედაქტირება ამ ჩანაწერს არ ცვლის. ბოლო 5 — ყველა თარიღიდან (2026-11-16; ადრე — მხოლოდ დღევანდელი). 🔐 მხოლოდ ავტორიზებული ოპერატორის საკუთარი ჩანაწერები და მხოლოდ
იმ ოქმებიდან, რომლებიც მას ახლაც ეკუთვნის (`scope.item_filter`). გვერდზე მიდის მხოლოდ ტექსტი და ვერდიქტი —
ოქმის ნომერი, საკადასტრო კოდი და პირები არა. ბაზაში არაფერი იწერება.
"""
import datetime as dt

from sqlalchemy import func, select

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


# ── QC მენეჯერის „ჩემი კომენტარები“ — ყველა ოქმიდან (2026-11-18, მეორე ვერსია) ─────────────────────────────────
# ადრე ბლოკი მხოლოდ მიმდინარე ოქმის მოვლენებს კითხულობდა: განსახილველ („არ დათანხმებულ“) ოქმზე მენეჯერს საკუთარი
# კომენტარი ჯერ არ აქვს → სია თითქმის ყოველთვის ცარიელი იყო. ახლა — იგივე პრინციპი, რაც QC ოპერატორის „ბოლო 5“-ს:
# შესული მომხმარებლის საკუთარი კომენტარები ყველა ოქმიდან, უახლესი თავში. ადრესატი — ისევ მხოლოდ მოვლენის სახეობით
# (QCM_TO_SURVEYOR / QCM_TO_OPERATOR); ჩვეულებრივი „comment“ — არა. ავტორის გარეშე ჩანაწერი არასოდეს შედის.
# 🔐 მხოლოდ ctx.user-ის ჩანაწერები და მხოლოდ scope.item_filter(ctx)-ის ოქმებიდან. ბაზაში არაფერი იწერება.
QCM_CARD_LIMIT = 5
QCM_PER_PAGE = 20
QCM_ACTION_LABELS = {"qcm_stand": "ხარვეზი რჩება", "qcm_field_right": "ველი მართალია",
                     "qcm_both_right": "ორივე მართალია", "qc_reviewed": "ოპერატორის შეფასება"}
QCM_CAT_ACTIONS = {"surveyor": QCM_TO_SURVEYOR, "operator": QCM_TO_OPERATOR}


def _qcm_where(ctx, cat=None):
    actions = QCM_CAT_ACTIONS.get(cat, QCM_TO_SURVEYOR + QCM_TO_OPERATOR)
    return (QcEvent.actor_id.is_not(None), QcEvent.actor_id == ctx.user.id,
            QcEvent.actor_role.in_((D.QC_MANAGER, D.ADMIN)), QcEvent.action.in_(actions),
            QcEvent.comment.is_not(None), func.trim(QcEvent.comment) != "", scope.item_filter(ctx))


def _qcm_rows(db, ctx, cat=None, limit=None, offset=0):
    q = (select(QcEvent.id, QcEvent.at, QcEvent.action, QcEvent.comment, QcEvent.item_id, QcItem.protocol_number)
         .join(QcItem, QcItem.id == QcEvent.item_id).where(*_qcm_where(ctx, cat))
         .order_by(QcEvent.at.desc(), QcEvent.id.desc()).offset(offset))
    if limit is not None:
        q = q.limit(limit)
    out = []
    for eid, at, action, text, item_id, protocol in db.execute(q):
        c = "surveyor" if action in QCM_TO_SURVEYOR else "operator"
        out.append({"id": eid, "at": at, "action": action, "action_label": QCM_ACTION_LABELS.get(action, action),
                    "cat": c, "cat_label": QCM_CATS[c], "text": text.strip(), "item_id": item_id,
                    "protocol": protocol})
    return out


def qcm_counts(db, ctx) -> dict:
    """{"all", "surveyor", "operator"} — საკუთარი კომენტარების რაოდენობა (ერთი დაჯგუფებული მოთხოვნა)."""
    rows = db.execute(select(QcEvent.action, func.count()).join(QcItem, QcItem.id == QcEvent.item_id)
                      .where(*_qcm_where(ctx)).group_by(QcEvent.action)).all()
    sv = sum(n for a, n in rows if a in QCM_TO_SURVEYOR)
    op = sum(n for a, n in rows if a in QCM_TO_OPERATOR)
    return {"all": sv + op, "surveyor": sv, "operator": op}


def qcm_recent(db, ctx, limit=QCM_CARD_LIMIT) -> list[dict]:
    """ოქმის გვერდის ბლოკი: ბოლო `limit` ყველა ადრესატზე + ბოლო `limit` თითოეულ ადრესატზე (გაერთიანებული, დუბლიკატის
    გარეშე, უახლესი თავში). `in_all` — ჩანაწერი „ყველა“ ფილტრის ბოლო `limit`-შია. ფილტრი გვერდზე CSS-ითაა (ახალი
    მოთხოვნის გარეშე), ამიტომ თითო ფილტრი სწორ „ბოლო 5“-ს აჩვენებს. მაქსიმუმ 3 მცირე მოთხოვნა."""
    if ctx.role not in (D.QC_MANAGER, D.ADMIN) or ctx.user is None:
        return []
    top = _qcm_rows(db, ctx, None, limit)
    top_ids = {r["id"] for r in top}
    by_id = {r["id"]: dict(r, in_all=True) for r in top}
    for cat in QCM_CAT_ACTIONS:
        for r in _qcm_rows(db, ctx, cat, limit):
            by_id.setdefault(r["id"], dict(r, in_all=r["id"] in top_ids))
    return sorted(by_id.values(), key=lambda r: (r["at"], r["id"]), reverse=True)


def qcm_page(db, ctx, cat=None, page=1, per_page=QCM_PER_PAGE) -> dict:
    """სრული ისტორია (გვერდებად): {"rows", "total", "page", "pages", "counts", "cat"}."""
    cat = cat if cat in QCM_CAT_ACTIONS else None
    counts = qcm_counts(db, ctx)
    total = counts[cat or "all"]
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(max(1, page), pages)
    rows = _qcm_rows(db, ctx, cat, per_page, (page - 1) * per_page)
    return {"rows": rows, "total": total, "page": page, "pages": pages, "counts": counts, "cat": cat}
