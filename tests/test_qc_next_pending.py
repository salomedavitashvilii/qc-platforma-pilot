# -*- coding: utf-8 -*-
"""QC ოპერატორი: „შემდეგი ოქმი“ — შემდეგი გაუვლელი (2026-11-16). შენახული (review_saved) ოქმი გამოიტოვება, ციკლი არ
იქმნება, სხვისი ოქმი არ მოდის, ბოლოს — „აღარ დარჩა“. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from app import domain as D
from app.routes.qc import next_pending
from app.security import Ctx
from app.workflow import apply
from conftest import make_item
from test_preqc_access import login

SAME = {"origin": "http://testserver"}


def queue(db, people, n=3):
    items = [make_item(db, people, protocol=f"64000{k:02d}", cad=f"202.51.12.40.010.{k:03d}") for k in range(n)]
    for k, it in enumerate(items):                                   # რიგი = განაწილების თანმიმდევრობა
        it.assigned_at = dt.datetime(2026, 11, 16, 9, k)
    db.commit()
    return items


def save(db, it, user):
    apply(db, it, user, D.QC_OPERATOR, "save_review", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "დრაფტი"})
    db.commit()


def test_saved_protocols_are_skipped_and_never_cycle(db, people):
    a, b, c = queue(db, people)
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_pending(db, ctx) == a.id
    save(db, a, people["op"])
    assert next_pending(db, ctx, a.id) == b.id
    save(db, b, people["op"])
    assert next_pending(db, ctx, b.id) == c.id                       # ადრე: b → a → b ... (შენახულებს შორის ციკლი)
    save(db, c, people["op"])
    assert next_pending(db, ctx, c.id) is None and next_pending(db, ctx) is None
    assert {x.state for x in (a, b, c)} == {D.PENDING}                # შენახული ოქმი სიაში „გასავლელში“ რჩება


def test_sent_protocol_is_skipped_too(db, people):
    a, b = queue(db, people, 2)
    apply(db, a, people["op"], D.QC_OPERATOR, "send", {"version": a.version, "verdict": D.POSITIVE})
    db.commit()
    assert next_pending(db, Ctx(people["op"], D.QC_OPERATOR)) == b.id


def test_other_operators_items_never_come(db, people):
    a, b = queue(db, people, 2)
    a.operator_id = people["op2"].id
    db.commit()
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    assert next_pending(db, ctx) == b.id and next_pending(db, ctx, b.id) is None


def test_save_with_go_next_opens_the_next_unprocessed(db, people):
    a, b, c = queue(db, people)
    save(db, a, people["op"])
    with login(people["op"], D.QC_OPERATOR) as client:
        r = client.post(f"/items/{b.id}/action", headers=SAME, follow_redirects=False,
                        data={"action": "save_review", "version": b.version, "verdict": D.NEGATIVE, "qc_comment": "x",
                              "go_next": "1", "back": "/qc?tab=todo"})
        assert r.status_code == 303 and f"/items/{c.id}?" in r.headers["location"]        # a (შენახული) — არა
        r = client.get("/qc/next", follow_redirects=False)
        assert f"/items/{c.id}?" in r.headers["location"]
        save(db, c, people["op"])
        r = client.get("/qc/next", follow_redirects=False)
        assert r.headers["location"].startswith("/qc?tab=todo")                              # აღარ დარჩა — ციკლის გარეშე
