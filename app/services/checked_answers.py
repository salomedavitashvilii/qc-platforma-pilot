# -*- coding: utf-8 -*-
"""
T-063 §5: „შემოწმებული პასუხების სტატისტიკა“ (QC მენეჯერი + ადმინი). ფორმატი = „სპეციალისტების სტატისტიკა“:
სპეციალისტი | ორშ…პარ | კვირის ჯამი; რამდენიმე კვირა — ცალკე ბლოკებად + მთლიანი პერიოდი (T-064). „ხარვეზი %“ — არა.

  უჯრა = QC ოპერატორის მოქმედებების რაოდენობა:
    • ველიდან დაბრუნებული პასუხის გადამოწმება (AWAITING_QC): „შესწორდა“ (qc_confirmed), „არ შესწორდა“ (qc_returned),
      „დაიხურა გამოსწორების გარეშე“ (qc_closed_no_fix);
    • „არ ვეთანხმები“-ზე ოპერატორის გადაწყვეტილება (services/dispute_operator: ხარვეზი რჩება / ველი მართალია).
  დღე = ოპერატორის მოქმედების დრო (QcEvent.at), Asia/Tbilisi (stats.tbilisi_date). ავტორი — მოვლენის actor_id,
  მხოლოდ QC ოპერატორის როლით შესრულებული. არქივირებული ოქმი არ ითვლება (როგორც რეპორტში). მხოლოდ კითხვა.
"""
import datetime as dt
from collections import defaultdict

from sqlalchemy import select

from .. import domain as D
from ..models import QcEvent, QcItem, User
from . import dispute_operator as DO
from . import stats as S

ACTIONS = S.RECHECK_CONFIRM + S.RECHECK_RETURN + S.RECHECK_NO_FIX + (DO.STAND_EV, DO.FIELD_RIGHT_EV)
TITLE = "შემოწმებული პასუხების სტატისტიკა"
ROLES = (D.QC_MANAGER, D.ADMIN)


def allowed(ctx) -> bool:
    return getattr(ctx, "role", None) in ROLES


def item_conditions(ctx, f, db):
    """Codex NO-GO (6af16b1, P2): ოქმის აქტიური ფილტრები (სახეობა / წყარო / მენეჯერი / ამზომველი / ზონა / ვერდიქტი /
    სტატუსი / კოდი / ჯგუფი / სიმძიმე / QC შეცდომა …) — stats.conditions-ით, იგივე წესით, რაც /stats-სა და რეპორტში.
    თარიღი და ოპერატორი აქ არ მონაწილეობს: დღე = მოქმედების დრო, ოპერატორი = მოქმედების ავტორი (build)."""
    return S.event_item_conditions(db, ctx, f)


WEEKDAYS = ("ორშაბათი", "სამშაბათი", "ოთხშაბათი", "ხუთშაბათი", "პარასკევი")


def _monday(d):
    return d - dt.timedelta(days=d.weekday())


def build(db, lo: dt.date, hi: dt.date, f=None, ctx=None) -> dict:
    """T-064 (ლუკა, 2026-12-02): კვირის შედეგი. პერიოდი [lo, hi] → თითო კვირა ცალკე ბლოკად:
      {"weeks": [{"key", "label" (dd.mm–dd.mm), "columns": [ორშ…პარ — {key, label, in_range}],
                  "rows": [{operator_id, label, values (5; პერიოდის გარეთ — None), total (კვირის ჯამი)}]}],
       "period": {"date_from", "date_to", "rows": [{operator_id, label, total}]},
       "columns" / "rows" — ბოლო კვირა (თავსებადობა), "date_from", "date_to"}.
    შაბათი / კვირა — არც სვეტი, არც ჯამი. ctx-ით — ოქმის ფილტრებიც (item_conditions); დღე = მოქმედება, თბილისი."""
    f = f or {}
    if hi < lo:                     # Codex NO-GO (50f2fe0, P2): შებრუნებული / ცარიელი პერიოდი (მაგ. მხოლოდ შაბ–კვ) → ცარიელი
        return {"weeks": [], "period": {"date_from": lo.isoformat(), "date_to": hi.isoformat(), "rows": [],
                                        "total_events": 0, "unique_items": 0},
                "columns": [], "rows": [], "date_from": lo.isoformat(), "date_to": hi.isoformat(), "empty": True}
    start, end = S._date(lo.isoformat()), S._date(hi.isoformat(), end=True)
    q = (select(QcEvent.actor_id, QcEvent.at, QcEvent.item_id).join(QcItem, QcItem.id == QcEvent.item_id)
         .where(QcEvent.action.in_(ACTIONS), QcEvent.actor_role == D.QC_OPERATOR, QcEvent.actor_id.is_not(None),
                QcEvent.at >= start, QcEvent.at <= end, QcItem.state != D.ARCHIVED))
    if ctx is not None:
        q = q.where(item_conditions(ctx, f, db))
    ops = S.operator_ids(f)
    if ops:
        q = q.where(QcEvent.actor_id.in_(ops))
    per = defaultdict(lambda: defaultdict(int))                   # actor → დღე → რაოდენობა (მხოლოდ ორშ–პარ)
    per_day_items = defaultdict(lambda: defaultdict(set))
    for actor, at, item_id in db.execute(q):
        day = S.tbilisi_date(at)
        if lo <= day <= hi and day.weekday() < 5:
            per[actor][day] += 1
            per_day_items[actor][day].add(item_id)
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(list(per) or [-1]))).all())
    order = sorted(per, key=lambda x: (names.get(x) or "", x))
    weeks = []
    mon = _monday(lo)
    while mon <= hi:
        days = [mon + dt.timedelta(days=k) for k in range(5)]
        inr = [lo <= d <= hi for d in days]
        active = [a for a in order if any(per[a][d] for d, ok in zip(days, inr) if ok)]
        rows = []
        for a in active:
            vals = [per[a][d] if ok else None for d, ok in zip(days, inr)]
            items = [per_day_items[a].get(d, set()) for d in days]
            rows.append({"operator_id": a, "label": names.get(a, "—"), "values": vals,
                         "total": sum(v for v in vals if v), "unique_values": [len(s) if ok else None for s, ok in zip(items, inr)],
                         "unique_items": len(set().union(*items))})
        weeks.append({"key": mon.isoformat(), "label": f"{mon:%d.%m}–{days[-1]:%d.%m}",
                      "columns": [{"key": d.isoformat(), "label": f"{WEEKDAYS[k]} {d:%d.%m}", "in_range": ok}
                                  for k, (d, ok) in enumerate(zip(days, inr))],
                      "rows": rows})
        mon += dt.timedelta(days=7)
    period = [{"operator_id": a, "label": names.get(a, "—"), "total": sum(per[a].values()),
               "unique_items": len(set().union(*per_day_items[a].values()))} for a in order]
    last = weeks[-1] if weeks else {"columns": [], "rows": []}
    unique_items = len({i for dates in per_day_items.values() for ids in dates.values() for i in ids})
    return {"weeks": weeks, "period": {"date_from": lo.isoformat(), "date_to": hi.isoformat(), "rows": period,
                                       "total_events": sum(r["total"] for r in period), "unique_items": unique_items},
            "columns": last["columns"], "rows": last["rows"], "date_from": lo.isoformat(), "date_to": hi.isoformat()}


def for_filters(db, f, ctx=None) -> dict:
    """პერიოდი: date_to (ან დღეს; შაბათ-კვირას — წინა პარასკევი, stat_reports.full_period) და date_from (ან date_to-ს
    კვირის ორშაბათი). რამდენიმე კვირა → რამდენიმე ბლოკი + მთლიანი პერიოდი."""
    from . import stat_reports as SR
    lo, hi, _since = SR.full_period(f)
    return build(db, S._day(f.get("date_from")) or lo, hi, f, ctx)


def write_sheet(wb, data):
    """Excel: შიტი CHECKED_SHEET — თითო კვირა ცალკე ბლოკად (სპეციალისტი | ორშ…პარ | კვირის ჯამი), ბოლოს — მთლიანი
    პერიოდი (სპეციალისტი | ჯამი)."""
    from openpyxl.styles import Font
    from .stat_reports import CHECKED_SHEET            # Excel-ის 31-სიმბოლოიანი ზღვარი — შემოკლებული სახელი
    ws = wb.create_sheet(CHECKED_SHEET)
    bold = Font(bold=True)
    for w in reversed(data["weeks"]):              # Codex NO-GO (50f2fe0, P2): ახლიდან ძველისკენ — როგორც /stats
        ws.append([f"კვირა {w['label']}"])
        ws.cell(ws.max_row, 1).font = bold
        ws.append(["სპეციალისტი"] + [c["label"] for c in w["columns"]] + ["კვირის ჯამი"])
        for c in ws[ws.max_row]:
            c.font = bold
        for r in w["rows"]:
            ws.append([r["label"]] + list(r["values"]) + [r["total"]])
        ws.append([])
    p = data["period"]
    ws.append([f"მთლიანი პერიოდი {p['date_from']} — {p['date_to']}"])
    ws.cell(ws.max_row, 1).font = bold
    ws.append(["სპეციალისტი", "ჯამი"])
    for c in ws[ws.max_row]:
        c.font = bold
    for r in p["rows"]:
        ws.append([r["label"], r["total"]])
    ws.append([])
    ws.append(["უჯრა = QC ოპერატორის გადამოწმებული პასუხები: ველიდან დაბრუნებული პასუხი (შესწორდა / არ შესწორდა / "
               "დაიხურა გამოსწორების გარეშე) + „არ ვეთანხმები“-ზე ოპერატორის გადაწყვეტილება. დღე = მოქმედების დრო, "
               "თბილისის დროით; შაბათი / კვირა არ ითვლება. არქივირებული ოქმი არ ითვლება."])
    ws.column_dimensions["A"].width = 28
    for col in "BCDEFG":
        ws.column_dimensions[col].width = 16
    return ws
