# -*- coding: utf-8 -*-
"""QC მენეჯერი: არ დათანხმებულზე გადაწყვეტილება ხარვეზის კოდების მიხედვით. მხოლოდ გამოგონილი მონაცემი.
მაგალითის ტექსტი კოდებს ავტომატური წესით იღებს (classify) — თითოეული წინადადება ცალკე: SLR-03 და ATR-04."""
import datetime as dt

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import QcEvent, QcItem, QcItemCode
from app.services.codes import classify
from conftest import make_item
from test_preqc_access import login

SAME = {"origin": "http://testserver"}
PART_SLR = "SLR განმცხადებელი და დაინტერესებული პირები არ ემთხვევა. მისათითებელია რა კავშირი აქვთ ერთმანეთთან."
PART_ATR = "03 შენობის მდგომარეობა სწორია? ფოტოებით დანგრეულს არ გავს."
TEXT = PART_SLR + " " + PART_ATR


def disputed(db, people, protocol="7800001", text=TEXT, codes=None):
    it = make_item(db, people, protocol=protocol)
    now = dt.datetime(2026, 11, 10, 10, 0)
    it.verdict = it.original_verdict = D.NEGATIVE
    it.qc_comment, it.checked_at, it.first_sent_at, it.sent_at = text, now, now, now
    it.state, it.dispute_count = D.AWAITING_QCM, 1
    for c in (classify(text) if codes is None else codes):
        db.add(QcItemCode(item_id=it.id, code=c, source="auto"))
    db.commit()
    return it.id


def post(c, db, iid, **form):
    v = db.get(QcItem, iid).version
    db.expire_all()
    return c.post(f"/items/{iid}/action", data={"version": v, **form}, headers=SAME, follow_redirects=False)


def state(db, iid):
    db.expire_all()
    i = db.get(QcItem, iid)
    return (i.state, i.verdict, i.close_reason, i.qc_error, i.both_right, i.qcm_decision, i.manager_required)


def qcm_events(db, iid):
    return db.scalars(select(QcEvent).where(QcEvent.item_id == iid, QcEvent.action.like("qcm_%"))
                      .order_by(QcEvent.id)).all()


def test_codes_come_from_each_part_not_from_order():
    assert classify(PART_SLR) == ["SLR-03"] and classify(PART_ATR) == ["ATR-04"]
    assert classify(TEXT) == ["ATR-04", "SLR-03"]


def test_mixed_decision_is_stored_per_code_and_shown(db, people):
    iid = disputed(db, people)
    with login(people["qcm"], D.QC_MANAGER) as c:
        page = c.get(f"/items/{iid}").text
        # 2026-11-19: ფორმაში კოდების მიხედვით აღარ არის (ერთიანი ფორმა); ბექენდი ძველ qcm_codes-ს ისევ იღებს
        assert 'name="code__SLR-03"' not in page and 'value="qcm_submit"' in page
        r = post(c, db, iid, action="qcm_codes", **{"code__SLR-03": "field_right", "code__ATR-04": "stand"},
                 comment="SLR კავშირი მითითებულია; შენობის მდგომარეობა გასასწორებელია.")
        assert r.status_code == 303 and "ok=" in r.headers["location"]
        again = c.get(f"/items/{iid}").text                                       # reopened
    assert state(db, iid)[:3] == (D.AWAITING_FIELD, D.NEGATIVE, None) and state(db, iid)[5] == D.QCM_STAND
    assert state(db, iid)[3] is False                                             # not counted as operator error
    ev, = qcm_events(db, iid)
    assert ev.action == "qcm_stand" and ev.data["code_decisions"] == {"SLR-03": "field_right", "ATR-04": "stand"}
    assert ev.actor_id == people["qcm"].id and ev.at is not None
    i = db.get(QcItem, iid)                                                       # original kept
    assert i.qc_comment == TEXT and i.original_verdict == D.NEGATIVE
    assert sorted((c.code, c.source) for c in i.codes) == [("ATR-04", "auto"), ("SLR-03", "auto")]
    assert "QC ოპერატორი არასწორია · ხარვეზი არ დასტურდება" in again and "QC ოპერატორი სწორია · ამზომველის ხარვეზი" in again
    assert "ბოლო გადაწყვეტილება კოდების მიხედვით" in again                          # manager's assessment card
    with login(people["sv"], D.SURVEYOR) as c:
        sv = c.get(f"/items/{iid}").text
    assert "ATR-04" not in sv and "SLR-03" not in sv                              # codes hidden from field roles (2026-11-19)
    assert '<li class="d-stand">ხარვეზი დადასტურდა</li>' in sv and '<li class="d-field_right">ხარვეზი არ დადასტურდა</li>' in sv
    assert "QC ოპერატორი" not in sv and "ბოლო გადაწყვეტილება კოდების მიხედვით" not in sv


@pytest.mark.parametrize("dec,old", [("stand", "qcm_stand"), ("field_right", "qcm_field_right")])
def test_same_decision_on_all_codes_equals_the_old_decision(db, people, dec, old):
    new, legacy = disputed(db, people, "7800002"), disputed(db, people, "7800003")
    extra = {"confirm_field_right": "on"} if dec == "field_right" else {}
    with login(people["qcm"], D.QC_MANAGER) as c:
        post(c, db, new, action="qcm_codes", comment="ახსნა", **{"code__SLR-03": dec, "code__ATR-04": dec}, **extra)
        post(c, db, legacy, action=old, comment="ახსნა", **extra)
    assert state(db, new) == state(db, legacy)                                    # status + statistics fields identical
    assert [e.action for e in qcm_events(db, new)] == [old] == [e.action for e in qcm_events(db, legacy)]
    assert "code_decisions" in qcm_events(db, new)[0].data and "code_decisions" not in (qcm_events(db, legacy)[0].data or {})


def test_incomplete_or_unconfirmed_decision_changes_nothing(db, people):
    iid = disputed(db, people)
    before = state(db, iid)
    with login(people["qcm"], D.QC_MANAGER) as c:
        r1 = post(c, db, iid, action="qcm_codes", comment="x", **{"code__SLR-03": "stand"})              # ATR-04 missing
        r2 = post(c, db, iid, action="qcm_codes", comment="x", **{"code__SLR-03": "x", "code__ATR-04": "stand"})
        r3 = post(c, db, iid, action="qcm_codes", **{"code__SLR-03": "field_right", "code__ATR-04": "field_right"})
        r4 = post(c, db, iid, action="qcm_codes", **{"code__SLR-03": "stand", "code__ATR-04": "field_right"})  # no comment
    # 2026-11-17: შევსების შეცდომა — გვერდი იმავე მისამართზე (200), შეცდომით და შევსებული ველებით (form_restore)
    assert all(r.status_code == 200 and "location" not in r.headers for r in (r1, r2, r3, r4))
    assert state(db, iid) == before and qcm_events(db, iid) == []


def test_only_qc_manager_or_admin_and_no_stale_overwrite(db, people):
    iid = disputed(db, people)
    form = {"action": "qcm_codes", "comment": "x", "code__SLR-03": "stand", "code__ATR-04": "stand"}
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR)):
        with login(people[who], role) as c:
            r = post(c, db, iid, **form)
            assert r.status_code in (303, 403, 404) and "ok=" not in r.headers.get("location", ""), who
            assert 'value="qcm_codes"' not in c.get(f"/items/{iid}").text, who
    assert qcm_events(db, iid) == []
    v = db.get(QcItem, iid).version
    with login(people["qcm"], D.QC_MANAGER) as c:
        assert "ok=" in post(c, db, iid, **form).headers["location"]
        stale = c.post(f"/items/{iid}/action", data={"version": v, **{**form, "code__SLR-03": "field_right"}},
                       headers=SAME, follow_redirects=False)                     # second tab, old version
    assert "err=" in stale.headers["location"]
    ev, = qcm_events(db, iid)
    assert ev.data["code_decisions"] == {"SLR-03": "stand", "ATR-04": "stand"}            # first decision not overwritten


def test_old_records_without_codes_or_without_per_code_data(db, people):
    bare = disputed(db, people, "7800004", codes=[])
    with login(people["qcm"], D.QC_MANAGER) as c:
        page = c.get(f"/items/{bare}").text
        assert 'value="qcm_codes"' not in page and 'value="qcm_stand"' in page    # old form only
        assert post(c, db, bare, action="qcm_codes", comment="x").status_code == 200      # 2026-11-17: form_restore
        assert "ok=" in post(c, db, bare, action="qcm_stand", comment="ძველი წესით").headers["location"]
        hist = c.get(f"/items/{bare}").text
    assert state(db, bare)[0] == D.AWAITING_FIELD and 'class="qcm-code-list"' not in hist


def test_assessment_card_shows_only_the_current_decision(db, people):
    """Codex QA P2 (f8ba8fe): ერთიანი გადაწყვეტილების შემდეგ ბარათი ძველ კოდების გადაწყვეტილებას აჩვენებდა."""
    iid = disputed(db, people)
    card = "ბოლო გადაწყვეტილება კოდების მიხედვით"
    with login(people["qcm"], D.QC_MANAGER) as c:
        post(c, db, iid, action="qcm_codes", comment="ნაწილი რჩება", **{"code__SLR-03": "field_right", "code__ATR-04": "stand"})
        assert card in c.get(f"/items/{iid}").text
        db.expire_all()
        db.get(QcItem, iid).state = D.AWAITING_QCM                                # a new dispute round (synthetic)
        db.commit()
        assert "ok=" in post(c, db, iid, action="qcm_stand", comment="მთლიანი ხარვეზი რჩება").headers["location"]
        page = c.get(f"/items/{iid}").text
    assert card not in page                                                       # current = unified decision
    assert page.count('class="qcm-code-list"') == 1                               # the older one stays in history
    assert [e.action for e in qcm_events(db, iid)] == ["qcm_stand", "qcm_stand"]
