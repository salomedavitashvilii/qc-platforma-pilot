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
    p["result"]["status"] = status
    p["result"]["counts"] = {"fail": int(status == "fail"), "warn": int(status == "warn"), "unknown": unknown}
    p["findings"] = [f for f in p["findings"] if f["severity"] in ("pass", status)]
    if name is not None:
        p["protocol"]["surveyor_name"] = name
    I.receive(db, p, p["validation_id"], token)


@pytest.fixture
def data(db, people, token, team, preqc_kept_history):
    case(db, people)                                                    # 6100001 — ამზომველები sv, sv2
    send(db, token, "6100001", people["sv"].full_name, "fail", 1)
    send(db, token, "6100001", people["sv"].full_name, "fail", 1)       # ხელახალი სინქრონი — იგივე შედეგი
    send(db, token, "6199999", people["sv"].full_name, "pass", 0)       # QC-მდე
    send(db, token, "6100001", people["other"].full_name, "warn", 0)    # შეუსაბამო შემთხვევასთან → არავის
    send(db, token, "6100001", None, "review", 2)                       # სახელის გარეშე (ძველი Sender)


def st(db, user, role, **f):
    return S.compute(db, Ctx(user, role), f)


def test_admin_totals_attribution_and_duplicates(db, people, data):
    # 2026-11-16 (სალომე): სტატისტიკა — მხოლოდ მიმდინარე შედეგი თითო ოქმზე (preqc_ingest.current_only). ადრე: checks == 4.
    # 6100001-ს სამი განსხვავებული ვალიდაცია აქვს (ხელახალი სინქრონი — იგივე, ერთხელ ინახება); checked_at ტოლია →
    # მიმდინარეა უდიდესი validation_id, ძველი ორი სტატისტიკაში აღარ ერევა.
    vid = lambda name, status: "pqv1-" + hashlib.sha1(f"6100001{name}{status}a".encode()).hexdigest()
    three = {vid(people["sv"].full_name, "fail"): ("fail", 1, "sv"), vid(people["other"].full_name, "warn"): ("warn", 0, "conflict"),
             vid(None, "review"): ("review", 2, "no_name")}
    status, unknown, who = three[max(three)]
    a = st(db, people["admin"], D.ADMIN)
    assert a["checks"] == 2 and a["protocols"] == 2
    assert a["by_status"] == {s: (s == "pass") + (s == status) for s in ("pass", "warn", "review", "fail")}
    assert (a["unknown_checks"], a["unknown_items"]) == (1 if unknown else 0, unknown)
    sv = [(r["name"], r["checks"], r["protocols"]) for r in a["surveyors"]]
    assert sv == [(people["sv"].full_name, 2 if who == "sv" else 1, 2 if who == "sv" else 1)]       # 6199999 — sv-ს
    assert a["unlinked"] == ({} if who == "sv" else {who: 1})


def test_role_scopes(db, people, data):
    """These results carry only a D2 name: Admin counts them, no field role sees them (tests/test_preqc_hmac_pilot.py has the ref cases)."""
    for key, role in (("sv", D.SURVEYOR), ("other", D.SURVEYOR), ("sv2", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("mgr2", D.FIELD_MANAGER)):
        assert st(db, people[key], role)["checks"] == 0
    assert st(db, people["sv"], D.SURVEYOR)["options"] == {"surveyors": [], "managers": []}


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
