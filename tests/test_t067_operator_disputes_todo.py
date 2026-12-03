# -*- coding: utf-8 -*-
"""T-067 (სალომე, 2026-12-03): QC ოპერატორის „არ დათანხმებულები“ — „გასავლელი“ (ნაგულისხმევი) მხოლოდ ჯერ გადაუწყვეტელს
აჩვენებს; „ხარვეზი რჩება“-ს შემდეგ ოქმი იქიდან ქრება (QC მენეჯრის „გადასამოწმებელში“ გადადის) და „ყველაში“ სანახავად რჩება.
მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from app.models import QcItem
from app.routes.qc import OP_SUBS
from app.services import dispute_operator as DO
from tests.conftest import inflight_return
from tests.test_decision_change import _do
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import STAND_NOTE, disagree
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს


def rows(c, url):
    r = c.get(url)
    assert r.status_code == 200
    return r, [x.id for x in r.context["rows"]]


def test_stood_dispute_leaves_operator_todo_but_stays_in_all(db, people):
    stood = disagree(db, people, proto="7670001")
    waiting = disagree(db, people, proto="7670002")
    _do(db, stood, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    db.expire_all()
    assert db.get(QcItem, stood.id).state == D.AWAITING_QCM and not DO.waiting(db, db.get(QcItem, stood.id))

    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements")                                  # ნაგულისხმევი — „გასავლელი“
    assert r.context["sub"] == "todo" and ids == [waiting.id]
    assert r.context["op_subs"] == OP_SUBS and r.context["op_sub_counts"] == {"todo": 1, "all": 2}
    assert r.context["decide_total"] == 1 and r.context["returned_total"] == 0
    html = r.text
    assert listed(html, "7670002") and not listed(html, "7670001")
    assert 'href="/qc/disagreements?sub=todo"' in html and 'href="/qc/disagreements?sub=all"' in html
    assert "sub=returned" not in html                                     # ძველი დაბრუნება არ არის → ჩანართი არ ჩანს

    r, ids = rows(c, "/qc/disagreements?sub=all")                          # „ყველა“ — ჯერ გადასაწყვეტი, მერე დანარჩენი
    assert ids == [waiting.id, stood.id]

    # QC მენეჯერთან — „გადასამოწმებელში“ (T-064 უცვლელი)
    _, ids = rows(login(people["qcm"], D.QC_MANAGER), "/qc/disagreements")
    assert ids == [stood.id]


def test_kind_tabs_and_filter_keep_sub(db, people):
    it = disagree(db, people, proto="7670011")
    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements?kind=all&sub=all")
    assert ids == [it.id] and r.context["sub"] == "all"
    assert 'name="sub" value="all"' in r.text and "kind=systematic&sub=all" in r.text
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    r, ids = rows(c, "/qc/disagreements?kind=all")
    assert ids == [] and r.context["by_kind"] == {}                        # მიმართულების რიცხვები — მიმდინარე ჩანართით
    assert "გასავლელი არ დათანხმებული ოქმი არ გაქვთ." in r.text
    assert rows(c, "/qc/disagreements?sub=bogus")[0].context["sub"] == "todo"


def test_legacy_return_is_operator_todo_and_keeps_returned_tab(db, people):
    it = disagree(db, people, proto="7670021")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    inflight_return(db, it, people["qcm"], "ძველი დაბრუნება — გამოგონილი")
    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements")
    assert ids == [it.id] and r.context["returned_total"] == 1 and it.id in r.context["returned_ids"]
    assert "ხელახლა გასავლელი" in r.text and 'href="/qc/disagreements?sub=returned"' in r.text
    r, ids = rows(c, "/qc/disagreements?sub=returned")
    assert ids == [it.id] and r.context["sub"] == "returned"


def test_initial_dispute_is_not_labelled_as_qcm_return(db, people):
    it = disagree(db, people, proto="7670031")
    r, ids = rows(login(people["op"], D.QC_OPERATOR), "/qc/disagreements")
    assert ids == [it.id] and r.context["returned_ids"] == set()           # „ხელახლა გასავლელი“ ნიშანი — მხოლოდ დაბრუნებაზე
    assert "ხელახლა განხილვა" not in r.text


# ── T-067b (Codex NO-GO b7e1ce8 + UI review) ─────────────────────────────
def test_t067d_operator_all_shows_only_active(db, people):
    """T-067d (ლუკა, 2026-12-03): „ყველა“ — მხოლოდ აქტიური: ოპერატორს არ უპასუხია ან „ხარვეზი რჩება“ მენეჯერთანაა.
    „ველი მართალია“ → CLOSED და მენეჯერის მიერ ველზე გაგზავნილი — არ ჩანს."""
    fr = disagree(db, people, proto="7670041")
    stood = disagree(db, people, proto="7670042")
    waiting = disagree(db, people, proto="7670043")
    other = disagree(db, people, proto="7670044")                            # სხვა ოპერატორის — იზოლაცია
    sent_back = disagree(db, people, proto="7670045")
    other.operator_id = people["op2"].id
    db.commit()
    _do(db, fr, people["op"], D.QC_OPERATOR, DO.FIELD_RIGHT_ACT)
    _do(db, stood, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    _do(db, sent_back, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    _do(db, sent_back, people["qcm"], D.QC_MANAGER, "qcm_stand", comment="ხარვეზი რჩება — გამოგონილი")
    db.expire_all()
    assert db.get(QcItem, fr.id).state == D.CLOSED and db.get(QcItem, sent_back.id).state == D.AWAITING_FIELD

    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements?sub=all")
    assert ids == [waiting.id, stood.id]                                       # ჯერ გადასაწყვეტი, მერე მენეჯერთან
    assert fr.id not in ids and sent_back.id not in ids and other.id not in ids
    assert r.context["op_sub_counts"] == {"todo": 1, "all": 2} and r.context["returned_total"] == 0
    r, ids = rows(c, "/qc/disagreements")
    assert ids == [waiting.id] and r.context["decide_total"] == 1
    assert "1 გასავლელი" in r.text.replace(" ", " ") and "სადავო</span>" not in r.text  # chip = ჩანართის სახელი
    assert "„ყველა“: აქტიური ოქმები" in r.text
    _, ids = rows(c, "/qc/disagreements?sub=returned")
    assert ids == []
    _, ids2 = rows(login(people["op2"], D.QC_OPERATOR), "/qc/disagreements?sub=all")
    assert ids2 == [other.id]
    _, qids = rows(login(people["qcm"], D.QC_MANAGER), "/qc/disagreements?sub=all")
    assert fr.id not in qids and sent_back.id not in qids and stood.id in qids


def test_t067b_never_routed_closed_item_not_in_all(db, people):
    from tests.test_decision_change import confirmed
    it = confirmed(db, people, "7670051")                                    # ოპერატორის, მაგრამ არასდროს სადავო
    _, ids = rows(login(people["op"], D.QC_OPERATOR), "/qc/disagreements?sub=all")
    assert it.id not in ids


def test_t067b_sub_tab_links_keep_filters(db, people):
    a = disagree(db, people, proto="7670061")
    disagree(db, people, proto="7670062")
    c = login(people["op"], D.QC_OPERATOR)
    r, ids = rows(c, "/qc/disagreements?protocol=7670061&page=1")
    assert ids == [a.id] and r.context["op_sub_counts"] == {"todo": 1, "all": 1}
    html = r.text
    assert 'href="/qc/disagreements?protocol=7670061&amp;sub=todo"' in html
    assert 'href="/qc/disagreements?protocol=7670061&amp;sub=all"' in html
    assert "page=" not in html.split('aria-label="არ დათანხმებულები"', 1)[1].split("</nav>", 1)[0]
    _, ids = rows(c, "/qc/disagreements?protocol=7670061&sub=all")             # ბმულის შედეგი = რიცხვი
    assert len(ids) == 1
    # QC მენეჯერი — იგივე (review / operator / all)
    q = login(people["qcm"], D.QC_MANAGER)
    r, _ = rows(q, "/qc/disagreements?protocol=7670061")
    for k in ("review", "operator", "all"):
        assert f'href="/qc/disagreements?protocol=7670061&amp;sub={k}"' in r.text
    n = r.context["sub_counts"]["operator"]
    _, ids = rows(q, "/qc/disagreements?protocol=7670061&sub=operator")
    assert len(ids) == n == 1


def test_t067b_returned_marker_matches_count(db, people):
    it = disagree(db, people, proto="7670071")
    _do(db, it, people["op"], D.QC_OPERATOR, DO.STAND_ACT, comment=STAND_NOTE)
    inflight_return(db, it, people["qcm"], "ძველი დაბრუნება — გამოგონილი")
    c = login(people["op"], D.QC_OPERATOR)
    for url in ("/qc/disagreements", "/qc/disagreements?sub=all", "/qc/disagreements?sub=returned"):
        r, ids = rows(c, url)
        assert r.context["returned_total"] == len(r.context["returned_ids"]) == 1, url
