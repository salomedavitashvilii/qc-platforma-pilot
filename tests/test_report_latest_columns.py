# -*- coding: utf-8 -*-
"""რეპორტის სვეტების ზღვარი (MAX_COLUMNS): გრძელ პერიოდში ჩანს უახლესი სვეტები, hi-ით დამთავრებული; ჯამი — მთელი
პერიოდი. მხოლოდ გამოგონილი მონაცემი (tests/test_full_report.py-ის ნაკრები)."""
import datetime as dt

from app import domain as D
from app.services import stat_reports as SR
from tests.test_full_report import _data, _table, _wb
from tests.test_preqc_access import login


def test_long_daily_period_keeps_latest_columns():
    lo, hi = dt.date(2026, 5, 1), dt.date(2026, 12, 10)
    cols = SR._columns(lo, hi, "daily")
    assert len(cols) == SR.MAX_COLUMNS
    assert cols[-1]["key"] == "2026-12-10"
    assert cols[0]["key"] == (hi - dt.timedelta(days=SR.MAX_COLUMNS - 1)).isoformat()


def test_short_and_weekly_periods_unchanged():
    assert [c["key"] for c in SR._columns(dt.date(2026, 11, 9), dt.date(2026, 11, 13), "daily")] == \
        [f"2026-11-{d:02d}" for d in range(9, 14)]
    weeks = SR._columns(dt.date(2026, 5, 1), dt.date(2026, 12, 10), "weekly")
    assert weeks[0]["key"] == "2026-04-27" and weeks[-1]["key"] == "2026-12-07" and len(weeks) == 33


def test_excel_long_period_shows_recent_work_and_full_total(db, people):
    _data(db, people)                                   # ნოემბრის კვირა + სექტემბრის ისტორიული + ივნისის ოქმი
    qcm = login(people["qcm"], D.QC_MANAGER)
    head, rows = _table(_wb(qcm, "/stats/reports/daily.xlsx?date_from=2026-05-01&date_to=2026-11-13&source=all").worksheets[0])
    days = [h for h in head if isinstance(h, str) and len(h) == 10 and h[4] == "-"]
    assert days[-1] == "2026-11-13" and len(days) == SR.MAX_COLUMNS
    op = next(r for r in rows if r[0] == people["op"].full_name)
    nov = sum(v for h, v in zip(head, op) if h in {"2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"})
    assert nov == 4                                     # 09.11 ×2, 10.11, 13.11 (არქივი — არა)
    assert any(isinstance(v, int) and v >= nov for v in op[len(days) + 1:])   # „სულ“ — მთელი პერიოდი, ივნისიც
