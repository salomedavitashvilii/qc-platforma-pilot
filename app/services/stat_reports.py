# -*- coding: utf-8 -*-
"""
სტატისტიკის Excel რეპორტები (2026-11-17) — ნიმუშების მიხედვით; QC მენეჯერი, ადმინი, კოორდინატორი, სამსახურის უფროსი.

ფილტრები = `stats.conditions` (ახალი / ისტორიული / ყველა — ნაგულისხმევი „ახალი“, ზონა, ოპერატორი, მდგომარეობა, სახეობა,
ვერდიქტი, კოდი…), ამიტომ რიცხვები /stats-ის იმავე ფილტრებით ემთხვევა:
  A daily     ოპერატორი × დღე — **გავლილი** (პირველი გაგზავნა, first_sent_at; = ოპერატორის „დღეს გავლილი“) არჩეულ
              პერიოდში; „სულ“ და „საშუალო დღეში“ — `since`-იდან (ნაგულისხმევად პერიოდის დასაწყისი) date_to-მდე.
              საშუალო = სულ ÷ **აქტიური დღეები** (დღე, როცა ოპერატორმა ≥1 ოქმი გაგზავნა) — სამუშაო დღის / შვებულების
              სანდო აღრიცხვა არ გვაქვს; კალენდარული დღის საშუალოც ცალკე სვეტადაა.
  B weekly    ოპერატორი × კვირა (ორშაბათი–კვირა) — გავლილი, კვირის ჯამი. შვებულება / ტექნიკური — **არ** ჩანს: ასეთი
              მონაცემი პლატფორმაში არ არის (0 = ამ კვირაში გავლილი არ აქვს, მიზეზი უცნობია).
  C decisions ვერდიქტი × დღე — სტატუსი მიენიჭა (checked_at; = KPI „შემოწმებული“ და დინამიკის დიაგრამა): უარყოფითი,
              დადებითი, რეკომენდაცია, (დაზუსტება — თუ არის), სულ შემოწმდა; „სულ“ და % — `since`-იდან.
ისტორიული ოქმი: ოპერატორი ფურცლიდანაა; ვინც ვერ დადგინდა — „ოპერატორი ვერ დადგინდა“ სტრიქონში (სვეტების ჯამი სრულია).
"""
import datetime as dt
from collections import defaultdict

from sqlalchemy import select

from .. import domain as D
from ..models import QcItem, User, UserRole
from . import operator_stats as OS
from . import stats as S

KINDS = ("daily", "weekly", "decisions")
TITLES = {"daily": "ყოველდღიური პროდუქტიულობა", "weekly": "კვირეული პროდუქტიულობა",
          "decisions": "გადაწყვეტილებების განაწილება"}
UNASSIGNED = "ოპერატორი ვერ დადგინდა"
VERDICT_ROWS = ((D.NEGATIVE, "უარყოფითი"), (D.POSITIVE, "დადებითი"), (D.RECOMMENDATION, "რეკომენდაცია"),
                (D.CLARIFICATION, "დაზუსტება"))
MAX_COLUMNS = 120


def allowed(ctx) -> bool:
    return OS.allowed(ctx)


def _period(f, kind):
    today = dt.datetime.now(S.TBILISI).date()
    hi = min(S._day(f.get("date_to")) or today, today)
    lo = S._day(f.get("date_from")) or hi - dt.timedelta(days=4 if kind != "weekly" else 27)
    lo = min(lo, hi)
    since = min(S._day(f.get("since")) or lo, lo)
    return lo, hi, since


def _columns(lo, hi, kind):
    cols, cur = [], (lo - dt.timedelta(days=lo.weekday())) if kind == "weekly" else lo
    while cur <= hi and len(cols) < MAX_COLUMNS:
        if kind == "weekly":
            cols.append({"key": cur.isoformat(), "label": f"{cur:%d.%m}–{cur + dt.timedelta(days=6):%d.%m}"})
            cur += dt.timedelta(days=7)
        else:
            cols.append({"key": cur.isoformat(), "label": cur.isoformat()})
            cur += dt.timedelta(days=1)
    return cols


def _operators(db, ids, only):
    ops = {u.id: u for u in db.scalars(select(User).join(UserRole).where(UserRole.role == D.QC_OPERATOR))}
    keep = {i for i, u in ops.items() if u.active} | {i for i in ids if i is not None}
    if only is not None:
        keep &= {only}
    missing = keep - set(ops)
    if missing:
        ops.update({u.id: u for u in db.scalars(select(User).where(User.id.in_(missing)))})
    return sorted(keep, key=lambda i: ops[i].full_name if i in ops else ""), ops


def build(db, ctx, f, kind) -> dict:
    """{"kind", "title", "date_from", "date_to", "since", "columns": [{key,label}], "rows": [{label, values[], ...}],
    "totals": {...}, "definitions": str, "filters": {...}}."""
    kind = kind if kind in KINDS else "daily"
    lo, hi, since = _period(f, kind)
    cols = _columns(lo, hi, kind)
    pos = {c["key"]: n for n, c in enumerate(cols)}
    col_of = (lambda d: (d - dt.timedelta(days=d.weekday())).isoformat()) if kind == "weekly" else \
        (lambda d: d.isoformat())
    base = {**f, "date_from": "", "date_to": ""}
    nodate = S.conditions(ctx, base, checked_only=False, db=db)
    t_since, t_hi = S._date(since.isoformat()), S._date(hi.isoformat(), True)
    out = {"kind": kind, "title": TITLES[kind], "date_from": lo.isoformat(), "date_to": hi.isoformat(),
           "since": since.isoformat(), "columns": cols, "source": f.get("source"), "filters": {
               k: v for k, v in f.items() if v and k not in ("date_from", "date_to")}}

    if kind == "decisions":
        dated = S.conditions(ctx, {**f, "date_from": since.isoformat(), "date_to": hi.isoformat()}, db=db)
        per = defaultdict(lambda: [0] * len(cols))
        tot = defaultdict(int)
        for ts, verdict in db.execute(select(QcItem.checked_at, QcItem.verdict).where(dated)):
            d = S.tbilisi_date(ts)
            tot[verdict] += 1
            if lo <= d <= hi and col_of(d) in pos:
                per[verdict][pos[col_of(d)]] += 1
        checked = sum(tot.values())
        rows = []
        for v, label in VERDICT_ROWS:
            if v == D.CLARIFICATION and not tot.get(v):
                continue
            rows.append({"key": v, "label": label, "values": per[v], "total": tot.get(v, 0),
                         "pct": round(100.0 * tot.get(v, 0) / checked, 2) if checked else None})
        day_tot = [sum(per[v][i] for v, _ in VERDICT_ROWS) for i in range(len(cols))]
        rows.append({"key": "checked", "label": "სულ შემოწმდა", "values": day_tot, "total": checked, "pct": None})
        out.update(rows=rows, totals={"checked": checked},
                   definitions="სტატუსი მიენიჭა (checked_at), თბილისის დროით; სულ და % — "
                               f"{since.isoformat()}-იდან {hi.isoformat()}-მდე; ფილტრები — /stats-ის იგივე.")
        return out

    per = defaultdict(lambda: [0] * len(cols))
    total, active = defaultdict(int), defaultdict(set)
    for op, ts in db.execute(select(QcItem.operator_id, QcItem.first_sent_at).where(
            nodate, QcItem.first_sent_at >= t_since, QcItem.first_sent_at <= t_hi)):
        d = S.tbilisi_date(ts)
        total[op] += 1
        active[op].add(d)
        if lo <= d <= hi and col_of(d) in pos:
            per[op][pos[col_of(d)]] += 1
    only = int(f["operator"]) if str(f.get("operator") or "").isdigit() else None
    ids, ops = _operators(db, set(total), only)
    cal_days = (hi - since).days + 1
    rows = []
    for i in ids + ([None] if None in total and only is None else []):
        n = total.get(i, 0)
        rows.append({"operator_id": i, "label": ops[i].full_name if i in ops else UNASSIGNED, "values": per[i],
                     "total": n, "active_days": len(active.get(i, ())),
                     "avg_active": round(n / len(active[i]), 1) if active.get(i) else 0,
                     "avg_calendar": round(n / cal_days, 1) if cal_days else 0})
    col_tot = [sum(r["values"][k] for r in rows) for k in range(len(cols))]
    out.update(rows=rows, totals={"columns": col_tot, "total": sum(r["total"] for r in rows), "calendar_days": cal_days},
               definitions="გავლილი = პირველი გაგზავნა (first_sent_at), თბილისის დროით. საშუალო — სულ ÷ აქტიური დღე "
                           "(≥1 გავლილი); კალენდარული საშუალოც ცალკეა. შვებულების / ტექნიკური დღის მონაცემი "
                           f"პლატფორმაში არ არის. სულ — {since.isoformat()}-იდან {hi.isoformat()}-მდე.")
    return out


def workbook(data):
    """რეპორტი → openpyxl Workbook (ნიმუშის განლაგება: სახელი | სვეტები | შეჯამება)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = data["title"][:31]
    head_fill, sum_fill = PatternFill("solid", fgColor="CFE2F3"), PatternFill("solid", fgColor="F8CBAD")
    labels = [c["label"] for c in data["columns"]]
    since = data["since"]
    if data["kind"] == "decisions":
        ws.append([""] + labels + [f"სულ შემოწმებული ({since}-იდან)", "პროც. მაჩვ."])
        for r in data["rows"]:
            ws.append([r["label"]] + r["values"] + [r["total"], (r["pct"] / 100) if r["pct"] is not None else None])
            if r["pct"] is not None:
                ws.cell(ws.max_row, len(labels) + 3).number_format = "0.00%"
    else:
        extra = ([f"საშუალო დღეში ({since}-იდან, აქტიური დღე)", f"სულ გავლილი ({since}-იდან)", "აქტიური დღეები",
                  "საშუალო (კალენდარული დღე)"] if data["kind"] == "daily" else [f"სულ ({since}-იდან)"])
        ws.append(["სპეციალისტი"] + labels + extra)
        for r in data["rows"]:
            tail = ([r["avg_active"], r["total"], r["active_days"], r["avg_calendar"]] if data["kind"] == "daily"
                    else [r["total"]])
            ws.append([r["label"]] + r["values"] + tail)
        ws.append(["სულ"] + data["totals"]["columns"] + ([None, data["totals"]["total"]] if data["kind"] == "daily"
                                                          else [data["totals"]["total"]]))
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), head_fill
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2):
        row[0].font = Font(bold=True)
        for c in row[len(labels) + 1:]:
            c.fill = sum_fill
    ws.column_dimensions["A"].width = 30
    ws.freeze_panes = "B2"
    ws.append([])
    ws.append([data["definitions"]])
    ws.append([f"წყარო: {data['source']}; ფილტრები: {data['filters'] or '—'}"])
    return wb
