# -*- coding: utf-8 -*-
"""QC ოპერატორის „ბოლო შენიშვნები“: ბოლო 5 ყველა თარიღიდან — საკუთარი უარყოფითი / რეკომენდაცია, უახლესი პირველი,
≤5 განსხვავებული ტექსტი, ტექსტი + სტატუსი; სხვისი, წინა დღის და მიუწვდომელი ოქმის ჩანაწერი არა; სხვა როლებს რუკა რჩება.
დრო ინახება სერვერის ლოკალურ naive დროში — ტესტები ნებისმიერი ზონის მანქანაზე ერთნაირად მუშაობს. სინთეტიკური მონაცემი."""
import datetime as dt
import re

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcEvent
from app.security import Ctx
from app.services import qc_notes
from conftest import make_item

SAME = {"origin": "http://testserver"}
TB = qc_notes.TBILISI


def local(t):
    """თბილისის დრო (aware) → სერვერის ლოკალური naive (ისე, როგორც `qc_events.at` ინახება)."""
    return t.astimezone().replace(tzinfo=None)


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def sent(db, item, user, verdict, text, at, role=D.QC_OPERATOR):
    db.add(QcEvent(item_id=item.id, actor_id=user.id, actor_role=role, action="sent", comment=text,
                   data={"verdict": verdict}, at=at, from_state=D.PENDING))
    db.commit()


def block(html):
    m = re.search(r'<section class="card recent-notes".*?</section>', html, re.S)
    return m.group(0) if m else None


def texts(html):
    return re.findall(r'<div class="rn-text">(.*?)</div>', block(html), re.S)


def test_page_today_own_negative_and_recommendation_newest_first_max_five(db, people):
    now = local(dt.datetime.now(TB)).replace(microsecond=0)
    page_item = make_item(db, people, protocol="6300000", cad="202.51.12.40.009.000")
    items = [make_item(db, people, protocol=f"63000{n:02d}", cad=f"202.51.12.40.009.{n:03d}") for n in range(1, 10)]
    at = lambda s: now - dt.timedelta(seconds=20 - s)                            # noqa: E731 — დღევანდელი, თანმიმდევრობით
    sent(db, items[0], people["op"], D.NEGATIVE, "წინა დღის — არ ჩანს", local(dt.datetime.now(TB) - dt.timedelta(days=1)))
    sent(db, items[1], people["op"], D.POSITIVE, "დადებითი — არ ჩანს", at(1))
    sent(db, items[2], people["op"], D.CLARIFICATION, "დაზუსტება — არ ჩანს", at(2))
    sent(db, items[3], people["op"], D.RECOMMENDATION, "რეკომენდაცია ა", at(3))
    sent(db, items[4], people["op"], D.NEGATIVE, "უარყოფითი ბ\nმეორე ხაზი", at(4))
    sent(db, items[5], people["op"], D.NEGATIVE, "უარყოფითი გ", at(5))
    sent(db, items[6], people["op"], D.RECOMMENDATION, "რეკომენდაცია დ", at(6))
    sent(db, items[7], people["op"], D.NEGATIVE, "უარყოფითი გ", at(7))          # იგივე ტექსტი — ერთხელ
    sent(db, page_item, people["op"], D.NEGATIVE, "მიმდინარე ოქმზე გაგზავნილი", at(8))
    sent(db, items[0], people["op2"], D.NEGATIVE, "სხვა ოპერატორის — არ ჩანს", at(9))
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{page_item.id}").text
    assert texts(html) == ["მიმდინარე ოქმზე გაგზავნილი", "უარყოფითი გ", "რეკომენდაცია დ", "უარყოფითი ბ\nმეორე ხაზი",
                           "რეკომენდაცია ა"]
    b = block(html)
    assert b.count('data-copy="') == 5 and 'data-copy="უარყოფითი ბ\nმეორე ხაზი"' in b
    assert "უარყოფითი</span>" in b and "რეკომენდაცია</span>" in b               # სტატუსი ჩანს
    assert not re.search(r"630000\d|202\.51\.12\.40", b)                         # ოქმი / საკ. კოდი — არა
    assert "ზონა რუკაზე" not in html and html.index("recent-notes") < html.index("<h2>ისტორია</h2>")


def test_last_five_from_all_dates_newest_first(db, people):
    # 2026-11-16: ბოლო 5 — ყველა თარიღიდან (ადრე — მხოლოდ დღევანდელი, თბილისის დრო)
    item = make_item(db, people, protocol="6300300", cad="202.51.12.40.009.300")
    ctx = Ctx(people["op"], D.QC_OPERATOR)
    for k, day in enumerate((1, 3, 5, 9, 10, 11, 12)):
        sent(db, item, people["op"], D.NEGATIVE, f"ნოემბრის {day}", local(dt.datetime(2026, 11, day, 10, k, tzinfo=TB)))
    assert [n["text"] for n in qc_notes.recent_notes(db, ctx)] == [
        "ნოემბრის 12", "ნოემბრის 11", "ნოემბრის 10", "ნოემბრის 9", "ნოემბრის 5"]


def test_repeated_events_do_not_truncate_older_distinct_notes(db, people):
    item = make_item(db, people, protocol="6300500", cad="202.51.12.40.009.500")
    now = dt.datetime(2026, 11, 16, 12)
    for k in range(5):
        db.add(QcEvent(item_id=item.id, actor_id=people["op"].id, actor_role=D.QC_OPERATOR,
                       action="sent", comment=f"older distinct {k}", data={"verdict": D.NEGATIVE},
                       at=now - dt.timedelta(days=k + 1)))
    # More than the old 60-event cap and more than one streaming batch. Equal
    # timestamps also verify that the highest event ID supplies the verdict.
    for k in range(129):
        db.add(QcEvent(item_id=item.id, actor_id=people["op"].id, actor_role=D.QC_OPERATOR,
                       action="sent", comment="  repeated note  ",
                       data={"verdict": D.RECOMMENDATION if k == 128 else D.NEGATIVE}, at=now))
    db.commit()
    notes = qc_notes.recent_notes(db, Ctx(people["op"], D.QC_OPERATOR))
    assert notes == [{"text": "repeated note", "verdict": D.RECOMMENDATION}] + [
        {"text": f"older distinct {k}", "verdict": D.NEGATIVE} for k in range(4)]


def test_empty_today_and_no_access_after_reassignment(db, people):
    page_item = make_item(db, people, protocol="6300100", cad="202.51.12.40.009.100")
    gone = make_item(db, people, protocol="6300101", cad="202.51.12.40.009.101")
    sent(db, gone, people["op"], D.NEGATIVE, "გადანაწილებულ ოქმზე", local(dt.datetime.now(TB)))
    gone.operator_id = people["op2"].id                                          # ოქმი სხვას გადაეცა
    db.commit()
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{page_item.id}").text
    assert "შენიშვნები ჯერ არ არის" in block(html) and "გადანაწილებულ ოქმზე" not in html


def test_other_roles_keep_the_zone_map_and_see_no_notes(db, people):
    item = make_item(db, people, protocol="6300200", cad="202.51.12.40.009.200")
    item.zone = "51"
    other = make_item(db, people, protocol="6300201", cad="202.51.12.40.009.201")
    db.commit()
    sent(db, other, people["op"], D.NEGATIVE, "ოპერატორის შენიშვნა", local(dt.datetime.now(TB)))
    for user, role in ((people["qcm"], D.QC_MANAGER), (people["admin"], D.ADMIN)):
        html = login(user, role).get(f"/items/{item.id}").text
        assert block(html) is None and "ზონა რუკაზე" in html and "ოპერატორის შენიშვნა" not in html


def test_insert_button_beside_copy_only_where_the_comment_field_exists(db, people):
    now = local(dt.datetime.now(TB)).replace(microsecond=0)
    open_item = make_item(db, people, protocol="6300400", cad="202.51.12.40.009.400")
    done = make_item(db, people, protocol="6300401", cad="202.51.12.40.009.401")
    done.state = D.CLOSED
    db.commit()
    sent(db, done, people["op"], D.NEGATIVE, "ხარვეზი\nმეორე ხაზი", now)
    c = login(people["op"], D.QC_OPERATOR)
    html = c.get(f"/items/{open_item.id}").text
    b = block(html)
    assert 'id="qc_comment"' in html
    assert re.search(r'data-insert="ხარვეზი\nმეორე ხაზი" data-insert-into="#qc_comment" aria-label="კომენტარში ჩასმა" '
                     r'title="კომენტარში ჩასმა"', b)
    assert 'aria-label="კოპირება" title="კოპირება"' in b and 'data-copy="ხარვეზი\nმეორე ხაზი"' in b   # კოპირება უცვლელი
    assert b.index("data-insert=") < b.index("data-copy=")                     # copy-ის შეტყობინება copy-ს მოსდევს
    closed = c.get(f"/items/{done.id}").text                                   # ველი არ არის → ჩასმის ღილაკიც არა
    assert ('id="qc_comment"' in closed) == ("data-insert=" in block(closed))
