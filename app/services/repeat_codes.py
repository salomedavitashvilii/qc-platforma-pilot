# -*- coding: utf-8 -*-
"""
განმეორებითი ხარვეზი ამზომველთან (2026-11-17) — **მხოლოდ საინფორმაციო** გაფრთხილება QC მხარისთვის; გადაწყვეტილებას
არ იღებს და ბაზაში არაფერს წერს.

წესი (არსებული მონაცემით, ტექსტის ანალიზის გარეშე): ოქმის ამზომველს (item_people, kind=surveyor) **სხვა** ოქმებში
იგივე ხარვეზის კოდი (qc_item_codes) უკვე ≥ THRESHOLD-ჯერ აქვს უარყოფით ან რეკომენდაციის ოქმზე, რომელიც გაგზავნილია
(first_sent_at); QC მენეჯერის მიერ უარყოფილი კოდი არ ითვლება (code_decisions). მიმდინარე ოქმი = მე-(N+1) შემთხვევა.
"""
from sqlalchemy import select

from .. import domain as D
from ..models import DefectCode, ItemPerson, QcItem, QcItemCode
from . import code_decisions as CD

THRESHOLD = 3
RECENT = 5


def warnings(db, item) -> list[dict]:
    """[{surveyor_id, code, name, count, on_this_item, recent: [{item_id, protocol, verdict, sent}]}] — count ≥ THRESHOLD."""
    surveyors = [p.user_id for p in item.people if p.kind == D.P_SURVEYOR and p.user_id]
    if not surveyors:
        return []
    ip = select(ItemPerson.item_id, ItemPerson.user_id).where(ItemPerson.kind == D.P_SURVEYOR,
                                                               ItemPerson.user_id.in_(surveyors)).subquery()
    base = (select(ip.c.user_id, QcItemCode.code, QcItem.id, QcItem.protocol_number, QcItem.verdict, QcItem.first_sent_at)
            .select_from(ip).join(QcItem, QcItem.id == ip.c.item_id)
            .join(QcItemCode, QcItemCode.item_id == QcItem.id)
            .where(QcItem.id != item.id, QcItem.first_sent_at.is_not(None),
                   QcItem.verdict.in_((D.NEGATIVE, D.RECOMMENDATION)), CD.confirmed_codes(db)))
    hits = {}
    for uid, code, iid, proto, verdict, sent in db.execute(base.order_by(QcItem.first_sent_at.desc())):
        h = hits.setdefault((uid, code), {"surveyor_id": uid, "code": code, "count": 0, "recent": [], "_ids": set()})
        if iid in h["_ids"]:
            continue
        h["_ids"].add(iid)
        h["count"] += 1
        if len(h["recent"]) < RECENT:
            h["recent"].append({"item_id": iid, "protocol": proto, "verdict": verdict,
                                "sent": sent.date().isoformat() if sent else None})
    out = [h for h in hits.values() if h["count"] >= THRESHOLD]
    names = dict(db.execute(select(DefectCode.code, DefectCode.name).where(
        DefectCode.code.in_({h["code"] for h in out} or {"-"}))).all())
    mine = set(item.code_list)
    for h in out:
        h.pop("_ids")
        h["name"] = names.get(h["code"], "")
        h["on_this_item"] = h["code"] in mine
    return sorted(out, key=lambda h: (not h["on_this_item"], -h["count"], h["code"]))


# ── განმეორებითი რეკომენდაცია (2026-11-18, სალომე) ──────────────────────────────────────────────────────────
# ამზომველი + კონკრეტული კოდი: სხვა, უკვე გაგზავნილ (first_sent_at) ოქმებზე **რეკომენდაციის** ვერდიქტით იგივე
# დადასტურებული კოდი (QC მენეჯერის უარყოფილი — არა) ≥ REC_THRESHOLD → რეკომენდაციის ნაცვლად უარყოფითი ხარვეზი უნდა
# გაფორმდეს. სხვა ამზომველი / სხვა კოდი / უარყოფითი ვერდიქტი — არ ითვლება. ამზომველი — item_people (kind=surveyor,
# user_id); ვინც მომხმარებლად ვერ დადგინდა (user_id = NULL), არ ითვლება. მხოლოდ კითხვა.
REC_THRESHOLD = 3


def recommendation_repeats(db, item, codes=None, any_code=False) -> list[dict]:
    """[{"surveyor_id", "code", "count"}] — მხოლოდ count ≥ REC_THRESHOLD; codes — ნაგულისხმევად ოქმის კოდები;
    any_code=True — ყველა კოდი (ფორმისთვის: კოდი ჯერ არჩეული არ არის)."""
    surveyors = sorted({p.user_id for p in item.people if p.kind == D.P_SURVEYOR and p.user_id})
    codes = sorted(set(codes if codes is not None else (c.code for c in item.codes)))
    if not surveyors or (not codes and not any_code):
        return []
    ip = select(ItemPerson.item_id, ItemPerson.user_id).where(ItemPerson.kind == D.P_SURVEYOR,
                                                               ItemPerson.user_id.in_(surveyors)).subquery()
    rows = db.execute(select(ip.c.user_id, QcItemCode.code, QcItem.id)
                      .select_from(ip).join(QcItem, QcItem.id == ip.c.item_id)
                      .join(QcItemCode, QcItemCode.item_id == QcItem.id)
                      .where(QcItem.id != item.id, QcItem.first_sent_at.is_not(None),
                             QcItem.verdict == D.RECOMMENDATION,
                             QcItemCode.code.in_(codes) if not any_code else QcItemCode.code.is_not(None),
                             CD.confirmed_codes(db)).distinct()).all()
    count = {}
    for uid, code, _ in rows:
        count[(uid, code)] = count.get((uid, code), 0) + 1
    return [{"surveyor_id": u, "code": c, "count": n} for (u, c), n in sorted(count.items()) if n >= REC_THRESHOLD]


def recommendation_warning(db, item) -> str:
    """შენახვის / გაგზავნის შეტყობინების დანამატი (QC ოპერატორი, ვერდიქტი „რეკომენდაცია“); სხვა შემთხვევაში — ""."""
    if item.verdict != D.RECOMMENDATION:
        return ""
    hits = recommendation_repeats(db, item)
    if not hits:
        return ""
    parts = ", ".join(f"{h['code']} — {h['count']}" for h in hits)
    return (f" ⚠ ამ ამზომველს იმავე კოდზე უკვე {REC_THRESHOLD}+ რეკომენდაცია აქვს ({parts}): "
            "რეკომენდაციის ნაცვლად უნდა გაფორმდეს უარყოფითი ხარვეზი.")


def recommendation_repeat_map(db, item) -> dict:
    """ფორმისთვის (გაგზავნამდე): {კოდი: რაოდენობა} — ოქმის ამზომველ(ებ)იდან მაქსიმუმი, მხოლოდ ≥ REC_THRESHOLD.
    კოდის არჩევისას (ვერდიქტი „რეკომენდაცია“) app.js გაფრთხილებას აჩვენებს; ბაზაში არაფერი იწერება."""
    out = {}
    for h in recommendation_repeats(db, item, any_code=True):
        out[h["code"]] = max(out.get(h["code"], 0), h["count"])
    return out
