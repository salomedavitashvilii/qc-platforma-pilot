# -*- coding: utf-8 -*-
"""T-053-SLOW A: GET /deputies — SQL-ის რაოდენობა მომხმარებლების რაოდენობაზე არ უნდა იყოს დამოკიდებული (N+1).
Production-ზე: sql=828, 2.7–3.8 წმ. მონაცემი გამოგონილია."""
import re

from app import domain as D
from tests.conftest import make_user
from tests.test_deputies import assign, teams  # noqa: F401 — autouse: საველე გუნდები
from tests.test_workflow_2026_11 import login


def _sql(client):
    r = client.get("/deputies")
    assert r.status_code == 200
    return int(re.search(r'sql;desc="(\d+)"', r.headers["Server-Timing"]).group(1))


def test_deputies_page_sql_does_not_grow_with_users(db, people):
    assign(db, people, D.FIELD_MANAGER, "mgr", "sv")
    admin = login(people["admin"], D.ADMIN)
    before = _sql(admin)
    for i in range(60):
        make_user(db, f"ტესტი მომხმარებელი {i}", D.SURVEYOR if i % 2 else D.QC_OPERATOR)
    db.commit()
    after = _sql(admin)
    assert after - before <= 2, (before, after)
    assert after < 40, after


def test_field_manager_page_sql_does_not_grow_with_users(db, people):
    mgr = login(people["mgr"], D.FIELD_MANAGER)
    before = _sql(mgr)
    for i in range(40):
        make_user(db, f"ტესტი ამზომველი {i}", D.SURVEYOR)
    db.commit()
    assert _sql(mgr) - before <= 2
