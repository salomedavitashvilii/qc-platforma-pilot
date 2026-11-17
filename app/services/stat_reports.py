# -*- coding: utf-8 -*-
"""
სტატისტიკის Excel რეპორტები (2026-11-17) — ნიმუშების მიხედვით; QC მენეჯერი, ადმინი, კოორდინატორი, სამსახურის უფროსი.

ფილტრები = `stats.conditions` (ახალი / ისტორიული / ყველა — ნაგულისხმევი „ახალი“, ზონა, ოპერატორი, მდგომარეობა, სახეობა,
ვერდიქტი, კოდი…), ამიტომ რიცხვები /stats-ის იმავე ფილტრებით ემთხვევა:
  A daily     ოპერატორი × დღე — **შემოწმებული** (სტატუსი მიენიჭა, checked_at; = /api/stats `trend_by_operator` და
              `trend_daily`) არჩეულ პერიოდში; „სულ“, „უარყოფითი გადაწყვეტილებების %“ (უარყოფითი ÷ შემოწმებული; ნიმუშის „ხარვეზი %“ არ არის — მისი ფორმულა დაუდგენელია) და „აქტიური დღის საშუალო“ —
              `since`-იდან (ნაგულისხმევად პერიოდის დასაწყისი) date_to-მდე. აქტიური დღის საშუალო = შემოწმებული ÷ დღეები,
              როცა ≥1 ოქმი შემოწმდა (სალომე, 2026-11-17).
  B weekly    ოპერატორი × კვირა (ორშაბათი–კვირა) — შემოწმებული, კვირის ჯამი; მეორე ფურცელზე — კვირის აქტიური დღის
              საშუალო. შვებულება / ტექნიკური — „მონაცემი არ არის“ (წყარო პლატფორმაში არ არის; 0 ≠ შვებულება).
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

    dated = S.conditions(ctx, {**f, "date_from": since.isoformat(), "date_to": hi.isoformat()}, db=db)
    per = defaultdict(lambda: [0] * len(cols))
    total, neg, active = defaultdict(int), defaultdict(int), defaultdict(set)
    col_days = defaultdict(lambda: defaultdict(set))           # ოპერატორი → სვეტი → აქტიური დღეები (კვირეულისთვის)
    for op, ts, is_neg in db.execute(select(QcItem.operator_id, QcItem.checked_at, QcItem.verdict == D.NEGATIVE)
                                     .where(dated)):
        d = S.tbilisi_date(ts)
        total[op] += 1
        neg[op] += 1 if is_neg else 0
        active[op].add(d)
        if lo <= d <= hi and col_of(d) in pos:
            per[op][pos[col_of(d)]] += 1
            col_days[op][pos[col_of(d)]].add(d)
    only = int(f["operator"]) if str(f.get("operator") or "").isdigit() else None
    ids, ops = _operators(db, set(total), only)
    if f.get("operators"):
        ids = [i for i in ids if i in set(f["operators"])]
    rows = []
    for i in ids + ([None] if None in total and only is None and not f.get("operators") else []):
        n = total.get(i, 0)
        rows.append({"operator_id": i, "label": ops[i].full_name if i in ops else UNASSIGNED, "values": per[i],
                     "total": n, "negative": neg.get(i, 0), "active_days": len(active.get(i, ())),
                     "active_day_avg": round(n / len(active[i]), 1) if active.get(i) else 0,
                     "negative_pct": round(100.0 * neg.get(i, 0) / n, 1) if n else None,
                     "week_avg": [round(v / len(col_days[i][k]), 1) if col_days[i].get(k) else 0
                                  for k, v in enumerate(per[i])]})
    col_tot = [sum(r["values"][k] for r in rows) for k in range(len(cols))]
    out.update(rows=rows, totals={"columns": col_tot, "total": sum(r["total"] for r in rows)},
               leave="მონაცემი არ არის",
               definitions="შემოწმებული = სტატუსი მიენიჭა (checked_at), თბილისის დროით — /stats-ის იგივე ჭრილი. "
                           "აქტიური დღის საშუალო = შემოწმებული ÷ დღეები, როცა ≥1 ოქმი შემოწმდა. უარყოფითი გადაწყვეტილებების % = უარყოფითი ÷ "
                           f"შემოწმებული. სულ — {since.isoformat()}-იდან {hi.isoformat()}-მდე. "
                           "შვებულება / ტექნიკური: მონაცემი არ არის.")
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
        extra = [f"აქტიური დღის საშუალო ({since}-იდან)", f"სულ შემოწმებული ოქმი ({since}-იდან)", "უარყოფითი გადაწყვეტილებების %",
                 "აქტიური დღეები"]
        ws.append(["სპეციალისტი"] + labels + extra)
        for r in data["rows"]:
            ws.append([r["label"]] + r["values"] + [r["active_day_avg"], r["total"],
                                                    (r["negative_pct"] / 100) if r["negative_pct"] is not None else None,
                                                    r["active_days"]])
            ws.cell(ws.max_row, len(labels) + 4).number_format = "0.0%"
        ws.append(["სულ"] + data["totals"]["columns"] + [None, data["totals"]["total"]])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), head_fill
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2):
        row[0].font = Font(bold=True)
        for c in row[len(labels) + 1:]:
            c.fill = sum_fill
    ws.column_dimensions["A"].width = 30
    ws.freeze_panes = "B2"
    if data["kind"] == "weekly":                 # კვირის აქტიური დღის საშუალო (ნიმუშის B ცხრილის მსგავსი რიცხვები)
        w2 = wb.create_sheet("კვირის საშუალო")
        w2.append(["სპეციალისტი"] + labels)
        for r in data["rows"]:
            w2.append([r["label"]] + r["week_avg"])
        for c in w2[1]:
            c.font, c.fill = Font(bold=True), head_fill
        w2.column_dimensions["A"].width = 30
        w2.append([])
        w2.append(["კვირის საშუალო = კვირის შემოწმებული ÷ ამ კვირის აქტიური დღეები. შვებულება / ტექნიკური: მონაცემი არ არის."])
    ws.append([])
    ws.append([data["definitions"]])
    ws.append([f"წყარო: {data['source']}; ფილტრები: {data['filters'] or '—'}"])
    return wb
