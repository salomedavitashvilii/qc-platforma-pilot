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
        def __init__(self, i, action, role, comment, actor=1):
            self.id, self.action, self.actor_role, self.comment, self.at = i, action, role, comment, T0
            self.actor_id = actor
    out = qc_notes.qcm_history([E(1, "qcm_both_right", D.QC_MANAGER, "ოპერატორს ვწერ ტექსტში"),
                                E(2, "qc_reviewed", D.QC_MANAGER, "ამზომველს — ტექსტში"),
                                E(3, "qcm_stand", D.QC_MANAGER, "   "), E(4, "qcm_stand", D.QC_OPERATOR, "x")], 1)
    assert [(x["text"], x["cat"]) for x in out] == [("ამზომველს — ტექსტში", "operator"),
                                                   ("ოპერატორს ვწერ ტექსტში", "surveyor")]


def test_only_current_qc_manager_author_filter_before_limit(db, people):
    """BLOCKER 1: ორი QC მენეჯერი ერთ ოქმზე — „ჩემი კომენტარები“ მხოლოდ შესულისაა; ფილტრი ლიმიტამდე; ავტორის გარეშე
    ჩანაწერი არასოდეს მიეწერება მიმდინარე მომხმარებელს."""
    from tests.conftest import make_user
    iid = disputed(db, people, "7800010")
    other = make_user(db, "მეორე QC მენეჯერი (გამოგონილი)", D.QC_MANAGER)
    q = people["qcm"]
    for k in range(3):
        ev(db, iid, q, D.QC_MANAGER, "qcm_stand", f"ჩემი {k}", k)                     # ძველი (0..2)
    for k in range(8):
        ev(db, iid, other, D.QC_MANAGER, "qc_reviewed", f"სხვისი {k}", 10 + k)        # უფრო ახალი (10..17)
    db.add(QcEvent(item_id=iid, at=T0 + dt.timedelta(minutes=30), actor_id=None, actor_role=D.QC_MANAGER,
                   action="qcm_stand", from_state=D.AWAITING_QCM, to_state=D.AWAITING_QCM, comment="ავტორის გარეშე"))
    db.commit()
    mine = page(people, iid).context["qcm_history"]
    assert [x["text"] for x in mine] == ["ჩემი 2", "ჩემი 1", "ჩემი 0"]              # სხვისი 8 ლიმიტს არ „ჭამს“
    theirs = login(other, D.QC_MANAGER).get(f"/items/{iid}").context["qcm_history"]
    assert [x["text"] for x in theirs] == [f"სხვისი {k}" for k in range(7, 0, -1)]   # 7 უახლესი, მხოლოდ საკუთარი
    assert all("ავტორის გარეშე" != x["text"] for x in mine + theirs)
    assert qc_notes.qcm_history([], None) == []


def test_qcm_recent_five_across_items_like_operator(db, people):
    """2026-11-18: QC მენეჯერს „არ დათანხმებულ“ ოქმზე — ბოლო 5 საკუთარი კომენტარი ყველა ოქმიდან (ოპერატორის
    „ბოლო შენიშვნების“ პრინციპი): უახლესი თავში, ერთნაირი ტექსტი ერთხელ, მხოლოდ ადრესატიანი მოვლენები, სხვისი — არა."""
    iid = disputed(db, people)
    other = make_item(db, people, protocol="7800177").id
    q, op = people["qcm"], people["op"]
    ev(db, other, q, D.QC_MANAGER, "qcm_stand", "ძველი", 0)
    for k in range(5):
        ev(db, other, q, D.QC_MANAGER, "qcm_field_right" if k % 2 else "qc_reviewed", f"სხვა ოქმზე {k}", 10 + k)
    ev(db, iid, q, D.QC_MANAGER, "qcm_stand", "სხვა ოქმზე 4", 30)                  # დუბლიკატი ტექსტი — ერთხელ
    ev(db, iid, q, D.QC_MANAGER, "comment", "საერთო", 31)                          # ადრესატის გარეშე — არა
    ev(db, iid, op, D.QC_OPERATOR, "qc_reviewed", "ოპერატორისა", 32)                # სხვისი (როლით) — არა
    db.commit()
    r = page(people, iid)
    rec = r.context["qcm_recent"]
    assert [x["text"] for x in rec] == ["სხვა ოქმზე 4", "სხვა ოქმზე 3", "სხვა ოქმზე 2", "სხვა ოქმზე 1", "სხვა ოქმზე 0"]
    assert rec[0]["cat"] == "surveyor" and rec[1]["cat"] == "surveyor" and rec[2]["cat"] == "operator"
    assert 'id="qcm-recent-h"' in r.text and 'data-copy="სხვა ოქმზე 4"' in r.text
    assert r.context["qcm_history"] is not None                                      # არსებული ბარათი — უცვლელი
    for who, role in (("admin", D.ADMIN), ("op", D.QC_OPERATOR)):
        assert page(people, iid, who, role).context.get("qcm_recent") is None, who
    assert page(people, other).context.get("qcm_recent") is None                      # დავის გარეშე ოქმზე — არა
