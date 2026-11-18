# -*- coding: utf-8 -*-
"""QC მენეჯრის „ჩემი კომენტარები“ (2026-11-18, მეორე ვერსია): ოქმის გვერდზე (რუკის ნაცვლად, მხოლოდ QC მენეჯერს,
„არ დათანხმებულ“ ოქმზე) — საკუთარი კომენტარები **ყველა ოქმიდან**, ბოლო 5 თითო ფილტრზე; სრული ისტორია
/qc/my-comments-ზე გვერდებად. ადრესატი — მოვლენის სახეობით (qcm_* → ამზომველი, qc_reviewed → QC ოპერატორი;
„comment“ — არა). მხოლოდ შესული მომხმარებლის ჩანაწერები; ცარიელი მდგომარეობა; ტექსტი უსაფრთხოდ. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from app import domain as D
from app.models import QcEvent, QcItem
from app.services import qc_notes
from tests.conftest import make_item, make_user
from tests.test_preqc_access import login
from tests.test_qcm_code_decisions import SAME, disputed

T0 = dt.datetime(2026, 11, 10, 9, 0)


def ev(db, iid, actor, role, action, comment, minutes):
    db.add(QcEvent(item_id=iid, at=T0 + dt.timedelta(minutes=minutes), actor_id=actor.id if actor else None,
                   actor_role=role, action=action, from_state=D.AWAITING_QCM, to_state=D.AWAITING_QCM, comment=comment))


def page(people, iid, who="qcm", role=D.QC_MANAGER):
    return login(people[who], role).get(f"/items/{iid}")


def card(html):
    return html.split('class="card recent-notes qcm-hist"')[1].split("</section>")[0]


def test_card_shows_own_comments_from_all_items_last5_per_filter(db, people):
    """მთავარი ხარვეზი: ახალ განსახილველ ოქმზე ისტორია ცარიელი იყო, რადგან მხოლოდ ამ ოქმის მოვლენებს კითხულობდა."""
    work = disputed(db, people, "7800001")                      # ახლა განსახილველი — მასზე ჯერ არაფერი დაწერილა
    db.get(QcItem, work).zone = "34"
    old = disputed(db, people, "7800002")
    q, op = people["qcm"], people["op"]
    for k in range(7):
        ev(db, old, q, D.QC_MANAGER, "qcm_stand", f"ამზომველს {k}", 2 * k)          # 0, 2, ..., 12
    for k in range(2):
        ev(db, old, q, D.QC_MANAGER, "qc_reviewed", f"ოპერატორს {k}", 1 + 2 * k)     # 1, 3 — ძველი
    ev(db, old, q, D.QC_MANAGER, "comment", "საერთო კომუნიკაცია", 20)                # ადრესატი არ ინახება — არა
    ev(db, old, op, D.QC_OPERATOR, "operator_note_to_qcm", "ოპერატორის შენიშვნა", 21)   # სხვისი — არა
    ev(db, old, q, D.QC_MANAGER, "qcm_field_right", "<b>xss</b>", 22)
    db.commit()
    r = page(people, work)
    h = r.context["qcm_history"]
    in_all = [x["text"] for x in h if x["in_all"]]
    assert in_all == ["<b>xss</b>", "ამზომველს 6", "ამზომველს 5", "ამზომველს 4", "ამზომველს 3"]   # ბოლო 5, უახლესი თავში
    assert [x["text"] for x in h if x["cat"] == "operator"] == ["ოპერატორს 1", "ოპერატორს 0"]   # ფილტრს — თავისი ბოლო 5
    assert len([x for x in h if x["cat"] == "surveyor"]) == 5
    assert r.context["qcm_counts"] == {"all": 10, "surveyor": 8, "operator": 2}
    assert all(x["protocol"] == "7800002" and x["item_id"] == old and x["at"] for x in h)
    assert {x["action_label"] for x in h} >= {"ხარვეზი რჩება", "ოპერატორის შეფასება", "ველი მართალია"}
    html = r.text
    assert "ზონა რუკაზე" not in html and 'href="/qc/my-comments"' in html
    c = card(html)
    assert "&lt;b&gt;xss&lt;/b&gt;" in c and "<b>xss</b>" not in c                    # უსაფრთხო ტექსტი
    assert f'href="/items/{old}?back=' in c and "ოქმი 7800002" in c
    assert "საერთო კომუნიკაცია" not in c and "ოპერატორის შენიშვნა" not in c
    assert c.count("qh-surveyor qh-in-all") == 5 and c.count("qh-operator") == 2
    assert 'data-insert-into="#c-qcm-codes, #c-qcm"' in c and 'data-insert-into="#c-rv"' in c   # ჩასმა — შესაბამის ფორმაში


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


def test_empty_state_then_real_workflow_comment_appears_once(db, people):
    iid = disputed(db, people, "7800003")
    r = page(people, iid)
    assert r.context["qcm_history"] == [] and r.context["qcm_counts"]["all"] == 0
    assert "კომენტარი ჯერ არ გაქვთ" in r.text and "ამზომველისთვის კომენტარი ჯერ არ გაქვთ" in r.text
    assert "სრული ისტორია" not in r.text
    n_events = db.query(QcEvent).count()
    c = login(people["qcm"], D.QC_MANAGER)
    v = db.get(QcItem, iid).version
    c.post(f"/items/{iid}/action", headers=SAME, follow_redirects=False,
           data={"action": "qcm_stand", "version": v, "comment": "ხარვეზი რჩება — გამოგონილი"})
    db.expire_all()
    assert db.query(QcEvent).count() == n_events + 1                               # ერთი მოვლენა, დუბლიკატის გარეშე
    other = disputed(db, people, "7800004")
    r2 = page(people, other)                                                      # სხვა ოქმზეც ჩანს
    assert [(x["text"], x["cat"], x["protocol"]) for x in r2.context["qcm_history"]] == \
        [("ხარვეზი რჩება — გამოგონილი", "surveyor", "7800003")]
    assert "სრული ისტორია (1)" in r2.text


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
    """ორი QC მენეჯერი — „ჩემი კომენტარები“ მხოლოდ შესულისაა; ფილტრი ლიმიტამდე; ავტორის გარეშე ჩანაწერი არასოდეს
    მიეწერება მიმდინარე მომხმარებელს; ცარიელი ტექსტი არ შედის."""
    iid = disputed(db, people, "7800010")
    other = make_user(db, "მეორე QC მენეჯერი (გამოგონილი)", D.QC_MANAGER)
    q = people["qcm"]
    for k in range(3):
        ev(db, iid, q, D.QC_MANAGER, "qcm_stand", f"ჩემი {k}", k)                     # ძველი (0..2)
    for k in range(8):
        ev(db, iid, other, D.QC_MANAGER, "qc_reviewed", f"სხვისი {k}", 10 + k)        # უფრო ახალი (10..17)
    ev(db, iid, None, D.QC_MANAGER, "qcm_stand", "ავტორის გარეშე", 30)
    ev(db, iid, q, D.QC_MANAGER, "qcm_stand", "   ", 31)
    db.commit()
    mine = page(people, iid).context["qcm_history"]
    assert [x["text"] for x in mine] == ["ჩემი 2", "ჩემი 1", "ჩემი 0"]              # სხვისი 8 ლიმიტს არ „ჭამს“
    theirs = login(other, D.QC_MANAGER).get(f"/items/{iid}").context["qcm_history"]
    assert [x["text"] for x in theirs if x["in_all"]] == [f"სხვისი {k}" for k in range(7, 2, -1)]
    assert all("ავტორის გარეშე" != x["text"] for x in mine + theirs)
    hist = login(q, D.QC_MANAGER).get("/qc/my-comments")
    assert hist.context["total"] == 3 and "სხვისი" not in hist.text and "ავტორის გარეშე" not in hist.text


def test_history_page_filters_pagination_and_access(db, people):
    iid = disputed(db, people, "7800020")
    q = people["qcm"]
    for k in range(25):
        ev(db, iid, q, D.QC_MANAGER, "qcm_stand", f"განმარტება {k:02d}", k)
    for k in range(3):
        ev(db, iid, q, D.QC_MANAGER, "qc_reviewed", f"შეფასება {k}", 100 + k)
    ev(db, iid, q, D.QC_MANAGER, "comment", "საერთო", 200)
    db.commit()
    c = login(q, D.QC_MANAGER)
    r = c.get("/qc/my-comments")
    assert r.status_code == 200 and r.context["counts"] == {"all": 28, "surveyor": 25, "operator": 3}
    assert r.context["pages"] == 2 and len(r.context["rows"]) == 20
    assert r.context["rows"][0]["text"] == "შეფასება 2" and "საერთო" not in r.text
    assert 'class="pager"' in r.text and f'href="/items/{iid}?back=' in r.text
    p2 = c.get("/qc/my-comments?page=2")
    assert len(p2.context["rows"]) == 8 and p2.context["rows"][-1]["text"] == "განმარტება 00"
    ids = [x["id"] for x in r.context["rows"] + p2.context["rows"]]
    assert len(ids) == len(set(ids)) == 28                                         # გვერდებს შორის დუბლიკატი არ არის
    sv = c.get("/qc/my-comments?cat=surveyor")
    assert sv.context["total"] == 25 and {x["cat"] for x in sv.context["rows"]} == {"surveyor"}
    opr = c.get("/qc/my-comments?cat=operator")
    assert [x["text"] for x in opr.context["rows"]] == ["შეფასება 2", "შეფასება 1", "შეფასება 0"]
    assert c.get("/qc/my-comments?cat=xx").context["cat"] is None                   # უცნობი ფილტრი → ყველა
    assert c.get("/qc/my-comments?page=99").context["page"] == 2
    for who, role in (("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        assert login(people[who], role).get("/qc/my-comments", follow_redirects=False).status_code in (302, 303, 403), who
    new = make_user(db, "ახალი QC მენეჯერი (გამოგონილი)", D.QC_MANAGER)
    db.commit()
    empty = login(new, D.QC_MANAGER).get("/qc/my-comments")
    assert empty.status_code == 200 and "კომენტარი ჯერ არ გაქვთ" in empty.text
