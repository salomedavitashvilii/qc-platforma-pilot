# -*- coding: utf-8 -*-
"""გეგმის შესრულება (სალომე, 2026-12-10) — ერთი წესი ვებგვერდზე, კვირეულ / დღიურ რეპორტში, შედარებაში და Excel-ში.

  • დღიური ნორმა თარიღით (D.PLAN_NORMS): 2026-07-01-მდე 25, მერე 35. ახალი ნორმა ძველ დღეებს არ ცვლის.
  • გეგმის დღე: ოპერატორმა ≥1 ოქმი შეამოწმა (შაბათ-კვირაც, თუ იმუშავა) ან ორშ–პარ დღეს აქვს კორექტირება.
    დღე მუშაობისა და კორექტირების გარეშე — არც საშუალოში, არც გეგმაში.
  • ვალდებულება: შვებულება / ბიულეტინი / დეიოფი → 0%; სხვა კორექტირება → შენახული obligation_pct (ცარიელი → 100%);
    კორექტირების გარეშე ნამუშევარი დღე → 100%. ერთ დღეს რამდენიმე ჩანაწერი → ბოლო (id). D.ADJ_COUNT (რაოდენობის
    შესწორება) ვალდებულება არ არის.
  • დღის გეგმა = ნორმა × ვალდებულება. შესრულება % = Σ შემოწმებული ÷ Σ გეგმა × 100 (Σ გეგმა = 0 → None).
    ჯამი და % — ზუსტი გეგმით (plan_exact); დამრგვალება მხოლოდ საჩვენებლად (plan).
    კორექტირებული დღიური საშუალო = Σ შემოწმებული ÷ Σ ვალდებულება (სამუშაო დღის ეკვივალენტი; 0 → None).
    0%-იანი დღე გეგმასა და ეკვივალენტს არ ზრდის; შემოწმებული ოქმების რაოდენობა არ იცვლება.
  კორექტირება იკითხება report_adjustments-დან (გაუქმებულის გარდა) — snapshot-ში იგივე ცხრილის ასლიდან, ანუ ცვლილება
  შემდეგ წარმატებულ განახლებაზე აისახება."""
import datetime as dt

from sqlalchemy import select

from .. import domain as D
from ..models import ReportAdjustment


def norm(day: dt.date) -> int:
    n = D.PLAN_NORM_BASE
    for start, value in D.PLAN_NORMS:
        if day >= start:
            n = value
    return n


def obligations(db, op_ids, lo=None, hi=None) -> dict:
    """{operator_id: {day: ვალდებულება 0..1}} — მხოლოდ კორექტირებული დღეები. op_ids=None — ყველა ოპერატორი."""
    q = (select(ReportAdjustment.operator_id, ReportAdjustment.day, ReportAdjustment.kind, ReportAdjustment.obligation_pct)
         .where(ReportAdjustment.revoked_at.is_(None), ReportAdjustment.kind != D.ADJ_COUNT)
         .order_by(ReportAdjustment.id))
    if op_ids is not None:
        ids = [i for i in op_ids if i is not None]
        if not ids:
            return {}
        q = q.where(ReportAdjustment.operator_id.in_(ids))
    if lo is not None:
        q = q.where(ReportAdjustment.day >= lo)
    if hi is not None:
        q = q.where(ReportAdjustment.day <= hi)
    out = {}
    for op, day, kind, pct in db.execute(q):
        share = 0.0 if kind in D.PLAN_ZERO_KINDS else (100 if pct is None else pct) / 100.0
        out.setdefault(op, {})[day] = share
    return out


def planned_operators(db, lo=None, hi=None) -> set:
    """ოპერატორები, რომლებსაც lo..hi-ში ორშ–პარ დღეს დადებითი ვალდებულება აქვთ — გეგმა > 0 შემოწმებული ოქმის გარეშეც.
    ასეთი ოპერატორი ჩანს ძირითად სტატისტიკაში, რეპორტსა და შედარებაში (გეგმის შესრულება 0%)."""
    return {op for op, days in obligations(db, None, lo, hi).items()
            if op is not None and any(share > 0 and d.weekday() < 5 for d, share in days.items())}


ITEM_FILTERS = ("kind", "manager", "surveyor", "zone", "verdict", "state", "cad", "protocol", "code", "group",
                "severity", "qc_error")


def item_filtered(f) -> bool:
    """ოქმის ნიშნით ფილტრი (ზონა, ვერდიქტი, მენეჯერი…, ისტორიული წყარო): კორექტირება ოქმს არ ეკუთვნის — ასეთ ფილტრზე
    ძირითადი ცხრილი ისევ მხოლოდ შესაბამისი ოქმების მქონე ოპერატორებს აჩვენებს."""
    from . import stats as S
    return any(f.get(k) for k in ITEM_FILTERS) or f.get("source") == S.SOURCE_LEGACY


def summarize(counts, obl, keep=None) -> dict:
    """counts — {day: შემოწმებული}, obl — {day: 0..1}; keep(day) — სვეტის / პერიოდის შეზღუდვა."""
    days = {d for d, c in counts.items() if c} | {d for d in obl if d.weekday() < 5}
    if keep is not None:
        days = {d for d in days if keep(d)}
    checked = sum(counts.get(d, 0) for d in days)
    plan = sum(norm(d) * obl.get(d, 1.0) for d in days)
    equiv = sum(obl.get(d, 1.0) for d in days)
    return {"plan": round(plan, 1), "plan_exact": plan, "plan_pct": round(100.0 * checked / plan, 1) if plan else None,
            "equiv_days": round(equiv, 2), "adj_day_avg": round(checked / equiv, 1) if equiv else None}


def grouped(counts, obl, key, keep=None) -> dict:
    """summarize() ერთი გავლით, ჯგუფებად: key(day) → სვეტი / bucket (None — არ ითვლება)."""
    acc = {}
    for d in {d for d, c in counts.items() if c} | {d for d in obl if d.weekday() < 5}:
        if keep is not None and not keep(d):
            continue
        k = key(d)
        if k is None:
            continue
        a = acc.setdefault(k, [0, 0.0, 0.0])
        share = obl.get(d, 1.0)
        a[0] += counts.get(d, 0)
        a[1] += norm(d) * share
        a[2] += share
    return {k: {"plan": round(p, 1), "plan_pct": round(100.0 * c / p, 1) if p else None,
                "equiv_days": round(e, 2), "adj_day_avg": round(c / e, 1) if e else None} for k, (c, p, e) in acc.items()}
