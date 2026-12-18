"""Pre-QC: ოქმთან დაკავშირება წაკითხვისას (read-time matching) — მხოლოდ სინთეტიკური მონაცემი.

⚠️ ერთადერთი protocol_number საქმის ნამდვილ მფლობელს არ ამტკიცებს (payload-ში cadcode არ არის).
   ეს ტესტები ამოწმებს მხოლოდ იზოლირებული სინთეტიკური Pilot-ის წესებს, არა რეალური მონაცემის უსაფრთხოებას.
"""
import copy
import datetime as dt
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app import domain as D
from app.db import SessionLocal
from app.main import app
from app.models import PreqcApiToken, PreqcValidation, QcItem
from app.services.preqc_ingest import ENDPOINT, issue_token, receive
from conftest import make_item

LATE = "7100001"


@pytest.fixture
def payload(db, people):
    _, token = issue_token(db, "synthetic-machine")
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    p["protocol"]["protocol_number"] = LATE
    return p, token


def send(p, token):
    with TestClient(app) as c:
        return c.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})


def case(db, people, protocol=LATE, cad="synthetic-a", manager="mgr", surveyor="sv"):
    item = make_item(db, people, protocol=protocol, cad=cad, managers=(manager,), surveyors=(surveyor,))
    item.first_sent_at = dt.datetime.now(); db.commit()
    return item


def bare_case(people, cad, manager="mgr"):
    return QcItem(protocol_number=LATE, cadcode=cad, kind=D.SYSTEMATIC, operator_id=people["op"].id,
                  field_manager_id=people[manager].id, state=D.PENDING, first_sent_at=dt.datetime.now())


def client(people, key, role=None):
    c = TestClient(app)
    data = {"user_id": people[key].id}
    if role:
        data["role"] = role
    assert c.post("/login/demo", data=data, headers={"origin": "http://testserver"}).status_code == 200
    return c


def validator_list(c):
    html = c.get("/preqc").text
    return html.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]


def sees(people, key, item, role=None):
    """(in list, detail status, detail shows snapshot)"""
    with client(people, key, role) as c:
        listed = f"/preqc/validator/{item.id}" in validator_list(c)
        r = c.get(f"/preqc/validator/{item.id}")
    return listed, r.status_code, 'id="preqc-validation"' in r.text


def stored(db, vid):
    db.expire_all()
    row = db.get(PreqcValidation, vid)
    return row.item_id, row.payload


def test_late_case_matches_at_read_time_without_writes(db, people, payload):
    p, t = payload
    assert send(p, t).status_code == 201
    item = case(db, people)
    assert sees(people, "mgr", item) == (False, 404, False)
    assert sees(people, "mgr2", item)[1] == 404
    with TestClient(app):                                   # startup: no backfill
        pass
    assert stored(db, p["validation_id"]) == (None, p)      # nothing written by reads or startup


@pytest.mark.parametrize("item_first", [True, False])
def test_two_independent_transactions(db, people, payload, item_first):
    p, t = payload
    token_id = db.scalar(select(PreqcApiToken.id))
    s_item, s_val = SessionLocal(), SessionLocal()
    try:
        s_item.add(bare_case(people, "synthetic-tx"))
        if item_first:
            s_item.commit()
            assert receive(s_val, copy.deepcopy(p), p["validation_id"], token_id) is False
        else:
            # validation commits while the case is still uncommitted in another session
            assert receive(s_val, copy.deepcopy(p), p["validation_id"], token_id) is False
            s_item.commit()
    finally:
        s_item.close(); s_val.close()
    item = db.scalar(select(QcItem).where(QcItem.protocol_number == LATE))
    assert stored(db, p["validation_id"])[0] == (item.id if item_first else None)
    assert sees(people, "mgr", item) == (False, 404, False)


def test_concurrent_duplicate_protocol_hidden_from_both_managers(db, people, payload):
    p, t = payload
    a, b = SessionLocal(), SessionLocal()
    try:
        a.add(bare_case(people, "synthetic-a", "mgr")); a.commit()
        token_id = db.scalar(select(PreqcApiToken.id))
        with SessionLocal() as s:                           # arrives while A is still unique → stored link to A
            assert receive(s, copy.deepcopy(p), p["validation_id"], token_id) is False
        b.add(bare_case(people, "synthetic-b", "mgr2")); b.commit()
    finally:
        a.close(); b.close()
    first, second = db.scalars(select(QcItem).where(QcItem.protocol_number == LATE).order_by(QcItem.id)).all()
    assert stored(db, p["validation_id"])[0] == first.id   # stale link kept, but not trusted
    for key, item in (("mgr", first), ("mgr2", second), ("sv", first)):
        listed, status, _ = sees(people, key, item)
        assert not listed and status == 404
        with client(people, key) as c:
            assert LATE not in validator_list(c)
    with client(people, "admin", D.ADMIN) as c:
        assert f'/preqc/received/{p["validation_id"]}' in validator_list(c)
        assert c.get(f'/preqc/received/{p["validation_id"]}').status_code == 200


def test_unique_number_window_is_documented_limitation(db, people, payload):
    """A unique protocol number proves nothing: without a trusted surveyor ref the case's manager does not see it."""
    p, t = payload
    a = case(db, people, cad="synthetic-a", manager="mgr")
    assert send(p, t).status_code == 201
    assert sees(people, "mgr", a) == (False, 404, False)
    b = case(db, people, cad="synthetic-b", manager="mgr2", surveyor="other")
    assert sees(people, "mgr", a)[1] == 404 and sees(people, "mgr2", b)[1] == 404


def test_unmatched_and_prefix_hidden(db, people, payload):
    p, t = payload
    assert send(p, t).status_code == 201
    other = case(db, people, protocol=LATE + "0", cad="synthetic-prefix")
    listed, status, shown = sees(people, "mgr", other)
    assert not listed and status == 404 and not shown
    with client(people, "mgr") as c:
        assert LATE not in validator_list(c)


def test_stale_stored_link_is_not_trusted(db, people, payload):
    p, t = payload
    old = case(db, people, cad="synthetic-old")
    assert send(p, t).status_code == 201
    assert stored(db, p["validation_id"])[0] == old.id
    old.protocol_number = "7100009"; db.commit()           # stored link now points at a different protocol
    assert sees(people, "mgr", old) == (False, 404, False)
    new = case(db, people, cad="synthetic-new", manager="mgr2", surveyor="other")
    assert sees(people, "mgr2", new) == (False, 404, False)
    assert sees(people, "mgr", new)[1] == 404


@pytest.mark.usefixtures("preqc_kept_history")
def test_history_lists_all_snapshots_for_matched_case(db, people, payload):
    p, t = payload
    assert send(p, t).status_code == 201
    q = copy.deepcopy(p); q["validation_id"] = "pqv1-" + "e" * 40
    q["checked_at"] = "2026-11-04T00:00:00Z"; q["result"]["score"] = 99
    item = case(db, people)
    assert send(q, t).status_code == 201
    db.execute(update(PreqcValidation).values(item_id=None)); db.commit()   # old NULL rows: shown by read rule only
    with client(people, "admin", D.ADMIN) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
        listing = validator_list(c)
    assert "99/100" in html and "40/100" in html and html.index("99/100") < html.index("40/100")
    assert "99/100" in listing and "40/100" not in listing                  # list shows latest only


@pytest.mark.parametrize("role,key,allowed", [
    ("surveyor", "sv", False), ("surveyor", "other", False), ("field_manager", "mgr", False),
    ("field_manager", "mgr2", False), ("qc_operator", "op", False), ("qc_manager", "qcm", False),
    ("admin", "admin", True),
])
def test_late_case_role_access(db, people, payload, role, key, allowed):
    p, t = payload
    assert send(p, t).status_code == 201
    item = case(db, people)
    with client(people, key, role) as c:
        r = c.get(f"/preqc/validator/{item.id}")
    if allowed:
        assert r.status_code == 200 and 'id="preqc-validation"' in r.text
    else:
        assert r.status_code in (403, 404) and 'id="preqc-validation"' not in r.text
