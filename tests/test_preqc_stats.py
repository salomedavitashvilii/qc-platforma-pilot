# -*- coding: utf-8 -*-
"""რეალური Pre-QC სტატისტიკა (`preqc_validations`) — წვდომა, ატრიბუცია, დუბლიკატი, ფილტრები. სინთეტიკური მონაცემი."""
import copy
import hashlib

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.security import Ctx
from app.services import preqc_ingest as I
from app.services import preqc_stats as S
from test_preqc_surveyor_name import BASE, case, team, token, visible  # noqa: F401 — fixtures

SAME = {"origin": "http://testserver"}


def send(db, token, protocol, name=None, status="fail", unknown=1, seed="a"):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + hashlib.sha1(f"{protocol}{name}{status}{seed}".encode()).hexdigest()
    p["protocol"]["protocol_number"] = protocol
    p["result"]["status"], p["result"]["counts"]["unknown"] = status, unknown
    if name is not None:
        p["protocol"]["surveyor_name"] = name
    I.receive(db, p, p["validation_id"], token)


@pytest.fixture
def data(db, people, token, team):
    case(db, people)                                                    # 6100001 — ამზომველები sv, sv2
    send(db, token, "6100001", people["sv"].full_name, "fail", 1)
    send(db, token, "6100001", people["sv"].full_name, "fail", 1)       # ხელახალი სინქრონი — იგივე შედეგი
    send(db, token, "6199999", people["sv"].full_name, "pass", 0)       # QC-მდე
    send(db, token, "6100001", people["other"].full_name, "warn", 0)    # შეუსაბამო შემთხვევასთან → არავის
    send(db, token, "6100001", None, "review", 2)                       # სახელის გარეშე (ძველი Sender)


def st(db, user, role, **f):
    return S.compute(db, Ctx(user, role), f)


def test_admin_totals_attribution_and_duplicates(db, people, data):
    a = st(db, people["admin"], D.ADMIN)
    assert a["checks"] == 4 and a["protocols"] == 2                    # ხელახალი სინქრონი არ ითვლება
    assert a["by_status"] == {"pass": 1, "warn": 1, "review": 1, "fail": 1}
    assert (a["unknown_checks"], a["unknown_items"]) == (2, 3)
    assert [(r["name"], r["checks"], r["protocols"]) for r in a["surveyors"]] == [(people["sv"].full_name, 2, 2)]
    assert [(r["name"], r["checks"]) for r in a["managers"]] == [(people["mgr"].full_name, 2)]
    assert a["unlinked"] == {"conflict": 1, "no_name": 1}             # არავის ეწერება


def test_role_scopes(db, people, data):
    sv = st(db, people["sv"], D.SURVEYOR)
    assert sv["checks"] == 3 and [r["checks"] for r in sv["surveyors"]] == [2] and sv["managers"] == []
    assert sv["options"] == {"surveyors": [], "managers": []}
    assert st(db, people["other"], D.SURVEYOR)["checks"] == 0          # შეუსაბამო შედეგი მას არ მიეწერა
    assert st(db, people["mgr"], D.FIELD_MANAGER)["checks"] == 3
    assert st(db, people["mgr2"], D.FIELD_MANAGER)["checks"] == 0
    sv2 = st(db, people["sv2"], D.SURVEYOR)
    assert sv2["surveyors"] == []                                      # ოქმის ნომრით ხედავს, მაგრამ არ ეწერება


def test_filters_and_foreign_filter_ignored(db, people, data):
    a = st(db, people["admin"], D.ADMIN, surveyor=str(people["sv"].id))
    assert a["checks"] == 2 and a["unlinked_total"] == 0
    assert st(db, people["admin"], D.ADMIN, manager=str(people["mgr"].id))["checks"] == 2
    assert st(db, people["admin"], D.ADMIN, date_to="2000-01-01")["checks"] == 0
    # მენეჯერი სხვა გუნდის ამზომველით ვერ გაფილტრავს — ფილტრი იგნორირდება, ხედვა ისევ საკუთარი გუნდია
    m = st(db, people["mgr2"], D.FIELD_MANAGER, surveyor=str(people["sv"].id))
    assert m["checks"] == 0 and m["filters"]["surveyor"] is None


def test_page_access(db, people, data):
    def login(user, role):
        c = TestClient(app)
        c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
        return c
    r = login(people["sv"], D.SURVEYOR).get("/preqc/stats")
    assert r.status_code == 200 and "Pre-QC სტატისტიკა" in r.text and "უნიკალური ოქმი" in r.text
    assert login(people["op"], D.QC_OPERATOR).get("/preqc/stats").status_code == 403
    assert "/preqc/stats" in login(people["admin"], D.ADMIN).get("/preqc").text
