# -*- coding: utf-8 -*-
"""გეგმის კორექტირება (ვალდებულება %, PR #48) რეპორტში და Excel-ში (სალომე, 2026-12-11).

  • მაგალითი: 07.12 შემოწმდა 21, ნორმა 35, სტანდარტული შესრულება 60%; ვალდებულება 60% → გეგმა 21, შესრულება 100%,
    სამუშაო დღის ეკვივალენტი 0.6, კორექტირებული დღიური საშუალო 21 ÷ 0.6 = 35.
  • რამდენიმე დღე: საშუალო = Σ შემოწმებული ÷ Σ ეკვივალენტი — არა დღიური პროცენტების / საშუალოების საშუალო.
  • შვებულება / ბიულეტინი / დეიოფი → ეკვივალენტი 0; „კორექტირება არ ეკუთვნის“ → 100%; ADJ_COUNT — სხვა მექანიზმია.
  • 01.07-მდე ნორმა 25 (უცვლელი).
  • ფაქტობრივი მაჩვენებლები (შემოწმებული, აქტიური დღის საშუალო, ვერდიქტები, უარყოფითი %, გადაწყვეტილებები…) —
    კორექტირებით არ იცვლება: JSON-შიც და Excel-შიც.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io
import re

import pytest
from openpyxl import load_workbook

from app import domain as D
from app.models import ReportAdjustment
from app.services import operator_stats as OS
from app.services import plan_fulfilment as PF
from app.services import stat_reports as SR
from app.services import stats as S
from app.services import stats_snapshots as SNAP
from tests.conftest import ctx as make_ctx, make_item
from tests.test_preqc_access import login

API = "/api/stats/plan"
SAME = {"origin": "http://testserver"}
MON, TUE, WED = dt.date(2026, 12, 7), dt.date(2026, 12, 8), dt.date(2026, 12, 9)
JUN29, JUL1 = dt.date(2026, 6, 29), dt.date(2026, 7, 1)          # ორშაბათი (ნორმა 25) · ოთხშაბათი (ნორმა 35)
N = [0]

# გეგმის / კორექტირების ველები — ერთადერთი, რაც კორექტირებამ შეიძლება შეცვალოს
PLAN_KEYS = {"plan", "plan_exact", "plan_pct", "equiv_days", "adj_day_avg", "adj_day_avg_exact", "adj_daily_avg", "col_plan_pct",
             "week_adj_avg_exact"}
VOLATILE = {"computed_at", "last_successful_refresh_at", "refreshing", "stale", "age_s"}   # snapshot-ის დრო — არა მონაცემი
# სტატუსის წარწერა კვირაზე (შვებულება / …) — თავად კორექტირების ჩვენება; Excel-ში ჩნდება მხოლოდ კვირაში, სადაც
# შემოწმება არ არის (ნული სიტყვით იცვლება) — ფაქტი არ იცვლება
ADJ_META = {"statuses"}
PLAN_HEADS = {"კორექტირებული დღიური საშუალო", "კორექტირებული საშუალო", "გეგმა (ოქმი)", "გეგმის შესრულება %"}


@pytest.fixture(autouse=True)
def _fresh_snapshots():
    SNAP.clear()
    yield
    SNAP.clear()


def _checked(db, people, day, k, op="op", verdict=D.POSITIVE, zone="11"):
    for _ in range(k):
        N[0] += 1
        it = make_item(db, people, f"87{N[0]:06d}", f"r.{N[0]}")
        it.verdict, it.state, it.zone = verdict, D.CLOSED, zone
        it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(10, 0))
        it.operator_id = people[op].id
    db.commit()


def _adjust(client, people, d1, d2, reason, pct, op="op"):
    """ჩვეულებრივი გზა — /stats/plan (Preview → შენახვა)."""
    body = {"operators": [people[op].id], "date_from": d1.isoformat(), "date_to": d2.isoformat(),
            "reason": reason, "pct": pct, "comment": ""}
    pv = client.post(f"{API}/preview", json=body, headers=SAME)
    assert pv.status_code == 200, pv.text
    r = client.post(API, json={**body, "version": pv.json()["version"]}, headers=SAME)
    assert r.status_code == 200, r.text
    SNAP.clear()


def _row(rows, uid, key="operator_id"):
    return next((r for r in rows if r[key] == uid), None)


def _report(client, people, d1, d2, kind="daily", extra=""):
    return _row(client.get(f"/api/stats/reports/{kind}?date_from={d1}&date_to={d2}&source=all{extra}").json()["rows"],
                people["op"].id)


def _xl_row(content, name, sheet=0):
    ws = load_workbook(io.BytesIO(content)).worksheets[sheet] if isinstance(sheet, int) else \
        load_workbook(io.BytesIO(content))[sheet]
    head = [c.value for c in ws[1]]
    vals = next([c.value for c in r] for r in ws.iter_rows(min_row=2) if r[0].value == name)
    return dict(zip(head, vals)), head, vals


def _col(row, prefix):
    return next(v for k, v in row.items() if isinstance(k, str) and k.startswith(prefix))


def _pf(rep):
    return (rep["total"], rep["plan"], rep["plan_pct"], rep["equiv_days"], rep["adj_day_avg"])


# ── 1. ზუსტი მაგალითი ─────────────────────────────────────────────────────────────────────────────────────────────

def test_example_21_checked_obligation_60_gives_plan_21_fulfilment_100_average_35(db, people):
    _checked(db, people, MON, 21)
    qcm = login(people["qcm"], D.QC_MANAGER)
    std = _report(qcm, people, MON, MON)                                       # სტანდარტული: ნორმა 35, 60%
    assert _pf(std) == (21, 35, 60.0, 1.0, 21.0)
    assert (std["active_days"], std["active_day_avg"]) == (1, 21.0)

    _adjust(qcm, people, MON, MON, "field", 60)
    r = _report(qcm, people, MON, MON)
    assert _pf(r) == (21, 21.0, 100.0, 0.6, 35.0)                              # 35 × 0.6 = 21; 21 ÷ 21; 21 ÷ 0.6
    assert r["col_plan_pct"] == [100.0]
    assert (r["active_days"], r["active_day_avg"], r["active_day_avg_exact"]) == (1, 21.0, 21.0)   # ფაქტი — უცვლელი
    assert PF.summarize({MON: 21}, {MON: 0.6})["plan_exact"] == pytest.approx(21.0)

    ops = _row(qcm.get(f"/api/stats?date_from={MON}&date_to={MON}&source=all").json()["operators"], people["op"].id, "id")
    assert (ops["checked"], ops["daily_avg"], ops["active_days"]) == (21, 21.0, 1)
    assert (ops["plan"], ops["plan_pct"], ops["equiv_days"], ops["adj_daily_avg"]) == (21.0, 100.0, 0.6, 35.0)
    cmp = _row(qcm.get(f"/api/stats/operators?date_from={MON}&date_to={MON}&source=all&by=day").json()["operators"],
               people["op"].id, "id")
    assert (cmp["totals"]["checked"], cmp["totals"]["daily_avg"]) == (21, 21.0)
    assert (cmp["totals"]["plan"], cmp["totals"]["plan_pct"], cmp["totals"]["adj_daily_avg"]) == (21.0, 100.0, 35.0)

    # Excel: A daily — ძირითადი ფურცელი და „გეგმის შესრულება“
    content = qcm.get(f"/stats/reports/daily.xlsx?date_from={MON}&date_to={MON}&source=all").content
    x, _, _ = _xl_row(content, people["op"].full_name)
    assert x["კორექტირებული დღიური საშუალო"] == 35.0 and x["გეგმა (ოქმი)"] == 21.0
    assert x["გეგმის შესრულება %"] == pytest.approx(1.0)
    assert _col(x, "დღიური საშუალო") == 35.0 and _col(x, "სულ შემოწმებული ოქმი") == 21   # Codex: ძირითადი — კორექტირებული
    assert x["აქტიური დღეები"] == 1 and x[MON.isoformat()] == 21
    p, _, _ = _xl_row(content, people["op"].full_name, SR.PLAN_SHEET)
    assert p["სამუშაო დღის ეკვივალენტი"] == 0.6 and p["კორექტირებული დღიური საშუალო"] == 35.0
    assert p[MON.isoformat()] == pytest.approx(1.0) and p["შესრულება %"] == pytest.approx(1.0)

    # ერთიანი რეპორტი (full-report.xlsx): საშუალო / გეგმა — 01.07-იდან
    content = qcm.get(f"/stats/full-report.xlsx?date_to={MON}").content
    f, _, _ = _xl_row(content, people["op"].full_name)
    assert f["კორექტირებული საშუალო"] == 35.0 and f["გეგმა (ოქმი)"] == 21.0
    assert f["გეგმის შესრულება %"] == pytest.approx(1.0) and f["სულ შემოწმებული ოქმი"] == 21
    assert f["1 ივლისიდან"] == pytest.approx(35.0)                             # Codex: ძირითადი საშუალო — კორექტირებული (21 ÷ 0.6)


# ── 2. რამდენიმე დღე: Σ შემოწმებული ÷ Σ ეკვივალენტი ────────────────────────────────────────────────────────────────

def test_multi_day_average_is_sum_checked_over_sum_equivalents_vacation_excluded(db, people):
    """21 @60% + 35 @100% + 0 შვებულებაზე → 56 ÷ (0.6 + 1 + 0) = 35; გეგმა 21 + 35 + 0 = 56 → 100%."""
    _checked(db, people, MON, 21)
    _checked(db, people, TUE, 35)
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, MON, MON, "field", 60)
    _adjust(qcm, people, WED, WED, "vacation", 50)                              # pct — სერვერზე 0
    assert db.query(ReportAdjustment).filter_by(day=WED).one().obligation_pct == 0
    r = _report(qcm, people, MON, WED)
    assert _pf(r) == (56, 56.0, 100.0, 1.6, 35.0)
    assert r["col_plan_pct"] == [100.0, 100.0, None]                            # შვებულების დღე — გეგმა 0 → „—“
    assert (r["active_days"], r["active_day_avg"]) == (2, 28.0)                 # ფაქტი: 56 ÷ 2 ნამუშევარი დღე
    content = qcm.get(f"/stats/reports/daily.xlsx?date_from={MON}&date_to={WED}&source=all").content
    x, _, _ = _xl_row(content, people["op"].full_name)
    assert (x["კორექტირებული დღიური საშუალო"], x["გეგმა (ოქმი)"], _col(x, "დღიური საშუალო")) == (35.0, 56.0, 35.0)
    p, _, _ = _xl_row(content, people["op"].full_name, SR.PLAN_SHEET)
    assert (p["სამუშაო დღის ეკვივალენტი"], p[WED.isoformat()]) == (1.6, "—")


@pytest.mark.parametrize("kind", ["vacation", "sick_leave", "day_off"])
def test_zero_obligation_kinds_have_zero_equivalent(db, people, kind):
    _checked(db, people, MON, 35)
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, TUE, TUE, kind, 80)
    assert _pf(_report(qcm, people, MON, TUE)) == (35, 35.0, 100.0, 1.0, 35.0)


def test_not_the_mean_of_daily_percentages_or_daily_averages(db, people):
    """21 @60% (100%) + 14 @100% (40%): შესრულება 35 ÷ 56 = 62.5% (არა 70%), საშუალო 35 ÷ 1.6 = 21.9 (არა 24.5)."""
    _checked(db, people, MON, 21)
    _checked(db, people, TUE, 14)
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, MON, MON, "field", 60)
    r = _report(qcm, people, MON, TUE)
    assert r["col_plan_pct"] == [100.0, 40.0]
    assert _pf(r) == (35, 56.0, 62.5, 1.6, 21.9)
    assert r["plan_pct"] != (100.0 + 40.0) / 2 and r["adj_day_avg"] != (35.0 + 14.0) / 2
    assert r["active_day_avg"] == 17.5                                          # ფაქტი: 35 ÷ 2
    week = _report(qcm, people, MON, TUE, "weekly")                             # კვირეული — იგივე ჯამური წესი
    assert (week["plan_pct"], week["adj_day_avg"], week["equiv_days"]) == (62.5, 21.9, 1.6)
    content = qcm.get(f"/stats/reports/weekly.xlsx?date_from={MON}&date_to={TUE}&source=all").content
    p, _, _ = _xl_row(content, people["op"].full_name, SR.PLAN_SHEET)
    assert p["კორექტირებული დღიური საშუალო"] == 21.9 and p["შესრულება %"] == pytest.approx(0.625)
    w, _, _ = _xl_row(content, people["op"].full_name, "კვირის საშუალო")       # კვირის საშუალო — ფაქტი (35 ÷ 2)
    assert list(w.values())[1] == 17.5


def test_no_adjust_is_full_obligation_and_count_adjustment_is_ignored(db, people):
    _checked(db, people, MON, 18)
    _checked(db, people, TUE, 35)
    db.add(ReportAdjustment(operator_id=people["op"].id, day=MON, kind="no_adjust", obligation_pct=100))
    db.add(ReportAdjustment(operator_id=people["op"].id, day=TUE, kind=D.ADJ_COUNT, delta=7))
    db.add(ReportAdjustment(operator_id=people["op"].id, day=WED, kind=D.ADJ_COUNT, delta=-3))
    db.commit()
    qcm = login(people["qcm"], D.QC_MANAGER)
    r = _report(qcm, people, MON, WED)
    assert _pf(r) == (53, 70.0, round(100 * 53 / 70, 1), 2.0, 26.5)            # 18 + 35; ნორმა 35 × 2; COUNT — არა
    assert r["values"] == [18, 35, 0] and r["active_day_avg"] == 26.5


# ── 3. ისტორიული ნორმა (01.07-მდე 25) ──────────────────────────────────────────────────────────────────────────────

def test_pre_july_day_uses_norm_25_and_mixed_period_keeps_each_norm(db, people):
    _checked(db, people, JUN29, 15)
    _checked(db, people, JUL1, 21)
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, JUN29, JUN29, "field", 60)
    _adjust(qcm, people, JUL1, JUL1, "field", 60)
    jun = _report(qcm, people, JUN29, JUN29)
    assert _pf(jun) == (15, 15.0, 100.0, 0.6, 25.0)                            # 25 × 0.6 = 15; 15 ÷ 0.6 = 25
    both = _report(qcm, people, JUN29, JUL1)
    assert _pf(both) == (36, 36.0, 100.0, 1.2, 30.0)                            # 15 + 21; 36 ÷ 1.2
    assert both["col_plan_pct"] == [100.0, None, 100.0]
    content = qcm.get(f"/stats/reports/daily.xlsx?date_from={JUN29}&date_to={JUL1}&source=all").content
    x, _, _ = _xl_row(content, people["op"].full_name)
    assert (x["გეგმა (ოქმი)"], x["კორექტირებული დღიური საშუალო"]) == (36.0, 30.0)
    assert x["გეგმის შესრულება %"] == pytest.approx(1.0) and _col(x, "დღიური საშუალო") == 30.0
    # ერთიანი რეპორტი: საშუალო / გეგმა — 01.07-იდან; „დან“ 01.07 → ივნისის დღე გეგმაში არ შედის, „სულ“ — 01.07-იდან
    f, _, _ = _xl_row(qcm.get(f"/stats/full-report.xlsx?date_to=2026-07-03&date_from={JUL1}").content,
                      people["op"].full_name)
    assert (f["გეგმა (ოქმი)"], f["კორექტირებული საშუალო"], f["სულ შემოწმებული ოქმი"]) == (21.0, 35.0, 21)
    # date_to-ს კვირა 29.06-ით იწყება → since = min(01.07, ორშაბათი) = 29.06: ორივე დღე, თავ-თავისი ნორმით
    f, _, _ = _xl_row(qcm.get("/stats/full-report.xlsx?date_to=2026-07-03").content, people["op"].full_name)
    assert (f["გეგმა (ოქმი)"], f["კორექტირებული საშუალო"], f["29 ივნისიდან"]) == (36.0, 30.0, pytest.approx(30.0))


# ── 4. ფილტრები ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_filters_operator_selection_and_item_filters(db, people):
    _checked(db, people, MON, 21)
    _checked(db, people, TUE, 35, "op2")
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, MON, MON, "field", 60)
    _adjust(qcm, people, WED, WED, "field", 50)                                 # დღე მხოლოდ კორექტირებით (შემოწმება 0)
    base = _report(qcm, people, MON, WED)
    assert _pf(base) == (21, 38.5, round(100 * 21 / 38.5, 1), 1.1, 19.1)        # 21 + 17.5 გეგმა; 21 ÷ 1.1
    one = _report(qcm, people, MON, WED, extra=f"&operator={people['op'].id}")
    assert _pf(one) == _pf(base)
    many = _report(qcm, people, MON, WED, extra=f"&operator={people['op'].id}&operator={people['op2'].id}")
    assert _pf(many) == _pf(base)
    assert _report(qcm, people, MON, WED, extra=f"&operator={people['op2'].id}") is None
    # ოქმის ფილტრი (ზონა): დღე მხოლოდ კორექტირებით არ ითვლება; ნამუშევარ დღეზე ვალდებულება — იგივე (P2-02)
    zone = _report(qcm, people, MON, WED, extra="&zone=11")
    assert _pf(zone) == (21, 21.0, 100.0, 0.6, 35.0)
    content = qcm.get(f"/stats/reports/daily.xlsx?date_from={MON}&date_to={WED}&source=all&zone=11").content
    x, _, _ = _xl_row(content, people["op"].full_name)
    assert (x["გეგმა (ოქმი)"], x["კორექტირებული დღიური საშუალო"]) == (21.0, 35.0)


# ── 5. ფაქტობრივი მაჩვენებლები კორექტირებით არ იცვლება ───────────────────────────────────────────────────────────

def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in PLAN_KEYS | VOLATILE | ADJ_META}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


def _cells(content, skip_heads=PLAN_HEADS):
    """ყველა ფურცლის ყველა უჯრა, გეგმის სვეტების და „გეგმის შესრულების“ ფურცლის გარდა."""
    wb = load_workbook(io.BytesIO(content))
    out = {}
    for ws in wb.worksheets:
        if ws.title in (SR.PLAN_SHEET, SR.FULL_SHEETS[1]):       # „პერიოდული შედეგები“ — კორექტირებული საშუალო (2026-12-21)
            continue
        head = [c.value for c in ws[1]]
        # ძირითადი დღიური საშუალო — Codex QA-ს შემდეგ კორექტირებულია (დღიური: „დღიური საშუალო (…)“, ერთიანი: „1 ივლისიდან“)
        skip = {n for n, h in enumerate(head) if h in skip_heads or (isinstance(h, str) and (
            h.startswith("დღიური საშუალო (") or re.fullmatch(r"\d+ \S+იდან", h)))}
        out[ws.title] = [[c.value for n, c in enumerate(r) if n not in skip] for r in ws.iter_rows()]
    return out


def _factual_snapshot(client, ctx, db, q):
    SNAP.clear()
    f = S.parse_filters({k: v for k, v in (p.split("=") for p in q.split("&"))})
    return {
        "daily": _strip(client.get(f"/api/stats/reports/daily?{q}").json()),
        "weekly": _strip(client.get(f"/api/stats/reports/weekly?{q}").json()),
        "decisions": _strip(client.get(f"/api/stats/reports/decisions?{q}").json()),
        "operators": _strip(client.get(f"/api/stats/operators?{q}&by=day").json()),
        "stats_ops": _strip(client.get(f"/api/stats?{q}").json()["operators"]),
        "series": _strip(OS.series(db, ctx, f, "day")),
        "xl_daily": _cells(client.get(f"/stats/reports/daily.xlsx?{q}").content),
        "xl_weekly": _cells(client.get(f"/stats/reports/weekly.xlsx?{q}").content),
        "xl_decisions": _cells(client.get(f"/stats/reports/decisions.xlsx?{q}").content),
        "xl_full": _cells(client.get("/stats/full-report.xlsx?date_to=2026-12-09").content),
    }


def test_adjustments_do_not_change_factual_counts_or_kpis(db, people):
    _checked(db, people, MON, 15)
    _checked(db, people, MON, 4, verdict=D.NEGATIVE)
    _checked(db, people, MON, 2, verdict=D.RECOMMENDATION)
    _checked(db, people, TUE, 30)
    _checked(db, people, TUE, 5, verdict=D.NEGATIVE)
    _checked(db, people, TUE, 9, "op2")
    qcm = login(people["qcm"], D.QC_MANAGER)
    cx = make_ctx(people["qcm"], D.QC_MANAGER)
    q = f"date_from={MON}&date_to={WED}&source=all"
    before = _factual_snapshot(qcm, cx, db, q)
    _adjust(qcm, people, MON, MON, "field", 60)
    _adjust(qcm, people, WED, WED, "vacation", 0)
    _adjust(qcm, people, TUE, TUE, "duty", 25, op="op2")
    db.add(ReportAdjustment(operator_id=people["op"].id, day=TUE, kind=D.ADJ_COUNT, delta=5))
    db.commit()
    after = _factual_snapshot(qcm, cx, db, q)
    for k in before:
        assert after[k] == before[k], k
    r = _report(qcm, people, MON, WED)                                          # ფაქტი: ჯამი, უარყოფითი, აქტიური დღეები
    assert (r["total"], r["negative"], r["negative_pct"], r["active_days"], r["active_day_avg"]) == \
        (56, 9, round(100 * 9 / 56, 1), 2, 28.0)
    assert _pf(r) == (56, 56.0, 100.0, 1.6, 35.0)                               # კორექტირებული — მხოლოდ გეგმის ველები
    dec = {x["key"]: x["total"] for x in before["decisions"]["rows"]}
    assert (dec[D.POSITIVE], dec[D.NEGATIVE], dec[D.RECOMMENDATION], dec["checked"]) == (54, 9, 2, 65)


def test_codex_full_report_main_average_is_adjusted_selected_period_too(db, people):
    """Codex QA (2026-12-11, stat_reports.py:503): ერთიანი რეპორტის ძირითადი საშუალო („1 ივლისიდან“ და მომხმარებლის
    არჩეული „დან“) და დღიური Excel-ის ძირითადი სვეტი — კორექტირებული; ფაქტობრივი რაოდენობები უცვლელია."""
    _checked(db, people, MON, 21)
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, MON, MON, "field", 60)
    for url in (f"/stats/full-report.xlsx?date_to={MON}", f"/stats/full-report.xlsx?date_to={MON}&date_from={MON}"):
        f, _, _ = _xl_row(qcm.get(url).content, people["op"].full_name)
        main = next(v for k, v in f.items() if isinstance(k, str) and (k.endswith("-იდან") or "იდან" in k))
        assert main == pytest.approx(35.0) and f["სულ შემოწმებული ოქმი"] == 21, f
    x, _, _ = _xl_row(qcm.get(f"/stats/reports/daily.xlsx?date_from={MON}&date_to={MON}&source=all").content,
                      people["op"].full_name)
    assert _col(x, "დღიური საშუალო") == 35.0 and x[MON.isoformat()] == 21 and x["აქტიური დღეები"] == 1


# ── 6. „პერიოდული შედეგები“ (ერთიანი რეპორტი) — კვირის საშუალო კორექტირებული ეკვივალენტით (სალომე, 2026-12-21) ─────

def _periodic(client, name, q=f"date_to={WED}"):
    content = client.get(f"/stats/full-report.xlsx?{q}").content
    return list(_xl_row(content, name, SR.FULL_SHEETS[1])[0].values())[1:], content


def test_periodic_sheet_week_average_uses_adjusted_equivalent(db, people):
    """21 @60% + 14 @100% + შვებულება: 35 ÷ 1.6 = 21.875 (ადრე 35 ÷ 2 = 17.5); სხვა კვირა და სხვა ოპერატორი უცვლელია."""
    prev = MON - dt.timedelta(days=7)
    _checked(db, people, MON, 21)
    _checked(db, people, TUE, 14)
    _checked(db, people, prev, 11)
    _checked(db, people, prev + dt.timedelta(days=1), 10)
    _checked(db, people, MON, 9, "op2")
    qcm, name = login(people["qcm"], D.QC_MANAGER), people["op"].full_name
    before, raw = _periodic(qcm, name)
    assert before == [0, 0, 10.5, 17.5]                                         # კორექტირების გარეშე — როგორც აქამდე
    other = _periodic(qcm, people["op2"].full_name)[0]
    assert other == [0, 0, 0, 9]

    _adjust(qcm, people, MON, MON, "field", 60)
    _adjust(qcm, people, WED, WED, "vacation", 0)                               # ეკვივალენტს არ ზრდის
    after, content = _periodic(qcm, name)
    assert after == [0, 0, 10.5, pytest.approx(35 / 1.6)]
    assert _periodic(qcm, people["op2"].full_name)[0] == other
    p = list(_xl_row(content, name, SR.PLAN_SHEET)[0].values())
    assert p[-1] == 3.6                                                         # 1.6 + წინა კვირის 2 დღე — იგივე ეკვივალენტი
    ws = load_workbook(io.BytesIO(content))[SR.FULL_SHEETS[1]]
    assert {c.number_format for r in ws.iter_rows(min_row=2, max_row=3, min_col=2, max_col=5) for c in r} == {"0"}
    # ფაქტობრივი რაოდენობა — უცვლელი
    a, b = _xl_row(raw, name)[0], _xl_row(content, name)[0]
    assert a["სულ შემოწმებული ოქმი"] == b["სულ შემოწმებული ოქმი"] == 56
    assert [v for v in list(a.values())[1:4]] == [v for v in list(b.values())[1:4]]


def test_periodic_sheet_unworked_adjusted_day_statuses_and_zero_equivalent(db, people):
    _checked(db, people, MON, 21)
    _checked(db, people, TUE, 10, "op2")
    qcm = login(people["qcm"], D.QC_MANAGER)
    _adjust(qcm, people, TUE, TUE, "field", 50)                                 # შემოწმების გარეშე დღე, ვალდებულება 50%
    _adjust(qcm, people, MON - dt.timedelta(days=7), MON - dt.timedelta(days=3), "vacation", 0)
    _adjust(qcm, people, TUE, TUE, "vacation", 0, op="op2")                     # შვებულებაში იმუშავა → ეკვივალენტი 0
    vals, content = _periodic(qcm, people["op"].full_name)
    assert vals == [0, 0, D.REPORT_ADJ_KINDS[D.ADJ_VACATION], pytest.approx(21 / 1.5)]
    assert _periodic(qcm, people["op2"].full_name)[0] == [0, 0, 0, "—"]          # როგორც „გეგმის შესრულებაში“
    assert _xl_row(content, people["op2"].full_name, SR.PLAN_SHEET)[0]["კორექტირებული დღიური საშუალო"] == "—"
    # ოქმის ფილტრი: დღე მხოლოდ კორექტირებით არ ითვლება (P2-02)
    assert _periodic(qcm, people["op"].full_name, f"date_to={WED}&zone=11")[0][-1] == 21
