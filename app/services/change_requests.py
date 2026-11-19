# -*- coding: utf-8 -*-
"""
QC ოპერატორის ერთიანი ბარათი „გადაწყვეტილების შეცვლის მოთხოვნა“ (2026-11-19, სალომე).

ორი **არსებული** მექანიზმი — მონაცემი და დამტკიცება არ ერთიანდება, მხოლოდ ჩვენება:
  1. საწყისი შეფასება (დადებითი / უარყოფითი / რეკომენდაცია) — workflow `request_verdict_change` → `verdict_requests`;
  2. გადამოწმების გადაწყვეტილება („შესწორდა“ ⇄ „არ შესწორდა“) — services/decision_change → `decision_change_requests`.
ხელმისაწვდომობა — მხოლოდ არსებული წესებით (available_actions / decision_change.detail_context); ახალი უფლება არ არის.
დაუშვებელზე — გასაგები მიზეზი. მხოლოდ QC ოპერატორის როლისთვის; სხვა როლი → None (მათი ხედი უცვლელია).
ბაზაში არაფერი იწერება.
"""
from .. import domain as D

ARROW = " → "


def _verdict_part(db, ctx, item, acts):
    from ..workflow import pending_request
    req = pending_request(db, item)
    if "request_verdict_change" in acts:
        return {"ok": True, "why": None, "pending": None}
    if item.operator_id != ctx.user.id:
        why = "მოთხოვნა შეუძლია ოქმის QC ოპერატორს."
    elif item.state == D.ARCHIVED:
        why = "ოქმი არქივშია."
    elif item.state == D.PENDING:
        why = "ოქმი ჯერ არ გაგზავნილა — შეფასებას შეფასების ფორმაში ცვლით."
    elif item.state == D.AWAITING_QCM:
        why = "ოქმი QC მენეჯერთან დავაშია — მის გადაწყვეტამდე მოთხოვნა არ იგზავნება."
    elif req is not None:
        why = ("მოთხოვნა უკვე განსახილველია: " + D.VERDICT_LABELS.get(req.from_verdict, req.from_verdict or "—")
               + ARROW + D.VERDICT_LABELS.get(req.to_verdict, req.to_verdict) + ".")
    else:
        why = "ამ მდგომარეობაში საწყისი შეფასების შეცვლის მოთხოვნა დაუშვებელია."
    return {"ok": False, "why": why, "pending": req}


def _decision_part(ctx, item, dc):
    if dc is None:
        return {"ok": False, "why": "გადამოწმების გადაწყვეტილების შეცვლა ამჟამად გამორთულია."}
    if dc["can_request"]:
        return {"ok": True, "why": None}
    if dc["pending"] is not None:
        why = "მოთხოვნა უკვე განსახილველია — QC მენეჯერი განიხილავს."
    elif not dc["decision"]:
        why = "ოქმს ჯერ გადამოწმების გადაწყვეტილება („შესწორდა“ / „არ შესწორდა“) არ აქვს."
    elif item.operator_id != ctx.user.id:
        why = "მოთხოვნა შეუძლია ოქმის QC ოპერატორს."
    elif dc["blocked"]:
        why = "გადაწყვეტილება აღარ იცვლება: " + dc["blocked"]
    else:
        why = dc.get("note") or "ამ მდგომარეობაში გადამოწმების გადაწყვეტილების შეცვლა დაუშვებელია."
    return {"ok": False, "why": why}


def operator_card(db, ctx, item, acts, dc):
    """ოქმის გვერდისთვის: None — არა QC ოპერატორი; სხვაგვარად {"verdict": {...}, "decision": {...}} (UI კონტრაქტი).
    verdict: {ok, why, pending}; decision: {ok, why} + dc-დან label / target (ფორმისთვის)."""
    if ctx.role != D.QC_OPERATOR or ctx.user is None:
        return None
    dec = _decision_part(ctx, item, dc)
    if dc is not None:
        dec.update(label=dc["decision_label"], target=dc["target"], target_label=dc["target_label"],
                   targets=dc.get("targets") or [], current=dc["decision"])
    return {"verdict": _verdict_part(db, ctx, item, acts), "decision": dec}
