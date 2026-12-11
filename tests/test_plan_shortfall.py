# -*- coding: utf-8 -*-
"""„დღიური გეგმა“ (2026-12-11): გეგმის ვერშესრულების ავტომატური გამოვლენა (services/plan_shortfall), განსახილველი სია,
კორექტირება / „კორექტირება არ ეკუთვნის“, ასახვა სტატისტიკასა და Excel-ში, როლები, მრიცხველი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, PlanShortfall, QcEvent, ReportAdjustment, Setting, User, UserRole
from app.services import plan_shortfall as SF
from app.services.stats import TBILISI
from app.services.people import name_key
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
    assert seen[0] == (JUL1, dt.date(2026, 7, 2))
    assert all(lo >= JUL1 and (hi - lo).days < SF.CHUNK_DAYS for lo, hi in seen)   # + შეცვლილი დღე (JUL1) — მიზნობრივად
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


# ── Codex QA (PR #49 @ aff3186): P1-02, P1-03, P1-04, P2 ─────────────────────────────────────────────────
GHOST = 900001                                     # ოპერატორი, რომელიც users-ში არ არის (ისტორიული ჩანაწერი)


def _ghost_items(db, people, day, k, ghost=GHOST):
    """ოქმები, რომელთა ოპერატორი users-ში არ არის: reassigned-ის data.from (FK არ აქვს) → checked_operator() = ghost."""
    for _ in range(k):
        N[0] += 1
        it = make_item(db, people, f"86{N[0]:06d}", f"g.{N[0]}")
        it.verdict, it.state = D.POSITIVE, D.CLOSED
        it.checked_at = it.first_sent_at = dt.datetime.combine(day, dt.time(10, 0))
        db.flush()
        db.add(QcEvent(item_id=it.id, action="reassigned", data={"from": ghost}, at=it.checked_at))
    db.commit()


def _add_user(db, uid, name):
    u = User(id=uid, full_name=name, name_key=name_key(name))
    u.roles.append(UserRole(role=D.QC_OPERATOR))
    db.add(u)
    db.commit()


def test_p1_02_unknown_operator_is_stored_hidden_and_appears_without_reprocessing(db, people):
    """Codex round 2 P1-02: უცნობი ოპერატორის შემთხვევა ცხრილში ინახება (FK არ არის) — სიაში / მრიცხველში არ ჩანს,
    თანამშრომლის გაჩენისას ავტომატურად ჩნდება; ხელახალი დამუშავების სია (და მისი 500-იანი ზღვარი) აღარ არსებობს."""
    _checked(db, people, JUL1, 10)                                     # ვალიდური — იმავე ნაწილში
    _ghost_items(db, people, JUL1, 12)                                 # არავალიდური
    SF.run_due(db, _at(JUL1, 21, 30))
    assert _rows(db) == {(people["op"].id, JUL1): 10, (GHOST, JUL1): 12}   # ნაწილი არ ჩავარდა, არაფერი დაიკარგა
    assert db.get(User, GHOST) is None                                 # თანამშრომელი არ გამოგონილა
    qcm = login(people["qcm"], D.QC_MANAGER)
    js = qcm.get(f"{API}/shortfalls").json()
    assert js["orphans"] == 1 and js["pending"] == 1 and [r["operator_id"] for r in js["rows"]] == [people["op"].id]
    assert qcm.get(f"{API}/shortfalls/count").json()["pending"] == 1
    _add_user(db, GHOST, "ოპერატორი სამი")                            # გაჩნდა — ხელახალი დათვლის გარეშე ჩანს
    js = qcm.get(f"{API}/shortfalls").json()
    assert js["orphans"] == 0 and js["pending"] == 2 and {r["operator_id"] for r in js["rows"]} == {people["op"].id, GHOST}


def test_p1_02_more_than_500_unknown_cases_are_all_kept(db, people):
    """Codex round 2 P1-02: 501+ უცნობი (ოპერატორი, დღე) — არცერთი არ იკარგება."""
    ghosts = range(GHOST, GHOST + 501)
    for g in ghosts:
        _ghost_items(db, people, JUN30, 2, ghost=g)
    SF.run_due(db, _at(JUL1, 21, 30))
    rows = _rows(db)
    assert len(rows) == 501 and all(rows[(g, JUN30)] == 2 for g in ghosts)
    assert SF.unknown_count(db) == 501 and SF.pending_count(db) == 0
    _add_user(db, GHOST + 500, "ოპერატორი ბოლო")                      # ბოლო (501-ე) — ჩანს
    assert SF.pending_count(db) == 1 and SF.unknown_count(db) == 500


def test_p1_04_stale_session_state_does_not_drop_concurrent_recheck(db, people, monkeypatch):
    """Codex round 2 P1-04: ფონურ სესიას მდგომარეობა უკვე წაკითხული აქვს (identity map); სხვა სესია recheck-ს ამატებს →
    ფონური ციკლი მას არ გადაწერს ძველით — დღეები დამუშავდება."""
    from app.db import SessionLocal
    _checked(db, people, JUN30, 10)
    SF.run_due(db, _at(JUL1, 21, 30))
    assert SF.state(db)["recheck"] == []                               # db-ს ახლა ძველი Setting ობიექტი აქვს
    other = SessionLocal()
    try:
        assert SF.queue_recheck(other, dt.date(2026, 6, 1), dt.date(2026, 6, 2)) == 2
    finally:
        other.close()
    seen = []
    real = SF.day_counts
    monkeypatch.setattr(SF, "day_counts", lambda db_, lo, hi: seen.append((lo, hi)) or real(db_, lo, hi))
    SF.run_due(db, _at(JUL1, 22, 0))
    assert (dt.date(2026, 6, 1), dt.date(2026, 6, 2)) in seen and SF.state(db)["recheck"] == []


def _move(db, items, to):
    """ოქმის თარიღის შეცვლა / მოხსნა — მოვლენით (T-072 undo-log ინახავს წინა checked_at-ს)."""
    for it in items:
        it.checked_at = None if to is None else dt.datetime.combine(to, dt.time(11, 0))
        db.add(QcEvent(item_id=it.id, action="edited", data={}, at=dt.datetime.now()))
    db.commit()


def _items_on(db, day, op):
    from app.models import QcItem
    lo = dt.datetime.combine(day, dt.time.min)
    return db.scalars(select(QcItem).where(QcItem.operator_id == op, QcItem.checked_at >= lo,
                                           QcItem.checked_at < lo + dt.timedelta(days=1)).order_by(QcItem.id)).all()


def test_p2_protocol_date_change_rechecks_old_and_new_day_and_cleared_date(db, people):
    """Codex round 2 P2: ოქმის თარიღი შეიცვალა → ძველი და ახალი დღე ორივე გადაითვლება; თარიღის მოხსნა → ძველი დღე."""
    jun29 = dt.date(2026, 6, 29)
    _checked(db, people, jun29, 30)                                    # 30 ≥ 25 — შესრულებული
    _checked(db, people, JUN30, 20)                                    # შემთხვევა
    SF.run_due(db, _at(JUL1, 21, 30))
    assert _rows(db) == {(people["op"].id, JUN30): 20}
    op = people["op"].id
    _move(db, _items_on(db, jun29, op)[:10], JUN30)                    # ძველი დღე → 20 (ჩანს მხოლოდ undo-log-ით), ახალი → 30
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 30))
    assert _rows(db) == {(op, jun29): 20}
    _move(db, _items_on(db, JUN30, op)[:7], None)                      # თარიღი მოიხსნა: 30 → 23 (ჩანს მხოლოდ undo-log-ით)
    SF.run_due(db, _at(dt.date(2026, 7, 3), 21, 30))
    assert _rows(db) == {(op, jun29): 20, (op, JUN30): 23}
    _move(db, _items_on(db, JUN30, op)[:22], None)                     # 23 → 1: დღე აღარ ითვლება → შემთხვევა იხსნება
    SF.run_due(db, _at(dt.date(2026, 7, 6), 21, 30))
    assert _rows(db) == {(op, jun29): 20}


# ── Codex round 2: კონკურენტული სცენარები (PostgreSQL — რეალური სტრიქონის საკეტები, ცალკე კავშირები) ──────────
def _pg(db):
    if db.get_bind().dialect.name != "postgresql":
        pytest.skip("row locks — PostgreSQL only")


def _hold_commit(session, held, delay=0.8):
    """session.commit — ჯერ held.set() (საკეტები აღებულია), მერე delay წამი, მერე ნამდვილი commit."""
    import time
    real = session.commit

    def commit():
        held.set()
        time.sleep(delay)
        real()
    session.commit = commit


def test_concurrent_background_update_during_save_with_old_preview_is_409(db, people):
    """ფონური დამუშავება შემთხვევას ცვლის (18 → 20) და საკეტს ინახავს; ამ დროს ძველი Preview-ით შენახვა ელოდება
    საკეტს და ახალ ფაქტს ხედავს → 409, კორექტირება არ იქმნება."""
    import threading
    from app.db import SessionLocal
    _pg(db)
    case = _shortfall(db, people, JUL1, 18)
    qcm = login(people["qcm"], D.QC_MANAGER)
    body = _body(case, people)
    v = qcm.post(f"{API}/preview", json=body, headers=SAME).json()["version"]
    _checked(db, people, JUL1, 2)
    bg, held = SessionLocal(), threading.Event()
    _hold_commit(bg, held)
    t = threading.Thread(target=SF.run_due, args=(bg, _at(JUL1, 22, 30)))
    t.start()
    try:
        assert held.wait(10)                                           # ფონურმა შემთხვევა დაბლოკა და შეცვალა (commit-მდე)
        r = qcm.post(API, json={**body, "version": v}, headers=SAME)
    finally:
        t.join(10)
        bg.close()
    db.expire_all()                                                    # ტესტის სესიის identity map — ბაზიდან
    assert r.status_code == 409 and not _active(db)
    assert _rows(db) == {(people["op"].id, JUL1): 20}


def test_concurrent_review_is_never_deleted_by_background(db, people):
    """მენეჯერი შემთხვევას განიხილავს (საკეტი + კორექტირება, commit-მდე); ამ დროს ფონური დამუშავება ხედავს, რომ გეგმა
    შესრულდა → ელოდება საკეტს, მერე ხედავს განხილვას → შემთხვევას არ შლის და კორექტირებას არ აუქმებს."""
    import threading
    from app.db import SessionLocal
    from app.services import plan_adjustments as PA
    _pg(db)
    case = _shortfall(db, people, JUL1, 18)
    body = _body(case, people)
    body["version"] = PA.preview(db, D.QC_MANAGER, body)["version"]
    db.rollback()
    _checked(db, people, JUL1, 30)                                     # 48 ≥ 35 — ფონური შემთხვევას მოხსნიდა
    mgr, held, out = SessionLocal(), threading.Event(), {}
    _hold_commit(mgr, held)

    def review():
        try:
            out["r"] = PA.apply(mgr, mgr.get(User, people["qcm"].id), D.QC_MANAGER, body)
            mgr.commit()
        except Exception as exc:                                       # noqa: BLE001 — ტესტში ვამოწმებთ
            out["err"] = exc
            mgr.rollback()
    t = threading.Thread(target=review)
    t.start()
    bg = SessionLocal()
    try:
        assert held.wait(10)                                           # მენეჯერს შემთხვევა დაბლოკილი აქვს
        SF.run_due(bg, _at(JUL1, 23, 0))                               # ელოდება (lock_timeout 2 წმ) → ხედავს განხილვას
    finally:
        t.join(10)
        bg.close()
        mgr.close()
    assert "err" not in out, out.get("err")
    db.expire_all()
    assert _rows(db) == {(people["op"].id, JUL1): 18}                  # არ წაშლილა, რიცხვი — განხილვისას არსებული
    assert _active(db)[(people["op"].id, JUL1)] == ("field", 50)


def test_concurrent_report_status_is_never_deleted_by_background(db, people):
    """Codex round 3: „რეპორტის სტატუსები“ (report_adjustments.add) — იგივე დაცვა: სტატუსი commit-მდე საკეტს ფლობს,
    ფონური ელოდება, მერე განხილვას ხედავს → შემთხვევა რჩება, სტატუსი აქტიურია."""
    import threading
    from app.db import SessionLocal
    from app.services import report_adjustments as RA
    _pg(db)
    _shortfall(db, people, JUL1, 18)
    db.rollback()
    _checked(db, people, JUL1, 30)
    mgr, held, out = SessionLocal(), threading.Event(), {}
    _hold_commit(mgr, held)

    def status():
        try:
            out["r"] = RA.add(mgr, mgr.get(User, people["qcm"].id), D.QC_MANAGER, people["op"].id, "vacation", JUL1, JUL1)
            mgr.commit()
        except Exception as exc:                                       # noqa: BLE001
            out["err"] = exc
            mgr.rollback()
    t = threading.Thread(target=status)
    t.start()
    bg = SessionLocal()
    try:
        assert held.wait(10)
        SF.run_due(bg, _at(JUL1, 23, 0))
    finally:
        t.join(10)
        bg.close()
        mgr.close()
    assert "err" not in out, out.get("err")
    db.expire_all()
    assert _rows(db) == {(people["op"].id, JUL1): 18}
    assert _active(db)[(people["op"].id, JUL1)][0] == "vacation"


def test_concurrent_lock_order_ids_vs_dates_no_deadlock(db, people):
    """Codex round 4: id-ების რიგი ≠ თარიღების რიგი (ძველ დღეს უფრო დიდი id). მენეჯერი id ↑ კეტავს (პატარა id უკვე
    აქვს), ფონური ორ დიაპაზონს (ძველი დღე → ახალი) ამუშავებს. ერთიანი რიგით ფონური ელოდება და არაფერს ფლობს →
    მენეჯერი მეორე საკეტსაც იღებს, deadlock არ ხდება, განხილული შემთხვევა არ იშლება, მონაცემი არ იკარგება."""
    import threading
    import time
    from sqlalchemy import text as sql_text
    from app.db import SessionLocal
    from app.services import report_adjustments as RA
    _pg(db)
    jun29, op = dt.date(2026, 6, 29), people["op"].id
    _checked(db, people, JUL1, 18)
    SF.run_due(db, _at(JUL1, 21, 30))                                  # JUL1 — პატარა id
    _checked(db, people, jun29, 10)
    assert SF.queue_recheck(db, jun29, jun29) == 1
    SF.run_due(db, _at(JUL1, 22, 0))                                   # JUN29 — დიდი id (ძველი დღე)
    low = db.scalar(select(PlanShortfall.id).where(PlanShortfall.day == JUL1))
    high = db.scalar(select(PlanShortfall.id).where(PlanShortfall.day == jun29))
    assert low < high
    _checked(db, people, jun29, 30)                                    # ფონური JUN29-ს მოხსნიდა (40 ≥ 25)
    assert SF.queue_recheck(db, jun29, jun29) == 1 and SF.queue_recheck(db, JUL1, JUL1) == 1
    db.rollback()
    mgr, out = SessionLocal(), {}
    mgr.execute(sql_text("SET LOCAL lock_timeout = '5s'"))
    mgr.execute(select(PlanShortfall.id).where(PlanShortfall.id == low).with_for_update())   # მენეჯერი: id ↑, პირველი

    def background():
        bg = SessionLocal()
        try:
            SF.run_due(bg, _at(JUL1, 22, 10))
        except Exception as exc:                                       # noqa: BLE001
            out["bg"] = exc
            bg.rollback()
        finally:
            bg.close()
    t = threading.Thread(target=background)
    t.start()
    try:
        time.sleep(0.5)                                                # ფონური უკვე ელოდება (ძველი კოდი: high უკვე მისია)
        mgr.execute(select(PlanShortfall.id).where(PlanShortfall.id == high).with_for_update())  # deadlock აქ იქნებოდა
        RA.add(mgr, mgr.get(User, people["qcm"].id), D.QC_MANAGER, op, "vacation", jun29, jun29)
        mgr.commit()
    except Exception as exc:                                           # noqa: BLE001
        out["mgr"] = exc
        mgr.rollback()
    finally:
        t.join(15)
        mgr.close()
    assert not out, out
    db.expire_all()
    assert _rows(db) == {(op, JUL1): 18, (op, jun29): 10}             # განხილული არ წაშლილა, JUL1 უცვლელი
    assert _active(db)[(op, jun29)][0] == "vacation" and SF.state(db)["recheck"] == []


def test_concurrent_recheck_request_during_background_step_is_preserved(db, people):
    """ფონური ნაბიჯი მდგომარეობის სტრიქონს ფლობს → ხელით გადათვლის მოთხოვნა არ ელოდება (409 / None); ნაბიჯის შემდეგ
    მოთხოვნა რიგში ჩადგება და ფონური ციკლი მას არ გადაწერს."""
    import threading
    from app.db import SessionLocal
    _pg(db)
    _checked(db, people, JUN30, 10)
    SF.run_due(db, _at(JUL1, 21, 30))
    db.rollback()
    bg, held = SessionLocal(), threading.Event()
    _hold_commit(bg, held)
    t = threading.Thread(target=SF.run_due, args=(bg, _at(JUL1, 22, 0)))
    t.start()
    other = SessionLocal()
    try:
        assert held.wait(10)
        assert SF.queue_recheck(other, dt.date(2026, 6, 1), dt.date(2026, 6, 2)) is None
        qcm = login(people["qcm"], D.QC_MANAGER)
        r = qcm.post(f"{API}/shortfalls/recheck", json={"date_from": "2026-06-01", "date_to": "2026-06-02"}, headers=SAME)
        assert r.status_code == 409
    finally:
        t.join(10)
        bg.close()
    try:
        assert SF.queue_recheck(other, dt.date(2026, 6, 1), dt.date(2026, 6, 2)) == 2
    finally:
        other.close()
    stale = SessionLocal()                                              # ფონური სესია ძველი მდგომარეობით
    try:
        assert SF.state(stale)["recheck"] == ["2026-06-01", "2026-06-02"]
        SF.run_due(stale, _at(JUL1, 22, 10))
        assert SF.state(stale)["recheck"] == []
    finally:
        stale.close()


def _active(db):
    return {(a.operator_id, a.day): (a.kind, a.obligation_pct) for a in db.scalars(
        select(ReportAdjustment).where(ReportAdjustment.revoked_at.is_(None)))}


def test_p1_03_case_adjustment_touches_only_its_own_slot(db, people):
    case = _shortfall(db, people, JUL1, 18)
    qcm, adm = login(people["qcm"], D.QC_MANAGER), login(people["admin"], D.ADMIN)
    op, op2, jul2 = people["op"].id, people["op2"].id, dt.date(2026, 7, 2)
    grp = {"operators": [op, op2], "date_from": "2026-07-01", "date_to": "2026-07-02", "reason": "field", "pct": 50,
           "comment": ""}                                              # ჯგუფი: 2 თანამშრომელი × 2 დღე
    assert _apply(qcm, grp).status_code == 200
    other = {"operators": [op], "date_from": "2026-07-03", "date_to": "2026-07-03", "reason": "technical", "pct": 25,
             "comment": ""}                                            # იმავე თანამშრომლის სხვა დღე
    assert _apply(qcm, other).status_code == 200
    before = _active(db)
    group = db.scalar(select(ReportAdjustment).where(ReportAdjustment.operator_id == op, ReportAdjustment.day == JUL1))
    gid = group.delta or group.id
    # ახალი განხილვა / ხელახალი რედაქტირება — მხოლოდ (op, JUL1)
    assert _apply(adm, _body(case, people, reason="no_adjust")).status_code == 200
    after = _active(db)
    assert after[(op, JUL1)] == ("no_adjust", 100)
    assert {k: v for k, v in after.items() if k != (op, JUL1)} == {k: v for k, v in before.items() if k != (op, JUL1)}
    assert after[(op2, JUL1)] == after[(op2, jul2)] == after[(op, jul2)] == ("field", 50)   # ჯგუფის სხვა წევრები
    assert _apply(qcm, _body(case, people, reason="field", pct=75)).status_code == 200
    again = _active(db)
    assert again[(op, JUL1)] == ("field", 75) and len(again) == len(after)
    # ჯგუფის რედაქტირება შემთხვევიდან — აკრძალულია (მთელ ჯგუფს გააუქმებდა)
    bad = {**_body(case, people), "edit_group": gid}
    assert qcm.post(f"{API}/preview", json=bad, headers=SAME).status_code == 422
    assert _active(db) == again
    # აუდიტი: ყოველი ცვლილება ჩაწერილია, გაუქმებულია მხოლოდ თითო ჩანაწერი
    log = db.scalars(select(AuditLog).where(AuditLog.action.in_(("plan_adjustment_added", "plan_adjustment_edited")))
                     .order_by(AuditLog.id)).all()
    assert len(log) == 4 and [len(x.detail["revoked_ids"]) for x in log[2:]] == [1, 1]
    assert all(x.detail["shortfall"] == case.id for x in log[2:])
    # ერთდროული განხილვა: მოძველებული Preview → 409
    body = _body(case, people, reason="field", pct=50)
    v1 = qcm.post(f"{API}/preview", json=body, headers=SAME).json()["version"]
    assert _apply(adm, _body(case, people, reason="technical", pct=25)).status_code == 200
    late = qcm.post(API, json={**body, "version": v1, "mode": "replace"}, headers=SAME)
    assert late.status_code == 409 and _active(db)[(op, JUL1)] == ("technical", 25)


def test_p1_04_get_never_computes_and_only_wakes_background(db, people, monkeypatch):
    _shortfall(db, people, JUL1, 18)
    monkeypatch.setattr(SF, "run_due", lambda *a, **k: (_ for _ in ()).throw(AssertionError("GET must not compute")))
    monkeypatch.setattr(SF, "_lock_state", lambda *a, **k: (_ for _ in ()).throw(AssertionError("GET must not lock")))
    woke = []
    monkeypatch.setattr(SF.background, "poke", lambda: woke.append(1))
    qcm = login(people["qcm"], D.QC_MANAGER)
    s = qcm.get(f"{API}/shortfalls").json()                           # cutoff > through (რეალური დრო) → მხოლოდ poke
    assert s["available"] and s["phase"] == "ready" and woke
    c = qcm.get(f"{API}/shortfalls/count").json()
    assert c == {"available": True, "pending": 1, "phase": "ready"}
    html = qcm.get("/stats").text
    assert 'data-count-api="/api/stats/plan/shortfalls/count"' in html and "stats-plan-badge.js" in html
    assert login(people["op"], D.QC_OPERATOR).get(f"{API}/shortfalls/count").status_code == 403


def test_p1_04_single_filler_small_steps_and_safe_resume(db, people, monkeypatch):
    _checked(db, people, dt.date(2026, 5, 4), 10)
    _checked(db, people, JUN30, 10)
    SF.run_due(db, _at(JUL1, 9, 0), max_chunks=1)                      # ერთი ნაბიჯი = CHUNK_DAYS დღე, commit
    assert _through(db) == (SF.START + dt.timedelta(days=SF.CHUNK_DAYS - 1)).isoformat()
    assert SF.state(db)["backfill_started_at"] and not SF.state(db)["backfilled_at"]
    assert login(people["qcm"], D.QC_MANAGER).get(f"{API}/shortfalls").json()["phase"] == "backfilling"
    real = SF.day_counts
    monkeypatch.setattr(SF, "day_counts", lambda *a: (_ for _ in ()).throw(RuntimeError("db")))
    with pytest.raises(RuntimeError):
        SF.run_due(db, _at(JUL1, 9, 0))
    db.rollback()
    assert _through(db) == "2026-05-07"                                # შეცდომამ არაფერი ჩაწერა — გაგრძელდება იქიდან
    monkeypatch.setattr(SF, "day_counts", real)
    monkeypatch.setattr(SF, "_lock_state", lambda db_: None)            # სხვა შემავსებელი მუშაობს (SKIP LOCKED)
    assert SF.run_due(db, _at(JUL1, 9, 0)) == 0 and _through(db) == "2026-05-07"
    qcm = login(people["qcm"], D.QC_MANAGER)
    r = qcm.post(f"{API}/shortfalls/recheck", json={"date_from": "2026-05-04", "date_to": "2026-05-04"}, headers=SAME)
    assert r.status_code == 409                                        # ლოდინის გარეშე
    monkeypatch.undo()
    SF.run_due(db, _at(JUL1, 9, 0))
    assert _through(db) == "2026-06-30" and set(_rows(db)) == {(people["op"].id, dt.date(2026, 5, 4)),
                                                                (people["op"].id, JUN30)}


def test_p2_after_21_late_and_old_day_changes_are_rechecked_targeted(db, people, monkeypatch):
    _checked(db, people, JUN30, 10)
    _checked(db, people, JUL1, 10)
    SF.run_due(db, _at(JUL1, 21, 30))
    _checked(db, people, JUL1, 5)                                      # 22:30 — იმავე (დახურულ) დღეზე
    SF.run_due(db, _at(JUL1, 22, 40))                                  # მომდევნო მსუბუქი ციკლი
    assert _rows(db)[(people["op"].id, JUL1)] == 15
    _checked(db, people, JUN30, 20)                                    # ძველ დღეს მოგვიანებით დაემატა → 30 ≥ 25
    seen = []
    real = SF.day_counts
    monkeypatch.setattr(SF, "day_counts", lambda db_, lo, hi: seen.append((lo, hi)) or real(db_, lo, hi))
    SF.run_due(db, _at(dt.date(2026, 7, 2), 21, 30))                  # შემდეგი დღე: სკანი → მხოლოდ შეცვლილი დღეები
    assert (people["op"].id, JUN30) not in _rows(db)
    assert all(lo >= JUN30 for lo, _ in seen) and any(lo <= JUN30 <= hi for lo, hi in seen[1:])
    qcm = login(people["qcm"], D.QC_MANAGER)                           # ხელით: არჩეული პერიოდი
    r = qcm.post(f"{API}/shortfalls/recheck", json={"date_from": "2026-06-01", "date_to": "2026-06-02"}, headers=SAME)
    assert r.status_code == 200 and r.json()["queued"] == 2 and SF.state(db)["recheck"] == ["2026-06-01", "2026-06-02"]
    assert qcm.post(f"{API}/shortfalls/recheck", json={"date_from": "2026-05-01", "date_to": "2026-08-01"},
                    headers=SAME).status_code == 422                   # მაქსიმუმ 62 დღე
    assert login(people["op"], D.QC_OPERATOR).post(f"{API}/shortfalls/recheck", json={"date_from": "2026-06-01"},
                                                   headers=SAME).status_code == 403


def test_p2_stale_preview_after_count_change_is_409(db, people):
    case = _shortfall(db, people, JUL1, 18)
    qcm = login(people["qcm"], D.QC_MANAGER)
    body = _body(case, people)
    v = qcm.post(f"{API}/preview", json=body, headers=SAME).json()["version"]
    _checked(db, people, JUL1, 2)
    SF.run_due(db, _at(JUL1, 22, 30))                                  # ფაქტი: 18 → 20
    r = qcm.post(API, json={**body, "version": v}, headers=SAME)
    assert r.status_code == 409 and not _active(db)
    s = qcm.get(f"{API}/shortfalls").json()["rows"][0]
    assert s["checked"] == 20 and s["status"] == "pending"
    assert _apply(qcm, body).status_code == 200                        # ახალი Preview-ით — კი
    _checked(db, people, JUL1, 30)                                     # შეასრულა → განსახილველიდან ქრება; განხილული რჩება
    SF.run_due(db, _at(JUL1, 23, 0))
    assert _rows(db) == {(people["op"].id, JUL1): 20} and _active(db)[(people["op"].id, JUL1)] == ("field", 50)


@pytest.mark.parametrize("kind", D.PLAN_ZERO_KINDS)
def test_p2_vacation_sick_day_off_are_zero_in_preview_and_saved(db, people, kind):
    case = _shortfall(db, people, JUL1, 18)
    qcm = login(people["qcm"], D.QC_MANAGER)
    reasons = {r["code"]: r for r in qcm.get(API).json()["reasons"]}
    assert reasons[kind]["zero"] is True and reasons[kind]["default_pct"] == 0 and reasons["field"]["zero"] is False
    body = _body(case, people, reason=kind, pct=60)
    assert qcm.post(f"{API}/preview", json=body, headers=SAME).json()["pct"] == 0
    assert _apply(qcm, body).status_code == 200 and _active(db)[(people["op"].id, JUL1)] == (kind, 0)
    rv = qcm.get(f"{API}/shortfalls").json()["rows"][0]["review"]
    assert (rv["pct"], rv["adjusted_plan"], rv["adjusted_pct"]) == (0, 0.0, None)
