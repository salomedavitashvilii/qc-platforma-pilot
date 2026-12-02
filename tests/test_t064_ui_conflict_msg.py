# -*- coding: utf-8 -*-
"""T-064d (Codex P3, UI): ვერსიის კონფლიქტის ტექსტი QC მენეჯრისთვის (templating.friendly_err).
„ოპერატორმა ამ დროს უკვე გადაწყვიტა“ — მხოლოდ როცა ბოლო ცვლილება ოპერატორის დავის გადაწყვეტილებაა მიმდინარე ეპიზოდში;
სხვა შემთხვევაში — ზოგადი CONFLICT_MSG. მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from app.models import QcItem
from app.templating import OPERATOR_RACE_MSG
from app.workflow import CONFLICT_MSG
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import SAME, STAND_NOTE, disagree


def stale_post(c, it, v_old):
    return c.post(f"/items/{it.id}/action", data={"version": v_old, "action": "qcm_stand", "comment": "გამოგონილი"},
                  headers=SAME, follow_redirects=True).text


def version(db, it):
    db.expire_all()
    return db.get(QcItem, it.id).version


def test_operator_decision_in_current_episode_is_named(db, people):
    for proto, act, extra in (("7640001", "operator_dispute_field_right", {}),
                              ("7640002", "operator_dispute_stand", {"comment": STAND_NOTE})):
        it = disagree(db, people, proto=proto)
        v_old = version(db, it)
        _do(db, it, people["op"], D.QC_OPERATOR, act, **extra)
        html = stale_post(login(people["qcm"], D.QC_MANAGER), it, v_old)
        assert OPERATOR_RACE_MSG in html and CONFLICT_MSG not in html, act


def test_other_change_keeps_generic_message(db, people):
    # ოპერატორის გადაწყვეტილების გარეშე — ზოგადი
    it = disagree(db, people, proto="7640011")
    v_old = version(db, it)
    _do(db, it, people["qcm"], D.QC_MANAGER, "reassign", operator_id=people["op2"].id)
    html = stale_post(login(people["qcm"], D.QC_MANAGER), it, v_old)
    assert CONFLICT_MSG in html and OPERATOR_RACE_MSG not in html
    # ოპერატორმა გადაწყვიტა, მაგრამ მის შემდეგ ოქმი სხვამ შეცვალა — ზოგადი (ბოლო ცვლილება ოპერატორისა არ არის)
    it = disagree(db, people, proto="7640012")
    _do(db, it, people["op"], D.QC_OPERATOR, "operator_dispute_stand", comment=STAND_NOTE)
    v_old = version(db, it)
    _do(db, it, people["qcm"], D.QC_MANAGER, "reassign", operator_id=people["op2"].id)
    html = stale_post(login(people["qcm"], D.QC_MANAGER), it, v_old)
    assert CONFLICT_MSG in html and OPERATOR_RACE_MSG not in html


def test_operator_tab_hint_names_locked_exception(db, people):
    disagree(db, people, proto="7640021")
    html = login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements?sub=operator").text
    assert "შეგიძლიათ ოპერატორამდე გადაწყვიტოთ" in html and "გამონაკლისი" in html and "დაბლოკილია" in html
