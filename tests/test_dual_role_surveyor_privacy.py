# -*- coding: utf-8 -*-
"""🔐 P1 (2026-11-20): ერთი ადამიანი — ისტორიული ამზომველი და ამავე დროს დღევანდელი QC ოპერატორი / ადმინი (როგორც
user 1 Production-ის 24 ისტორიულ ოქმზე). ამზომველი / საველე მენეჯერი:
  • ხედავს მის სახელს, როგორც ამზომველის (ბარათი, წინა პასუხის ავტორი, ისტორიული ტექსტი) — მონაწილეობა არ იკარგება;
  • ვერ იგებს მის QC როლს (არც „ხარისხის კონტროლი“ მის ველის მოქმედებაზე);
  • ვერ იგებს, რომ ის რომელიმე ოქმის QC ოპერატორია (სხვა ოქმზე — სახელი / ID / პროფილი / operator არ ჩანს).
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import ItemPerson, QcEvent
from app.services import response_history as RH
from app.security import Ctx
from tests.conftest import make_item, make_user
from tests.test_decision_change import _do

DUAL = "ნიკა ორმაგიძე"                                   # გამოგონილი: ისტორიული ამზომველი + დღეს QC ოპერატორი/ადმინი
TOKENS = ("ორმაგიძ",)                                   # „ნიკა“ ⊂ „კომუნიკაცია“ — ცრუ დამთხვევა
QC_WORDS = ("ადმინ", "QC ოპერატორ", "კონტროლის ოპერატორ", "QC მენეჯერ")


def login(user, role):
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers={"origin": "http://testserver"},
                  follow_redirects=False).status_code == 303
    return c


def text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@pytest.fixture(params=[(D.QC_OPERATOR,), (D.ADMIN,), (D.ADMIN, D.QC_OPERATOR)], ids=["qc_op", "admin", "both"])
def world(request, db, people):
    dual = make_user(db, DUAL, *request.param)
    db.commit()
    # L — ისტორიული (მიგრირებული) ოქმი: dual ამზომველად; მისი წინა პასუხი; სახელი ძველ ტექსტში
    L = make_item(db, people, protocol="6106001", cad="202.51.12.40.601.001")
    L.people = [p for p in L.people if p.kind != D.P_SURVEYOR] + [
        ItemPerson(kind=D.P_SURVEYOR, user_id=dual.id, position=0, is_primary=True, source="legacy"),
        ItemPerson(kind=D.P_SURVEYOR, user_id=people["sv"].id, position=1, source="legacy")]
    L.is_legacy, L.legacy_source, L.verdict = True, "xlsx:სხვა ოპერატორი", D.NEGATIVE
    L.first_sent_at = L.sent_at = dt.datetime(2026, 9, 1)
    L.state, L.manager_required = D.AWAITING_FIELD, True
    L.returned_comment = "ისევ არ არის გასწორებული"
    L.field_comment = f"{DUAL}: გავასწორებ"
    db.add(QcEvent(item_id=L.id, at=dt.datetime(2026, 11, 20), actor_role="system", action="state_migrated",
                   from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                   data={"tag": "t", "prev": {"field_response": D.R_ACKNOWLEDGE, "field_comment": f"{DUAL}: გავასწორებ",
                                              "field_responder_id": dual.id,
                                              "field_responded_at": "2026-09-05T12:00:00"}}))
    # M — ახალი ოქმი, სადაც dual ამ ოქმის QC ოპერატორია (ველი ამას ვერ უნდა იგებდეს)
    M = make_item(db, people, protocol="6106002", cad="202.51.12.40.602.001")
    M.operator_id = dual.id
    db.commit()
    _do(db, M, dual, D.QC_OPERATOR if D.QC_OPERATOR in request.param else D.ADMIN, "send",
        verdict=D.NEGATIVE, qc_comment="ფოტო აკლია")
    _do(db, M, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, M, dual, D.QC_OPERATOR if D.QC_OPERATOR in request.param else D.ADMIN, "qc_return",
        comment="ისევ აკლია")
    return dual, L, M


@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)])
def test_dual_role_person_field_view(db, people, world, who, role):
    dual, L, M = world
    c = login(people[who], role)
    # L: ლეგიტიმური ამზომველი — სახელი ჩანს (ბარათი, წინა პასუხის ავტორი, ძველი ტექსტი); QC როლი — არა
    hl = c.get(f"/items/{L.id}").text
    assert DUAL in hl
    blk = re.search(r'<details class="edit-box rh".*?</details>', hl, re.S).group(0)
    resp = re.search(r'<li class="rh-item rh-response">.*?</li>', blk, re.S).group(0)    # წინა პასუხის ჩანაწერი
    assert f"{DUAL} ·" in text(resp) and D.QC_ANON_LABEL not in text(resp), "previous answer author must stay the surveyor"
    assert f"{DUAL}: გავასწორებ" in text(hl), "historical surveyor name in legacy text must stay"
    h = RH.history(db, Ctx(people[who], role), L)
    assert h[0]["author"] == DUAL
    # M: ამ ოქმის QC ოპერატორი — ვინაობა / ID / პროფილი / operator არ ჩანს (არც HTML, არც HTMX, არც JSON)
    for url, hdr in ((f"/items/{M.id}", {}), (f"/items/{M.id}", {"hx-request": "true"}),
                     (f"/api/items/{M.id}", {}), ("/api/items?per=50", {}), ("/field?tab=systematic", {}),
                     ("/field?tab=systematic", {"hx-request": "true"})):
        body = c.get(url, headers=hdr).text
        if url.startswith("/api/items?") or url.startswith("/field"):
            # სიებში dual ჩანს მხოლოდ L-ის ამზომველად — ოპერატორად არსად
            assert '"operator"' not in body and "operator_id" not in body, url
            continue
        assert not any(t in body for t in TOKENS), (url, "item operator identity leaked")
        assert f"/admin/users/{dual.id}" not in body and f'"operator"' not in body, url
    # როლის სიტყვები ველის გვერდებზე არ ჩნდება
    for iid in (L.id, M.id):
        t = text(c.get(f"/items/{iid}").text)
        assert not [w for w in QC_WORDS if w in t], (iid, [w for w in QC_WORDS if w in t])


def test_qc_side_unchanged(db, people, world):
    dual, L, M = world
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{M.id}").text
    assert DUAL in html
