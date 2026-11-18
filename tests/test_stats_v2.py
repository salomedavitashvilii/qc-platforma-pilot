# -*- coding: utf-8 -*-
"""/stats 2026-11-11: სისტემური / სპორადული / გასავლელი KPI, კოდები qc-dashboard-main-ის წესით, კოორდინატორის ახალი
უფლებები (ოპერატორები, შეზღუდული), ამოღებული ელემენტები და „?“ განმარტებები. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app import domain as D
from app.models import DefectCode, QcItemCode
from app.security import Ctx
from app.services import stats as S
from conftest import make_item
from test_preqc_access import login

JS = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "stats.js").read_text(encoding="utf-8")
NOW = dt.datetime(2026, 11, 5, 10, 0)


def checked(db, people, n, kind=D.SYSTEMATIC, verdict=D.POSITIVE, codes=(), state=D.CLOSED, **kw):
    it = make_item(db, people, protocol=f"81{n:05d}", **kw)
    it.kind, it.verdict, it.state, it.checked_at, it.first_sent_at = kind, verdict, state, NOW, NOW
    for c in codes:
        db.add(QcItemCode(item_id=it.id, code=c))
    db.commit()
    return it


@pytest.fixture
def world(db, people):
    checked(db, people, 1, verdict=D.NEGATIVE, codes=("GEO-01", "DOC-02"))
    checked(db, people, 2, verdict=D.NEGATIVE, codes=("GEO-01",))
    checked(db, people, 3, kind=D.SPORADIC, verdict=D.NEGATIVE, codes=("GEO-01", "ATR-04"))
    checked(db, people, 4, kind=D.SPORADIC, verdict=D.RECOMMENDATION, codes=("DOC-02",))   # რეკომენდაცია — წილში არა
    checked(db, people, 5, verdict=D.POSITIVE)
    p = make_item(db, people, protocol="8199999")                                      # გასავლელი (PENDING)
    assert p.state == D.PENDING
    return people


def api(people, who, role):
    with login(people[who], role) as c:
        return c.get("/api/stats").json()


# ── KPI ──
def test_kpi_splits_systematic_and_sporadic_and_keeps_pending_rule(db, world):
    k = S.kpi(db, Ctx(world["admin"], D.ADMIN), S.parse_filters({}))
    assert (k["systematic"], k["sporadic"], k["checked"]) == (3, 2, 5)
    assert k["systematic"] + k["sporadic"] == k["checked"] and k["pending"] == 1
    assert k["defect_rate"] == 60.0                       # 3 უარყოფითი ÷ 5 შემოწმებული — უცვლელი წესი
    f = S.kpi(db, Ctx(world["admin"], D.ADMIN), S.parse_filters({"kind": D.SPORADIC}))
    assert (f["systematic"], f["sporadic"]) == (0, 2)


@pytest.mark.parametrize("who,role,has", [("admin", D.ADMIN, True), ("qcm", D.QC_MANAGER, True), ("coord", D.COORDINATOR, True),
                                          ("op", D.QC_OPERATOR, True), ("head", D.HEAD_OF_SERVICE, False),
                                          ("mgr", D.FIELD_MANAGER, False), ("sv", D.SURVEYOR, False)])
def test_pending_card_only_where_it_already_was(db, world, who, role, has):
    assert ("pending" in api(world, who, role)["kpi"]) is has


def test_kpi_ui_labels_renamed_and_removed():
    for label in ("შემოწმებული (სისტემური)", "შემოწმებული (სპორადული)", "'გასავლელი'", "'გასწორდა'",
                  "ველის გასავლელი ოქმები", "QC დასადასტურებელი ოქმები"):
        assert label in JS, label
    for gone in ("ოქმი ≥1 კრიტიკულით", "უარყოფითიდან გასწორდა", "დადასტურებული (M)", "tile('ველზე ღია'",
                 "tile('QC-ის გადასამოწმებელი'", "დაზუსტების პროცესში", "პასუხის დრო (მედიანა)", "renderInsights",
                 "სპორადული · ", "ჯერ გასავლელი"):
        assert gone not in JS, gone


# ── კოდები ──
def test_codes_count_negative_protocols_once_and_share_of_all_occurrences(db, world):
    rows = S.codes(db, Ctx(world["admin"], D.ADMIN), S.parse_filters({}))
    got = {r["code"]: (r["count"], r["share"], r["recommendation"]) for r in rows}
    # უარყოფითი: GEO-01 ×3, DOC-02 ×1, ATR-04 ×1 → სულ 5 დაფიქსირება; DOC-02 რეკომენდაციაში — ცალკე
    assert got["GEO-01"] == (3, 60.0, 0) and got["DOC-02"] == (1, 20.0, 1) and got["ATR-04"] == (1, 20.0, 0)
    assert [r["code"] for r in rows][0] == "GEO-01"
    tied = [r["code"] for r in rows if r["count"] == 1]
    assert tied == ["DOC-02", "ATR-04"] or tied == sorted(tied, key=lambda c: list(S._catalog()["codes"]).index(c))
    assert round(sum(r["share"] for r in rows if r["count"]), 1) == 100.0


def test_codes_names_and_severity_from_catalog_when_reference_table_is_empty(db, world):
    assert db.query(DefectCode).count() == 0              # Hosted-ის მსგავსად: defect_codes ცარიელია
    rows = {r["code"]: r for r in S.codes(db, Ctx(world["admin"], D.ADMIN), S.parse_filters({}))}
    cat = S._catalog()["codes"]
    for code in ("GEO-01", "DOC-02", "ATR-04"):
        assert rows[code]["name"] == cat[code]["name"] and rows[code]["severity"] == cat[code]["sev"]
        assert rows[code]["description"] == cat[code]["desc"]


def test_codes_reference_table_wins_over_catalog(db, world):
    db.add(DefectCode(code="GEO-01", name="ცნობარის სახელი (სინთ.)", group="ჯგუფი", severity="Critical", sort=0))
    db.commit()
    row = next(r for r in S.codes(db, Ctx(world["admin"], D.ADMIN), S.parse_filters({})) if r["code"] == "GEO-01")
    assert row["name"] == "ცნობარის სახელი (სინთ.)" and row["severity"] == "Critical"


def test_codes_respect_role_scope(db, world, people):
    other = make_item(db, people, protocol="8188888", surveyors=("other",))
    other.kind, other.verdict, other.state, other.checked_at = D.SYSTEMATIC, D.NEGATIVE, D.CLOSED, NOW
    db.add(QcItemCode(item_id=other.id, code="SLR-01"))
    db.commit()
    sv = {r["code"] for r in S.codes(db, Ctx(people["sv"], D.SURVEYOR), S.parse_filters({}))}
    assert "SLR-01" not in sv and "GEO-01" in sv
    assert "SLR-01" in {r["code"] for r in S.codes(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))}


# ── როლები ──
@pytest.mark.parametrize("who,role,ops,qcerr,falsefix", [
    ("admin", D.ADMIN, True, True, True), ("qcm", D.QC_MANAGER, True, True, True),
    ("coord", D.COORDINATOR, True, True, True), ("op", D.QC_OPERATOR, True, False, False),
    ("head", D.HEAD_OF_SERVICE, True, True, False),          # 2026-11-18: უფროსს — ოპერატორები + QC შეცდომები
    ("mgr", D.FIELD_MANAGER, False, False, True),
    ("sv", D.SURVEYOR, False, False, False)])
def test_section_visibility_per_role(db, world, who, role, ops, qcerr, falsefix):
    d = api(world, who, role)
    assert ("operators" in d) is ops
    r = d.get("restricted") or {}
    assert ("qc_errors" in r) is qcerr and ("false_fix_by_manager" in r) is falsefix


def test_coordinator_sees_operator_table_and_restricted_on_the_page(db, world):
    with login(world["coord"], D.COORDINATOR) as c:
        html = c.get("/stats").text
        d = c.get("/api/stats").json()
    assert 'id="t-operators"' in html and 'id="t-qcerr"' in html and 'id="t-falsefix"' in html
    assert {o["name"] for o in d["operators"]} == {world["op"].full_name}


def test_field_manager_false_fix_stays_in_own_scope(db, world, people):
    foreign = make_item(db, people, protocol="8177777", managers=("mgr2",), surveyors=("other",))
    foreign.kind, foreign.verdict, foreign.state, foreign.checked_at = D.SYSTEMATIC, D.NEGATIVE, D.CLOSED, NOW
    foreign.false_fix_count, foreign.return_count = 4, 4
    db.commit()
    d = api(people, "mgr", D.FIELD_MANAGER)
    names = {r["name"] for r in d["restricted"]["false_fix_by_manager"]}
    assert people["mgr2"].full_name not in names and "operators" not in d and "qc_errors" not in d["restricted"]
    coord = api(people, "coord", D.COORDINATOR)
    assert people["mgr2"].full_name in {r["name"] for r in coord["restricted"]["false_fix_by_manager"]}


def test_item_page_flags_did_not_widen(db, people):
    from app import scope
    c = Ctx(people["coord"], D.COORDINATOR)
    assert not scope.can_see_restricted_stats(c) and not scope.can_see_false_fix(c)       # ოქმის გვერდი — უცვლელი


# ── გვერდი: ამოღებული სექცია, „?“ განმარტებები, კოდების ფანჯრები ──
@pytest.mark.parametrize("who,role", [("admin", D.ADMIN), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE),
                                      ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_page_structure_for_every_role(db, world, who, role):
    with login(world[who], role) as c:
        html = c.get("/stats").text
    assert "შეჯამება და დასკვნები" not in html and 'id="insights"' not in html
    assert 'id="ch-codes"' in html and 'id="t-codes"' in html and 'id="codes-foot"' in html
    assert "წილი გამოითვლება ხარვეზის კოდების საერთო დაფიქსირებიდან" in html
    # 2026-11-11 (დახვეწა): ძველი „?“ აღარ არის; ფილტრებში და სათაურებში — არცერთი info-ღილაკი
    assert 'class="info-tip"' not in html and "data-tip=" not in html
    form = html[html.index('id="stats-filters"'):html.index("</form>")]
    assert "info-btn" not in form
    for h2 in re.findall(r"<h2>.*?</h2>", html, flags=re.S):
        assert "info-btn" not in h2, h2[:80]
    # ყოველ info-ღილაკს თავისი ტექსტი აქვს; ღილაკი ბლოკის კუთხეშია (.has-info), არა სათაურში
    for ref in re.findall(r'data-tip-for="(tip-[a-z]+)"', html):
        assert f'<template id="{ref}">' in html, ref
    assert html.count('class="info-btn"') == html.count("has-info")
    assert 'aria-label="განმარტება: ' in html
    for g in ("volume", "quality", "process"):           # KPI ჯგუფები (stats.js) — ერთი ტექსტი თითოზე
        assert f'<template id="tip-{g}">' in html
    if role in D.FIELD_ROLES:                              # QC-ის როლი/სექცია ველის HTML-ში არ ჩანს (T-031)
        assert "QC ოპერატორები" not in html and 'id="t-qcerr"' not in html and 'id="tip-operators"' not in html


@pytest.mark.parametrize("who,role,has", [("admin", D.ADMIN, True), ("coord", D.COORDINATOR, True), ("op", D.QC_OPERATOR, False),
                                          ("mgr", D.FIELD_MANAGER, True), ("sv", D.SURVEYOR, False)])
def test_restricted_info_only_where_section_is(db, world, who, role, has):
    with login(world[who], role) as c:
        html = c.get("/stats").text
    assert ('id="tip-restricted"' in html) is has and ('data-sec="restricted"' in html) is has
    if has:
        tip = html[html.index('id="tip-restricted"'):]
        tip = tip[:tip.index("</template>")]
        assert "ვის უჩანს" in tip and ("ოპერატორის შეცდომები" in tip) is (role != D.FIELD_MANAGER)


# ── დინამიკა: კალენდარული დღე / კვირა თბილისის დროით, დიაპაზონის ეტიკეტი, ცარიელი ერთეული ნულით ──
TBS = dt.timezone(dt.timedelta(hours=4))


@pytest.fixture(autouse=True)
def _stored_as_tbilisi(monkeypatch):
    """ტესტის ნაგულისხმევი: შენახული naive დრო = თბილისის დრო (მანქანის ზონაზე არ არის დამოკიდებული).
    Render-ის შემთხვევა (UTC) — ცალკე ტესტებში, monkeypatch-ით."""
    monkeypatch.setattr(S, "LOCAL_TZ", TBS)


def _at(db, people, n, when, verdict=D.POSITIVE):
    it = checked(db, people, n, verdict=verdict)
    it.checked_at = when
    db.commit()
    return it


def test_trend_groups_by_calendar_week_with_range_label(db, people):
    mon = dt.datetime(2026, 11, 9, 9, 0)                    # ორშაბათი
    for i, d in enumerate((0, 1, 2)):                        # 09.11, 10.11, 11.11 — ერთი კვირა
        _at(db, people, 10 + i, mon + dt.timedelta(days=d), D.NEGATIVE if i == 0 else D.POSITIVE)
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))
    assert len(t) == 1
    w = t[0]
    assert (w["week_start"], w["week_end"]) == ("2026-11-09", "2026-11-15")
    assert w["label"].startswith("09.11–15.11") and (w["checked"], w["negative"], w["positive"]) == (3, 1, 2)
    assert w["defect_rate"] == 33.3 and w["reliable"] is False


def test_trend_fills_empty_weeks_between_first_and_last(db, people):
    _at(db, people, 20, dt.datetime(2026, 10, 19, 12, 0))
    _at(db, people, 21, dt.datetime(2026, 11, 8, 23, 30))   # კვირა — 02.11–08.11 კვირაში
    _at(db, people, 22, dt.datetime(2026, 11, 9, 0, 30))    # ორშაბათი — ახალი კვირა
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))
    assert [w["week_start"] for w in t] == ["2026-10-19", "2026-10-26", "2026-11-02", "2026-11-09"]
    assert [w["checked"] for w in t] == [1, 0, 1, 1]
    assert t[1]["defect_rate"] == 0.0 and t[1]["reliable"] is False
    assert sum(w["checked"] for w in t) == S.kpi(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))["checked"]


def test_trend_respects_scope_and_period(db, people):
    _at(db, people, 30, dt.datetime(2026, 11, 2, 10, 0))
    other = make_item(db, people, protocol="8130031", surveyors=("other",))
    other.kind, other.verdict, other.state, other.checked_at = D.SYSTEMATIC, D.NEGATIVE, D.CLOSED, dt.datetime(2026, 11, 3)
    db.commit()
    sv = S.trend(db, Ctx(people["sv"], D.SURVEYOR), S.parse_filters({}))
    assert sum(w["checked"] for w in sv) == 1 and sum(w["negative"] for w in sv) == 0
    f = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({"date_from": "2026-11-03"}))
    assert sum(w["checked"] for w in f) == 1
    d = S.trend(db, Ctx(people["sv"], D.SURVEYOR), S.parse_filters({}), by="day")
    assert sum(w["checked"] for w in d) == 1 and sum(w["negative"] for w in d) == 0      # დღიურიც — იგივე ჭრილი


def test_daily_trend_counts_each_day_and_fills_gaps(db, people):
    # 09.11: 2 (1 უარყ.), 10.11: 0, 11.11: 3 (1 რეკ.)
    _at(db, people, 40, dt.datetime(2026, 11, 9, 10, 0), D.NEGATIVE)
    _at(db, people, 41, dt.datetime(2026, 11, 9, 18, 0))
    for i, v in enumerate((D.POSITIVE, D.POSITIVE, D.RECOMMENDATION)):
        _at(db, people, 42 + i, dt.datetime(2026, 11, 11, 9 + i, 0), v)
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}), by="day")
    assert [(r["day"], r["label"], r["checked"], r["negative"], r["recommendation"]) for r in t] == [
        ("2026-11-09", "09.11", 2, 1, 0), ("2026-11-10", "10.11", 0, 0, 0), ("2026-11-11", "11.11", 3, 0, 1)]
    assert [r["defect_rate"] for r in t] == [50.0, 0.0, 0.0] and not any(r["reliable"] for r in t)
    assert sum(r["checked"] for r in t) == S.kpi(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))["checked"]
    w = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))
    assert len(w) == 1 and w[0]["checked"] == 5 and w[0]["label"].startswith("09.11–15.11")


def test_daily_trend_fills_selected_period_but_not_future(db, people, monkeypatch):
    _at(db, people, 50, dt.datetime(2026, 11, 10, 12, 0))
    f = S.parse_filters({"date_from": "2026-11-08", "date_to": "2099-01-01"})
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), f, by="day")
    assert t[0]["day"] == "2026-11-08" and t[2]["checked"] == 1
    assert t[-1]["day"] <= dt.datetime.now(TBS).date().isoformat()          # მომავალი დღეები არ ივსება


def test_percent_needs_minimum_volume_per_day(db, people):
    for i in range(S.MIN_N):                                                # 30 შემოწმება ერთ დღეს → სანდო
        _at(db, people, 100 + i, dt.datetime(2026, 11, 9, 8, 0) + dt.timedelta(minutes=i), D.NEGATIVE if i < 6 else D.POSITIVE)
    _at(db, people, 200, dt.datetime(2026, 11, 10, 8, 0), D.NEGATIVE)       # 1 შემოწმება → არასანდო
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}), by="day")
    assert (t[0]["checked"], t[0]["defect_rate"], t[0]["reliable"]) == (30, 20.0, True)
    assert (t[1]["checked"], t[1]["defect_rate"], t[1]["reliable"]) == (1, 100.0, False)


# Render: სერვერის საათი UTC-ია — naive დრო UTC-ით ინახება; დღე / კვირა მაინც თბილისის დროით
def test_tbilisi_midnight_boundary_when_server_stores_utc(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    _at(db, people, 60, dt.datetime(2026, 11, 9, 19, 59))    # 23:59 თბილისი, 09.11
    _at(db, people, 61, dt.datetime(2026, 11, 9, 20, 0))     # 00:00 თბილისი, 10.11
    _at(db, people, 62, dt.datetime(2026, 11, 10, 22, 30))   # 02:30 თბილისი, 11.11
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}), by="day")
    assert [(r["day"], r["checked"]) for r in t] == [("2026-11-09", 1), ("2026-11-10", 1), ("2026-11-11", 1)]


def test_tbilisi_week_boundary_when_server_stores_utc(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    _at(db, people, 70, dt.datetime(2026, 11, 8, 19, 59))    # კვირა 23:59 თბილისი → 02.11–08.11
    _at(db, people, 71, dt.datetime(2026, 11, 8, 20, 0))     # ორშაბათი 00:00 თბილისი → 09.11–15.11
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))
    assert [(r["week_start"], r["checked"]) for r in t] == [("2026-11-02", 1), ("2026-11-09", 1)]


# ── პერიოდის ფილტრი თბილისის დღით (Render — UTC) ──
def _utc_edges(db, people):
    """09.11 თბილისის დღის კიდეები, UTC-ით შენახული: 08.11 19:59:59 / 20:00:00 და 09.11 19:59:59 / 20:00:00."""
    _at(db, people, 90, dt.datetime(2026, 11, 8, 19, 59, 59), D.NEGATIVE)   # თბილისი 08.11 23:59:59
    _at(db, people, 91, dt.datetime(2026, 11, 8, 20, 0, 0))                 # თბილისი 09.11 00:00:00
    _at(db, people, 92, dt.datetime(2026, 11, 9, 19, 59, 59), D.NEGATIVE)   # თბილისი 09.11 23:59:59
    _at(db, people, 93, dt.datetime(2026, 11, 9, 20, 0, 0))                 # თბილისი 10.11 00:00:00


def test_date_filter_is_tbilisi_day_inclusive_when_server_stores_utc(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    _utc_edges(db, people)
    c = Ctx(people["admin"], D.ADMIN)
    one = S.parse_filters({"date_from": "2026-11-09", "date_to": "2026-11-09"})
    k = S.kpi(db, c, one)
    assert (k["checked"], k["negative"], k["defect_rate"]) == (2, 1, 50.0)          # მხოლოდ 91 და 92
    day = S.trend(db, c, one, by="day")
    assert [(r["day"], r["checked"]) for r in day] == [("2026-11-09", 2)]
    # მეზობელი დღეები — გამოტოვებისა და ორჯერ დათვლის გარეშე: 08 + 09 + 10 = ყველა
    per = [S.kpi(db, c, S.parse_filters({"date_from": d, "date_to": d}))["checked"] for d in ("2026-11-08", "2026-11-09", "2026-11-10")]
    assert per == [1, 2, 1] and sum(per) == S.kpi(db, c, S.parse_filters({}))["checked"] == 4
    assert S._date("2026-11-09") == dt.datetime(2026, 11, 8, 20, 0)
    assert S._date("2026-11-09", True) == dt.datetime(2026, 11, 9, 19, 59, 59, 999999)


def test_kpi_and_both_charts_share_the_same_period(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    _utc_edges(db, people)
    _at(db, people, 94, dt.datetime(2026, 11, 15, 19, 59))                   # კვირა 23:59 თბილისი — 09–15.11 კვირა
    _at(db, people, 95, dt.datetime(2026, 11, 15, 20, 0))                    # ორშაბათი 00:00 თბილისი — 16.11 კვირა
    c = Ctx(people["admin"], D.ADMIN)
    f = S.parse_filters({"date_from": "2026-11-09", "date_to": "2026-11-15"})
    k = S.kpi(db, c, f)
    week = S.trend(db, c, f)
    day = S.trend(db, c, f, by="day")
    assert [(r["week_start"], r["checked"]) for r in week] == [("2026-11-09", 4)]   # 91, 92, 93, 94
    assert sum(r["checked"] for r in day) == sum(r["checked"] for r in week) == k["checked"] == 4
    assert sum(r["negative"] for r in day) == sum(r["negative"] for r in week) == k["negative"] == 1
    assert day[0]["day"] == "2026-11-09" and day[-1]["day"] == "2026-11-15"


def test_operator_period_uses_tbilisi_day_too(db, people, monkeypatch):
    """„გავლილი“ (first_sent_at) და შემოწმებული (checked_at) — იგივე საზღვარი."""
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    a = _at(db, people, 96, dt.datetime(2026, 11, 8, 20, 0))                 # თბილისი 09.11 00:00
    b = _at(db, people, 97, dt.datetime(2026, 11, 8, 19, 59))                # თბილისი 08.11 23:59
    a.first_sent_at, b.first_sent_at = a.checked_at, b.checked_at
    db.commit()
    rows = S.by_operator(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({"date_from": "2026-11-09", "date_to": "2026-11-09"}))
    op = next(r for r in rows if r["name"] == people["op"].full_name)
    assert (op["checked"], op["passed"]) == (1, 1)


@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)])
def test_tbilisi_period_keeps_role_scope(db, people, monkeypatch, who, role):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    _at(db, people, 98, dt.datetime(2026, 11, 8, 20, 30))
    other = make_item(db, people, protocol="8130099", managers=("mgr2",), surveyors=("other",))
    other.kind, other.verdict, other.state, other.checked_at = D.SYSTEMATIC, D.NEGATIVE, D.CLOSED, dt.datetime(2026, 11, 8, 21, 0)
    db.commit()
    f = S.parse_filters({"date_from": "2026-11-09", "date_to": "2026-11-09"})
    c = Ctx(people[who], role)
    assert S.kpi(db, c, f)["checked"] == 1 and sum(r["checked"] for r in S.trend(db, c, f, by="day")) == 1
    assert S.kpi(db, Ctx(people["admin"], D.ADMIN), f)["checked"] == 2


def test_tbilisi_conversion_is_noop_when_server_is_in_tbilisi(db, people):
    _at(db, people, 80, dt.datetime(2026, 11, 9, 23, 59))
    _at(db, people, 81, dt.datetime(2026, 11, 10, 0, 0))
    t = S.trend(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}), by="day")
    assert [(r["day"], r["checked"]) for r in t] == [("2026-11-09", 1), ("2026-11-10", 1)]


@pytest.mark.parametrize("who,role", [("admin", D.ADMIN), ("coord", D.COORDINATOR), ("op", D.QC_OPERATOR),
                                      ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_api_has_both_views_within_role_scope(db, world, who, role):
    d = api(world, who, role)
    assert sum(r["checked"] for r in d["trend_daily"]) == sum(r["checked"] for r in d["trend"]) == d["kpi"]["checked"]


def test_day_week_switch_on_page_and_in_js(db, world):
    with login(world["admin"], D.ADMIN) as c:
        html = c.get("/stats").text
    assert 'id="trend-by"' in html and 'data-by="day" aria-pressed="true"' in html and 'data-by="week" aria-pressed="false"' in html
    assert 'id="trend-title">შემოწმების შედეგები დღეების მიხედვით<' in html and 'id="rate-title"' in html
    for hook in ("let trendBy = 'day'", "d.trend_daily", "'trend-title'", "'rate-title'", "data-by"):
        assert hook in JS, hook


# ── კოდების სრული ცნობარი (ნულოვანი კოდებიც) ──
@pytest.mark.parametrize("who,role", [("admin", D.ADMIN), ("coord", D.COORDINATOR), ("sv", D.SURVEYOR)])
def test_code_catalog_lists_every_official_code_for_the_table(db, world, who, role):
    d = api(world, who, role)
    cat = d["code_catalog"]
    seed = S._catalog()
    assert [c["code"] for c in cat] == list(seed["codes"]) + [seed["pending"]["code"]]
    assert len(cat) == 28 and all(set(c) == {"code", "name", "group", "severity", "description"} for c in cat)
    g = next(c for c in cat if c["code"] == "GEO-01")
    assert g["name"] == seed["codes"]["GEO-01"]["name"] and g["description"] == seed["codes"]["GEO-01"]["desc"]
    assert {c["code"] for c in d["codes"]} <= {c["code"] for c in cat}      # დაფიქსირებული — იგივე, უცვლელი


def test_code_catalog_prefers_reference_table(db, world):
    db.add(DefectCode(code="GEO-01", name="ცნობარის სახელი (სინთ.)", group="ჯგუფი", severity="Critical", sort=0))
    db.commit()
    cat = S.code_catalog(db)
    assert [c["code"] for c in cat] == ["GEO-01"] and cat[0]["name"] == "ცნობარის სახელი (სინთ.)"


def test_tooltip_is_keyboard_and_touch_ready():
    for hook in ("'focusin'", "'click'", "'mouseover'", "'Escape'", "role', 'tooltip'", "aria-describedby", "aria-expanded"):
        assert hook in JS, hook
    # KPI: ერთი info-ღილაკი ჯგუფზე; ცალკეულ KPI-ს ღილაკი აღარ აქვს
    assert JS.count("infoBtn(id, title)") == 1 and "tipBtn" not in JS and "TIP." not in JS
    for g in ("'volume', 'მოცულობა'", "'quality', 'ხარისხი'", "'process', 'პროცესი'"):
        assert f"group({g}" in JS, g
    # popover არ იჭრება: position: fixed და viewport-ის საზღვრები
    assert "documentElement.clientWidth" in JS and "replaceChildren(tpl.content.cloneNode(true))" in JS


def test_excel_export_matches_screen(db, world):
    with login(world["coord"], D.COORDINATOR) as c:
        wb = load_workbook(io.BytesIO(c.get("/stats/export.xlsx").content))
    labels = [r[0].value for r in wb["ჯამური"].iter_rows(min_row=2)]
    for label in ("შემოწმებული (სისტემური)", "შემოწმებული (სპორადული)", "გასავლელი", "გასწორდა",
                  "ველის გასავლელი ოქმები", "QC დასადასტურებელი ოქმები"):
        assert label in labels, label
    assert "პასუხის მედიანა (დღე)" not in labels and "ოპერატორები" in wb.sheetnames
    codes = [r for r in wb["კოდები"].iter_rows(min_row=2, values_only=True)]
    assert codes[0][1] == "GEO-01" and codes[0][5] == 3 and codes[0][6] == 60.0
