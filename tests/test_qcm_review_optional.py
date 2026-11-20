# -*- coding: utf-8 -*-
"""2026-11-21: QC მენეჯრის qcm_submit — ოპერატორის შეფასება არასავალდებულოა. ცარიელზე გადაწყვეტილება სრულდება,
QcReview არ იქმნება (ავტომატური „სწორია“ არა); მონიშნულზე — როგორც დღემდე; „ველი მართალია“ → qc_error უცვლელი.
მხოლოდ გამოგონილი მონაცემი."""
from sqlalchemy import select

from app import domain as D
from app.models import QcEvent, QcItem, QcReview
from test_preqc_access import login
from test_qcm_code_decisions import disputed, post, state


def reviews(db, iid):
    return db.scalars(select(QcReview).where(QcReview.item_id == iid)).all()


def acts(db, iid):
    return [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == iid).order_by(QcEvent.id))]


def test_stand_without_review_completes_and_creates_no_review(db, people):
    iid = disputed(db, people, "7820001")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_stand", surveyor_comment="ფოტო აკლია")
    assert r.status_code == 303
    assert state(db, iid)[0] == D.AWAITING_FIELD and state(db, iid)[5] == D.QCM_STAND
    assert reviews(db, iid) == [] and "qc_reviewed" not in acts(db, iid)


def test_field_right_without_review_keeps_qc_error_rule(db, people):
    iid = disputed(db, people, "7820002")
    with login(people["qcm"], D.QC_MANAGER) as c:
        post(c, db, iid, action="qcm_submit", decision="qcm_field_right")
    db.expire_all()
    it = db.get(QcItem, iid)
    assert it.state == D.CLOSED and it.qc_error and it.qcm_decision == D.QCM_FIELD_RIGHT
    assert reviews(db, iid) == []


def test_marked_review_still_saved_as_before(db, people):
    iid = disputed(db, people, "7820003")
    with login(people["qcm"], D.QC_MANAGER) as c:
        post(c, db, iid, action="qcm_submit", decision="qcm_both_right", marks=["wrong_defect"],
             operator_comment="ხარვეზი არ იყო")
    rv, = reviews(db, iid)
    assert rv.marks == ["wrong_defect"] and rv.comment == "ხარვეზი არ იყო" and acts(db, iid)[-1] == "qc_reviewed"


def test_ui_marks_optional(db, people):
    iid = disputed(db, people, "7820004")
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{iid}").text
    part = html.split('id="qcm-decision"')[1].split("</form>")[0]
    assert "(არასავალდებულო)" in part and 'name="marks"' in part and 'name="marks" value="correct" required' not in part
