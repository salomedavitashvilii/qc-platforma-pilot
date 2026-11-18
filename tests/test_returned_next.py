# -*- coding: utf-8 -*-
"""დაბრუნებულის გადამოწმება: „შესწორდა“ / „არ შესწორდა“ წარმატებით → შემდეგი დაბრუნებული ოქმი (რიგით, ფილტრით, მხოლოდ
საკუთარი, დამუშავებული — აღარ); ბოლო → სიაში; შეცდომა → იმავე ოქმზე (2026-11-17). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
from urllib.parse import parse_qs, quote, urlsplit

from app import domain as D
from app.models import QcItem
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login

LIST = "/qc?tab=returned"


def _returned(db, people, n, proto, cad, op="op", kind=D.SYSTEMATIC):
    it = make_item(db, people, proto, cad)
    it.state, it.verdict, it.kind = D.AWAITING_QC, D.NEGATIVE, kind
    it.first_sent_at = it.sent_at = dt.datetime(2026, 11, 1)
    it.field_response, it.field_responded_at = D.R_CORRECTED, dt.datetime(2026, 11, 10, 9, n)
    it.operator_id = people[op].id
    db.commit()
    return it


def _act(c, it, action, back=LIST, **extra):
    return c.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                  data={"action": action, "version": it.version, "back": back, **extra})


def _target(r):
    loc = r.headers["location"]
    return urlsplit(loc).path, parse_qs(urlsplit(loc).query)


def test_both_decisions_open_the_next_returned_item_then_back_to_list(db, people):
    a = _returned(db, people, 1, "6990001", "c1")
    b = _returned(db, people, 2, "6990002", "c2")
    c_ = _returned(db, people, 3, "6990003", "c3")
    _returned(db, people, 0, "6990009", "c9", op="op2")                     # სხვისი — არასოდეს
    cl = login(people["op"], D.QC_OPERATOR)

    r = _act(cl, a, "qc_confirm")                                           # „შესწორდა“
    assert r.status_code == 303 and _target(r)[0] == f"/items/{b.id}"
    assert _target(r)[1]["back"] == [LIST] and "შემდეგი" in _target(r)[1]["ok"][0]
    db.expire_all()
    assert db.get(QcItem, a.id).state == D.CLOSED

    r = _act(cl, b, "qc_return", comment="ფოტო ისევ აკლია")                # „არ შესწორდა“ + შენიშვნა
    assert _target(r)[0] == f"/items/{c_.id}"
    db.expire_all()
    assert db.get(QcItem, b.id).state == D.AWAITING_FIELD and db.get(QcItem, b.id).returned_comment == "ფოტო ისევ აკლია"

    r = _act(cl, c_, "qc_confirm")                                          # ბოლო → სიაში (a, b — დამუშავებულია)
    path, q = _target(r)
    assert path == "/qc" and q["tab"] == ["returned"] and "აღარ დარჩა" in q["ok"][0]


def test_validation_error_stays_on_the_item(db, people):
    a = _returned(db, people, 1, "6990101", "c1")
    _returned(db, people, 2, "6990102", "c2")
    r = _act(login(people["op"], D.QC_OPERATOR), a, "qc_return", comment="")    # შენიშვნის გარეშე — შეცდომა
    path, q = _target(r)
    assert path == f"/items/{a.id}" and "err" in q
    db.expire_all()
    assert db.get(QcItem, a.id).state == D.AWAITING_QC


def test_next_respects_active_list_filters(db, people):
    a = _returned(db, people, 1, "6990201", "c1")
    _returned(db, people, 2, "6990202", "c2")                               # ფილტრს არ აკმაყოფილებს
    s = _returned(db, people, 3, "6990203", "c3", kind=D.SPORADIC)
    lst = "/qc?tab=returned&kind=sporadic"
    a.kind = D.SPORADIC
    db.commit()
    r = _act(login(people["op"], D.QC_OPERATOR), a, "qc_confirm", back=lst)
    path, q = _target(r)
    assert path == f"/items/{s.id}" and q["back"] == [lst]
    assert quote(lst, safe="") in r.headers["location"] or "kind%3Dsporadic" in r.headers["location"]


def test_opened_mid_queue_wraps_to_earlier_unprocessed_never_repeats(db, people):
    """2026-11-18: შუიდან ხელით გახსნილი → შემდეგი წინ; ბოლოს — დასაწყისიდან დარჩენილი დაუმუშავებელი (არ გამოტოვდება);
    დამუშავებული აღარ ბრუნდება; ყველა დამუშავდა → სიაში. „გამოტოვება“ — წინ, wrap-ის გარეშე (ციკლი არ იქმნება)."""
    a = _returned(db, people, 1, "6990101", "w1")
    b = _returned(db, people, 2, "6990102", "w2")
    c_ = _returned(db, people, 3, "6990103", "w3")
    cl = login(people["op"], D.QC_OPERATOR)
    skip = cl.get(f"/qc/returned/next?after={c_.id}", follow_redirects=False)            # გამოტოვება ბოლოდან
    assert not skip.headers["location"].startswith(f"/items/{a.id}")
    assert _target(_act(cl, b, "qc_confirm"))[0] == f"/items/{c_.id}"                     # შუიდან → წინ
    assert _target(_act(cl, db.get(QcItem, c_.id), "qc_confirm"))[0] == f"/items/{a.id}"  # ბოლო → წინა დაუმუშავებელი
    db.expire_all()
    path, q = _target(_act(cl, db.get(QcItem, a.id), "qc_confirm"))
    assert path == "/qc" and "აღარ დარჩა" in q["ok"][0]
    db.expire_all()
    assert {db.get(QcItem, x.id).state for x in (a, b, c_)} == {D.CLOSED}
