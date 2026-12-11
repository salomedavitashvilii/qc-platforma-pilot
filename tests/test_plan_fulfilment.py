# -*- coding: utf-8 -*-
"""გეგმის შესრულება (სალომე, 2026-12-10): ნორმა 25 → 35 (2026-07-01-დან), ვალდებულება (%), 0%-იანი დღე, შაბათ-კვირა,
ნულოვანი მნიშვნელი; ერთი წესი დღიურ / კვირეულ რეპორტში, ოპერატორების ცხრილსა და შედარებაში, Excel-ში.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io
from pathlib import Path

import pytest

from openpyxl import load_workbook

from app import domain as D
from app.models import ReportAdjustment
from app.services import plan_fulfilment as PF
from app.services import stat_reports as SR
from tests.conftest import ctx as make_ctx, make_item
from tests.test_preqc_access import login

JUN = dt.date(2026, 6, 29)          # ორშაბათი (ნორმა 25)
JUL = dt.date(2026, 7, 1)           # ოთხშაბათი (ნორმა 35)


def test_norm_by_day_and_future_change_keeps_history(monkeypatch):
    assert PF.norm(dt.date(2026, 6, 30)) == 25 and PF.norm(JUL) == 35 and PF.norm(dt.date(2026, 12, 10)) == 35
    monkeypatch.setattr(D, "PLAN_NORMS", D.PLAN_NORMS + ((dt.date(2027, 1, 1), 40),))
    assert PF.norm(dt.date(2026, 12, 31)) == 35 and PF.norm(dt.date(2027, 1, 4)) == 40 and PF.norm(JUN) == 25


def test_examples_from_the_rules():
    s = PF.summarize
    assert s({JUN: 25}, {})["plan_pct"] == 100.0                               # ივნისი, სრული დღე
    assert s({JUL: 35}, {})["plan_pct"] == 100.0                               # ივლისი, სრული დღე
    assert s({JUN: 10}, {JUN: 0.5})["plan"] == 12.5                            # ივნისი, 50%
    r = s({JUL: 14}, {JUL: 0.5})
    assert r["plan"] == 17.5 and r["plan_pct"] == 80.0 and r["adj_day_avg"] == 28.0
    mixed = s({JUN: 25, JUL: 35}, {})                                          # ივნისი + ივლისი — თავ-თავისი ნორმით
    assert mixed["plan"] == 60 and mixed["plan_pct"] == 100.0 and mixed["adj_day_avg"] == 30.0


def test_zero_day_weekend_and_empty_denominator():
    thu, sat, sun = dt.date(2026, 7, 2), dt.date(2026, 7, 4), dt.date(2026, 7, 5)
    r = PF.summarize({JUL: 35}, {thu: 0.0})                                    # შვებულება — საშუალოს არ ამცირებს
    assert (r["plan"], r["plan_pct"], r["adj_day_avg"], r["equiv_days"]) == (35, 100.0, 35.0, 1.0)
    assert PF.summarize({JUL: 35}, {sat: 0.5})["plan"] == 35                   # შაბათი უმუშაოდ — არ ითვლება
    assert PF.summarize({JUL: 35, sun: 7}, {})["plan"] == 70                   # კვირა, თუ იმუშავა — ითვლება
    none = PF.summarize({}, {thu: 0.0})                                        # მხოლოდ 0%-იანი დღე
    assert none["plan"] == 0 and none["plan_pct"] is None and none["adj_day_avg"] is None
    assert PF.summarize({}, {})["plan_pct"] is None                            # არც მუშაობა, არც კორექტირება


def _checked(db, people, n, day, op="op"):
    it = make_item(db, people, f"84{n:05d}", f"z.{n}")
    it.verdict, it.state = D.POSITIVE, D.CLOSED
    it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(9, 0))
    it.operator_id = people[op].id
    return it


def _data(db, people):
    n = 0
    for day, k in ((JUN, 25), (JUL, 14)):                                     # 29.06 სრული; 01.07 — 50%
        for _ in range(k):
            n += 1
            _checked(db, people, n, day)
    db.add(ReportAdjustment(operator_id=people["op"].id, day=JUL, kind="field", obligation_pct=50))
    db.add(ReportAdjustment(operator_id=people["op"].id, day=dt.date(2026, 7, 2), kind=D.ADJ_VACATION))
    db.add(ReportAdjustment(operator_id=people["op"].id, day=dt.date(2026, 7, 3), kind="field", obligation_pct=50,
                            revoked_at=dt.datetime(2026, 7, 3, 12)))         # გაუქმებული — არ ითვლება
    db.add(ReportAdjustment(operator_id=people["op"].id, day=dt.date(2026, 6, 30), kind=D.ADJ_COUNT, delta=3))
    db.commit()


def test_reports_table_comparison_and_excel_use_the_same_rule(db, people):
    _data(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    q = "date_from=2026-06-29&date_to=2026-07-03&source=all"
    daily = qcm.get(f"/api/stats/reports/daily?{q}").json()
    row = next(r for r in daily["rows"] if r["operator_id"] == people["op"].id)
    assert row["total"] == 39                                                   # შემოწმებული — უცვლელი
    assert row["plan"] == 42.5 and row["plan_pct"] == round(100 * 39 / 42.5, 1) and row["adj_day_avg"] == 26.0
    assert row["col_plan_pct"][:3] == [100.0, None, 80.0]                       # 29.06 · 30.06 (მხოლოდ count) · 01.07
    weekly = qcm.get(f"/api/stats/reports/weekly?{q}").json()
    wrow = next(r for r in weekly["rows"] if r["operator_id"] == people["op"].id)
    assert wrow["plan_pct"] == row["plan_pct"] and wrow["col_plan_pct"] == [row["plan_pct"]]
    ops = qcm.get(f"/api/stats?{q}").json()["operators"]
    orow = next(r for r in ops if r["id"] == people["op"].id)
    assert (orow["plan_pct"], orow["adj_daily_avg"]) == (row["plan_pct"], 26.0)
    cmp = qcm.get(f"/api/stats/operators?{q}&by=week").json()
    crow = next(o for o in cmp["operators"] if o["id"] == people["op"].id)
    assert crow["totals"]["plan_pct"] == row["plan_pct"] and "plan_pct" in cmp["metrics"]
    wb = load_workbook(io.BytesIO(qcm.get(f"/stats/reports/daily.xlsx?{q}").content))
    head = [c.value for c in wb.worksheets[0][1]]
    vals = next([c.value for c in r] for r in wb.worksheets[0].iter_rows(min_row=2) if r[0].value == people["op"].full_name)
    assert vals[head.index("გეგმა (ოქმი)")] == 42.5
    assert abs(vals[head.index("გეგმის შესრულება %")] - row["plan_pct"] / 100) < 1e-9
    assert SR.PLAN_SHEET in wb.sheetnames
    full = load_workbook(io.BytesIO(qcm.get("/stats/full-report.xlsx?date_to=2026-07-03&date_from=2026-06-29").content))
    h1 = [c.value for c in full.worksheets[0][1]]
    assert h1[-3:] == ["კორექტირებული საშუალო", "გეგმა (ოქმი)", "გეგმის შესრულება %"] and SR.PLAN_SHEET in full.sheetnames


def test_checked_answers_light_api_period_and_access(db, people):
    qcm = login(people["qcm"], D.QC_MANAGER)
    r = qcm.get("/api/stats/checked-answers?date_from=2026-11-02&date_to=2026-11-20")
    assert r.status_code == 200
    body = r.json()
    assert body["period"]["date_from"] == "2026-11-02" and body["period"]["date_to"] == "2026-11-20"
    assert [w["key"] for w in body["weeks"]] == ["2026-11-02", "2026-11-09", "2026-11-16"]
    assert login(people["mgr"], D.FIELD_MANAGER).get("/api/stats/checked-answers").status_code == 403


# ── Codex QA, PR #48 @ e659ca6 (NO-GO): P2-01…P2-04 — რეგრესიის ტესტები ─────────────────────────────────────────
ROOT = Path(__file__).resolve().parents[1]
JS_STATS = (ROOT / "app" / "static" / "js" / "stats.js").read_text(encoding="utf-8")
JS_INS = (ROOT / "app" / "static" / "js" / "stats-insights.js").read_text(encoding="utf-8")


def _row(rows, uid, key="operator_id"):
    return next((r for r in rows if r[key] == uid), None)


def test_p2_01_period_percent_uses_exact_plan_not_rounded_rows(db, people):
    """გეგმა 6.25 (ნორმა 25 × 25%), შემოწმებული 25 → 400% ყველგან (არა 25 ÷ 6.2 = 403.2%)."""
    for n in range(25):
        _checked(db, people, n + 1, JUN)
    db.add(ReportAdjustment(operator_id=people["op"].id, day=JUN, kind="field", obligation_pct=25))
    db.commit()
    assert PF.summarize({JUN: 25}, {JUN: 0.25})["plan_exact"] == 6.25
    qcm = login(people["qcm"], D.QC_MANAGER)
    q = "date_from=2026-06-29&date_to=2026-06-29&source=all"
    daily = qcm.get(f"/api/stats/reports/daily?{q}").json()
    assert _row(daily["rows"], people["op"].id)["plan_pct"] == 400.0
    assert daily["totals"]["plan_pct"] == 400.0 and daily["totals"]["plan"] == round(6.25, 1)
    ops = qcm.get(f"/api/stats?{q}").json()["operators"]
    assert _row(ops, people["op"].id, "id")["plan_pct"] == 400.0 and _row(ops, people["op"].id, "id")["plan_exact"] == 6.25
    wb = load_workbook(io.BytesIO(qcm.get(f"/stats/reports/daily.xlsx?{q}").content))
    head = [c.value for c in wb.worksheets[0][1]]
    vals = next([c.value for c in r] for r in wb.worksheets[0].iter_rows(min_row=2) if r[0].value == people["op"].full_name)
    assert vals[head.index("გეგმის შესრულება %")] == 4.0
    # UI: პერიოდის % — სერვერის totals.plan_pct; დამრგვალებული r.plan-ების ჯამიდან აღარ ითვლება
    assert "T.plan_pct" in JS_STATS and "pct(planPct)" in JS_STATS
    assert "a + (r.plan || 0), 0);       // პერიოდის %" not in JS_STATS and "Math.round(1000 * fact / plan) / 10), `გეგმა" not in JS_STATS


def _plan_only(db, people):
    """op2 — კორექტირება 29.06 (ნორმა 25 × 50% → გეგმა 12.5), შემოწმებული 0. op — ერთი ნამდვილი შემოწმებული ოქმი."""
    db.add(ReportAdjustment(operator_id=people["op2"].id, day=JUN, kind="field", obligation_pct=50))
    _checked(db, people, 1, JUN)
    db.commit()


Q2 = "date_from=2026-06-29&date_to=2026-07-03"


def _plan_views(client, q, user):
    """(გეგმა, %) ოთხ ადგილას: ძირითადი სტატისტიკა, რეპორტი, შედარება, Excel; სტრიქონი არ არის → None."""
    main = _row(client.get(f"/api/stats?{q}").json()["operators"], user.id, "id")
    rep = _row(client.get(f"/api/stats/reports/daily?{q}").json()["rows"], user.id)
    cmp = _row(client.get(f"/api/stats/operators?{q}&by=week").json()["operators"], user.id, "id")
    ws = load_workbook(io.BytesIO(client.get(f"/stats/reports/daily.xlsx?{q}").content)).worksheets[0]
    head = [c.value for c in ws[1]]
    xl = next(([c.value for c in r] for r in ws.iter_rows(min_row=2) if r[0].value == user.full_name), None)
    return {"main": main and (main["plan"], main["plan_pct"]),
            "report": rep and (rep["plan"], rep["plan_pct"]),
            "compare": cmp and (cmp["totals"]["plan"], cmp["totals"]["plan_pct"]),
            "excel": xl and (xl[head.index("გეგმა (ოქმი)")], xl[head.index("გეგმის შესრულება %")])}


def _no_plan(v):
    """სტრიქონი არ ჩანს, ან ჩანს (აქტიური ოპერატორი — რეპორტი / შედარება) გეგმის გარეშე."""
    return v is None or (v[0] in (0, None) and v[1] in (None, "—"))


@pytest.mark.parametrize("extra", ["", "&source=all", "&operator={op2}"])
def test_p2_02_plan_only_operator_shown_without_item_filter(db, people, extra):
    _plan_only(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    v = _plan_views(qcm, Q2 + extra.format(op2=people["op2"].id), people["op2"])
    assert v == {"main": (12.5, 0.0), "report": (12.5, 0.0), "compare": (12.5, 0.0), "excel": (12.5, 0)}, v


@pytest.mark.parametrize("extra", ["&zone=99", "&protocol=NO-SUCH-1", "&source=legacy", "&source=new"])
def test_p2_02_item_filter_hides_adjustment_only_plan_everywhere(db, people, extra):
    """კორექტირებას ზონა / ოქმი / წყარო არ აქვს — შეუსაბამო ფილტრზე მისი გეგმა არსად ჩანს (ერთი წესი ოთხ ადგილას)."""
    _plan_only(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    v = _plan_views(qcm, Q2 + extra, people["op2"])
    assert v["main"] is None and all(_no_plan(x) for x in v.values()), v
    if extra == "&source=new":                    # ნამდვილი შემოწმება ფილტრს შეესაბამება — მისი გეგმა რჩება
        assert _plan_views(qcm, Q2 + extra, people["op"])["main"] == (25, 4.0)


def test_p2_02_operator_selection_and_role_scope(db, people):
    _plan_only(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    other = _plan_views(qcm, f"{Q2}&operator={people['op'].id}", people["op2"])     # სხვა ოპერატორი არჩეული
    assert other == {"main": None, "report": None, "compare": None, "excel": None}, other
    own = login(people["op"], D.QC_OPERATOR)                                       # QC ოპერატორი — მხოლოდ საკუთარი
    assert [r["id"] for r in own.get(f"/api/stats?{Q2}").json()["operators"]] == [people["op"].id]
    assert own.get(f"/api/stats/reports/daily?{Q2}").status_code == 403
    assert own.get(f"/api/stats/operators?{Q2}").status_code == 403
    mgr = login(people["mgr"], D.FIELD_MANAGER)
    assert mgr.get(f"/api/stats?{Q2}").json().get("operators", []) == []
    assert mgr.get(f"/api/stats/reports/daily?{Q2}").status_code == 403
    assert mgr.get(f"/api/stats/operators?{Q2}").status_code == 403


def test_p2_03_full_report_plan_columns_use_only_their_period(db, people):
    """ოპერატორმა მხოლოდ ივნისში იმუშავა (ახლა არააქტიურია); ნაგულისხმევი რეპორტი: საშუალო და გეგმა — 01.07-იდან,
    „სულ“ — მთელი დრო. გეგმა 0, % „—“ — ივნისის აქტივობა გეგმის სვეტებში არ ხვდება."""
    for n in range(25):
        _checked(db, people, n + 1, JUN)
    people["op"].active = False
    db.commit()
    rep = SR.full_report(db, make_ctx(people["qcm"], D.QC_MANAGER), {"date_to": "2026-07-10"})
    assert rep["since"] == "2026-07-01"
    row = _row(rep["daily"]["rows"], people["op"].id)
    assert row["total_all"] == 25                                                 # „სულ“ — უცვლელი
    assert (row["plan"], row["plan_pct"], row["adj_day_avg"], row["equiv_days"]) == (0, None, None, 0)
    assert all(v is None for v in row["col_plan_pct"])
    qcm = login(people["qcm"], D.QC_MANAGER)
    wb = load_workbook(io.BytesIO(qcm.get("/stats/full-report.xlsx?date_to=2026-07-10").content))
    ws = wb.worksheets[0]
    h1 = [c.value for c in ws[1]]
    vals = next([c.value for c in r] for r in ws.iter_rows(min_row=2) if r[0].value == people["op"].full_name)
    assert vals[h1.index("სულ შემოწმებული ოქმი")] == 25
    assert vals[h1.index("გეგმა (ოქმი)")] == 0 and vals[h1.index("გეგმის შესრულება %")] == "—"
    notes = " ".join(str(c.value) for r in ws.iter_rows() for c in r if c.value)
    assert "„გეგმა (ოქმი)“ და „გეგმის შესრულება %“ — იგივე პერიოდი (2026-07-01-იდან 2026-07-10-მდე)" in notes


def test_p2_04_section_period_wiring():
    """ახალი snapshot → checked-answers-ის არჩეული პერიოდი თავიდან (stats-chk-load.js; ქცევა — tests/js, node --test)."""
    assert "fetch: (api, qs) => getJSON(api, qs, true, () => false)" in JS_STATS    # ჩაწერა — მხოლოდ sectionApi-ში
    assert "() => true)" not in JS_STATS.split("window.QCP_STATS_CORE")[1].split("\n\n")[0]
    assert "e.retryAfterHeader = r.headers.get('Retry-After');" in JS_STATS
    assert "d.last_successful_refresh_at || d.computed_at" in JS_INS
    assert "if (prev && g && g !== prev && !CHK.def) chkLoad(true);" in JS_INS
    assert "window.QCP_CHK_LOADER.sectionApi(window.QCP_STATS_CORE)" in JS_INS and "SA.noteGen(g)" in JS_INS
    assert "window.QCP_CHK_LOADER.create(" in JS_INS and "CL.load(r, fresh);" in JS_INS and "CL.reset()" in JS_INS
    assert "CHK.seq" not in JS_INS and "CHK.data =" not in JS_INS                # ერთი წყარო — CL.state
    html = (ROOT / "app" / "templates" / "stats" / "index.html").read_text(encoding="utf-8")
    assert html.index("/static/js/stats-chk-load.js") < html.index("/static/js/stats-insights.js")


def test_p2_04_retry_behaviour_node():
    """შესრულებადი JS ტესტი (node --test): წარმატება → ახალი snapshot → 503 → ძველი რჩება → ცდა → განახლება."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Node არ არის — tests/js CI-ში ეშვება")
    r = subprocess.run([node, "--test", str(ROOT / "tests" / "js" / "stats_chk_load.test.cjs")],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
