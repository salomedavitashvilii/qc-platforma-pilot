# -*- coding: utf-8 -*-
"""„დღიური გეგმა“ (2026-12-11): გეგმის ვერშესრულების ავტომატური გამოვლენა (services/plan_shortfall), განსახილველი სია,
კორექტირება / „კორექტირება არ ეკუთვნის“, ასახვა სტატისტიკასა და Excel-ში, როლები, მრიცხველი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app import domain as D
from app.models import PlanShortfall, ReportAdjustment, Setting
from app.services import plan_shortfall as SF
from app.services.stats import TBILISI
from tests.conftest import make_item
from tests.test_preqc_access import login

API = "/api/stats/plan"
SAME = {"origin": "http://testserver"}
JUN30 = dt.date(2026, 6, 30)        # სამშაბათი, ნორმა 25
JUL1 = dt.date(2026, 7, 1)          # ოთხშაბათი, ნორმა 35
JUL4 = dt.date(2026, 7, 4)          # შაბათი
N = [0]


def _checked(db, people, day, k, op="op"):
    for _ in range(k):
        N[0] += 1
        it = make_item(db, people, f"85{N[0]:06d}", f"s.{N[0]}")
        it.verdict, it.state = D.POSITIVE, D.CLOSED
        it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(9, 0))
        it.operator_id = people[op].id
    db.commit()


def _at(day, hh, mm=0):
    return dt.datetime.combine(day, dt.time(hh, mm), tzinfo=TBILISI)


def _rows(db):
    return {(r.operator_id, r.day): r.checked for r in db.scalars(select(PlanShortfall))}


def _through(db):
    return SF.state(db)["through"]


def test_historical_norms_and_range(db, people):
    """25 → 2..24, 35 → 2..34; 0 / 1 ოქმი და შესრულებული გეგმა — არა; ისტორია START-იდან."""
    _checked(db, people, dt.date(2026, 4, 30), 5)                      # START-მდე — არა
    _checked(db, people, dt.date(2026, 6, 29), 1)                      # 1 ოქმი — არა
    _checked(db, people, JUN30, 24)                                    # 24 < 25 — კი
    _checked(db, people, JUN30, 25, "op2")                             # 25 = ნორმა — არა
    _checked(db, people, JUL1, 34)                                     # 34 < 35 — კი
    _checked(db, people, JUL1, 2, "op2")                               # 2 — კი
    _checked(db, people, dt.date(2026, 7, 2), 35, "op2")              # 35 = ნორმა — არა
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 5))
    op, op2 = people["op"].id, people["op2"].id
    assert _rows(db) == {(op, JUN30): 24, (op, JUL1): 34, (op2, JUL1): 2}
    norms = {(r.operator_id, r.day): r.norm for r in db.scalars(select(PlanShortfall))}
    assert norms[(op, JUN30)] == 25 and norms[(op, JUL1)] == 35
    assert _through(db) == "2026-07-02" and SF.state(db)["backfilled_at"]


def test_today_only_after_21_tbilisi_and_missed_days_are_filled(db, people):
    _checked(db, people, JUL1, 10)
    _checked(db, people, dt.date(2026, 7, 2), 10)
    _checked(db, people, dt.date(2026, 7, 3), 10)
    SF.run_due(db, _at(JUL1, 20, 59))                                  # 21:00-მდე — დღევანდელი არა
    assert _rows(db) == {} and _through(db) == "2026-06-30"
    SF.run_due(db, _at(JUL1, 21, 0))
    assert set(_rows(db)) == {(people["op"].id, JUL1)}
    SF.run_due(db, _at(dt.date(2026, 7, 4), 9, 0))                    # სერვერს ეძინა 02.07 და 03.07 21:00-ზე
    assert {d for _, d in _rows(db)} == {JUL1, dt.date(2026, 7, 2), dt.date(2026, 7, 3)}
    assert _through(db) == "2026-07-03"


def test_idempotent_no_duplicates_and_daily_run_is_incremental(db, people, monkeypatch):
    _checked(db, people, JUL1, 10)
    SF.run_due(db, _at(JUL1, 21, 30))
    SF.run_due(db, _at(JUL1, 22, 0))                                   # იგივე დღე ორჯერ
    assert db.scalar(select(func.count(PlanShortfall.id))) == 1
    seen = []
    real = SF.day_counts
    monkeypatch.setattr(SF, "day_counts", lambda db_, lo, hi: seen.append((lo, hi)) or real(db_, lo, hi))
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 30))                  # დღიური — მხოლოდ through..cutoff, არა მთელი ისტორია
    assert seen == [(JUL1, dt.date(2026, 7, 2))]
    assert db.scalar(select(func.count(Setting.key)).where(Setting.key == SF.STATE_KEY)) == 1


def test_recheck_updates_pending_and_keeps_reviewed(db, people):
    _checked(db, people, JUL1, 10)
    _checked(db, people, JUL1, 12, "op2")
    SF.run_due(db, _at(JUL1, 21, 30))
    db.add(ReportAdjustment(operator_id=people["op2"].id, day=JUL1, kind="field", obligation_pct=50))
    db.commit()
    _checked(db, people, JUL1, 30)                                     # op: 21:00-ის შემდეგ — სულ 40 ≥ 35
    _checked(db, people, JUL1, 30, "op2")                              # op2: განხილულია — არ იცვლება
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 30))
    assert _rows(db) == {(people["op2"].id, JUL1): 12}


def _shortfall(db, people, day, k, op="op"):
    _checked(db, people, day, k, op)
    SF.run_due(db, _at(day, 21, 30))
    return db.scalar(select(PlanShortfall).where(PlanShortfall.operator_id == people[op].id, PlanShortfall.day == day))


def _apply(client, body):
    pv = client.post(f"{API}/preview", json=body, headers=SAME)
    assert pv.status_code == 200, pv.text
    extra = {"mode": "replace"} if pv.json()["conflicts"] else {}
    return client.post(API, json={**body, "version": pv.json()["version"], **extra}, headers=SAME)


def _body(case, people, reason="field", pct=50, op="op"):
    return {"operators": [people[op].id], "date_from": case.day.isoformat(), "date_to": case.day.isoformat(),
            "reason": reason, "pct": pct, "comment": "", "shortfall": case.id}


def test_adjustment_moves_case_to_reviewed_and_reflects_in_stats_and_excel(db, people):
    """სტანდარტი 35, შემოწმებული 18, ვალდებულება 50% → გეგმა 17.5, შესრულება 102.9%."""
    case = _shortfall(db, people, JUL1, 18)
    qcm = login(people["qcm"], D.QC_MANAGER)
    s = qcm.get(f"{API}/shortfalls").json()
    assert s["available"] and s["pending"] == 1 and s["rows"][0]["status"] == "pending"
    assert (s["rows"][0]["checked"], s["rows"][0]["norm"], s["rows"][0]["remaining"], s["rows"][0]["pct"]) == (18, 35, 17, 51.4)
    r = _apply(qcm, _body(case, people))
    assert r.status_code == 200, r.text
    s = qcm.get(f"{API}/shortfalls").json()
    rv = s["rows"][0]["review"]
    assert s["pending"] == 0 and s["rows"][0]["status"] == "reviewed"
    assert (rv["pct"], rv["adjusted_plan"], rv["adjusted_pct"]) == (50, 17.5, 102.9)
    q = "date_from=2026-07-01&date_to=2026-07-01&source=all"
    row = next(x for x in qcm.get(f"/api/stats/reports/daily?{q}").json()["rows"] if x["operator_id"] == people["op"].id)
    assert (row["total"], row["plan"], row["plan_pct"], row["adj_day_avg"]) == (18, 17.5, 102.9, 36.0)
    op = next(x for x in qcm.get(f"/api/stats?{q}").json()["operators"] if x["id"] == people["op"].id)
    assert (op["checked"], op["plan_pct"]) == (18, 102.9)
    ws = load_workbook(io.BytesIO(qcm.get(f"/stats/reports/daily.xlsx?{q}").content)).worksheets[0]
    head = [c.value for c in ws[1]]
    vals = next([c.value for c in x] for x in ws.iter_rows(min_row=2) if x[0].value == people["op"].full_name)
    assert vals[head.index("გეგმა (ოქმი)")] == 17.5 and abs(vals[head.index("გეგმის შესრულება %")] - 1.029) < 1e-9


def test_no_adjustment_marks_reviewed_without_reducing_plan(db, people):
    case = _shortfall(db, people, JUL1, 18)
    adm = login(people["admin"], D.ADMIN)
    r = _apply(adm, _body(case, people, reason="no_adjust", pct=0))               # pct — სერვერზე 100
    assert r.status_code == 200, r.text
    a = db.scalar(select(ReportAdjustment).where(ReportAdjustment.day == JUL1, ReportAdjustment.revoked_at.is_(None)))
    assert (a.kind, a.obligation_pct) == ("no_adjust", 100)
    qcm = login(people["qcm"], D.QC_MANAGER)                                      # საერთო სია: ადმინის განხილვა QCM-საც უჩანს
    s = qcm.get(f"{API}/shortfalls").json()
    assert s["pending"] == 0 and s["rows"][0]["review"]["label"] == "კორექტირება არ ეკუთვნის"
    row = next(x for x in qcm.get("/api/stats/reports/daily?date_from=2026-07-01&date_to=2026-07-01&source=all")
               .json()["rows"] if x["operator_id"] == people["op"].id)
    assert (row["plan"], row["plan_pct"]) == (35, 51.4)                         # სტანდარტული გეგმა უცვლელი
    assert "no_adjust" not in [x["code"] for x in qcm.get(API).json()["reasons"]]
    bad = {"operators": [people["op"].id], "date_from": "2026-07-01", "date_to": "2026-07-01", "reason": "no_adjust",
           "pct": 100, "comment": ""}
    assert qcm.post(f"{API}/preview", json=bad, headers=SAME).status_code == 422              # შემთხვევის გარეშე — არა


def test_reopen_reviewed_case_replaces_with_audit(db, people):
    case = _shortfall(db, people, JUL1, 18)
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert _apply(qcm, _body(case, people, reason="no_adjust")).status_code == 200
    r = _apply(qcm, _body(case, people, reason="field", pct=50))                  # ხელახლა გახსნა → ჩანაცვლება
    assert r.status_code == 200 and r.json()["replaced"] == 1
    act = db.scalars(select(ReportAdjustment).where(ReportAdjustment.day == JUL1, ReportAdjustment.revoked_at.is_(None))).all()
    assert [(a.kind, a.obligation_pct) for a in act] == [("field", 50)]
    assert db.scalar(select(func.count(ReportAdjustment.id)).where(ReportAdjustment.revoked_at.is_not(None))) == 1
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 30))                            # ავტომატური გაშვება განხილულს არ ცვლის
    assert qcm.get(f"{API}/shortfalls").json()["rows"][0]["status"] == "reviewed"


def test_weekend_case_and_wrong_case_payload(db, people):
    case = _shortfall(db, people, JUL4, 10)                                     # შაბათი, იმუშავა → შემთხვევაა
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert _apply(qcm, _body(case, people)).status_code == 200                   # შემთხვევის დღე — შაბათიც
    wrong = {**_body(case, people), "operators": [people["op2"].id]}
    assert qcm.post(f"{API}/preview", json=wrong, headers=SAME).status_code == 422
    plain = {**_body(case, people)}
    plain.pop("shortfall")
    assert qcm.post(f"{API}/preview", json=plain, headers=SAME).status_code == 422             # ჩვეულებრივ ფორმაში შაბათი — როგორც ადრე


@pytest.mark.parametrize("role,who", [(D.QC_OPERATOR, "op"), (D.FIELD_MANAGER, "mgr"), (D.COORDINATOR, "coord"),
                                      (D.HEAD_OF_SERVICE, "head")])
def test_only_qc_manager_and_admin(db, people, role, who):
    _shortfall(db, people, JUL1, 18)
    c = login(people[who], role)
    assert c.get(f"{API}/shortfalls").status_code == 403
    assert c.get("/stats/plan", follow_redirects=False).status_code in (303, 403)
    page = c.get("/stats")
    assert page.status_code != 200 or "დღიური გეგმა" not in page.text


def test_stats_button_badge_counts_pending_and_hides_at_zero(db, people):
    c1 = _shortfall(db, people, JUL1, 18)
    _shortfall(db, people, dt.date(2026, 7, 2), 20)
    qcm = login(people["qcm"], D.QC_MANAGER)
    html = qcm.get("/stats").text
    assert "დღიური გეგმა" in html and 'aria-label="2 განსახილველი შემთხვევა"' in html
    assert _apply(qcm, _body(c1, people)).status_code == 200
    assert 'aria-label="1 განსახილველი შემთხვევა"' in qcm.get("/stats").text
    c2 = db.scalar(select(PlanShortfall).where(PlanShortfall.day == dt.date(2026, 7, 2)))
    assert _apply(login(people["admin"], D.ADMIN), _body(c2, people, reason="no_adjust")).status_code == 200
    html = qcm.get("/stats").text
    assert "დღიური გეგმა" in html and "განსახილველი შემთხვევა" not in html


def test_missing_table_hides_feature(db, people, monkeypatch):
    monkeypatch.setattr(SF, "present", lambda db_: False)
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert qcm.get(f"{API}/shortfalls").json() == {"available": False, "pending": 0, "rows": [], "through": None,
                                                    "backfilled": False}
    assert "განსახილველი შემთხვევა" not in qcm.get("/stats").text
