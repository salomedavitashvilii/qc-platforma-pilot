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
    assert abs(row[8] - errors / total) < 1e-9          # 2026-11-19: ისტორიულიც მნიშვნელშია (მათი 2 — შეცდომა არაა)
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
    assert std.sheetnames == SR.sheet_names(True)          # T-063: + შემოწმებული პასუხების შიტი (QC მენეჯერი)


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



def test_legacy_disagree_positive_counts_once_other_legacy_in_denominator(db, people):
    """2026-11-19 (სალომე): ისტორიული ოქმი „არ ვეთანხმები“ + „დადებითი“ — შეცდომა (ერთხელ); სხვა ისტორიული —
    მხოლოდ მნიშვნელში; ძველი Excel-ის TYPE შეფასება — არა."""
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
    assert after[7] == 43 and abs(after[8] - 2 / 43) < 1e-9                       # 1 ახალი + 1 ისტორიული შეცდომა


# ── Codex blockers (2026-11-18) ──
def test_head_of_service_gets_qc_error_stats_in_api(db, people):
    setup_errors(db, people)
    j = login(people["head"], D.HEAD_OF_SERVICE).get("/api/stats?source=all").json()
    assert "qc_errors" in j.get("restricted", {}) and "operators" in j                 # უფროსი — გაფართოებული წვდომა
    for who, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        j2 = login(people[who], role).get("/api/stats?source=all").json()
        assert "qc_errors" not in (j2.get("restricted") or {}) and "operators" not in j2, who
    jo = login(people["op"], D.QC_OPERATOR).get("/api/stats?source=all").json()
    assert "restricted" not in jo                                                     # ოპერატორი — უცვლელი


def test_operator_filter_uses_original_sender_on_all_sheets(db, people):
    it = item(db, people, 800, D.POSITIVE, qc_error=True)                            # op-მა გაგზავნა
    it.operator_id = people["op2"].id                                                 # მერე op2-ზე გადანაწილდა
    item(db, people, 801, D.NEGATIVE, op="op2")                                       # op2-ის საკუთარი
    db.commit()
    q = login(people["qcm"], D.QC_MANAGER)
    wb = load_workbook(io.BytesIO(q.get(URL + f"&operator={people['op'].id}").content))
    s1 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[0]])[1]}
    row = s1[people["op"].full_name]
    assert row[2] == 1 and row[7] == 1 and row[8] == 1.0                              # 10.11 სვეტი, სულ, ხარვეზი %
    assert people["op2"].full_name not in s1
    s3 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[2]])[1]}
    assert s3["სულ შემოწმდა"][6] == 1
    s2 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[1]])[1]}
    assert s2[people["op"].full_name][4] == 1.0                                       # მე-2 ფურცელიც — გამგზავნით
    wb2 = load_workbook(io.BytesIO(q.get(URL + f"&operator={people['op2'].id}").content))
    r2 = {r[0]: r for r in _table(wb2[SR.FULL_SHEETS[0]])[1]}[people["op2"].full_name]
    assert r2[7] == 1 and r2[8] == 0                                                  # გადანაწილებული op2-ს არ ეწერება


def test_explicit_date_from_is_exact_not_monday(db, people):
    mon = item(db, people, 900, D.POSITIVE, qc_error=True)                            # ორშაბათი 09.11
    mon.checked_at = dt.datetime(2026, 11, 9, 9, 0)
    wed = item(db, people, 901, D.NEGATIVE)                                           # ოთხშაბათი 11.11
    wed.checked_at = dt.datetime(2026, 11, 11, 9, 0)
    db.commit()
    q = login(people["qcm"], D.QC_MANAGER)
    full = rate_row(q, people["op"].full_name)
    assert full[7] == 2 and full[8] == 0.5
    r = rate_row(q, people["op"].full_name, URL + "&date_from=2026-11-11")             # ოთხშაბათიდან — ზუსტად
    assert r[7] == 1 and r[8] == 0 and r[1] == 0 and r[3] == 1                        # ორშაბათი აღარ ითვლება
    s3 = {x[0]: x for x in _table(load_workbook(io.BytesIO(
        q.get(URL + "&date_from=2026-11-11").content))[SR.FULL_SHEETS[2]])[1]}
    assert s3["სულ შემოწმდა"][6] == 1


def test_multiple_operators_on_all_sheets_with_matching_totals(db, people):
    """რამდენიმე ოპერატორი (operator=A&operator=B): სამივე ფურცელზე ორივე, ჯამები ემთხვევა; გადანაწილებული ოქმი —
    თავდაპირველ გამგზავნთან; არჩეული არ — არ შედის."""
    from tests.conftest import make_user
    third = make_user(db, "მესამე ოპერატორი (გამოგონილი)", D.QC_OPERATOR)
    item(db, people, 950, D.POSITIVE, qc_error=True)                                  # op
    moved = item(db, people, 951, D.NEGATIVE)                                         # op → გადანაწილდა third-ზე
    moved.operator_id = third.id
    item(db, people, 952, D.NEGATIVE, op="op2")                                       # op2
    db.commit()
    db.add(QcItem(protocol_number="8399999", cadcode="e.x", kind=D.SYSTEMATIC, operator_id=third.id,
                  state=D.CLOSED, verdict=D.POSITIVE, checked_at=dt.datetime.combine(DAY, dt.time(9, 0))))
    db.commit()                                                                       # third-ის საკუთარი — არა
    q = login(people["qcm"], D.QC_MANAGER)
    wb = load_workbook(io.BytesIO(q.get(URL + f"&operator={people['op'].id}&operator={people['op2'].id}").content))
    s1 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[0]])[1]}
    assert set(s1) == {people["op"].full_name, people["op2"].full_name}
    assert s1[people["op"].full_name][7] == 2 and s1[people["op2"].full_name][7] == 1
    assert s1[people["op"].full_name][8] == 0.5
    s2 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[1]])[1]}
    assert set(s2) == set(s1) and s2[people["op"].full_name][4] == 2 and s2[people["op2"].full_name][4] == 1
    s3 = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[2]])[1]}
    assert s3["სულ შემოწმდა"][6] == 3 == sum(r[7] for r in s1.values())
    assert s3["სულ შემოწმდა"][2] == sum(r[2] for r in s1.values()) == 3              # დღე 10.11 — იგივე



def test_stats_api_error_rate_same_rule_no_double_count(db, people):
    """/api/stats (შეზღუდული ბლოკი): error_items / error_rate — იგივე წესი, ერთხელ ოქმზე; პენდინგი მოთხოვნა — არა."""
    item(db, people, 801, D.POSITIVE, qc_error=True)                              # ახალი — დადასტურებული
    leg = item(db, people, 802, D.POSITIVE, legacy=True, field_response=D.R_DISAGREE, dispute_count=1)
    leg.qc_error = True                                                           # ორივე წესი ერთ ოქმზე → ერთხელ
    item(db, people, 803, D.NEGATIVE)
    item(db, people, 804, D.NEGATIVE, legacy=True, field_response=D.R_DISAGREE)    # „არ ვეთანხმები“, უარყოფითი — არა
    db.commit()
    j = login(people["head"], D.HEAD_OF_SERVICE).get("/api/stats?source=all").json()
    row = next(r for r in j["restricted"]["qc_errors"] if r["name"] == people["op"].full_name)
    assert row["error_items"] == 2 and row["checked"] == 4 and row["error_rate"] == 50.0
