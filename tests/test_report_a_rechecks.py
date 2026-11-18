# -*- coding: utf-8 -*-
"""Report A (ყოველდღიური): ცალკე ბლოკი „დაბრუნებული პასუხების დამუშავება“ (2026-11-18) — ოპერატორი × დღე, მოვლენის
დროით, ვინც შეასრულა; იგივე რიცხვი, რაც ოპერატორების სტატისტიკის `rechecked`; ძირითადი ცხრილი და ერთიანი რეპორტის
სამი ფურცელი — უცვლელი; სამსახურის უფროსის წვდომა რჩება. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io

from openpyxl import load_workbook

from app import domain as D
from app.models import QcEvent
from app.services import operator_stats as OS
from app.services import stat_reports as SR
from app.security import Ctx
from tests.conftest import make_item
from tests.test_preqc_access import login


def test_report_a_has_recheck_block_matching_operator_stats(db, people):
    today = dt.datetime.now(SR.S.TBILISI).date()
    at = dt.datetime.combine(today, dt.time(12, 0))
    it = make_item(db, people, "6620001", "q1")
    it.state, it.verdict, it.checked_at, it.first_sent_at = D.CLOSED, D.NEGATIVE, at, at
    for action, role, who in (("qc_confirmed", D.QC_OPERATOR, "op"), ("qc_returned", D.QC_OPERATOR, "op"),
                              ("qc_confirmed", D.QC_MANAGER, "qcm"), ("comment", D.QC_OPERATOR, "op")):
        db.add(QcEvent(item_id=it.id, at=at, actor_id=people[who].id, actor_role=role, action=action,
                       from_state=D.AWAITING_QC, to_state=D.CLOSED))
    db.commit()
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    f = {"date_from": today.isoformat(), "date_to": today.isoformat(), "source": "all"}
    data = SR.build(db, ctx, f, "daily")
    row = next(r for r in data["rows"] if r["operator_id"] == people["op"].id)
    assert row["rechecked_total"] == 2 and sum(row["rechecked"]) == 2           # QC მენეჯერი / comment — არა
    series = OS.series(db, ctx, {**f}, "day")
    op = next(o for o in series["operators"] if o["id"] == people["op"].id)
    assert op["totals"]["rechecked"] == row["rechecked_total"]                 # იგივე წესი
    ws = SR.workbook(data).active
    col_a = [c.value for c in ws["A"]]
    assert SR.RECHECK_LABEL in col_a and col_a.index(SR.RECHECK_LABEL) > col_a.index("სულ")   # ძირითადის შემდეგ
    c = login(people["head"], D.HEAD_OF_SERVICE) if "head" in people else login(people["qcm"], D.QC_MANAGER)
    r = c.get("/stats/reports/daily.xlsx?source=all")
    assert r.status_code == 200 and SR.RECHECK_LABEL in [x.value for x in load_workbook(io.BytesIO(r.content)).active["A"]]
    full = c.get("/stats/full-report.xlsx")
    assert full.status_code == 200 and load_workbook(io.BytesIO(full.content)).sheetnames[:3] == list(SR.FULL_SHEETS)


def test_report_a_counts_rechecks_of_inactive_operator_without_main_row(db, people):
    """Codex blocker (2026-11-18): დამმუშავებელი არააქტიური ოპერატორია და ძირითად ცხრილში სტრიქონი არ აქვს —
    ადრე Report A = 0, ოპერატორების სტატისტიკა = 1. ახლა ბლოკში ითვლება (recheck_extra), ძირითადი ცხრილი უცვლელია,
    ოპერატორის ფილტრი მოქმედებს."""
    from tests.conftest import make_user
    today = dt.datetime.now(SR.S.TBILISI).date()
    at = dt.datetime.combine(today, dt.time(11, 0))
    gone = make_user(db, "წასული ოპერატორი (გამოგონილი)", D.QC_OPERATOR)
    gone.active = False
    it = make_item(db, people, "6620002", "q2")
    it.operator_id = gone.id                                            # ოპერატორის ფილტრი ოქმზე მოქმედებს (/stats-ის იგივე)
    it.state, it.verdict, it.first_sent_at = D.CLOSED, D.NEGATIVE, at
    it.checked_at = at - dt.timedelta(days=400)                         # შემოწმება პერიოდს გარეთაა
    db.add(QcEvent(item_id=it.id, at=at, actor_id=gone.id, actor_role=D.QC_OPERATOR, action="qc_confirmed",
                   from_state=D.AWAITING_QC, to_state=D.CLOSED))
    db.commit()
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    f = {"date_from": today.isoformat(), "date_to": today.isoformat(), "source": "all"}
    data = SR.build(db, ctx, f, "daily")
    assert gone.id not in [r["operator_id"] for r in data["rows"]]          # ძირითადი ცხრილი — უცვლელი
    extra = {r["operator_id"]: r for r in data["recheck_extra"]}
    assert extra[gone.id]["rechecked_total"] == 1 and sum(extra[gone.id]["rechecked"]) == 1
    op = next(o for o in OS.series(db, ctx, {**f}, "day")["operators"] if o["id"] == gone.id)
    assert op["totals"]["rechecked"] == 1                                    # იგივე რიცხვი, რაც ოპერატორების სტატისტიკაში
    ws = SR.workbook(data).active
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    head = next(n for n, r in enumerate(rows) if r[0] == SR.RECHECK_LABEL)
    block = rows[head + 1:]
    tot = len(data["columns"]) + 2                                           # „სულ (…-იდან)“ სვეტი ბლოკში
    assert any(r[0] == gone.full_name and r[tot] == 1 for r in block)
    assert next(r for r in block if r[0] == "სულ")[tot] == sum(x["rechecked_total"] for x in data["rows"] + data["recheck_extra"])
    only_other = SR.build(db, ctx, {**f, "operator": str(people["op"].id)}, "daily")
    assert gone.id not in {r["operator_id"] for r in only_other["recheck_extra"]}   # ფილტრი — სხვა ოპერატორი
    only_gone = SR.build(db, ctx, {**f, "operators": [gone.id]}, "daily")
    assert [r["rechecked_total"] for r in only_gone["recheck_extra"] if r["operator_id"] == gone.id] == [1]
