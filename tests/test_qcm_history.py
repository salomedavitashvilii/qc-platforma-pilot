# -*- coding: utf-8 -*-
"""QC მენეჯრის კომენტარების ისტორია „არ დათანხმებულ“ ოქმზე (2026-11-18): რუკის ნაცვლად, მხოლოდ QC მენეჯერს; ბოლო 7,
უახლესი თავში; ადრესატი — მოვლენის სახეობით (qcm_* → ამზომველი, qc_reviewed → QC ოპერატორი; „comment“ — არა);
ცარიელი მდგომარეობა; ტექსტი უსაფრთხოდ. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from app import domain as D
from app.models import QcEvent, QcItem
from app.services import qc_notes
from tests.conftest import make_item
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import SAME, disputed

T0 = dt.datetime(2026, 11, 10, 9, 0)


def ev(db, iid, actor, role, action, comment, minutes):
    db.add(QcEvent(item_id=iid, at=T0 + dt.timedelta(minutes=minutes), actor_id=actor.id, actor_role=role,
                   action=action, from_state=D.AWAITING_QCM, to_state=D.AWAITING_QCM, comment=comment))


def page(people, iid, who="qcm", role=D.QC_MANAGER):
    return login(people[who], role).get(f"/items/{iid}")


def test_qcm_sees_history_instead_of_map_with_classification_order_limit(db, people):
    iid = disputed(db, people)
    db.get(QcItem, iid).zone = "34"
    q, op = people["qcm"], people["op"]
    for k in range(5):
        ev(db, iid, q, D.QC_MANAGER, "qcm_stand", f"ამზომველს {k}", k)              # 0..4
    for k in range(4):
        ev(db, iid, q, D.QC_MANAGER, "qc_reviewed", f"ოპერატორს {k}", 10 + k)        # 10..13
    ev(db, iid, q, D.QC_MANAGER, "comment", "საერთო კომუნიკაცია", 20)               # ადრესატი არ ინახება — არა
    ev(db, iid, op, D.QC_OPERATOR, "operator_note_to_qcm", "ოპერატორის შენიშვნა", 21)   # სხვისი — არა
    ev(db, iid, q, D.QC_MANAGER, "qcm_field_right", "<b>xss</b>", 22)
    db.commit()
    r = page(people, iid)
    h = r.context["qcm_history"]
    assert len(h) == 7                                                            # ლიმიტი
    assert [x["text"] for x in h] == ["<b>xss</b>", "ოპერატორს 3", "ოპერატორს 2", "ოპერატორს 1", "ოპერატორს 0",
                                      "ამზომველს 4", "ამზომველს 3"]                # უახლესი თავში
    assert [x["cat"] for x in h] == ["surveyor"] + ["operator"] * 4 + ["surveyor"] * 2
    assert all(x["at"] for x in h) and h[1]["cat_label"] == "QC ოპერატორისთვის"
    html = r.text
    assert 'class="card recent-notes qcm-hist"' in html and "ზონა რუკაზე" not in html
    assert "&lt;b&gt;xss&lt;/b&gt;" in html and "<b>xss</b>" not in html          # უსაფრთხო ტექსტი
    assert 'for="qh-sv">ამზომველისთვის' in html and 'for="qh-op">QC ოპერატორისთვის' in html
    assert "საერთო კომუნიკაცია" not in html.split('class="card recent-notes qcm-hist"')[1].split("</section>")[0]


def test_other_roles_and_non_disputed_items_keep_their_cards(db, people):
    iid = disputed(db, people)
    db.get(QcItem, iid).zone = "34"
    plain = make_item(db, people, protocol="7800099")
    plain.zone = "34"
    db.commit()
    for who, role in (("admin", D.ADMIN), ("coord", D.COORDINATOR)):
        r = page(people, iid, who, role)
        assert r.context.get("qcm_history") is None and "qcm-hist" not in r.text, who
    assert "ზონა რუკაზე" in page(people, iid, "admin", D.ADMIN).text                    # რუკა სხვა როლზე უცვლელი
    op = page(people, iid, "op", D.QC_OPERATOR)
    assert op.context["qcm_history"] is None and "ბოლო შენიშვნები" in op.text          # ოპერატორის ისტორია უცვლელი
    r = page(people, plain.id)                                                    # QC მენეჯერი, არა-სადავო ოქმი
    assert r.context["qcm_history"] is None and "ზონა რუკაზე" in r.text


def test_empty_state_and_real_workflow_comment(db, people):
    iid = disputed(db, people, "7800002")
    r = page(people, iid)
    assert r.context["qcm_history"] == [] and "კომენტარი ჯერ არ არის" in r.text
    assert "ამზომველისთვის კომენტარი არ არის" in r.text and "QC ოპერატორისთვის კომენტარი არ არის" in r.text
    c = login(people["qcm"], D.QC_MANAGER)
    v = db.get(QcItem, iid).version
    c.post(f"/items/{iid}/action", headers=SAME, follow_redirects=False,
           data={"action": "qcm_stand", "version": v, "comment": "ხარვეზი რჩება — გამოგონილი"})
    db.expire_all()
    h = page(people, iid).context["qcm_history"]
    assert h and h[0]["text"] == "ხარვეზი რჩება — გამოგონილი" and h[0]["cat"] == "surveyor"


def test_classifier_uses_only_event_type():
    class E:
        def __init__(self, i, action, role, comment):
            self.id, self.action, self.actor_role, self.comment, self.at = i, action, role, comment, T0
    out = qc_notes.qcm_history([E(1, "qcm_both_right", D.QC_MANAGER, "ოპერატორს ვწერ ტექსტში"),
                                E(2, "qc_reviewed", D.QC_MANAGER, "ამზომველს — ტექსტში"),
                                E(3, "qcm_stand", D.QC_MANAGER, "   "), E(4, "qcm_stand", D.QC_OPERATOR, "x")])
    assert [(x["text"], x["cat"]) for x in out] == [("ამზომველს — ტექსტში", "operator"),
                                                   ("ოპერატორს ვწერ ტექსტში", "surveyor")]
