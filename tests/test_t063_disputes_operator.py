# -*- coding: utf-8 -*-
"""T-063: „არ ვეთანხმები“ ჯერ QC ოპერატორთან (services/dispute_operator), არსებულის გადანაწილება (სკრიპტი), მენეჯრის
შენიშვნა ოპერატორს (services/manager_note), „შემოწმებული პასუხების სტატისტიკა“ (services/checked_answers).
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import importlib
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app import domain as D
from app import scope
from app.db import engine
from app.models import QcEvent, QcItem, QcReview
from app.routes.qc import TABS, mark_rows
from app.services import checked_answers as CA
from app.services import dispute_operator as DO
from app.services import operator_return as OR
from app.services import stat_reports as SR
from app.services import stats as S
from app.workflow import WorkflowError, available_actions
from tests.conftest import make_item, make_user
from tests.test_decision_change import _do
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}
STAND_NOTE = "შიდა-განმარტება-T063-სინთეტიკური"


def disagree(db, people, proto="7630001", verdict=D.NEGATIVE):
    """გაგზავნა → ველი „არ ვეთანხმები“ → საველე მენეჯრის დადასტურება → AWAITING_QCM."""
    it = make_item(db, people, protocol=proto, cad=f"202.51.12.40.{proto[-3:]}.001")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=verdict, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები — გამოგონილი")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QCM
    return it


def actions(db, it):
    return [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id))]


def to_decide(db):
    return set(db.scalars(select(QcItem.id).where(OR.to_decide_clause())))


def post(c, db, it, **form):
    db.expire_all()
    v = db.get(QcItem, it.id).version
    return c.post(f"/items/{it.id}/action", data={"version": v, **form}, headers=SAME, follow_redirects=False)


# ── 1. ახალი გზა ─────────────────────────────────────────────────────────────────────────────────────
def test_dispute_goes_to_operator_first_and_manager_is_blocked(db, people):
    it = disagree(db, people)
    assert actions(db, it)[-2:] == ["manager_approved", DO.ROUTE_EV]
    assert DO.waiting(db, it) and it.id not in to_decide(db)
    op_acts = available_actions(db, it, people["op"], D.QC_OPERATOR)
    assert {DO.STAND_ACT, DO.FIELD_RIGHT_ACT} <= set(op_acts)
    qcm_acts = set(available_actions(db, it, people["qcm"], D.QC_MANAGER))
    assert not {"qcm_stand", "qcm_field_right", "qcm_both_right", "qcm_submit", "qcm_return_to_operator",
                "change_verdict", "edit", "review"} & qcm_acts
    assert "reassign" in qcm_acts                               # ოპერატორის ეტაპზე გადანაწილება დასაშვებია
    with pytest.raises(WorkflowError):
        _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_stand", comment="x")
    db.rollback()
    # Codex NO-GO (6af16b1, P2): საწყისი ეტაპი — ცალკე რიცხვი; „QC მენეჯერმა დააბრუნა“ — მხოლოდ რეალური დაბრუნება
    assert DO.count_for_operator(db, people["op"].id) == 1
    assert OR.returned_count(db, scope_ctx(people["op"], D.QC_OPERATOR)) == 0
    assert login(people["op"], D.QC_OPERATOR).get("/api/qc/returned-to-operator/count").json() == {"returned": 0}
    # T-063b: QC მენეჯრის „არ დათანხმებულების“ სიაში ჩანს (row.at_operator), რაოდენობაში — არა
    r = login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements")
    assert it.protocol_number in r.text and r.context["decide_total"] == 0


def scope_ctx(user, role):
    from tests.conftest import ctx
    return ctx(user, role)


def test_operator_field_right_closes_positive_with_qc_error(db, people):
    it = disagree(db, people, "7630002")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.FIELD_RIGHT_ACT)              # განმარტება არასავალდებულოა
    assert it.state == D.CLOSED and it.close_reason == D.CR_QC_ERROR
    assert it.verdict == D.POSITIVE and it.original_verdict == D.NEGATIVE and it.qc_error
    assert it.qcm_decision == D.QCM_FIELD_RIGHT
    assert actions(db, it)[-1] == DO.FIELD_RIGHT_EV
    assert not DO.waiting(db, it) and it.id not in to_decide(db)


def test_operator_stand_goes_to_manager_then_field(db, people):
    it = disagree(db, people, "7630003")
    with pytest.raises(WorkflowError):                                        # განმარტება სავალდებულოა
        _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT)
    db.rollback()
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    assert it.state == D.AWAITING_QCM and it.verdict == D.NEGATIVE
    assert not DO.waiting(db, it) and it.id in to_decide(db)
    assert DO.STAND_ACT not in available_actions(db, it, people["op"], D.QC_OPERATOR)     # ერთხელ
    assert {"qcm_stand", "qcm_field_right", "qcm_both_right", "qcm_submit"} <= set(
        available_actions(db, it, people["qcm"], D.QC_MANAGER))
    # QC მენეჯერი ხედავს ოპერატორის განმარტებას; ველს — არა (QC-ის შიდა მოვლენა)
    assert STAND_NOTE in login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert DO.STAND_EV in scope.QC_INTERNAL_EVENTS and DO.ROUTE_EV in scope.QC_INTERNAL_EVENTS
    # დღევანდელი ნაკადი: ხარვეზი რჩება → ველზე
    _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_stand", comment="ხარვეზი რჩება — გამოგონილი")
    assert it.state == D.AWAITING_FIELD
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        page = login(people[who], role).get(f"/items/{it.id}").text
        assert STAND_NOTE not in page and people["op"].full_name not in page
    # ველი ისევ „არ ვეთანხმები“ → ისევ ოპერატორთან
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="მაინც — გამოგონილი")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert DO.waiting(db, it) and it.dispute_count == 2


def test_field_right_event_is_anonymous_for_field(db, people):
    it = disagree(db, people, "7630004")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.FIELD_RIGHT_ACT, comment="ველი მართალია — გამოგონილი")
    assert D.FIELD_EVENT_LABELS[DO.FIELD_RIGHT_EV].startswith(D.QC_ANON_LABEL)
    page = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}")
    assert page.status_code == 200 and people["op"].full_name not in page.text
    assert D.EVENT_LABELS[DO.ROUTE_EV] not in page.text                      # შიდა მოვლენა ველს არ უჩანს


# ── 2. fallback QC მენეჯერზე ───────────────────────────────────────────────────────────────────────
def test_inactive_operator_goes_directly_to_manager(db, people):
    people["op"].active = False
    db.commit()
    it = disagree(db, people, "7630005")
    assert DO.ROUTE_EV not in actions(db, it) and it.id in to_decide(db)
    assert "qcm_stand" in available_actions(db, it, people["qcm"], D.QC_MANAGER)


def test_legacy_item_goes_directly_to_manager(db, people):
    it = make_item(db, people, protocol="7630006", cad="202.51.12.40.606.001")
    it.is_legacy = True
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="გამოგონილი")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert DO.ROUTE_EV not in actions(db, it) and it.id in to_decide(db)


def test_operator_deactivated_while_waiting_unblocks_manager(db, people):
    it = disagree(db, people, "7630007")
    assert it.id not in to_decide(db)
    people["op"].active = False
    db.commit()
    assert it.id in to_decide(db) and not DO.waiting(db, it)
    assert "qcm_stand" in available_actions(db, it, people["qcm"], D.QC_MANAGER)


# ── 3. აკრძალვები ──────────────────────────────────────────────────────────────────────────────────
def test_operator_cannot_change_verdict_on_dispute(db, people):
    it = disagree(db, people, "7630008")
    acts = set(available_actions(db, it, people["op"], D.QC_OPERATOR))
    assert not {"edit", "request_verdict_change", "change_verdict", "save_review", "send"} & acts
    for action, form in (("request_verdict_change", {"new_verdict": D.RECOMMENDATION, "comment": "x"}),
                         ("change_verdict", {"new_verdict": D.POSITIVE, "comment": "x"}),
                         ("edit", {"qc_comment": "x"})):
        with pytest.raises(WorkflowError):
            _do(db, it, people["op"], D.QC_OPERATOR, action, **form)
        db.rollback()
    db.refresh(it)
    assert it.verdict == D.NEGATIVE and it.state == D.AWAITING_QCM


def test_other_operator_cannot_decide(db, people):
    it = disagree(db, people, "7630009")
    assert DO.STAND_ACT not in available_actions(db, it, people["op2"], D.QC_OPERATOR)
    with pytest.raises(WorkflowError):
        _do(db, it, people["op2"], D.QC_OPERATOR, DO.FIELD_RIGHT_ACT)
    db.rollback()
    r = post(login(people["op2"], D.QC_OPERATOR), db, it, action=DO.FIELD_RIGHT_ACT)
    assert r.status_code in (403, 404)                                        # სხვისი ოქმი — არ უჩანს
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_QCM


def test_http_operator_decision(db, people):
    it = disagree(db, people, "7630010")
    c = login(people["op"], D.QC_OPERATOR)
    page = c.get(f"/items/{it.id}").text
    assert f'value="{DO.STAND_ACT}"' in page and f'value="{DO.FIELD_RIGHT_ACT}"' in page
    r = post(c, db, it, action=DO.STAND_ACT, comment=STAND_NOTE)
    assert r.status_code == 303
    db.expire_all()
    assert actions(db, db.get(QcItem, it.id))[-1] == DO.STAND_EV


# ── 4. არსებულის გადანაწილება (სკრიპტი) ────────────────────────────────────────────────────────────
@pytest.fixture
def mig(monkeypatch):
    monkeypatch.setenv("QCP_PERF_DB_URL", "sqlite:///" + engine.url.database)
    import scripts.migrate_t063_disputes_to_operator as M
    return importlib.reload(M)


def old_dispute(db, people, proto, **kw):
    """ძველი წესით შექმნილი „არ დათანხმებული“ (T-063-მდე): AWAITING_QCM, `dispute_to_operator` მოვლენის გარეშე."""
    it = make_item(db, people, protocol=proto, cad=f"202.51.12.40.{proto[-3:]}.002")
    it.state, it.verdict, it.first_sent_at, it.dispute_count = D.AWAITING_QCM, D.NEGATIVE, dt.datetime.now(), 1
    db.add(QcEvent(item_id=it.id, actor_id=people["mgr"].id, actor_role=D.FIELD_MANAGER, action="manager_approved",
                   from_state=D.AWAITING_MANAGER, to_state=D.AWAITING_QCM))
    for k, v in kw.items():
        setattr(it, k, v)
    db.commit()
    return it


def test_redistribution_dry_run_apply_idempotent_rollback(db, people, mig, capsys):
    move = [old_dispute(db, people, f"763010{n}") for n in range(1, 4)]
    legacy = old_dispute(db, people, "7630111", is_legacy=True)
    no_op = old_dispute(db, people, "7630112", operator_id=None)
    inactive_op = make_user(db, "არააქტიური ოპერატორი", D.QC_OPERATOR)
    inactive_op.active = False
    inactive = old_dispute(db, people, "7630113", operator_id=inactive_op.id)
    already = disagree(db, people, "7630114")                              # ახალი გზით — უკვე ოპერატორთან
    stay = {legacy.id, no_op.id, inactive.id}
    mig.dry_run()
    out = capsys.readouterr().out
    assert f"{mig.CATS['move']}: 3" in out and f"{mig.CATS['already']}: 1" in out
    assert f"{mig.CATS['legacy']}: 1" in out and f"{mig.CATS['no_operator']}: 1" in out
    assert f"{mig.CATS['operator_inactive']}: 1" in out
    for it in move + [legacy, no_op, inactive, already]:                   # 🔐 მხოლოდ რაოდენობები
        assert it.protocol_number not in out and str(it.cadcode) not in out
    for u in people.values():
        assert u.full_name not in out
    db.expire_all()
    assert all(i.id in to_decide(db) for i in move)                        # dry-run — არაფერი შეცვლილა
    sha = out.split("--sha ")[1].split()[0]
    with pytest.raises(SystemExit):                                        # არასწორი --expect → STOP
        mig.apply(2, sha)
    mig.apply(3, sha)
    tag = capsys.readouterr().out.split("TAG (rollback-ისთვის): ")[1].split()[0]
    db.expire_all()
    for it in move:
        it = db.get(QcItem, it.id)
        assert DO.waiting(db, it) and it.state == D.AWAITING_QCM and it.verdict == D.NEGATIVE
        assert DO.STAND_ACT in available_actions(db, it, people["op"], D.QC_OPERATOR)
    assert stay <= to_decide(db)
    mig.dry_run()                                                          # idempotent
    assert f"{mig.CATS['move']}: 0" in capsys.readouterr().out
    # ოპერატორმა ერთზე უკვე გადაწყვიტა → rollback მას არ ეხება
    decided = db.get(QcItem, move[0].id)
    _do(db, decided, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment="რჩება — გამოგონილი")
    mig.rollback(tag)
    assert "დაბრუნდა QC მენეჯერთან: 2" in capsys.readouterr().out
    db.expire_all()
    assert {i.id for i in move} <= to_decide(db)
    assert actions(db, db.get(QcItem, move[1].id))[-1] == DO.REVERT_EV
    assert actions(db, db.get(QcItem, move[0].id))[-1] == DO.STAND_EV


# ── 5. მენეჯრის შენიშვნა ოპერატორს ────────────────────────────────────────────────────────────────
NOTE = "მენეჯრის-შენიშვნა-T063-სინთეტიკური"


def test_manager_note_without_marks_is_saved_and_visible_to_operator_only(db, people):
    it = disagree(db, people, "7630201")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    r = post(login(people["qcm"], D.QC_MANAGER), db, it, action="qcm_submit", decision="qcm_stand",
             surveyor_comment="ხარვეზი რჩება — გამოგონილი", operator_comment=NOTE)
    assert r.status_code == 303
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert actions(db, it)[-2:] == ["qcm_stand", "qcm_note_to_operator"]
    assert db.get(QcReview, it.id) is None                                 # QcReview — არა
    assert "qcm_note_to_operator" in scope.QC_INTERNAL_EVENTS
    assert NOTE in login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert NOTE not in login(people[who], role).get(f"/items/{it.id}").text
    rows = mark_rows(db, [it])
    assert rows[0].has_manager_note


def test_review_note_and_return_note_reach_operator_card(db, people):
    it = disagree(db, people, "7630202")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_return_to_operator", comment="დაბრუნების-მიზეზი-T063")
    _do(db, it, people["op"], D.QC_OPERATOR, "operator_return_to_field", comment="ამზომველს — გამოგონილი")
    assert it.state == D.AWAITING_FIELD
    # QC მენეჯრის დაბრუნების მიზეზი ოპერატორის ბარათზე დაბრუნების დასრულების შემდეგაც ჩანს
    assert "დაბრუნების-მიზეზი-T063" in login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    assert "დაბრუნების-მიზეზი-T063" not in login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    with pytest.raises(WorkflowError):                                     # ცარიელი შეფასება და შენიშვნა — არა
        _do(db, it, people["qcm"], D.QC_MANAGER, "review")
    db.rollback()


# ── 6. ჩანართები / ნიშნები ──────────────────────────────────────────────────────────────────────────
def test_operator_tabs_and_row_flags(db, people):
    assert list(TABS) == ["todo", "saved", "disputed", "returned", "sent", "closed", "all"]
    it = disagree(db, people, "7630301")
    c = login(people["op"], D.QC_OPERATOR)
    page = c.get("/qc?tab=disputed")
    assert page.status_code == 200 and it.protocol_number in page.text
    assert "ყველა გასავლელი" not in c.get("/qc?tab=todo").text             # ქვე-ზოლი წაიშალა
    row = mark_rows(db, [db.get(QcItem, it.id)])[0]
    assert row.disputed and row.at_operator and not row.has_manager_note


# ── 7. შემოწმებული პასუხების სტატისტიკა ───────────────────────────────────────────────────────────
def _ev(db, item, user, action, at):
    db.add(QcEvent(item_id=item.id, actor_id=user.id, actor_role=D.QC_OPERATOR, action=action,
                   from_state=D.AWAITING_QC, to_state=D.CLOSED, at=at))


def test_checked_answers_counts_by_action_day_tbilisi(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)                 # სერვერი — UTC (Render)
    it = make_item(db, people, protocol="7630401")
    op, op2 = people["op"], people["op2"]
    _ev(db, it, op, "qc_confirmed", dt.datetime(2026, 11, 9, 8, 0))       # ორშ 12:00 თბილისი
    _ev(db, it, op, "qc_returned", dt.datetime(2026, 11, 10, 21, 30))     # სამშ 21:30 UTC = ოთხ 01:30 თბილისი
    _ev(db, it, op, "qc_closed_no_fix", dt.datetime(2026, 11, 11, 9, 0))
    _ev(db, it, op, DO.STAND_EV, dt.datetime(2026, 11, 13, 7, 0))
    _ev(db, it, op2, DO.FIELD_RIGHT_EV, dt.datetime(2026, 11, 12, 10, 0))
    _ev(db, it, op, "qc_confirmed", dt.datetime(2026, 10, 1, 10, 0))      # სხვა კვირა — მხოლოდ „სულ“-ში
    _ev(db, it, op, "sent", dt.datetime(2026, 11, 9, 9, 0))               # გაგზავნა — არ ითვლება
    db.add(QcEvent(item_id=it.id, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER, action="qc_confirmed",
                   at=dt.datetime(2026, 11, 9, 9, 0)))                    # QC მენეჯერი — არ ითვლება
    db.commit()
    d = CA.build(db, dt.date(2026, 11, 9), dt.date(2026, 11, 13), SR.ALL_TIME)
    assert [c["label"] for c in d["columns"]] == ["09.11", "10.11", "11.11", "12.11", "13.11"]
    rows = {r["operator_id"]: r for r in d["rows"]}
    assert rows[op.id]["values"] == [1, 0, 2, 0, 1] and rows[op.id]["total"] == 5
    assert rows[op2.id]["values"] == [0, 0, 0, 1, 0] and rows[op2.id]["total"] == 1
    # Excel: ცალკე შიტი „სპეციალისტების სტატისტიკის“ გვერდით — მხოლოდ QC მენეჯერს / ადმინს
    url = "/stats/full-report.xlsx?date_to=2026-11-13"
    wb = load_workbook(io.BytesIO(login(people["qcm"], D.QC_MANAGER).get(url).content))
    assert wb.sheetnames == SR.sheet_names(True) and wb.sheetnames[1] == SR.CHECKED_SHEET
    ws = wb[SR.CHECKED_SHEET]
    assert [c.value for c in ws[1]] == ["სპეციალისტი", "09.11", "10.11", "11.11", "12.11", "13.11",
                                        "სულ გადამოწმებული პასუხი"]
    got = {r[0]: list(r[1:]) for r in ws.iter_rows(min_row=2, max_row=3, values_only=True)}
    assert got[op.full_name] == [1, 0, 2, 0, 1, 5]
    coord = load_workbook(io.BytesIO(login(people["coord"], D.COORDINATOR).get(url).content))
    assert coord.sheetnames == SR.sheet_names(False)
    # /api/stats — QC მენეჯერს კი, ოპერატორს არა
    assert "checked_answers" in login(people["qcm"], D.QC_MANAGER).get("/api/stats?date_to=2026-11-13").json()
    assert "checked_answers" not in login(people["op"], D.QC_OPERATOR).get("/api/stats").json()


# ── 8. T-063b: QC მენეჯრის სია — ორივე, რაოდენობა — მხოლოდ მენეჯრის ───────────────────────────────────
def test_t063b_manager_list_shows_both_badge_counts_manager_only(db, people):
    from app.templating import nav_counts
    at_op = disagree(db, people, "7630501")                               # ოპერატორთან
    mine = disagree(db, people, "7630502")                                # ოპერატორმა გაიარა → მენეჯერთან
    _do(db, mine, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    people["op2"].active = False
    db.commit()
    fb = make_item(db, people, protocol="7630503", cad="202.51.12.40.503.001")    # fallback (არააქტიური ოპერატორი)
    fb.operator_id = people["op2"].id
    db.commit()
    fb.state, fb.verdict, fb.first_sent_at, fb.dispute_count = D.AWAITING_QCM, D.NEGATIVE, dt.datetime.now(), 1
    db.commit()
    for role in (D.QC_MANAGER, D.ADMIN):
        who = "qcm" if role == D.QC_MANAGER else "admin"
        r = login(people[who], role).get("/qc/disagreements")
        assert r.status_code == 200
        ids = [x.id for x in r.context["rows"]]
        assert set(ids) == {at_op.id, mine.id, fb.id}
        assert ids[-1] == at_op.id                                            # ჯერ მენეჯრის, შემდეგ ოპერატორთან მყოფი
        flags = {x.id: x.at_operator for x in r.context["rows"]}
        assert flags == {at_op.id: True, mine.id: False, fb.id: False}
        assert r.context["decide_total"] == 2 and r.context["at_operator_total"] == 1
        assert sum(r.context["by_kind"].values()) == 2
    assert nav_counts(scope_ctx(people["qcm"], D.QC_MANAGER)).get("disputes") == 2      # მენიუს badge
    assert len(to_decide(db)) == 2
    # ოპერატორთან მყოფზე მენეჯრის გადაწყვეტილება — უარი (POST), ოქმი უცვლელი
    c = login(people["qcm"], D.QC_MANAGER)
    for form in ({"action": "qcm_submit", "decision": "qcm_field_right"},
                 {"action": "qcm_stand", "comment": "x"},
                 {"action": "qcm_field_right", "confirm_positive": "on"}):
        post(c, db, at_op, **form)
        db.expire_all()
        cur = db.get(QcItem, at_op.id)
        assert cur.state == D.AWAITING_QCM and cur.verdict == D.NEGATIVE and DO.waiting(db, cur), form
    assert "reassign" in available_actions(db, db.get(QcItem, at_op.id), people["qcm"], D.QC_MANAGER)


# ── 9. T-063e (Codex NO-GO 6af16b1) ────────────────────────────────────────────────────────────────
SECRET = "ოპერატორის-ფარული-განმარტება-T063e"


def test_t063e_field_right_explanation_is_qc_only(db, people, monkeypatch):
    from app.models import EmailMessage
    it = disagree(db, people, "7630601")
    r = post(login(people["op"], D.QC_OPERATOR), db, it, action=DO.FIELD_RIGHT_ACT, comment=SECRET, notify="on")
    assert r.status_code == 303
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert it.close_reason == D.CR_QC_ERROR
    close = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == DO.FIELD_RIGHT_EV)).one()
    assert close.comment is None                                             # საჯარო მოვლენა — ტექსტის გარეშე
    note = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == DO.NOTE_EV)).one()
    assert note.comment == SECRET and DO.NOTE_EV in scope.QC_INTERNAL_EVENTS
    mails = db.scalars(select(EmailMessage).where(EmailMessage.item_id == it.id)).all()
    assert mails and all(SECRET not in (m.html or "") + (m.text or "") for m in mails)   # ✉ ორივე სხეული
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[who], role)
        page, api = c.get(f"/items/{it.id}"), c.get(f"/api/items/{it.id}")
        assert page.status_code == 200 and api.status_code == 200
        assert SECRET not in page.text and SECRET not in api.text
        assert D.FIELD_EVENT_LABELS[DO.FIELD_RIGHT_EV] in page.text         # ანონიმური შედეგი ჩანს
    for who, role in (("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)):
        assert SECRET in login(people[who], role).get(f"/items/{it.id}").text   # QC-ში ჩანს


def test_t063e_previous_stand_not_shown_on_new_dispute(db, people):
    it = disagree(db, people, "7630602")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_stand", comment="ხარვეზი რჩება — გამოგონილი")
    assert it.state == D.AWAITING_FIELD
    people["op"].active = False                                              # ახალი დავა — პირდაპირ მენეჯერთან
    db.commit()
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="ისევ — გამოგონილი")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QCM and it.id in to_decide(db)
    assert DO.last_operator_decision(db, it) is None
    assert DO.detail_context(db, scope_ctx(people["qcm"], D.QC_MANAGER), it)["stand_note"] is None
    assert 'id="dispute-op-stand"' not in login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text   # ბარათი არა


def test_t063e_checked_answers_respect_item_filters(db, people, monkeypatch):
    monkeypatch.setattr(S, "LOCAL_TZ", dt.timezone.utc)
    sysi = make_item(db, people, protocol="7630701", cad="202.51.12.40.701.001")          # სისტემური
    spo = make_item(db, people, protocol="7630702", cad="202.51.12.40.702.001")
    spo.kind = D.SPORADIC
    db.commit()
    _ev(db, sysi, people["op"], "qc_confirmed", dt.datetime(2026, 11, 10, 8, 0))
    _ev(db, spo, people["op"], "qc_returned", dt.datetime(2026, 11, 11, 8, 0))
    db.commit()
    qcm = scope_ctx(people["qcm"], D.QC_MANAGER)
    lo, hi = dt.date(2026, 11, 9), dt.date(2026, 11, 13)
    allr = CA.build(db, lo, hi, SR.ALL_TIME, {}, qcm)["rows"]
    assert allr[0]["values"] == [0, 1, 1, 0, 0] and allr[0]["total"] == 2
    only_sys = CA.build(db, lo, hi, SR.ALL_TIME, {"kind": D.SYSTEMATIC}, qcm)["rows"]
    assert only_sys[0]["values"] == [0, 1, 0, 0, 0] and only_sys[0]["total"] == 1
    c = login(people["qcm"], D.QC_MANAGER)
    api = c.get(f"/api/stats?date_to=2026-11-13&kind={D.SPORADIC}").json()["checked_answers"]["rows"]
    assert api[0]["values"] == [0, 0, 1, 0, 0] and api[0]["total"] == 1
    wb = load_workbook(io.BytesIO(c.get(f"/stats/full-report.xlsx?date_to=2026-11-13&kind={D.SYSTEMATIC}").content))
    got = {r[0]: list(r[1:]) for r in wb[SR.CHECKED_SHEET].iter_rows(min_row=2, max_row=2, values_only=True)}
    assert got[people["op"].full_name] == [0, 1, 0, 0, 0, 1]
