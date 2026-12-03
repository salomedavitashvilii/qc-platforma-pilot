# -*- coding: utf-8 -*-
"""სპორადული: ამზომველი ვერ მოიძებნა → ოქმი მაინც ნაწილდება, ამზომველის გარეშე; ფაილის სახელი ინახება; QC ოპერატორი
ამზომველს ხელით ირჩევს (მენეჯერი — გუნდიდან, მოვლენა + audit); შემდეგ ოქმი ამზომველისა და მენეჯერის ხედშია
(სალომე, 2026-11-17). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, QcEvent, QcItem, Team, TeamMember
from app.services import sporadic
from tests.test_workflow_2026_11 import ORIGIN, _team, _xlsx, login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

UNKNOWN = "გამოგონილი უცნობი ამზომველი"


def _rows_29(people):
    """29 ოქმი: 28 — ცნობილი ამზომველი (გუნდში), 1 — უცნობი; კოდები რეალური ფაილის სტრუქტურით (ზონები 5,4,3,2,2…)."""
    zones = [51] * 5 + [52] * 4 + [53] * 3 + [54] * 2 + [55] * 2 + list(range(60, 73))
    rows = []
    for n, z in enumerate(zones):
        name = UNKNOWN if n == 28 else (people["sv"].full_name if n % 2 else people["sv2"].full_name)
        rows.append((7500000 + n, f"202.{z}.{10 + n % 3}.{n:02d}.001.001", name))
    return rows


def test_29_rows_one_unknown_surveyor_is_distributed_and_assignable(db, people, tmp_path):
    _team(db, people)
    path = _xlsx(tmp_path / "s29.xlsx", _rows_29(people))
    recs = sporadic.read_file(path)
    ops = {str(people["op"].id): 0, str(people["op2"].id): 0}
    pv = sporadic.prepare_list(db, recs, {"operators": ops, "seed": 29})
    c = pv["counts"]
    assert (c["ready"], c["assigned"], c["without_surveyor"], c["problems"], c["unknown_surveyor"]) == (29, 29, 1, 0, 0)
    unk = next(r for r in pv["rows"] if r["protocol"] == "7500028")
    assert unk["operator_id"] in (people["op"].id, people["op2"].id) and unk["surveyors"] == [] and unk["unresolved"]
    assert sorted(o["protocols"] for o in pv["operators"]) == [14, 15]           # ბალანსი — სხვაობა ≤ 1
    planned = {r["protocol"]: r["operator_id"] for r in pv["rows"]}

    sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    made = {i.protocol_number: i.operator_id for i in db.scalars(select(QcItem).where(QcItem.kind == D.SPORADIC))}
    assert made == planned and len(made) == 29                                   # preview = საბოლოო
    it = db.scalar(select(QcItem).where(QcItem.protocol_number == "7500028"))
    assert it.surveyors == [] and it.field_manager_id is None and it.protocol_creator_id is None
    assert it.protocol_creator_name is None and not [p for p in it.people if p.kind == D.P_MANAGER]
    assert it.sporadic_meta["surveyor_unresolved"] is True and it.sporadic_meta["file_surveyor"] == UNKNOWN
    known = db.scalar(select(QcItem).where(QcItem.protocol_number == "7500001"))
    assert known.surveyors and known.field_manager_id == people["mgr"].id and "surveyor_unresolved" not in known.sporadic_meta

    again = sporadic.prepare_list(db, recs, {"operators": ops, "seed": 29})      # განმეორებითი ატვირთვა
    assert again["counts"]["ready"] == 0 and again["counts"]["already"] == 29
    assert db.scalar(select(func.count()).select_from(QcItem)) == 29

    # QC ოპერატორი ამზომველს ხელით მიუთითებს (ოქმის ოპერატორი) — არსებული ფორმით
    op = people["op"] if it.operator_id == people["op"].id else people["op2"]
    c_op = login(op, D.QC_OPERATOR)
    page = c_op.get(f"/items/{it.id}")
    assert page.status_code == 200
    r = c_op.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                  data={"action": "save_review", "version": it.version, "surveyors_present": "1",
                        "surveyors": str(people["sv"].id)})
    assert r.status_code == 303, r.headers.get("location")
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert [p.user_id for p in it.surveyors] == [people["sv"].id]
    assert it.field_manager_id == people["mgr"].id                               # მენეჯერი — ამზომველის გუნდიდან
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "surveyor_assigned"))
    assert ev.actor_id == op.id and ev.data["surveyors"] == [people["sv"].id] and ev.data["file_surveyor"] == UNKNOWN
    au = db.scalar(select(AuditLog).where(AuditLog.action == "sporadic_surveyor_assigned", AuditLog.entity_id == it.id))
    assert au.actor_id == op.id and au.at is not None and au.detail["surveyors"] == [people["sv"].id]

    # გაგზავნის შემდეგ — ამზომველისა და მისი მენეჯერის ხედში; შიდა მოვლენა ველს არ ჩანს
    r = c_op.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                  data={"action": "send", "version": it.version, "verdict": D.NEGATIVE, "qc_comment": "ხარვეზი"})
    assert r.status_code == 303
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        cl = login(people[who], role)
        assert listed(cl.get("/field?tab=sporadic").text, "7500028")
        detail = cl.get(f"/items/{it.id}")
        assert detail.status_code == 200 and UNKNOWN not in detail.text
    assert login(people["sv2"], D.SURVEYOR).get(f"/items/{it.id}").status_code == 404    # სხვა ამზომველს — არა


def test_unknown_surveyor_is_not_auto_replaced_and_other_problems_remain(db, people, tmp_path):
    _team(db, people)
    rows = [(7600001, "202.20.01.01.001.001", UNKNOWN), (7600001, "202.20.01.01.001.001", UNKNOWN),    # დუბლიკატი
            (None, "202.20.01.01.002.001", people["sv"].full_name), (7600003, "202.20.01.01.003.001", "")]
    pv = sporadic.prepare_list(db, sporadic.read_file(_xlsx(tmp_path / "s.xlsx", rows)),
                               {"operators": {str(people["op"].id): 0}})
    c = pv["counts"]
    assert (c["ready"], c["duplicates"], c["empty"], c["without_surveyor"]) == (2, 1, 1, 2)
    assert all(r["surveyors"] == [] and r["manager_id"] is None for r in pv["rows"])   # სხვა ამზომველი არ ენიჭება


def test_full_format_unknown_surveyor_is_distributed_without_surveyor(db, people, tmp_path, monkeypatch):
    import openpyxl
    t = Team(name="t", kind="field", manager_id=people["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["sv"].id))
    db.commit()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["FLD_PAPER_ID", "CADCODE", "SURVEY_DAY", "CALL_STATUS", "ST_NAME", "TR_NAME", "USER_REAL_NAME"])
    y = dt.datetime(2026, 10, 20)
    for pid, cad in (("6210001", "202.71.56.11.001.001"), ("6210002", "202.71.56.11.002.001")):
        ws.append([pid, cad, y, sporadic.COMPLETED, "დასრულებულია", "ადგილზე დათვალიერება", "დამგეგმავი"])
    wb.save(tmp_path / "f.xlsx")
    monkeypatch.setattr(sporadic.source, "lookup_protocols", lambda ids: {
        "6210001": [{"cadcode": "202.71.56.11.001.001", "oqmi": "სისტემური სერვისი", "moxaz": "ამზომველი F",
                     "status": "", "created": "2026-10-19"}],
        "6210002": [{"cadcode": "202.71.56.11.002.001", "oqmi": "სისტემური სერვისი", "moxaz": UNKNOWN,
                     "status": "", "created": "2026-10-19"}]})
    pv = sporadic.prepare(db, sporadic.read_file(tmp_path / "f.xlsx"), {"operators": {str(people["op"].id): ""}},
                          today=dt.date(2026, 10, 21))
    assert pv["counts"]["assigned"] == 2 and pv["counts"]["without_surveyor"] == 1 and pv["counts"]["not_field"] == 0
    sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    it = db.scalar(select(QcItem).where(QcItem.protocol_number == "6210002"))
    assert it.surveyors == [] and it.field_manager_id is None and it.sporadic_meta["file_surveyor"] == UNKNOWN
    ok = db.scalar(select(QcItem).where(QcItem.protocol_number == "6210001"))
    assert ok.field_manager_id == people["mgr"].id and ok.surveyors


# ── ამზომველის გარეშე ველზე გაგზავნა იბლოკება (ყველა გზა); შენახვა / დადებითი — დასაშვებია ─────────────────
def _unresolved_item(db, people, proto, kind=D.SPORADIC, flagged=True):
    it = QcItem(protocol_number=proto, cadcode=f"202.30.01.01.{proto[-3:]}.001", kind=kind, operator_id=people["op"].id,
                state=D.PENDING, sporadic_meta={"surveyor_unresolved": True, "file_surveyor": UNKNOWN} if flagged else None)
    db.add(it)
    db.commit()
    return it


def test_send_to_field_without_surveyor_is_blocked_on_every_path(db, people):
    import pytest
    from app.workflow import NEED_SURVEYOR, WorkflowError, apply
    _team(db, people)
    op, qcm = people["op"], people["qcm"]

    def act(it, user, role, action, **form):
        db.refresh(it)
        try:
            apply(db, it, user, role, action, {"version": it.version, **form}, [])
            db.commit()
        except WorkflowError:
            db.rollback()
            raise

    it = _unresolved_item(db, people, "7700001")
    for verdict in (D.NEGATIVE, D.RECOMMENDATION):                       # ამზომველის პასუხს წარმოქმნის → ბლოკი
        with pytest.raises(WorkflowError, match=NEED_SURVEYOR):
            act(it, op, D.QC_OPERATOR, "send", verdict=verdict, qc_comment="ხარვეზი")
        db.expire_all()
        assert db.get(QcItem, it.id).state == D.PENDING and db.get(QcItem, it.id).first_sent_at is None
    act(it, op, D.QC_OPERATOR, "save_review", verdict=D.NEGATIVE, qc_comment="ხარვეზი")    # შენახვა — დასაშვებია
    assert db.get(QcItem, it.id).draft_saved_at is not None
    act(it, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ხარვეზი",          # მითითება + გაგზავნა ერთად
        surveyors=[str(people["sv"].id)])
    it = db.get(QcItem, it.id)
    assert it.state == D.AWAITING_FIELD and [p.user_id for p in it.surveyors] == [people["sv"].id]

    pos = _unresolved_item(db, people, "7700002")                        # დადებითი — ველზე არ მიდის, დასაშვებია
    act(pos, op, D.QC_OPERATOR, "send", verdict=D.POSITIVE)
    assert db.get(QcItem, pos.id).state == D.CLOSED
    with pytest.raises(WorkflowError, match=NEED_SURVEYOR):              # გვერდის ავლა: QC მენეჯერი → უარყოფითი
        act(pos, qcm, D.QC_MANAGER, "change_verdict", new_verdict=D.NEGATIVE, comment="შეცდომა")
    db.expire_all()
    assert db.get(QcItem, pos.id).state == D.CLOSED and db.get(QcItem, pos.id).verdict == D.POSITIVE

    plain = _unresolved_item(db, people, "7700003", kind=D.SYSTEMATIC, flagged=False)    # სხვა ოქმები — უცვლელი
    act(plain, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ხარვეზი")
    assert db.get(QcItem, plain.id).state == D.AWAITING_FIELD
    resolved = _unresolved_item(db, people, "7700004", flagged=False)
    act(resolved, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ხარვეზი")
    assert db.get(QcItem, resolved.id).state == D.AWAITING_FIELD


def test_send_without_surveyor_shows_clear_error_in_the_page(db, people):
    from app.workflow import NEED_SURVEYOR
    it = _unresolved_item(db, people, "7700011")
    c = login(people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=True,
               data={"action": "send", "version": it.version, "verdict": D.NEGATIVE, "qc_comment": "ხარვეზი"})
    assert r.status_code == 200 and NEED_SURVEYOR in r.text
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.PENDING
    assert db.scalar(select(func.count()).select_from(QcEvent).where(QcEvent.item_id == it.id)) == 0
