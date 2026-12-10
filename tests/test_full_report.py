# -*- coding: utf-8 -*-
"""ერთიანი რეპორტი (/stats/full-report.xlsx, 2026-11-18): სამი ფურცელი, სვეტები, ჯამები, პროცენტები, წყარო (ახალი +
ისტორიული), არქივი არ ითვლება, შვებულება — მხოლოდ ხელით შესწორებიდან, უფლებები, ერთი „რეპორტი“ ღილაკი.
მხოლოდ გამოგონილი მონაცემი; რიცხვები ტესტშივე ითვლება, Production-ის რიცხვები არ არის."""
import datetime as dt
import io

from openpyxl import load_workbook

from app import domain as D
from app.models import QcItem, ReportAdjustment
from app.services import stat_reports as SR
from tests.conftest import make_item
from tests.test_preqc_access import login

URL = "/stats/full-report.xlsx?date_to=2026-11-13"            # პარასკევი; კვირა 09.11–13.11
WEEK = [dt.date(2026, 11, 9) + dt.timedelta(days=k) for k in range(5)]


def _checked(db, people, n, day, verdict, op="op", legacy=False, state=D.CLOSED):
    it = make_item(db, people, f"82{n:05d}", f"x.{n}")
    it.verdict, it.state, it.is_legacy = verdict, state, legacy
    it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(9, 0))   # 13:00 თბილისით — იგივე დღე
    it.operator_id = people[op].id if op else None
    return it


def _data(db, people):
    n = 0
    plan = [("op", 0, D.NEGATIVE), ("op", 0, D.POSITIVE), ("op", 1, D.POSITIVE), ("op", 4, D.RECOMMENDATION),
            ("op2", 2, D.NEGATIVE), ("op2", 2, D.POSITIVE)]
    for op, k, v in plan:
        n += 1
        _checked(db, people, n, WEEK[k], v, op=op)
    for k in range(3):                                                          # ისტორიული (Excel), ივლისის შემდეგ
        n += 1
        _checked(db, people, n, dt.date(2026, 9, 1 + k), D.NEGATIVE, op="op", legacy=True)
    n += 1
    _checked(db, people, n, WEEK[3], D.POSITIVE, op=None, legacy=True)           # ოპერატორი ვერ დადგინდა
    n += 1
    _checked(db, people, n, WEEK[1], D.NEGATIVE, op="op", state=D.ARCHIVED)      # არქივი — არ ითვლება
    n += 1
    _checked(db, people, n, dt.date(2026, 6, 20), D.POSITIVE, op="op")           # 1 ივლისამდე: „სულ“-ში კი, საშუალოში არა
    n += 1
    _checked(db, people, n, dt.date(2026, 11, 14), D.POSITIVE, op="op")          # date_to-ს შემდეგ — არსად
    n += 1
    _checked(db, people, n, dt.date(2026, 11, 8), D.POSITIVE, op="op2")           # კვირა (8.11) — სვეტში არა, ჯამში კი
    db.add(ReportAdjustment(operator_id=people["op2"].id, day=dt.date(2026, 10, 27), kind=D.ADJ_VACATION))
    db.commit()


def _wb(client, url=URL):
    r = client.get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return load_workbook(io.BytesIO(r.content))


def _table(ws):
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    end = next((i for i, r in enumerate(rows) if not any(v is not None for v in r)), len(rows))
    return rows[0], rows[1:end]


def test_three_sheets_columns_totals_and_percentages(db, people):
    _data(db, people)
    wb = _wb(login(people["qcm"], D.QC_MANAGER))
    assert wb.sheetnames == SR.sheet_names(True)   # T-063: + „შემოწმებული პასუხების სტატისტიკა“ (QC მენეჯერი)

    head, rows = _table(wb[SR.FULL_SHEETS[0]])                                  # 1. სპეციალისტები
    assert head == ["სპეციალისტი", "2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13",
                    "1 ივლისიდან", "სულ შემოწმებული ოქმი", "ხარვეზი %",
                    "კორექტირებული საშუალო", "გეგმა (ოქმი)", "გეგმის შესრულება %"]   # გეგმის შესრულება (2026-12-10)
    by = {r[0]: r for r in rows}
    op, op2 = by[people["op"].full_name], by[people["op2"].full_name]
    assert op[1:6] == [2, 1, 0, 0, 1] and op2[1:6] == [0, 0, 2, 0, 0]
    # საშუალო (1 ივლისიდან) op: 7 ÷ 6 აქტიური დღე (09, 10, 13.11 + 3 სექტემბრის) = 1.2; „სულ“ — მთელი დრო: 7 + ივნისი = 8
    # op2: 2 (11.11) + 1 (კვირა 08.11 — სვეტში არა) = 3; აქტიური დღეები 2 → 1.5
    assert op[7] == 8 and abs(op[6] - 7 / 6) < 1e-9 and op2[7] == 3 and op2[6] == 1.5    # ზუსტი, დამრგვალების გარეშე
    assert wb[SR.FULL_SHEETS[0]].cell(2, 7).number_format == "0"                          # ჩვენება — Excel-ის წესით
    assert op[8] == 0                                                           # „ხარვეზი %“: შეცდომა არ არის → 0%
    assert by[SR.UNASSIGNED][4] == 1

    head3, rows3 = _table(wb[SR.FULL_SHEETS[2]])                                # 3. QC შედეგების შეჯამება
    assert head3[1:6] == [d.isoformat() for d in WEEK] and head3[6:] == ["სულ შემოწმებული ოქმი", "პროც. მაჩვ."]
    t = {r[0]: r for r in rows3}
    assert t["უარყოფითი"][1:7] == [1, 0, 1, 0, 0, 5]                           # 2 ახალი + 3 ისტორიული; არქივი — არა
    total = t["სულ შემოწმდა"][6]
    assert total == sum(t[k][6] for k in ("უარყოფითი", "დადებითი", "რეკომენდაცია"))
    assert total == sum(r[7] for r in rows)                                     # = სპეციალისტების „სულ“ (ორმაგად არა)
    assert abs(sum(t[k][7] for k in ("უარყოფითი", "დადებითი", "რეკომენდაცია")) - 1) < 0.0002
    assert wb[SR.FULL_SHEETS[2]].cell(2, 8).number_format == "0.00%"
    for d_ in range(5):                                                         # დღის ჯამი = სპეციალისტების დღის ჯამი
        assert t["სულ შემოწმდა"][1 + d_] == sum(r[1 + d_] for r in rows)
    assert wb[SR.FULL_SHEETS[0]].freeze_panes == "B2" and wb[SR.FULL_SHEETS[2]].freeze_panes == "B2"


def test_weekly_periods_mon_fri_and_vacation_only_from_adjustments(db, people):
    _data(db, people)
    ws = _wb(login(people["qcm"], D.QC_MANAGER))[SR.FULL_SHEETS[1]]
    head, rows = _table(ws)
    assert head == ["სპეციალისტი", "19.10–23.10", "26.10–30.10", "02.11–06.11", "09.11–13.11"]
    by = {r[0]: r for r in rows}
    assert by[people["op2"].full_name][1:] == [0, "შვებულება", 0, 2]           # შვებულება — ჩანაწერიდან; 0 ≠ შვებულება
    assert abs(by[people["op"].full_name][4] - 4 / 3) < 1e-9                    # 4 შემოწმება ÷ 3 აქტიური დღე — ზუსტი
    assert ws.cell(2, 2).number_format == "0"
    assert "ტექნიკური" not in {v for r in rows for v in r}                     # წყარო არ არის — არ იგონება


def test_source_filter_archive_and_permissions(db, people):
    _data(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    all_ = {r[0]: r for r in _table(_wb(qcm)[SR.FULL_SHEETS[2]])[1]}
    new = {r[0]: r for r in _table(_wb(qcm, URL + "&source=new")[SR.FULL_SHEETS[2]])[1]}
    assert all_["სულ შემოწმდა"][6] - new["სულ შემოწმდა"][6] == 4                # 4 ისტორიული
    assert all_["სულ შემოწმდა"][6] == 12                                         # 6 + 4 + 08.11 + ივნისი; არქივი / 14.11 — არა
    assert db.query(QcItem).filter(QcItem.state == D.ARCHIVED).count() == 1
    for who, role in (("admin", D.ADMIN), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)):
        assert login(people[who], role).get(URL).status_code == 200, who
    for who, role in (("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        assert login(people[who], role).get(URL).status_code == 403, who


def test_stats_page_has_one_report_button(db, people):
    html = login(people["qcm"], D.QC_MANAGER).get("/stats").text
    assert html.count('href="/stats/full-report.xlsx"') == 1 and "რეპორტი</a>" in html
    assert 'id="xlsx"' not in html and 'id="rep-xlsx"' not in html and "/stats/export.xlsx" not in html
    assert "full-report.xlsx" not in login(people["mgr"], D.FIELD_MANAGER).get("/stats").text
