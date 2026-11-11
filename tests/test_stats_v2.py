# -*- coding: utf-8 -*-
"""/stats 2026-11-11: სისტემური / სპორადული / გასავლელი KPI, კოდები qc-dashboard-main-ის წესით, კოორდინატორის ახალი
უფლებები (ოპერატორები, შეზღუდული), ამოღებული ელემენტები და „?“ განმარტებები. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io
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
    ("head", D.HEAD_OF_SERVICE, False, False, False), ("mgr", D.FIELD_MANAGER, False, False, True),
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
    tips = html.count('class="info-tip"')
    assert tips >= 8, tips
    assert 'aria-label="განმარტება: ' in html
    if role in D.FIELD_ROLES:                              # QC-ის როლი/სექცია ველის HTML-ში არ ჩანს (T-031)
        assert "QC ოპერატორები" not in html and 'id="t-qcerr"' not in html


def test_tooltip_is_keyboard_and_touch_ready():
    for hook in ("'focusin'", "'click'", "'mouseover'", "'Escape'", "role', 'tooltip'", "aria-describedby"):
        assert hook in JS, hook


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
