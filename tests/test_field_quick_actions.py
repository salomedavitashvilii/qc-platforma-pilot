# -*- coding: utf-8 -*-
"""2026-12-11: საველე მენეჯრის სწრაფი ნახვის მოქმედებები („არ ვეთანხმები“ — დადასტურება / ამზომველთან დაბრუნება).
ახალი Backend არ არის: app.js პანელში გადმოაქვს ბარათის (/items/{id}) სერვერის ფორმა და აგზავნის იმავე POST-ს.
აქ მოწმდება ის კონტრაქტი, რომელსაც JS ეყრდნობა: ფორმა მხოლოდ პასუხისმგებელ საველე მენეჯერს და მხოლოდ დასაშვებ სტატუსში;
POST-ის შედეგი — redirect-ის ok / err პარამეტრით; მეორე (ორმაგი) გაგზავნა მეორე მოვლენას არ ქმნის; სია / მრიცხველი
ახლდება. გამოგონილი მონაცემი."""
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import domain as D
from app.models import QcEvent, QcItem
from tests.test_field_manager_sections import cnt, disagree, protos
from tests.test_manager_review import returned_mr
from tests.test_decision_change import _do
from tests.test_preqc_access import login

ORIGIN = {"origin": "http://testserver"}
APP_JS = Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "app.js"


def form_buttons(html):
    m = re.search(r'<form[^>]*action="/items/\d+/action"[^>]*>(?:(?!</form>).)*value="manager_approve"(?:(?!</form>).)*</form>', html, re.S)
    return m and m.group(0)


def seed(db, people):
    d = disagree(db, people, "7992001")
    v = returned_mr(db, people, "7992002")
    _do(db, v, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)   # → „დაბრუნებული — დასავიზებელი“
    o = disagree(db, people, "7992003")
    o.field_manager_id = people["mgr2"].id                                           # სხვა გუნდის
    db.commit()
    return d, v, o


def post(c, it, action, comment=""):
    r = c.post(f"/items/{it.id}/action", data={"version": it.version, "action": action, "comment": comment},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303, r.status_code
    return parse_qs(urlparse(r.headers["location"]).query)


def test_form_only_where_the_full_card_allows_it(db, people):
    d, v, o = seed(db, people)
    mgr = login(people["mgr"], D.FIELD_MANAGER)
    for it in (d, v):
        f = form_buttons(mgr.get(f"/items/{it.id}").text)
        assert f and 'value="manager_reject"' in f and 'data-require="#c-m"' in f and 'name="version"' in f
    other = login(people["mgr2"], D.FIELD_MANAGER).get(f"/items/{d.id}")      # არა პასუხისმგებელი
    assert other.status_code != 200 or not form_buttons(other.text)
    assert not form_buttons(login(people["sv"], D.SURVEYOR).get(f"/items/{d.id}").text)   # ამზომველი
    assert not form_buttons(mgr.get(f"/items/{o.id}").text) if mgr.get(f"/items/{o.id}").status_code == 200 else True


def test_approve_once_then_list_and_count_update(db, people):
    d, v, o = seed(db, people)
    mgr = login(people["mgr"], D.FIELD_MANAGER)
    ver = d.version
    assert "ok" in post(mgr, d, "manager_approve")
    db.expire_all()
    it = db.get(QcItem, d.id)
    assert it.state != D.AWAITING_MANAGER
    # ორმაგი დაჭერა (იგივე ფორმა, ძველი version) — მეორე მოვლენა არ იქმნება
    r = mgr.post(f"/items/{d.id}/action", data={"version": ver, "action": "manager_approve", "comment": ""},
                 headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    db.expire_all()
    assert db.query(QcEvent).filter_by(item_id=d.id, action="manager_approved").count() == 1
    assert not form_buttons(mgr.get(f"/items/{d.id}").text)                    # პანელი — ღილაკების გარეშე
    page = mgr.get("/field?tab=disagree").text                                 # refreshField-ის წყარო
    assert "7992001" not in protos(page) and cnt(page, "disagree") == 0


def test_return_requires_comment_then_goes_to_surveyor(db, people):
    d, v, o = seed(db, people)
    mgr = login(people["mgr"], D.FIELD_MANAGER)
    assert "err" in post(mgr, v, "manager_reject", "")                          # კომენტარი სავალდებულოა (სერვერიც)
    db.expire_all()
    it = db.get(QcItem, v.id)
    assert it.state == D.AWAITING_MANAGER
    assert "ok" in post(mgr, it, "manager_reject", "დაზუსტება — გამოგონილი")
    db.expire_all()
    assert db.get(QcItem, v.id).state == D.AWAITING_FIELD
    page = mgr.get("/field?tab=visa").text
    assert "7992002" not in protos(page) and cnt(page, "visa") == 0


def test_app_js_uses_the_card_form_only():
    js = APP_JS.read_text(encoding="utf-8")
    assert "function quickAct(doc, btn)" in js and "QA_TABS = ['disagree', 'visa']" in js
    assert "button[value=\"manager_approve\"]" in js and "form.dataset.busy" in js
    assert "/api/" not in js[js.index("function quickAct"):js.index("function refreshField")]   # ახალი API არ არის
