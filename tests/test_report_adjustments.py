# -*- coding: utf-8 -*-
"""რეპორტის სტატუსების ფორმა (/stats/adjustments, 2026-11-18): QC მენეჯერი / ადმინი; დიაპაზონი → სამუშაო დღეები;
გადაფარვა — დუბლიკატის გარეშე; გაუქმება ჯგუფად, წაშლის გარეშე, audit; „ტექნიკური“ — რეპორტის მე-2 ფურცელზე;
როლი / უფლება არ იცვლება; რეპორტის დათვლა = /stats. დამრგვალება — ზუსტი მნიშვნელობა + Excel-ის ფორმატი.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io

from openpyxl import load_workbook
from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, ReportAdjustment, UserRole
from app.routes.stats import compute
from app.security import Ctx
from app.services import stat_reports as SR
from app.services import stats as S
from tests.test_full_report import URL, _checked, _data, _table
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}
FORM = "/stats/adjustments"


def post(c, url, **form):
    return c.post(url, data=form, headers=SAME, follow_redirects=False)


def active(db, op_id):
    db.expire_all()
    return sorted(db.scalars(select(ReportAdjustment.day).where(ReportAdjustment.operator_id == op_id,
                                                                ReportAdjustment.revoked_at.is_(None))))


def test_add_range_overlap_revoke_audit(db, people):
    op = people["op"]
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert qcm.get(FORM).status_code == 200
    r = post(qcm, FORM, operator_id=op.id, kind=D.ADJ_VACATION, date_from="2026-10-23", date_to="2026-10-27",
             note="გამოგონილი")                                             # პარ, (შაბ, კვ), ორშ, სამ
    assert "ok=" in r.headers["location"]
    assert active(db, op.id) == [dt.date(2026, 10, 23), dt.date(2026, 10, 26), dt.date(2026, 10, 27)]
    r = post(qcm, FORM, operator_id=op.id, kind=D.ADJ_TECHNICAL, date_from="2026-10-27", date_to="2026-10-28")
    assert "ok=" in r.headers["location"]                                    # 27 უკვე იყო — გამოტოვდა
    db.expire_all()
    days = dict(db.execute(select(ReportAdjustment.day, ReportAdjustment.kind).where(
        ReportAdjustment.operator_id == op.id, ReportAdjustment.revoked_at.is_(None))).all())
    assert days[dt.date(2026, 10, 27)] == D.ADJ_VACATION and days[dt.date(2026, 10, 28)] == D.ADJ_TECHNICAL
    assert "err=" in post(qcm, FORM, operator_id=op.id, kind=D.ADJ_SICK, date_from="2026-10-26",
                          date_to="2026-10-27").headers["location"]          # ყველა დღე დაკავებულია
    assert "err=" in post(qcm, FORM, operator_id=op.id, kind=D.ADJ_VACATION, date_from="2026-10-30",
                          date_to="2026-10-29").headers["location"]          # მდე < დან
    assert "err=" in post(qcm, FORM, operator_id=people["sv"].id, kind=D.ADJ_VACATION, date_from="2026-10-30",
                          date_to="2026-10-30").headers["location"]          # არა QC ოპერატორი
    assert "err=" in post(qcm, FORM, operator_id=op.id, kind=D.ADJ_COUNT, date_from="2026-10-30",
                          date_to="2026-10-30").headers["location"]          # „შესწორება“ — ფორმაში არა
    anchor = db.scalar(select(func.min(ReportAdjustment.id)).where(ReportAdjustment.kind == D.ADJ_VACATION))
    assert "ok=" in post(login(people["admin"], D.ADMIN), f"{FORM}/{anchor}/revoke").headers["location"]
    assert active(db, op.id) == [dt.date(2026, 10, 28)]                      # შვებულება — მთელი ჯგუფი გაუქმდა
    assert db.scalar(select(func.count(ReportAdjustment.id))) == 4           # არაფერი წაშლილა
    acts = [a for a, in db.execute(select(AuditLog.action).order_by(AuditLog.id))]
    assert acts.count("report_adjustment_added") == 2 and acts.count("report_adjustment_revoked") == 1
    assert "err=" in post(qcm, f"{FORM}/{anchor}/revoke").headers["location"]   # უკვე გაუქმებულია
    assert {r for r, in db.execute(select(UserRole.role).where(UserRole.user_id == op.id))} == {D.QC_OPERATOR}
    page = qcm.get(FORM).text
    assert "ტექნიკური" in page and "გაუქმდა" in page                          # სია: აქტიური + გაუქმებული


def test_permissions_and_view_as(db, people):
    for who, role in (("op", D.QC_OPERATOR), ("coord", D.COORDINATOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[who], role)
        assert c.get(FORM).status_code == 403, who
        assert post(c, FORM, operator_id=people["op"].id, kind=D.ADJ_VACATION, date_from="2026-10-30",
                    date_to="2026-10-30").status_code == 403, who
    a = login(people["admin"], D.ADMIN)
    a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=SAME,
           follow_redirects=False)
    assert post(a, FORM, operator_id=people["op"].id, kind=D.ADJ_VACATION, date_from="2026-10-30",
                date_to="2026-10-30").status_code == 403
    assert db.scalar(select(func.count(ReportAdjustment.id))) == 0
    assert 'href="/stats/adjustments"' in login(people["qcm"], D.QC_MANAGER).get("/stats").text


def test_technical_status_in_report_sheet2(db, people):
    _data(db, people)
    qcm = login(people["qcm"], D.QC_MANAGER)
    post(qcm, FORM, operator_id=people["op2"].id, kind=D.ADJ_TECHNICAL, date_from="2026-10-19", date_to="2026-10-23")
    rows = {r[0]: r for r in _table(load_workbook(io.BytesIO(qcm.get(URL).content))[SR.FULL_SHEETS[1]])[1]}
    assert rows[people["op2"].full_name][1:3] == ["ტექნიკური", "შვებულება"]


def test_excel_display_rounding_uses_exact_values(db, people):
    days = [dt.date(2026, 11, 9)] * 3 + [dt.date(2026, 11, 10)] * 4               # 7 ÷ 2 აქტიური დღე = 3.5
    for n, day in enumerate(days, 1):
        _checked(db, people, 900 + n, day, D.POSITIVE, op="op")
    db.commit()
    wb = load_workbook(io.BytesIO(login(people["qcm"], D.QC_MANAGER).get(URL).content))
    row = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[1]])[1]}[people["op"].full_name]
    assert row[4] == 3.5                       # ზუსტი; Excel-ის „0“ ფორმატი აჩვენებს 4-ს (Python round(3.5) — 4, round(2.5) — 2)
    assert {r[0]: r for r in _table(wb[SR.FULL_SHEETS[0]])[1]}[people["op"].full_name][6] == 3.5
    share = {r[0]: r for r in _table(wb[SR.FULL_SHEETS[2]])[1]}["დადებითი"][7]
    assert share == 1.0 and wb[SR.FULL_SHEETS[2]].cell(3, 8).number_format == "0.00%"


def test_report_counts_equal_stats_counts(db, people):
    """რეპორტის „სულ“ = /stats-ის KPI (იგივე წყარო, იგივე წესი: checked_at, არქივის გარეშე, source=all)."""
    _data(db, people)
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    k = compute(db, ctx, S.parse_filters({"source": "all", "date_to": "2026-11-13"}))["kpi"]
    rows = {r[0]: r for r in _table(load_workbook(io.BytesIO(
        login(people["qcm"], D.QC_MANAGER).get(URL).content))[SR.FULL_SHEETS[2]])[1]}
    assert rows["სულ შემოწმდა"][6] == k["checked"]
    assert (rows["დადებითი"][6], rows["უარყოფითი"][6], rows["რეკომენდაცია"][6]) == \
        (k["positive"], k["negative"], k["recommendation"])


def test_same_second_submissions_are_separate_groups(db, people, monkeypatch):
    """BLOCKER 2: ორი დამოუკიდებელი შენახვა ზუსტად ერთ წამში (იგივე ოპერატორი, სახე, ავტორი) — ორი ჯგუფი;
    ერთის გაუქმება მეორეს არ ეხება. ძველი ჩანაწერი (delta = 0) — მხოლოდ თავად უქმდება."""
    from app.services import report_adjustments as RA

    class Frozen(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 18, 12, 0, 0)
    monkeypatch.setattr(RA.dt, "datetime", Frozen)
    op, q = people["op"], people["qcm"]
    RA.add(db, q, D.QC_MANAGER, op.id, D.ADJ_VACATION, dt.date(2026, 10, 19), dt.date(2026, 10, 20))   # ჯგუფი A
    RA.add(db, q, D.QC_MANAGER, op.id, D.ADJ_VACATION, dt.date(2026, 10, 26), dt.date(2026, 10, 27))   # ჯგუფი B
    db.commit()
    rows = db.scalars(select(ReportAdjustment).order_by(ReportAdjustment.id)).all()
    assert len({r.created_at for r in rows}) == 1                                     # ერთი და იგივე წამი
    ga, gb = rows[0].delta, rows[2].delta
    assert ga and gb and ga != gb and rows[1].delta == ga and rows[3].delta == gb
    gs = RA.groups(db)
    assert len(gs) == 2 and sorted(g["days"] for g in gs) == [2, 2]
    monkeypatch.undo()
    b_anchor = next(g["id"] for g in gs if g["from"] == dt.date(2026, 10, 26))
    assert "ok=" in post(login(q, D.QC_MANAGER), f"{FORM}/{b_anchor}/revoke").headers["location"]
    assert active(db, op.id) == [dt.date(2026, 10, 19), dt.date(2026, 10, 20)]         # A უცვლელი
    # ძველი ჩანაწერები ჯგუფის ნომრის გარეშე, იგივე წამით — თითოეული მხოლოდ თავად
    t = dt.datetime(2026, 11, 1, 9, 0, 0)
    for d in (dt.date(2026, 11, 2), dt.date(2026, 11, 3)):
        db.add(ReportAdjustment(operator_id=op.id, day=d, kind=D.ADJ_SICK, delta=0, created_by_id=q.id, created_at=t))
    db.commit()
    old = db.scalars(select(ReportAdjustment).where(ReportAdjustment.kind == D.ADJ_SICK)
                     .order_by(ReportAdjustment.id)).all()
    assert len([g for g in RA.groups(db) if g["kind"] == D.ADJ_SICK]) == 2
    post(login(q, D.QC_MANAGER), f"{FORM}/{old[0].id}/revoke")
    assert active(db, op.id) == [dt.date(2026, 10, 19), dt.date(2026, 10, 20), dt.date(2026, 11, 3)]
    audit = db.scalars(select(AuditLog.detail).where(AuditLog.action == "report_adjustment_revoked")).all()
    assert [a["count"] for a in audit] == [2, 1]
