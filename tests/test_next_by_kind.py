# -*- coding: utf-8 -*-
"""„შემდეგი ოქმი“ მიმართულების მიხედვით (2026-11-17): სისტემურ განყოფილებაში — მხოლოდ სისტემური, სპორადულში — მხოლოდ
სპორადული; kind=all / მის გარეშე — მიმდინარე ოქმის მიმართულება. სიის ფილტრი, როლის წვდომა და რიგი — უცვლელი;
შემდეგი თუ არ არის — სწორი შეტყობინება და დაბრუნება იმავე განყოფილების სიაში. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
from urllib.parse import parse_qs, urlsplit

from app import domain as D
from app.routes.qc import next_pending, next_returned
from app.security import Ctx
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login


def _pending(db, people, k, kind, op="op"):
    it = make_item(db, people, f"68100{k:02d}", f"203.11.12.40.010.{k:03d}")
    it.kind, it.operator_id, it.assigned_at = kind, people[op].id, dt.datetime(2026, 11, 17, 9, k)
    db.commit()
    return it


def _returned(db, people, k, kind, op="op"):
    it = _pending(db, people, k, kind, op)
    it.state, it.verdict = D.AWAITING_QC, D.NEGATIVE
    it.first_sent_at = it.sent_at = dt.datetime(2026, 11, 1)
    it.field_response, it.field_responded_at = D.R_CORRECTED, dt.datetime(2026, 11, 10, 9, k)
    db.commit()
    return it


def _target(r):
    u = urlsplit(r.headers["location"])
    return u.path, parse_qs(u.query)


def _send(c, it, back):
    return c.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                  data={"action": "send", "version": it.version, "verdict": D.POSITIVE, "go_next": "1", "back": back})


def test_pending_next_stays_in_the_same_kind(db, people):
    s1 = _pending(db, people, 1, D.SYSTEMATIC)
    p1 = _pending(db, people, 2, D.SPORADIC)                    # რიგში წინაა, მაგრამ სხვა მიმართულებისაა
    s2 = _pending(db, people, 3, D.SYSTEMATIC)
    p2 = _pending(db, people, 4, D.SPORADIC)
    _pending(db, people, 0, D.SYSTEMATIC, op="op2")             # სხვისი — არასოდეს
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_pending(db, ctx, s1.id, D.SYSTEMATIC) == s2.id
    assert next_pending(db, ctx, p1.id, D.SPORADIC) == p2.id
    # kind-ის გარეშე — ოპერატორის ერთიანი რიგი (2026-11-20: სისტემური და სპორადული ერთად, „გასავლელის“ სიის რიგით)
    from sqlalchemy import select
    from app.models import QcItem
    from app.routes.qc import operator_queue_ids
    q = operator_queue_ids(db, select(QcItem).where(QcItem.operator_id == people["op"].id, QcItem.id != s1.id), ctx)
    assert next_pending(db, ctx, s1.id) == q[0]


def test_send_go_next_systematic_section(db, people):
    s1 = _pending(db, people, 1, D.SYSTEMATIC)
    _pending(db, people, 2, D.SPORADIC)
    s2 = _pending(db, people, 3, D.SYSTEMATIC)
    c = login(people["op"], D.QC_OPERATOR)
    r = _send(c, s1, "/qc?tab=todo&kind=systematic")
    path, q = _target(r)
    assert path == f"/items/{s2.id}" and q["back"] == ["/qc?tab=todo&kind=systematic"] and q["queue"] == ["1"]
    page = c.get(f"/items/{s2.id}?back=%2Fqc%3Ftab%3Dtodo%26kind%3Dsystematic&queue=1")
    assert page.status_code == 200                              # შემდეგი ოქმის ბმული — იმავე განყოფილებით


def test_send_go_next_sporadic_section_and_all_uses_current_kind(db, people):
    s1 = _pending(db, people, 1, D.SYSTEMATIC)
    p1 = _pending(db, people, 2, D.SPORADIC)
    s2 = _pending(db, people, 3, D.SYSTEMATIC)
    p2 = _pending(db, people, 4, D.SPORADIC)
    c = login(people["op"], D.QC_OPERATOR)
    path, q = _target(_send(c, p1, "/qc?tab=todo&kind=sporadic"))
    assert path == f"/items/{p2.id}" and q["back"] == ["/qc?tab=todo&kind=sporadic"]
    path, q = _target(_send(c, s1, "/qc?tab=todo&kind=all"))     # „ყველა“ → მიმდინარე ოქმის მიმართულება
    assert path == f"/items/{s2.id}" and q["back"] == ["/qc?tab=todo&kind=systematic"]


def test_no_next_in_section_returns_to_section_list(db, people):
    s1 = _pending(db, people, 1, D.SYSTEMATIC)
    _pending(db, people, 2, D.SPORADIC)                         # სხვა მიმართულება — არ იხსნება
    c = login(people["op"], D.QC_OPERATOR)
    r = _send(c, s1, "/qc?tab=todo&kind=systematic")
    assert r.status_code == 303 and urlsplit(r.headers["location"]).path == "/qc"   # back-ზე (ძველი ქცევა)
    r = c.get(f"/qc/next?after={s1.id}", follow_redirects=False)
    path, q = _target(r)
    assert path == "/qc" and q["tab"] == ["todo"] and q["kind"] == ["systematic"]
    assert "სისტემურ განყოფილებაში" in q["ok"][0]


def test_qc_next_endpoint_kind_param(db, people):
    _pending(db, people, 1, D.SYSTEMATIC)
    p1 = _pending(db, people, 2, D.SPORADIC)
    c = login(people["op"], D.QC_OPERATOR)
    path, q = _target(c.get("/qc/next?kind=sporadic", follow_redirects=False))
    assert path == f"/items/{p1.id}" and q["back"] == ["/qc?tab=todo&kind=sporadic"]


def test_returned_next_stays_in_kind_and_keeps_filters(db, people):
    a = _returned(db, people, 1, D.SYSTEMATIC)
    p = _returned(db, people, 2, D.SPORADIC)                    # რიგით შემდეგია, მაგრამ სპორადულია
    b = _returned(db, people, 3, D.SYSTEMATIC)
    _returned(db, people, 0, D.SYSTEMATIC, op="op2")            # სხვისი
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_returned(db, ctx, a.id, "/qc?tab=returned") == b.id          # kind-ის გარეშე — ოქმის მიმართულება
    assert next_returned(db, ctx, a.id, "/qc?tab=returned&kind=all") == b.id
    assert next_returned(db, ctx, p.id, "/qc?tab=returned&kind=sporadic") is None
    assert next_returned(db, ctx, a.id, f"/qc?tab=returned&kind=systematic&protocol={b.protocol_number}") == b.id
    assert next_returned(db, ctx, a.id, "/qc?tab=returned&kind=systematic&protocol=0000000") is None
    c = login(people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{p.id}/action", headers=ORIGIN, follow_redirects=False,
               data={"action": "qc_confirm", "version": p.version, "back": "/qc?tab=returned&kind=sporadic"})
    path, q = _target(r)
    assert path == "/qc" and q["kind"] == ["sporadic"] and "აღარ დარჩა" in q["ok"][0]
