# -*- coding: utf-8 -*-
"""QC მენეჯერის გადაწყვეტილება ხარვეზის კოდების მიხედვით — სტატისტიკისთვის (მხოლოდ წაკითხვა).

წყარო — ოქმის **ბოლო** QC მენეჯერის გადაწყვეტილების მოვლენა (qcm_stand / qcm_field_right / qcm_both_right) და მისი
data["code_decisions"] ({კოდი: "stand" | "field_right"}, app/workflow.py). ბოლო გადაწყვეტილება თუ ერთიანია
(code_decisions არ აქვს) — არცერთი კოდი უარყოფილად არ ითვლება. qc_item_codes და ისტორია არ იცვლება."""
from sqlalchemy import func, select, true, tuple_

from ..models import QcEvent, QcItemCode

QCM_ACTIONS = ("qcm_stand", "qcm_field_right", "qcm_both_right")
REJECTED = "field_right"


def latest(db) -> dict:
    """{item_id: {კოდი: გადაწყვეტილება}} — მხოლოდ ოქმები, რომელთა ბოლო გადაწყვეტილება კოდების მიხედვითაა."""
    last = (select(QcEvent.item_id, func.max(QcEvent.id).label("eid"))
            .where(QcEvent.action.in_(QCM_ACTIONS)).group_by(QcEvent.item_id).subquery())
    out = {}
    for iid, data in db.execute(select(QcEvent.item_id, QcEvent.data).join(last, QcEvent.id == last.c.eid)):
        dec = (data or {}).get("code_decisions") if isinstance(data, dict) else None
        if isinstance(dec, dict) and dec:
            out[iid] = dec
    return out


def rejected_pairs(db) -> list:
    """[(item_id, კოდი)] — კოდი, რომელზეც QC მენეჯერმა თქვა: ამზომველის ხარვეზი არ დასტურდება."""
    return sorted((iid, c) for iid, dec in latest(db).items() for c, d in dec.items() if d == REJECTED)


def confirmed_codes(db):
    """QcItemCode-ის პირობა: კოდი QC მენეჯერს არ უარუყვია (დადასტურებული ხარვეზების სტატისტიკისთვის)."""
    pairs = rejected_pairs(db)
    return tuple_(QcItemCode.item_id, QcItemCode.code).not_in(pairs) if pairs else true()


def partial_error_items(db) -> set:
    """ოქმები, სადაც ბოლო გადაწყვეტილებით ზოგი კოდი უარყოფილია და ზოგი დადასტურებული — ოპერატორის ნაწილობრივი
    შეცდომა. ყველა კოდი უარყოფილი = მთლიანი შეცდომა (qc_error), აქ არ შედის."""
    return {iid for iid, dec in latest(db).items()
            if REJECTED in dec.values() and any(v != REJECTED for v in dec.values())}
