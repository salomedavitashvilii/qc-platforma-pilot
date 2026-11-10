# -*- coding: utf-8 -*-
"""QC ოპერატორის „ბოლო შენიშვნები“: მხოლოდ საკუთარი უარყოფითი / რეკომენდაცია, უახლესი პირველი, ≤5, ტექსტი + სტატუსი,
სხვისი და მიუწვდომელი ოქმის ჩანაწერი არა; სხვა როლებს ძველი რუკა რჩება. სინთეტიკური მონაცემი."""
import datetime as dt
import re

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcEvent
from conftest import make_item

SAME = {"origin": "http://testserver"}
T0 = dt.datetime(2026, 11, 1, 9, 0)


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def sent(db, item, user, verdict, text, minutes, role=D.QC_OPERATOR):
    db.add(QcEvent(item_id=item.id, actor_id=user.id, actor_role=role, action="sent", comment=text,
                   data={"verdict": verdict}, at=T0 + dt.timedelta(minutes=minutes), from_state=D.PENDING))
    db.commit()


def block(html):
    m = re.search(r'<section class="card recent-notes".*?</section>', html, re.S)
    return m.group(0) if m else None


def texts(html):
    return re.findall(r'<div class="rn-text">(.*?)</div>', block(html), re.S)


def test_own_negative_and_recommendation_newest_first_max_five(db, people):
    page_item = make_item(db, people, protocol="6300000", cad="202.51.12.40.009.000")
    items = [make_item(db, people, protocol=f"63000{n:02d}", cad=f"202.51.12.40.009.{n:03d}") for n in range(1, 10)]
    sent(db, items[0], people["op"], D.NEGATIVE, "ძველი უარყოფითი", 1)
    sent(db, items[1], people["op"], D.POSITIVE, "დადებითი — არ ჩანს", 2)
    sent(db, items[2], people["op"], D.CLARIFICATION, "დაზუსტება — არ ჩანს", 3)
    sent(db, items[3], people["op"], D.RECOMMENDATION, "რეკომენდაცია ა", 4)
    sent(db, items[4], people["op"], D.NEGATIVE, "უარყოფითი ბ\nმეორე ხაზი", 5)
    sent(db, items[5], people["op"], D.NEGATIVE, "უარყოფითი გ", 6)
    sent(db, items[6], people["op"], D.RECOMMENDATION, "რეკომენდაცია დ", 7)
    sent(db, items[7], people["op"], D.NEGATIVE, "უარყოფითი გ", 8)                # იგივე ტექსტი — ერთხელ
    sent(db, items[8], people["op"], D.NEGATIVE, "უახლესი", 9)
    sent(db, page_item, people["op"], D.NEGATIVE, "ამ ოქმის საკუთარი — არ ჩანს", 10)
    sent(db, items[0], people["op2"], D.NEGATIVE, "სხვა ოპერატორის — არ ჩანს", 11)
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{page_item.id}").text
    assert texts(html) == ["უახლესი", "უარყოფითი გ", "რეკომენდაცია დ", "უარყოფითი ბ\nმეორე ხაზი", "რეკომენდაცია ა"]
    b = block(html)
    assert b.count('data-copy="') == 5 and 'data-copy="უარყოფითი ბ\nმეორე ხაზი"' in b
    assert "უარყოფითი</span>" in b and "რეკომენდაცია</span>" in b               # სტატუსი ჩანს
    assert not re.search(r"630000\d|202\.51\.12\.40", b)                         # ოქმი / საკ. კოდი — არა
    assert "ზონა რუკაზე" not in html and html.index("recent-notes") < html.index("<h2>ისტორია</h2>")


def test_empty_state_and_no_access_after_reassignment(db, people):
    page_item = make_item(db, people, protocol="6300100", cad="202.51.12.40.009.100")
    gone = make_item(db, people, protocol="6300101", cad="202.51.12.40.009.101")
    sent(db, gone, people["op"], D.NEGATIVE, "გადანაწილებულ ოქმზე", 1)
    gone.operator_id = people["op2"].id                                          # ოქმი სხვას გადაეცა
    db.commit()
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{page_item.id}").text
    assert "ბოლო შენიშვნები ჯერ არ არის" in block(html) and "გადანაწილებულ ოქმზე" not in html


def test_other_roles_keep_the_zone_map_and_see_no_notes(db, people):
    item = make_item(db, people, protocol="6300200", cad="202.51.12.40.009.200")
    item.zone = "51"
    other = make_item(db, people, protocol="6300201", cad="202.51.12.40.009.201")
    db.commit()
    sent(db, other, people["op"], D.NEGATIVE, "ოპერატორის შენიშვნა", 1)
    for user, role in ((people["qcm"], D.QC_MANAGER), (people["admin"], D.ADMIN)):
        html = login(user, role).get(f"/items/{item.id}").text
        assert block(html) is None and "ზონა რუკაზე" in html and "ოპერატორის შენიშვნა" not in html
