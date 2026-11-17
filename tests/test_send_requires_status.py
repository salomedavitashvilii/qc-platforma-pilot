# -*- coding: utf-8 -*-
"""გაგზავნა სტატუსის გარეშე (2026-11-17): ხარვეზზე კომენტარი დაწერილია, მაგრამ სავალდებულო სტატუსი არ არის არჩეული →
„გაგზავნა“ არ სრულდება (ბაზაში არაფერი იცვლება), გვერდი იმავე მისამართზე იხატება (200) შეცდომით და დაწერილი ტექსტი /
უკვე არჩეული სტატუსები უბრუნდება შაბლონს (form_restore). რამდენიმე ხარვეზი ერთად — აკლია მხოლოდ შეუვსებელი კოდები.
უფლების ნაკლებობა — როგორც ადრე (გადამისამართება). მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from app.models import QcEvent, QcItem
from sqlalchemy import func, select
from tests.test_qcm_code_decisions import SAME, disputed, login, state
from tests.conftest import make_item

TEXT_A = "ფოტო აკლია — გამოგონილი"
TEXT_B = "განმარტება ორ ხარვეზზე — გამოგონილი"


def _post(c, db, iid, **form):
    v = db.get(QcItem, iid).version
    db.expire_all()
    return c.post(f"/items/{iid}/action", data={"version": v, **form}, headers=SAME, follow_redirects=False)


def _events(db, iid):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(QcEvent).where(QcEvent.item_id == iid))


def test_operator_send_without_verdict_keeps_comment(db, people):
    it = make_item(db, people, protocol="7810001")
    before = _events(db, it.id)
    with login(people["op"], D.QC_OPERATOR) as c:
        r = _post(c, db, it.id, action="send", qc_comment=TEXT_A, codes="ATR-04", go_next="1",
                  back="/qc?tab=todo&kind=systematic")
    assert r.status_code == 200 and "location" not in r.headers
    assert r.context["err"] == "აირჩიეთ ვერდიქტი."
    assert r.context["form_restore"]["qc_comment"] == TEXT_A and r.context["form_restore"]["codes"] == "ATR-04"
    assert r.context["form_restore_action"] == "send" and r.context["back"] == "/qc?tab=todo&kind=systematic"
    assert r.context["queue"] is True
    db.expire_all()
    i = db.get(QcItem, it.id)
    assert i.state == D.PENDING and i.qc_comment is None and i.verdict is None and _events(db, it.id) == before


def test_operator_send_negative_without_comment_keeps_choice(db, people):
    it = make_item(db, people, protocol="7810002")
    with login(people["op"], D.QC_OPERATOR) as c:
        r = _post(c, db, it.id, action="send", verdict=D.NEGATIVE, qc_comment="")
    assert r.status_code == 200 and r.context["form_restore"]["verdict"] == D.NEGATIVE
    assert db.get(QcItem, it.id).state == D.PENDING


def test_several_defects_one_missing_status(db, people):
    iid = disputed(db, people)                                           # ორი კოდი: ATR-04, SLR-03
    before = state(db, iid)
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = _post(c, db, iid, action="qcm_codes", comment=TEXT_B, **{"code__SLR-03": "stand"})
        assert r.status_code == 200 and "აირჩიეთ გადაწყვეტილება ყველა კოდზე" in r.context["err"]
        fr = r.context["form_restore"]
        assert fr["comment"] == TEXT_B and fr["code__SLR-03"] == "stand" and "code__ATR-04" not in fr
        assert r.context["form_restore_missing"] == ["ATR-04"]
        r = _post(c, db, iid, action="qcm_codes", comment=TEXT_B)        # არცერთი არჩეული — ორივე აკლია
        assert r.context["form_restore_missing"] == ["ATR-04", "SLR-03"]
        r = _post(c, db, iid, action="qcm_codes", comment=TEXT_B, **{"code__SLR-03": "stand", "code__ATR-04": "bogus"})
        assert r.status_code == 200 and r.context["form_restore_missing"] == ["ATR-04"]
    assert state(db, iid) == before


def test_complete_form_still_sends(db, people):
    iid = disputed(db, people, "7810004")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = _post(c, db, iid, action="qcm_codes", comment=TEXT_B, **{"code__SLR-03": "stand", "code__ATR-04": "stand"})
    assert r.status_code == 303 and "ok=" in r.headers["location"]


def test_no_permission_still_redirects(db, people):
    iid = disputed(db, people, "7810005")
    with login(people["op"], D.QC_OPERATOR) as c:                        # ოპერატორს qcm_codes არ აქვს
        r = _post(c, db, iid, action="qcm_codes", comment=TEXT_B)
    assert r.status_code == 303 and "err=" in r.headers["location"]
