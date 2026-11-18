# -*- coding: utf-8 -*-
"""„ხარვეზი %“ და რეპორტის „ფილტრები“ (2026-11-18). შეცდომა (stats.qc_error_clause): QC მენეჯერმა ველი გაამართლა
(qc_error), ნაწილობრივი (კოდებით), შეფასება „არასწორი ხარვეზი“, „გამორჩენილი ხარვეზი“ დადებით ოქმზე; ძველი Excel-ის TYPE
(source = legacy) — არა; „ორივე მართალია“ / „ხარვეზი რჩება“ / დავის მოლოდინი — არა; ერთხელ ოქმზე; ოპერატორი — ვინც
გაგზავნა. მნიშვნელი — შემოწმებული (checked_at), ისტორიულიც. ფილტრები სამივე ფურცელზე = /stats. მხოლოდ გამოგონილი."""
import datetime as dt
import io

from openpyxl import load_workbook
from sqlalchemy import select

from app import domain as D
from app.models import QcEvent, QcItem, QcItemCode, QcReview
from app.routes.stats import compute
from app.security import Ctx
from app.services import stat_reports as SR
from app.services import stats as S
from tests.test_full_report import _table
from tests.test_preqc_access import login

DAY = dt.date(2026, 11, 10)
URL = "/stats/full-report.xlsx?date_to=2026-11-13"


def item(db, people, n, verdict=D.NEGATIVE, op="op", legacy=False, **kw):
    from tests.conftest import make_item
    it = make_item(db, people, f"83{n:05d}", f"e.{n}")
    it.verdict = it.original_verdict = verdict
    it.state, it.is_legacy, it.operator_id = D.CLOSED, legacy, people[op].id
    it.checked_at = it.first_sent_at = dt.datetime.combine(DAY, dt.time(9, 0))
    for k, v in kw.items():
        setattr(it, k, v)
    db.flush()
    if not legacy:                                                    # გაგზავნის მოვლენა — პასუხისმგებელი ოპერატორი
        db.add(QcEvent(item_id=it.id, at=it.checked_at, actor_id=people[op].id, actor_role=D.QC_OPERATOR,
                       action="sent", from_state=D.PENDING, to_state=D.AWAITING_FIELD, data={"verdict": verdict}))
    return it


def review(db, it, *marks, source="manual"):
    db.add(QcReview(item_id=it.id, marks=list(marks), source=source, at=dt.datetime(2026, 11, 11, 9, 0)))


def rate_row(client, who_name, url=URL):
    ws = load_workbook(io.BytesIO(client.get(url).content))[SR.FULL_SHEETS[0]]
    return {r[0]: r for r in _table(ws)[1]}[who_name]


def setup_errors(db, people):
    n = 0
    def nx():
        nonlocal n
        n += 1
        return n
    item(db, people, nx(), D.POSITIVE, qc_error=True, qcm_decision=D.QCM_FIELD_RIGHT)          # A — ველი მართალია
    item(db, people, nx(), D.POSITIVE, both_right=True, qcm_decision=D.QCM_BOTH_RIGHT)         # ორივე მართალია — არა
    item(db, people, nx(), D.NEGATIVE, qcm_decision=D.QCM_STAND)                               # ხარვეზი რჩება — არა
    item(db, people, nx(), D.NEGATIVE, state=D.AWAITING_QCM, dispute_count=1)                  # დავა მოლოდინში — არა
    review(db, item(db, people, nx(), D.NEGATIVE), D.MARK_WRONG)                               # არასწორი ხარვეზი — კი
    review(db, item(db, people, nx(), D.POSITIVE), D.MARK_MISSED)                              # B — კი
    review(db, item(db, people, nx(), D.NEGATIVE), D.MARK_MISSED)                              # გამორჩენილი, არა დადებითზე — არა
    review(db, item(db, people, nx(), D.POSITIVE), D.MARK_INCOMPLETE)                          # არასრულყოფილი — არა
    both = item(db, people, nx(), D.POSITIVE, qc_error=True)                                    # A + B ერთ ოქმზე → ერთხელ
    review(db, both, D.MARK_MISSED)
    review(db, item(db, people, nx(), D.POSITIVE, legacy=True), D.MARK_MISSED, source="legacy")  # Excel TYPE — არა
    item(db, people, nx(), D.NEGATIVE, legacy=True)                                             # ისტორიული — მნიშვნელში
    part = item(db, people, nx(), D.NEGATIVE, qcm_decision=D.QCM_STAND)                         # ნაწილობრივი — კი
    db.add(QcItemCode(item_id=part.id, code="SLR-03"))
    db.add(QcItemCode(item_id=part.id, code="ATR-04"))
    db.add(QcEvent(item_id=part.id, at=dt.datetime(2026, 11, 11, 10, 0), actor_id=people["qcm"].id,
                   actor_role=D.QC_MANAGER, action="qcm_stand", from_state=D.AWAITING_QCM, to_state=D.AWAITING_FIELD,
                   comment="x", data={"code_decisions": {"SLR-03": "field_right", "ATR-04": "stand"}}))
    db.commit()
    return n


def test_error_rate_definition_and_no_double_count(db, people):
    total = setup_errors(db, people)                                              # 12 ოქმი, ყველა op-ის (2 ისტორიული)
    errors = 5                                                                    # A, wrong, B, A+B, ნაწილობრივი
    row = rate_row(login(people["qcm"], D.QC_MANAGER), people["op"].full_name)
    assert row[7] == total                                                        # „სულ“ — ისტორიულის ჩათვლით
    assert abs(row[8] - errors / (total - 2)) < 1e-9                              # „ხარვეზი %“ — ისტორიულის გარეშე
    ws = load_workbook(io.BytesIO(login(people["qcm"], D.QC_MANAGER).get(URL).content))[SR.FULL_SHEETS[0]]
    assert ws.cell(2, 9).number_format == "0.0%"


def test_reassignment_keeps_original_operator(db, people):
    it = item(db, people, 90, D.POSITIVE, qc_error=True)
    it.operator_id = people["op2"].id                                             # გადანაწილება გაგზავნის შემდეგ
    db.commit()
    rates = SR.error_rates(db, Ctx(people["qcm"], D.QC_MANAGER), S.parse_filters({"source": "all"}),
                           dt.date(2000, 1, 1), dt.date(2026, 11, 13))
    assert rates[people["op"].id] == (1, 1) and people["op2"].id not in rates


def test_filters_apply_to_all_sheets_and_match_stats(db, people):
    setup_errors(db, people)
    q = login(people["qcm"], D.QC_MANAGER)
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    for extra, f in (("&qc_error=yes", {"qc_error": "yes"}), ("&qc_error=no", {"qc_error": "no"}),
                     ("&verdict=positive", {"verdict": "positive"}), ("&source=new", {"source": "new"}),
                     (f"&operator={people['op'].id}", {"operator": str(people["op"].id)})):
        wb = load_workbook(io.BytesIO(q.get(URL + extra).content))
        s3 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[2]])[1]}
        s1 = _table(wb[SR.FULL_SHEETS[0]])[1]
        k = compute(db, ctx, S.parse_filters({"source": "all", "date_to": "2026-11-13", **f}))["kpi"]
        assert s3["სულ შემოწმდა"][6] == k["checked"] == sum(r[7] for r in s1), extra
    yes = {r[0]: r for r in _table(load_workbook(io.BytesIO(q.get(URL + "&qc_error=yes").content))[SR.FULL_SHEETS[0]])[1]}
    assert yes[people["op"].full_name][7] == 5 and yes[people["op"].full_name][8] == 1.0
    assert "QC შეცდომა: yes" in [c.value for c in load_workbook(io.BytesIO(
        q.get(URL + "&qc_error=yes").content))[SR.FULL_SHEETS[0]]["A"] if c.value][-1]
    std = load_workbook(io.BytesIO(q.get(URL).content))                           # სტანდარტული — ფილტრის გარეშე
    assert std.sheetnames == list(SR.FULL_SHEETS)


def test_date_from_limits_totals_and_denominator(db, people):
    item(db, people, 70, D.POSITIVE, qc_error=True)                               # 10.11
    old = item(db, people, 71, D.NEGATIVE)
    old.checked_at = dt.datetime(2026, 9, 1, 9, 0)
    db.commit()
    q = login(people["qcm"], D.QC_MANAGER)
    assert rate_row(q, people["op"].full_name)[7:9] == [2, 0.5]
    r = rate_row(q, people["op"].full_name, URL + "&date_from=2026-11-01")
    assert r[7] == 1 and r[8] == 1.0


def test_head_of_service_sees_operator_data_field_roles_do_not(db, people):
    setup_errors(db, people)
    head = login(people["head"], D.HEAD_OF_SERVICE)
    row = rate_row(head, people["op"].full_name)
    assert isinstance(row[8], float)                                              # უფროსს — „ხარვეზი %“ (2026-11-18)
    for who, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR), ("op", D.QC_OPERATOR)):
        assert login(people[who], role).get(URL).status_code == 403, who
    page = head.get("/stats").text
    assert "rep-filters" in page and 'name="qc_error"' in page
    assert 'name="qc_error"' not in login(people["mgr"], D.FIELD_MANAGER).get("/stats").text



def test_legacy_protocols_cannot_dilute_error_rate(db, people):
    """ისტორიული ოქმები (თუნდაც „არ ვეთანხმები“ + „დადებითი“) „ხარვეზი %“-ს არ ცვლის — არც მრიცხველში, არც მნიშვნელში;
    „სულ შემოწმებული“ მათ ითვლის."""
    item(db, people, 501, D.POSITIVE, qc_error=True)                              # 1 შეცდომა / 2 ახალი
    item(db, people, 502, D.NEGATIVE)
    db.commit()
    q = login(people["qcm"], D.QC_MANAGER)
    before = rate_row(q, people["op"].full_name)
    assert before[7] == 2 and before[8] == 0.5
    for k in range(40):                                                           # 40 ისტორიული, შეცდომის გარეშე
        item(db, people, 600 + k, D.NEGATIVE, legacy=True)
    leg = item(db, people, 700, D.POSITIVE, legacy=True, field_response=D.R_DISAGREE, dispute_count=1)
    review(db, leg, D.MARK_WRONG, source="legacy_xlsx")
    db.commit()
    after = rate_row(q, people["op"].full_name)
    assert after[7] == 43 and after[8] == 0.5                                     # ჯამი გაიზარდა, % — უცვლელი
