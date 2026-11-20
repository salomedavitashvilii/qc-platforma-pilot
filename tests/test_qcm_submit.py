# -*- coding: utf-8 -*-
"""QC მენეჯერის ერთიანი „გაგზავნა“ (2026-11-19): ორივე ნაწილი ერთ ტრანზაქციაში; რომელიმე არასწორია → არაფერი;
მხოლოდ „გაგზავნა“ ასრულებს workflow-ს; შემდეგი „არ დათანხმებული“; შეცდომის % (795f44b) — ერთხელ ოქმზე;
შეტყობინება — მხოლოდ მოთხოვნისას. მხოლოდ გამოგონილი მონაცემი."""
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import select

from app import domain as D
from app.models import EmailMessage, QcEvent, QcItem, QcReview
from app.security import Ctx
from app.services import stats as S
from test_preqc_access import login
from test_qcm_code_decisions import disputed, post, state


def events(db, iid):
    return [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == iid).order_by(QcEvent.id))]


def test_stand_and_review_saved_together_then_next_dispute(db, people):
    a, b = disputed(db, people, "7810001"), disputed(db, people, "7810002")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, a, action="qcm_submit", decision="qcm_stand", surveyor_comment="ფოტო აკლია",
                 marks=["correct"], operator_comment="სწორად შეაფასე")
    loc = urlsplit(r.headers["location"])
    assert r.status_code == 303 and loc.path == f"/items/{b}"                     # შემდეგი არ დათანხმებული
    assert state(db, a)[0] == D.AWAITING_FIELD and state(db, a)[5] == D.QCM_STAND
    assert events(db, a)[-2:] == ["qcm_stand", "qc_reviewed"]
    rv = db.scalars(select(QcReview).where(QcReview.item_id == a)).one()
    assert rv.marks == ["correct"] and rv.comment == "სწორად შეაფასე" and rv.reviewer_id == people["qcm"].id
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == a, QcEvent.action == "qcm_stand")).one()
    assert ev.comment == "ფოტო აკლია" and ev.actor_id == people["qcm"].id


def test_invalid_part_saves_nothing(db, people):
    iid = disputed(db, people, "7810003")
    before = (state(db, iid), events(db, iid))
    with login(people["qcm"], D.QC_MANAGER) as c:
        for form in ({"decision": "qcm_stand", "surveyor_comment": "x", "operator_comment": "y"},  # შენიშვნა შეფასების გარეშე (2026-11-21)
                     {"marks": ["correct"]},                                                   # გადაწყვეტილება არ არის
                     {"decision": "qcm_stand", "marks": ["correct"]},                          # „ხარვეზი რჩება“ ახსნის გარეშე
                     {"decision": "qcm_field_right", "marks": ["correct", "wrong_defect"]}):   # „სწორია“ + სხვა
            r = post(c, db, iid, action="qcm_submit", **form)
            assert r.status_code == 200 and r.context.get("err"), form           # იგივე გვერდი, ფორმა აღდგება
    assert (state(db, iid), events(db, iid)) == before
    assert db.scalars(select(QcReview).where(QcReview.item_id == iid)).all() == []


def test_field_right_counts_operator_error_once_and_notify_only_on_request(db, people):
    iid = disputed(db, people, "7810004")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_field_right", surveyor_comment="ველი მართალია",
                 marks=["wrong_defect"], operator_comment="ხარვეზი არ იყო")
    assert "აღარ დარჩა" in parse_qs(urlsplit(r.headers["location"]).query)["ok"][0]
    st = state(db, iid)
    assert st[0] == D.CLOSED and st[1] == D.POSITIVE and st[3] is True
    assert db.scalars(select(EmailMessage)).all() == []                           # notify-ის გარეშე — მეილი არა
    err = db.scalar(select(QcItem.id).where(QcItem.id == iid, S.operator_error_clause(db)))
    assert err == iid                                                             # qc_error + wrong_defect → ერთი ოქმი
    j = login(people["head"], D.HEAD_OF_SERVICE).get("/api/stats?source=all").json()
    row = next(x for x in j["restricted"]["qc_errors"] if x["name"] == people["op"].full_name)
    assert row["error_items"] == 1


def test_only_qc_manager_and_admin(db, people):
    iid = disputed(db, people, "7810005")
    with login(people["op"], D.QC_OPERATOR) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_both_right", marks=["correct"])
    assert "err=" in r.headers["location"] and state(db, iid)[0] == D.AWAITING_QCM
    with login(people["admin"], D.ADMIN) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_both_right", marks=["incomplete_info"],
                 notify="on")
    assert state(db, iid)[0] == D.CLOSED and state(db, iid)[4] is True


def test_each_recipient_sees_own_part_and_submit_asks_confirmation(db, people):
    iid = disputed(db, people, "7810006")
    with login(people["qcm"], D.QC_MANAGER) as c:
        assert 'value="qcm_submit" type="submit" data-confirm="' in c.get(f"/items/{iid}").text   # ერთი დადასტურება
        post(c, db, iid, action="qcm_submit", decision="qcm_stand", surveyor_comment="ამზომველს-ტექსტი",
             marks=["wrong_defect"], operator_comment="ოპერატორს-ტექსტი")
    with login(people["op"], D.QC_OPERATOR) as c:                                  # ოპერატორი — ორივე
        h = c.get(f"/items/{iid}").text
        assert "ოპერატორს-ტექსტი" in h and D.MARK_LABELS[D.MARK_WRONG] in h and "ამზომველს-ტექსტი" in h
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):               # ველი — მხოლოდ განმარტება
        with login(people[who], role) as c:
            h = c.get(f"/items/{iid}").text
            assert "ამზომველს-ტექსტი" in h and "ოპერატორს-ტექსტი" not in h, who


def test_validation_error_restores_the_filled_form(db, people):
    """სერვერული შეცდომა → იგივე გვერდი (200) და form_restore: გადაწყვეტილება, ორივე შენიშვნა, შეფასება, ნიშნები."""
    iid = disputed(db, people, "7810007")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_stand", surveyor_comment="",   # ახსნა აკლია
                 marks=["wrong_defect", "missed_defect"], operator_comment="ოპერატორს", manager_required="on")
    assert r.status_code == 200
    fr = r.context["form_restore"]
    assert r.context["form_restore_action"] == "qcm_submit" and r.context.get("err")
    assert fr["decision"] == "qcm_stand" and fr["operator_comment"] == "ოპერატორს" and fr["surveyor_comment"] == ""
    assert fr["marks"] == ["wrong_defect", "missed_defect"] and fr["manager_required"] == "on"
    assert state(db, iid)[0] == D.AWAITING_QCM                                    # არაფერი შეინახა
