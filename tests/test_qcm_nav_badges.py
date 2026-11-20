# -*- coding: utf-8 -*-
"""QC მენეჯერის მენიუს მრიცხველები: „არ დათანხმებულები“ და „სტატუსის მოთხოვნები“. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from app.models import VerdictRequest
from conftest import make_item
from test_preqc_access import login


def badges(html):
    """{nav key href: number} — მხოლოდ გვერდითა მენიუდან."""
    nav = html.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]
    return dict(re.findall(r'<a href="([^"]+)" class="nav-item[^>]*>.*?<span class="cnt hot"[^>]*>(\d+)</span></a>', nav))


def add(db, people, disputes=0, requests=0, closed_requests=0, start=0):
    for n in range(max(disputes, requests, closed_requests)):
        it = make_item(db, people, protocol=f"7700{start + n:03d}")
        if n < disputes:
            it.state = D.AWAITING_QCM
        if n < requests:
            db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, to_verdict="positive", status="pending"))
        if n < closed_requests:
            db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, to_verdict="positive", status="rejected"))
    db.commit()


def qcm_page(people, url="/"):
    with login(people["qcm"], D.QC_MANAGER) as c:
        return c.get(url).text


def test_zero_shows_no_badge(db, people):
    add(db, people, closed_requests=2)                       # decided requests are not counted
    assert badges(qcm_page(people)) == {}


def test_one_and_several_match_the_pages(db, people):
    add(db, people, disputes=1, requests=1)
    assert badges(qcm_page(people)) == {"/qc/disagreements": "1", "/qc/requests": "1"}
    add(db, people, disputes=3, requests=2, start=10)                # 1 + 3 disputes, 1 + 2 requests (new protocol numbers)
    b = badges(qcm_page(people, "/qc/requests"))             # refreshed on any page load, active page included
    assert b == {"/qc/disagreements": "4", "/qc/requests": "3"}


def test_other_roles_get_no_badges(db, people):
    add(db, people, disputes=2, requests=2)
    # ადმინი — „სტატუსის მოთხოვნების“ მრიცხველი 2026-11-18-დან აქვს (templating.request_counts); ოპერატორს — მხოლოდ
    # „ხელახლა გასავლელი“ (2026-11-20), აქ არ არის
    for who, role in (("op", D.QC_OPERATOR), ("coord", D.COORDINATOR), ("mgr", D.FIELD_MANAGER),
                      ("sv", D.SURVEYOR)):
        with login(people[who], role) as c:
            assert 'class="cnt hot"' not in c.get("/").text.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0], who
