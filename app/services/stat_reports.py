# -*- coding: utf-8 -*-
"""
სტატისტიკის Excel რეპორტები (2026-11-17) — ნიმუშების მიხედვით; QC მენეჯერი, ადმინი, კოორდინატორი, სამსახურის უფროსი.

ფილტრები = `stats.conditions` (ახალი / ისტორიული / ყველა — ნაგულისხმევი „ყველა“, ზონა, ოპერატორი, მდგომარეობა, სახეობა,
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
from . import plan_fulfilment as PF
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
    today = S.stats_today()
    hi = min(S._day(f.get("date_to")) or today, today)
    lo = S._day(f.get("date_from")) or hi - dt.timedelta(days=4 if kind != "weekly" else 27)
    lo = min(lo, hi)
    since = S._day(f.get("since")) or lo
    if not f.get("since_exact"):                  # ზუსტი „დან“ (ერთიანი რეპორტი) — ორშაბათამდე / lo-მდე არ ფართოვდება
        since = min(since, lo)
    return lo, hi, since


def _columns(lo, hi, kind):
    """სვეტები lo..hi; MAX_COLUMNS-ზე გრძელ პერიოდში — ბოლო (უახლესი) MAX_COLUMNS სვეტი, hi-ით დამთავრებული.
    ადრე ზღვარი პერიოდის დასაწყისიდან ითვლებოდა: 2026-05-01..2026-12-10 → მხოლოდ 01.05–28.08, უახლესი თვეები
    ფაილიდან ქრებოდა. ძველი დღეები „სულ“-სა და საშუალოში ისევ ითვლება (build: since..hi)."""
    step = dt.timedelta(days=7 if kind == "weekly" else 1)
    first = (lo - dt.timedelta(days=lo.weekday())) if kind == "weekly" else lo
    last = (hi - dt.timedelta(days=hi.weekday())) if kind == "weekly" else hi
    cols, cur = [], max(first, last - step * (MAX_COLUMNS - 1))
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
        per = defaultdict(lambda: [0] * len(cols))
        tot = defaultdict(int)
        ff = {**f, "date_from": since.isoformat(), "date_to": hi.isoformat()}
        for d, counts in S.decision_days(db, ctx, ff).items():
            for metric, count in counts.items():
                tot[metric] += count
                if lo <= d <= hi and col_of(d) in pos:
                    per[metric][pos[col_of(d)]] += count
        checked = tot["checked"]
        rows = []
        for v, label in VERDICT_ROWS:
            if v == D.CLARIFICATION and not tot.get(v):
                continue
            rows.append({"key": v, "label": label, "values": per[v], "total": tot.get(v, 0),
                         "pct": round(100.0 * tot.get(v, 0) / checked, 2) if checked else None,
                         "share": tot.get(v, 0) / checked if checked else None})      # ზუსტი — Excel-ისთვის
        rows.append({"key": "checked", "label": "სულ შემოწმდა", "values": per["checked"], "total": checked, "pct": None})
        out.update(rows=rows, totals={"checked": checked},
                   undated=S.undated_decisions(db, ctx, f),
                   definitions="სტატუსი მიენიჭა (checked_at), თბილისის დროით; სულ და % — "
                               f"{since.isoformat()}-იდან {hi.isoformat()}-მდე; ფილტრები — /stats-ის იგივე.")
        return out

    op_col = S.checked_operator()
    dated = S.conditions(ctx, {**f, "date_from": since.isoformat(), "date_to": hi.isoformat()}, db=db,
                         operator_col=op_col)
    per = defaultdict(lambda: [0] * len(cols))
    total, neg, active = defaultdict(int), defaultdict(int), defaultdict(set)
    daycnt = defaultdict(lambda: defaultdict(int))             # ოპერატორი → დღე → შემოწმებული (გეგმის შესრულებისთვის)
    col_days = defaultdict(lambda: defaultdict(set))           # ოპერატორი → სვეტი → აქტიური დღეები (კვირეულისთვის)
    for op, ts, is_neg, excel in db.execute(select(op_col, QcItem.checked_at, QcItem.verdict == D.NEGATIVE,
                                                   S.legacy_calendar(QcItem.checked_at))
                                     .where(dated)):
        d = S.work_day(ts, excel)
        total[op] += 1
        neg[op] += 1 if is_neg else 0
        active[op].add(d)
        daycnt[op][d] += 1
        if lo <= d <= hi and col_of(d) in pos and not (f.get("weekdays_only") and d.weekday() >= 5):
            per[op][pos[col_of(d)]] += 1                      # weekdays_only — ერთიანი რეპორტის კვირა (ორშ–პარ)
            col_days[op][pos[col_of(d)]].add(d)
    # ერთი ოპერატორი — მხოლოდ თუ სიაში (operators) რამდენიმე არ არის არჩეული; რამდენიმეზე `operator` = ბოლო მნიშვნელობაა
    only = int(f["operator"]) if str(f.get("operator") or "").isdigit() and not f.get("operators") else None
    ids, ops = _operators(db, set(total) | PF.operators_for(db, f, since, hi), only)   # გეგმა > 0, შემოწმებული 0
    if f.get("operators"):
        ids = [i for i in ids if i in set(f["operators"])]
    rows = []
    for i in ids + ([None] if None in total and only is None and not f.get("operators") else []):
        n = total.get(i, 0)
        rows.append({"operator_id": i, "label": ops[i].full_name if i in ops else UNASSIGNED, "values": per[i],
                     "total": n, "negative": neg.get(i, 0), "active_days": len(active.get(i, ())),
                     "active_day_avg": round(n / len(active[i]), 1) if active.get(i) else 0,
                     "active_day_avg_exact": n / len(active[i]) if active.get(i) else 0,     # დამრგვალების გარეშე
                     "negative_pct": round(100.0 * neg.get(i, 0) / n, 1) if n else None,
                     "week_avg": [round(v / len(col_days[i][k]), 1) if col_days[i].get(k) else 0
                                  for k, v in enumerate(per[i])],
                     "week_avg_exact": [v / len(col_days[i][k]) if col_days[i].get(k) else 0
                                        for k, v in enumerate(per[i])]})
    # გეგმის შესრულება (services/plan_fulfilment): პერიოდი since..hi — როგორც „სულ“ და საშუალო; სვეტზე — მისი დღეები
    obl = PF.obligations(db, [r["operator_id"] for r in rows], since, hi)
    wk, adj = f.get("weekdays_only"), not PF.item_filtered(f)     # ოქმის ფილტრი — დღე მხოლოდ კორექტირებით არა (P2-02)
    for r in rows:
        cnt, ob = daycnt.get(r["operator_id"], {}), obl.get(r["operator_id"], {})
        r.update(PF.summarize(cnt, ob, adj_days=adj))
        per = PF.grouped(cnt, ob, key=lambda d: col_of(d) if col_of(d) in pos else None,
                         keep=lambda d: lo <= d <= hi and not (wk and d.weekday() >= 5), adj_days=adj)
        r["col_plan_pct"] = [per.get(c["key"], {}).get("plan_pct") for c in cols]
        # კვირის კორექტირებული საშუალო („პერიოდული შედეგები“): შემოწმებული ÷ ეკვივალენტი; ეკვივალენტი 0 — როგორც main_avg
        r["week_adj_avg_exact"] = [main_avg({**per.get(c["key"], {}), "active_day_avg_exact": r["week_avg_exact"][k]},
                                            exact=True) for k, c in enumerate(cols)]
    col_tot = [sum(r["values"][k] for r in rows) for k in range(len(cols))]
    if kind == "daily":                                       # დაბრუნებული პასუხების დამუშავება (2026-11-18)
        out["recheck_extra"] = _add_rechecks(db, ctx, f, rows, cols, pos, col_of, lo, hi, since,
                                             allowed={only} if only is not None else
                                             (set(f["operators"]) if f.get("operators") else None))
    plan_sum = sum(r["plan_exact"] for r in rows)            # ზუსტი გეგმით; დამრგვალება — მხოლოდ საჩვენებლად
    fact = sum(r["total"] for r in rows)
    out.update(rows=rows, totals={"columns": col_tot, "total": fact, "plan": round(plan_sum, 1),
                                  "plan_pct": round(100.0 * fact / plan_sum, 1) if plan_sum else None},
               statuses=_statuses(db, ids, lo, hi) if kind == "weekly" else {},
               definitions="შემოწმებული = სტატუსი მიენიჭა (checked_at), თბილისის დროით — /stats-ის იგივე ჭრილი. "
                           "აქტიური დღის საშუალო = შემოწმებული ÷ დღეები, როცა ≥1 ოქმი შემოწმდა. უარყოფითი გადაწყვეტილებების % = უარყოფითი ÷ "
                           f"შემოწმებული. სულ — {since.isoformat()}-იდან {hi.isoformat()}-მდე.")
    return out


RECHECK_LABEL = "დაბრუნებული პასუხების დამუშავება"


def _add_rechecks(db, ctx, f, rows, cols, pos, col_of, lo, hi, since, allowed=None):
    """Report A: QC ოპერატორის მიერ დამუშავებული დაბრუნებული (ველის) პასუხები — იგივე წესი, რაც ოპერატორების
    სტატისტიკის `rechecked`-ში (operator_stats): მოვლენა qc_confirmed / qc_returned / clarification_resolved,
    actor_role = QC ოპერატორი, **ვინც შეასრულა**, მოვლენის რეალური დროით (თბილისი); ერთი მოვლენა = ერთი დამუშავება.
    ოქმის ფილტრები — /stats-ის იგივე (თარიღის გარეშე); სვეტები — იგივე დღეები; სულ — since-იდან. მხოლოდ კითხვა.
    დამმუშავებელს ძირითად ცხრილში სტრიქონი თუ არ აქვს (მაგ. არააქტიური ოპერატორი, პერიოდში შემოწმებული ოქმის გარეშე),
    მისი დამუშავება არ იკარგება: ბრუნდება ცალკე სიით (`recheck_extra`) — მხოლოდ ამ ბლოკისთვის, ძირითადი ცხრილი უცვლელია.
    `allowed` — ოპერატორის ფილტრი (ერთი / რამდენიმე); None — ყველა."""
    from ..models import QcEvent
    nodate = S.event_item_conditions(db, ctx, f)
    t1, t2 = S._date(since.isoformat()), S._date(hi.isoformat(), True)
    by_op = {r["operator_id"]: r for r in rows}
    for r in rows:
        r["rechecked"], r["rechecked_total"] = [0] * len(cols), 0
    q = (select(QcEvent.actor_id, QcEvent.at).join(QcItem, QcItem.id == QcEvent.item_id)
         .where(nodate, QcEvent.action.in_(S.RECHECK_ACTIONS), QcEvent.actor_role == D.QC_OPERATOR,
                QcEvent.at >= t1, QcEvent.at <= t2))
    if allowed:
        q = q.where(QcEvent.actor_id.in_(allowed))
    extra = {}
    for actor, ts in db.execute(q):
        r = by_op.get(actor)
        if r is None:
            if actor is None or (allowed is not None and actor not in allowed):
                continue                                        # ოპერატორის ფილტრის გარეთ — არ ითვლება
            r = extra.get(actor)
            if r is None:                                       # სტრიქონი ძირითად ცხრილში არ აქვს — მხოლოდ ამ ბლოკში
                r = extra[actor] = {"operator_id": actor, "rechecked": [0] * len(cols), "rechecked_total": 0,
                                    "recheck_only": True}
        d = S.tbilisi_date(ts)
        r["rechecked_total"] += 1
        if lo <= d <= hi and col_of(d) in pos and not (f.get("weekdays_only") and d.weekday() >= 5):
            r["rechecked"][pos[col_of(d)]] += 1
    if not extra:
        return []
    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(extra))).all())
    for i, r in extra.items():
        r["label"] = names.get(i) or UNASSIGNED
    return sorted(extra.values(), key=lambda r: r["label"])


PLAN_SHEET = "გეგმის შესრულება"
PLAN_NOTE = ("გეგმა = დღის ნორმა (2026-07-01-მდე 25, მერე 35) × ვალდებულება; შვებულება / ბიულეტინი / დეიოფი — 0%, სხვა "
             "კორექტირება — მითითებული %, ნამუშევარი დღე კორექტირების გარეშე — 100%. დღე მუშაობისა და კორექტირების "
             "გარეშე არ ითვლება; შაბათ-კვირა — მხოლოდ თუ იმუშავა. შესრულება = შემოწმებული ÷ გეგმა; კორექტირებული "
             "საშუალო = შემოწმებული ÷ სამუშაო დღის ეკვივალენტი. „—“ — გეგმა 0.")


def _plan_sheet(wb, rows, labels, since):
    from openpyxl.styles import Alignment, Font
    ws = wb.create_sheet(PLAN_SHEET)
    ws.append(["სპეციალისტი"] + labels + [f"გეგმა ({since}-იდან)", "შესრულება %", "კორექტირებული დღიური საშუალო",
                                          "სამუშაო დღის ეკვივალენტი"])
    for r in rows:
        vals = [(v / 100) if v is not None else "—" for v in r.get("col_plan_pct", [])]
        ws.append([r["label"]] + vals + [r.get("plan"), (r["plan_pct"] / 100) if r.get("plan_pct") is not None else "—",
                                         r.get("adj_day_avg") if r.get("adj_day_avg") is not None else "—",
                                         r.get("equiv_days")])
        for c in ws[ws.max_row][1:len(labels) + 1] + (ws.cell(ws.max_row, len(labels) + 3),):
            c.number_format = "0.0%"
    for c in ws[1]:
        c.font = Font(bold=True)
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    ws.column_dimensions["A"].width = 30
    ws.freeze_panes = "B2"
    ws.append([])
    ws.append([PLAN_NOTE])
    return ws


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
        extra = [f"დღიური საშუალო ({since}-იდან, კორექტირებული)", f"სულ შემოწმებული ოქმი ({since}-იდან)", "უარყოფითი გადაწყვეტილებების %",
                 "აქტიური დღეები", "კორექტირებული დღიური საშუალო", "გეგმა (ოქმი)", "გეგმის შესრულება %"]
        ws.append(["სპეციალისტი"] + labels + extra)
        for r in data["rows"]:
            ws.append([r["label"]] + r["values"] + [main_avg(r), r["total"],
                                                    (r["negative_pct"] / 100) if r["negative_pct"] is not None else None,
                                                    r["active_days"], r.get("adj_day_avg"), r.get("plan"),
                                                    (r["plan_pct"] / 100) if r.get("plan_pct") is not None else None])
            ws.cell(ws.max_row, len(labels) + 4).number_format = "0.0%"
            ws.cell(ws.max_row, len(labels) + 8).number_format = "0.0%"
        ws.append(["სულ"] + data["totals"]["columns"] + [None, data["totals"]["total"]])
    recheck_head = None
    rrows = data["rows"] + data.get("recheck_extra", [])   # + დამმუშავებლები ძირითადი ცხრილის სტრიქონის გარეშე
    if data["kind"] == "daily" and any("rechecked" in r for r in rrows):
        ws.append([])                                       # ცალკე ბლოკი — ძირითადი ცხრილი უცვლელია
        ws.append([RECHECK_LABEL] + labels + [None, f"სულ ({since}-იდან)"])
        recheck_head = ws.max_row
        for r in rrows:
            ws.append([r["label"]] + r["rechecked"] + [None, r["rechecked_total"]])
        ws.append(["სულ"] + [sum(r["rechecked"][k] for r in rrows) for k in range(len(labels))]
                  + [None, sum(r["rechecked_total"] for r in rrows)])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), head_fill
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2):
        row[0].font = Font(bold=True)
        for c in row[len(labels) + 1:]:
            c.fill = sum_fill
    if recheck_head:
        for c in ws[recheck_head]:
            c.font, c.fill = Font(bold=True), head_fill
    ws.column_dimensions["A"].width = 30
    ws.freeze_panes = "B2"
    if data["kind"] in ("daily", "weekly"):      # გეგმის შესრულება სვეტების მიხედვით (plan_fulfilment)
        _plan_sheet(wb, data["rows"], labels, since)
    if data["kind"] == "weekly":                 # კვირის აქტიური დღის საშუალო (ნიმუშის B ცხრილის მსგავსი რიცხვები)
        w2 = wb.create_sheet("კვირის საშუალო")
        w2.append(["სპეციალისტი"] + labels)
        for r in data["rows"]:
            status = data["statuses"].get(r["operator_id"], {})
            w2.append([r["label"]] + [status[c["key"]] if not r["values"][i] and c["key"] in status else v
                                      for i, (c, v) in enumerate(zip(data["columns"], r["week_avg"]))])
        for c in w2[1]:
            c.font, c.fill = Font(bold=True), head_fill
        w2.column_dimensions["A"].width = 30
        w2.append([])
        w2.append(["კვირის საშუალო = კვირის შემოწმებული ÷ ამ კვირის აქტიური დღეები."])
    ws.append([])
    ws.append([data["definitions"]])
    ws.append([f"წყარო: {data['source']}; ფილტრები: {data['filters'] or '—'}"])
    if data["kind"] == "decisions" and data["undated"]["checked"]:
        _write_undated(ws, data["undated"])
    return wb


def _write_undated(ws, counts):
    ws.append(["ისტორიული გადაწყვეტილებები თარიღის გარეშე", counts["checked"]])
    for verdict, label in VERDICT_ROWS:
        if verdict in counts:
            ws.append([label, counts[verdict]])



# ══════════════════════════════════════════════════════════════════════
#  ერთიანი რეპორტი (2026-11-18): ერთი XLSX, სამი ფურცელი — ნიმუშების მიხედვით. რიცხვები — build()-იდან (იგივე
#  წყარო და წესი, რაც A/B/C-ში და /stats-ში): შემოწმებული = checked_at, თბილისის დროით; არქივი არ ითვლება.
#  ნაგულისხმევი: წყარო — ყველა (ახალი + ისტორიული), სვეტები — მხოლოდ ორშ–პარ, „სულ“ / საშუალო — D.REPORT_SINCE-იდან.
# ══════════════════════════════════════════════════════════════════════
FULL_SHEETS = ("სპეციალისტების სტატისტიკა", "პერიოდული შედეგები", "QC შედეგების შეჯამება")
# T-063 §5: მეოთხე შიტი „შემოწმებული პასუხების სტატისტიკა“ — „სპეციალისტების სტატისტიკის“ გვერდით (index 1), მხოლოდ
# QC მენეჯერს / ადმინს (services/checked_answers.allowed). FULL_SHEETS-ის ინდექსები (0, 1, 2) უცვლელია.
CHECKED_SHEET = "შემოწმ. პასუხების სტატისტიკა"        # Excel: შიტის სახელი ≤ 31 სიმბოლო


def sheet_names(with_checked: bool) -> list:
    return [FULL_SHEETS[0]] + ([CHECKED_SHEET] if with_checked else []) + list(FULL_SHEETS[1:]) + [PLAN_SHEET]
NO_SOURCE = "წყარო არ არის"
ALL_TIME = dt.date(2000, 1, 1)                    # „სულ“ — მთელი დრო (სალომე, 2026-11-18); საშუალო — REPORT_SINCE-იდან
MONTHS_FROM = ("იანვრიდან", "თებერვლიდან", "მარტიდან", "აპრილიდან", "მაისიდან", "ივნისიდან", "ივლისიდან",
               "აგვისტოდან", "სექტემბრიდან", "ოქტომბრიდან", "ნოემბრიდან", "დეკემბრიდან")


def main_avg(r, exact=False):
    """რეპორტის ძირითადი დღიური საშუალო (Codex QA, 2026-12-11): კორექტირებული — შემოწმებული ÷ სამუშაო დღის ეკვივალენტი
    (plan_fulfilment.summarize, არსებული ფორმულა). ეკვივალენტი 0 — „—“ (თუ შემოწმებული იყო) / 0 (მონაცემი არ არის).
    ფაქტობრივი აქტიური დღის საშუალო (active_day_avg) მონაცემში უცვლელია."""
    adj = r.get("adj_day_avg_exact" if exact else "adj_day_avg")
    if adj is not None:
        return adj
    return "—" if r.get("active_day_avg_exact") else 0


def _weekday_idx(cols):
    return [n for n, c in enumerate(cols) if dt.date.fromisoformat(c["key"]).weekday() < 5]


def full_period(f):
    """(lo, hi, since): hi — date_to ან დღეს (შაბათ-კვირას — წინა პარასკევი); lo — hi-ის კვირის ორშაბათი;
    since — `since` ან D.REPORT_SINCE (1 ივლისი)."""
    today = S.stats_today()
    hi = min(S._day(f.get("date_to")) or today, today)
    while hi.weekday() >= 5:
        hi -= dt.timedelta(days=1)
    lo = hi - dt.timedelta(days=hi.weekday())
    since = min(S._day(f.get("since")) or D.REPORT_SINCE, lo)
    return lo, hi, since


def _statuses(db, ids, lo, hi):
    """ოპერატორი → კვირის ორშაბათი → სტატუსის წარწერა (ReportAdjustment: შვებულება / ბიულეტინი / …, გაუქმებულის
    გარდა; რამდენიმე — D.ADJ_STATUS_KINDS-ის რიგით). ცხრილი ცარიელია → {}."""
    from ..models import ReportAdjustment
    out = defaultdict(dict)
    rank = {k: n for n, k in enumerate(D.ADJ_STATUS_KINDS)}
    rows = db.execute(select(ReportAdjustment.operator_id, ReportAdjustment.day, ReportAdjustment.kind)
                      .where(ReportAdjustment.revoked_at.is_(None), ReportAdjustment.kind.in_(D.ADJ_STATUS_KINDS),
                             ReportAdjustment.day >= lo, ReportAdjustment.day <= hi,
                             ReportAdjustment.operator_id.in_([i for i in ids if i is not None] or [-1])))
    for op, day, kind in rows:
        wk = (day - dt.timedelta(days=day.weekday())).isoformat()
        cur = out[op].get(wk)
        if cur is None or rank[kind] < rank[cur]:
            out[op][wk] = kind
    return {op: {wk: D.REPORT_ADJ_KINDS[k] for wk, k in m.items()} for op, m in out.items()}


def error_rates(db, ctx, f, start, hi) -> dict:
    """Unique error items / checked items for the same cohort and checking operator."""
    from sqlalchemy import case
    cond = S.conditions(ctx, {**f, "date_from": start.isoformat(), "date_to": hi.isoformat()}, db=db)
    # 2026-11-19 (სალომე): ისტორიულიც შედის — შეცდომა = stats.operator_error_clause (ისტორიული: „არ ვეთანხმები“ +
    # „დადებითი“; ახალი: QC მენეჯერის დადასტურებული), ერთხელ ოქმზე; მნიშვნელი — ყველა შემოწმებული ოქმი
    err = case((S.operator_error_clause(db), 1), else_=0)
    rows = db.execute(select(S.checked_operator(), err).where(cond)).all()
    out = defaultdict(lambda: [0, 0])
    for op, e in rows:
        d = out[op]
        d[0] += e
        d[1] += 1
    return {k: tuple(v) for k, v in out.items()}


def full_report(db, ctx, f, source=None) -> dict:
    """სამივე ფურცლის მონაცემი: daily (ფურცელი 1), weekly (2), decisions (3) — build()-ით, ერთი და იგივე ფილტრებით.
    source — მხოლოდ თუ პირდაპირ მითითებულია; ნაგულისხმევად „ყველა“ (ახალი + ისტორიული). ფილტრები (stats.conditions:
    ოპერატორ(ებ)ი, ვერდიქტი, სახეობა, მენეჯერი, ზონა, QC შეცდომა…) — სამივე ფურცელზე და „ხარვეზი %“-ზე ერთნაირად.
    date_to — რეპორტის კვირა; date_from — „სულ“-ის და საშუალოს დასაწყისი (ნაგულისხმევი: სულ — მთელი დრო,
    საშუალო — D.REPORT_SINCE)."""
    selected_source = source if source in S.SOURCES else f.get("source")
    f = {**f, "source": selected_source if selected_source in S.SOURCES else S.SOURCE_ALL}
    lo, hi, since = full_period(f)
    start = S._day(f.get("date_from"))                # ზუსტად — ორშაბათამდე არ ფართოვდება (2026-11-18)
    since = start or since
    tot_from = start or ALL_TIME
    base = {**f, "date_to": hi.isoformat(), "since": since.isoformat(), "since_exact": bool(start)}
    daily = build(db, ctx, {**base, "date_from": lo.isoformat()}, "daily")              # საშუალო — since-იდან
    whole = build(db, ctx, {**base, "date_from": lo.isoformat(), "since": tot_from.isoformat()}, "daily")
    tot = {r["operator_id"]: r["total"] for r in whole["rows"]}
    known = {r["operator_id"] for r in daily["rows"]}
    extra = [r for r in whole["rows"] if r["operator_id"] not in known]
    adj = not PF.item_filtered(f)                 # იგივე ფილტრის წესი, რაც build-ში (P2-02)
    obl = PF.obligations(db, [r["operator_id"] for r in extra], since, hi)
    for r in extra:                               # ვინც მხოლოდ since-მდე მუშაობდა — სტრიქონი მაინც (ჯამი სრულია)
        ob = obl.get(r["operator_id"], {})        # გეგმა — since..hi (იგივე, რაც საშუალოს სვეტში); since-მდე მუშაობა არ ითვლება
        per = PF.grouped({}, ob, key=lambda d: d.isoformat(), keep=lambda d: lo <= d <= hi, adj_days=adj)
        daily["rows"].append({**r, "active_day_avg": 0, "active_day_avg_exact": 0,
                              **PF.summarize({}, ob, keep=lambda d: since <= d <= hi, adj_days=adj),
                              "col_plan_pct": [per.get(c["key"], {}).get("plan_pct") for c in daily["columns"]]})
    show_err = scope_errors(ctx)
    rates = error_rates(db, ctx, f, tot_from, hi) if show_err else {}
    for r in daily["rows"]:
        r["total_all"] = tot.get(r["operator_id"], 0)
        e, n = rates.get(r["operator_id"], (0, 0))
        r["errors"], r["error_base"] = e, n
        r["error_rate"] = (e / n) if (show_err and n) else None
    decisions = build(db, ctx, {**base, "date_from": lo.isoformat(), "since": tot_from.isoformat()}, "decisions")
    w_lo = lo - dt.timedelta(days=7 * (D.REPORT_WEEKS_DEFAULT - 1))
    weekly = build(db, ctx, {**base, "date_from": w_lo.isoformat(), "since": max(w_lo, start or w_lo).isoformat(),
                             "weekdays_only": True}, "weekly")
    for c in weekly["columns"]:                           # კვირა = ორშ–პარ (ნიმუში: 19.10–23.10)
        m = dt.date.fromisoformat(c["key"])
        c["label"] = f"{m:%d.%m}–{m + dt.timedelta(days=4):%d.%m}"
    applied = {k: v for k, v in f.items() if v and k in FILTER_LABELS}
    from . import checked_answers as CA                  # T-063 §5 — იგივე კვირა და „სულ“-ის დასაწყისი
    checked = CA.build(db, start or lo, hi, f, ctx) if CA.allowed(ctx) else None   # T-064: კვირის ბლოკები
    return {"daily": daily, "checked_answers": checked, "weekly": weekly, "decisions": decisions, "date_from": lo.isoformat(),
            "date_to": hi.isoformat(), "since": since.isoformat(), "source": f["source"],
            "total_from": start.isoformat() if start else None, "show_errors": show_err, "filters": applied}


FILTER_LABELS = {"operator": "QC ოპერატორი", "operators": "QC ოპერატორები", "verdict": "ვერდიქტი", "kind": "სახეობა",
                 "manager": "საველე მენეჯერი", "zone": "ზონა", "qc_error": "QC შეცდომა", "date_from": "დან"}


def scope_errors(ctx) -> bool:
    from .. import scope
    return scope.can_see_qc_error_stats(ctx)


def full_workbook(rep):
    """ერთიანი რეპორტი → openpyxl Workbook (სამი ფურცელი, ნიმუშების განლაგებით და ფორმატით)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter as L
    thin = Side(style="thin", color="808080")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)

    def fill(c):
        return PatternFill("solid", fgColor=c)
    HEAD, GREY, ORANGE, BLUE = fill("CFE2F3"), fill("D9D9D9"), fill("F8CBAD"), fill("BDD7EE")
    ROW = {D.NEGATIVE: fill("E6B8B7"), D.POSITIVE: fill("D8E4BC"), D.RECOMMENDATION: fill("FFF2CC"),
           D.CLARIFICATION: fill("E4DFEC"), "checked": fill("DDEBF7")}
    SUM = {D.NEGATIVE: fill("DA9694"), D.POSITIVE: fill("C4D79B"), D.RECOMMENDATION: fill("FFD966"),
           D.CLARIFICATION: fill("CCC0DA"), "checked": BLUE}
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    since = dt.date.fromisoformat(rep["since"])

    def style(ws, ncols, first_width=26, width=13, rows=None):
        last = rows or ws.max_row
        for row in ws.iter_rows(min_row=1, max_row=last, max_col=ncols):
            for c in row:
                c.border, c.alignment = box, center
        for c in ws[1][:ncols]:
            c.font = Font(bold=True)
            if c.fill.fgColor.rgb in (None, "00000000"):
                c.fill = HEAD
        ws.column_dimensions["A"].width = first_width
        for k in range(2, ncols + 1):
            ws.column_dimensions[L(k)].width = width
        ws.row_dimensions[1].height = 42
        ws.freeze_panes = "B2"

    wb = Workbook()
    # ── 1. სპეციალისტების სტატისტიკა ──
    d = rep["daily"]
    idx = _weekday_idx(d["columns"])
    n = len(idx)
    ws = wb.active
    ws.title = FULL_SHEETS[0]
    ws.append(["სპეციალისტი"] + [d["columns"][i]["label"] for i in idx]
              + [f"{since.day} {MONTHS_FROM[since.month - 1]}", "სულ შემოწმებული ოქმი", "ხარვეზი %",
                 "კორექტირებული საშუალო", "გეგმა (ოქმი)", "გეგმის შესრულება %"])
    for k, r in enumerate(d["rows"]):
        er = r.get("error_rate")
        ws.append([r["label"]] + [r["values"][i] for i in idx]
                  + [main_avg(r, exact=True), r["total_all"], er if er is not None else "—",
                     r.get("adj_day_avg") if r.get("adj_day_avg") is not None else "—", r.get("plan", 0),
                     (r["plan_pct"] / 100) if r.get("plan_pct") is not None else "—"])
        row = ws.max_row
        ws.cell(row, n + 7).number_format = "0.0%"
        ws.cell(row, n + 2).number_format = "0"
        ws.cell(row, n + 4).number_format = "0.0%"
        ws.cell(row, n + 2).fill = GREY
        ws.cell(row, n + 3).fill = ws.cell(row, n + 4).fill = ORANGE
        if k % 2:
            ws.cell(row, 1).fill = GREY
    rows1 = ws.max_row
    ws.cell(1, n + 2).fill = GREY
    ws.cell(1, n + 3).fill = ws.cell(1, n + 4).fill = ORANGE
    style(ws, n + 7, rows=rows1)
    ws.column_dimensions[L(n + 3)].width = 16
    ws.append([])
    for t in (d["definitions"],
              f"„{ws.cell(1, n + 2).value}“ = დღიური საშუალო {rep['since']}-იდან (კორექტირებული: შემოწმებული ÷ სამუშაო დღის ეკვივალენტი); „კორექტირებული საშუალო“, "
              f"„გეგმა (ოქმი)“ და „გეგმის შესრულება %“ — იგივე პერიოდი ({rep['since']}-იდან {rep['date_to']}-მდე); "
              f"„სულ შემოწმებული ოქმი“ — "
              f"{(rep['total_from'] + '-იდან ') if rep.get('total_from') else 'მთელი დრო, '}{rep['date_to']}-მდე. "
              f"წყარო: {rep['source']}. არქივირებული ოქმი არ ითვლება.",
              "„ხარვეზი %“ = დადასტურებული QC შეცდომის ოქმები ÷ ოპერატორის შემოწმებული ოქმები (იგივე პერიოდი და ფილტრები). "
              "შეცდომა: QC მენეჯერმა ველი გაამართლა (სრულად ან ნაწილობრივ, კოდებით); QC მენეჯრის შეფასება „არასწორი "
              "ხარვეზი“; „გამორჩენილი ხარვეზი“ დადებით ოქმზე. ისტორიულ ოქმზე შეცდომაა „არ ვეთანხმები“ და საბოლოო "
              "„დადებითი“ ერთად. ოპერატორი — ვინც სტატუსი პირველად მიანიჭა."
              if rep.get("show_errors") else "„ხარვეზი %“ — თქვენს როლს არ უჩანს.",
              "ფილტრები: " + (", ".join(f"{FILTER_LABELS[k]}: {v}" for k, v in rep.get("filters", {}).items())
                              or "— (სტანდარტული რეპორტი)")):
        ws.append([t])

    # ── 1ბ. შემოწმებული პასუხების სტატისტიკა (T-063 §5; მხოლოდ QC მენეჯერი / ადმინი) ──
    if rep.get("checked_answers") is not None:
        from . import checked_answers as CA
        ca = CA.write_sheet(wb, rep["checked_answers"])
        wb.move_sheet(ca, offset=1 - wb.index(ca))

    # ── 2. პერიოდული შედეგები ──
    w = rep["weekly"]
    w2 = wb.create_sheet(FULL_SHEETS[1])
    w2.append(["სპეციალისტი"] + [c["label"] for c in w["columns"]])
    for k, r in enumerate(w["rows"]):
        st = w["statuses"].get(r["operator_id"], {})
        w2.append([r["label"]] + [st[c["key"]] if (not r["values"][j] and c["key"] in st)
                                  else r["week_adj_avg_exact"][j]
                                  for j, c in enumerate(w["columns"])])
        for j in range(len(w["columns"])):              # ზუსტი მნიშვნელობა; ჩვენება — Excel-ის დამრგვალებით
            w2.cell(w2.max_row, j + 2).number_format = "0"
        if k % 2:
            w2.cell(w2.max_row, 1).fill = GREY
    style(w2, len(w["columns"]) + 1, width=14)
    w2.append([])
    w2.append(["მნიშვნელობა = კვირის შემოწმებული ÷ ამ კვირის სამუშაო დღის ეკვივალენტი (როგორც „გეგმის შესრულების“ "
               "ფურცელზე): ნამუშევარი დღე კორექტირების გარეშე — 1, კორექტირებული დღე — მითითებული %, შვებულება / "
               "ბიულეტინი / დეიოფი — 0. „—“ — ეკვივალენტი 0. "
               "სტატუსი (შვებულება / ბიულეტინი / …) — ხელით შესწორებებიდან (report_adjustments), თუ კვირაში "
               "შემოწმება არ არის."])

    # ── 3. QC შედეგების შეჯამება ──
    c3 = rep["decisions"]
    idx3 = _weekday_idx(c3["columns"])
    m = len(idx3)
    w3 = wb.create_sheet(FULL_SHEETS[2])
    w3.append([""] + [c3["columns"][i]["label"] for i in idx3] + ["სულ შემოწმებული ოქმი", "პროც. მაჩვ."])
    for r in c3["rows"]:
        w3.append([r["label"]] + [r["values"][i] for i in idx3]
                  + [r["total"], r.get("share")])
        row = w3.max_row
        for col in range(1, m + 2):
            w3.cell(row, col).fill = ROW.get(r["key"], HEAD)
        w3.cell(row, m + 2).fill = w3.cell(row, m + 3).fill = SUM.get(r["key"], BLUE)
        w3.cell(row, m + 2).font = Font(size=13)
        w3.cell(row, m + 3).font = Font(size=13)
        w3.cell(row, m + 3).number_format = "0.00%"
        w3.cell(row, 1).font = Font(bold=True)
    style(w3, m + 3, first_width=22)
    w3.column_dimensions[L(m + 2)].width = 16
    for r in range(2, w3.max_row + 1):
        w3.cell(r, 1).font = Font(bold=True)
    w3.append([])
    w3.append([f"სტატუსი მიენიჭა (checked_at), თბილისის დროით. დღეები — მიმდინარე კვირა (ორშ–პარ); „სულ“ და % — მთელი "
               f"დრო, {rep['date_to']}-მდე. წყარო: {rep['source']}. არქივირებული ოქმი არ ითვლება."])
    if c3["undated"]["checked"]:
        _write_undated(w3, c3["undated"])
    wk = rep["weekly"]                                   # გეგმის შესრულება კვირების მიხედვით (plan_fulfilment)
    _plan_sheet(wb, wk["rows"], [c["label"] for c in wk["columns"]], wk["since"])
    return wb
