# -*- coding: utf-8 -*-
"""Pre-QC-ის სექციიდან (/preqc) წაშლა: ერთი, მონიშნული, გაფილტრული, სრული სია. ფორმები თავად გვერდიდან იკითხება —
იგზავნება ზუსტად ის, რასაც ბრაუზერი გაგზავნიდა. წაშლა არსებულ ნაკადს იყენებს. მხოლოდ გამოგონილი მონაცემი."""
import copy
import datetime as dt
import html
import re
from html.parser import HTMLParser

import pytest
from sqlalchemy import insert, select

from app import domain as D
from app.models import AuditLog, PreqcValidation, QcEvent
from app.services import preqc_delete as X
from test_preqc_access import login
from test_preqc_replace_delete import (BASE, H, P1, P2, P3, T1, T2, add_map, check, extras, post, qc_snapshot, send,  # noqa: F401
                                       stored, token, vid)

pytestmark = pytest.mark.usefixtures("preqc_case_refs")


class Page(HTMLParser):
    """ფორმები, მათი ველები (form="…" ატრიბუტითაც) და ღილაკები."""
    def __init__(self, text):
        super().__init__()
        self.forms, self.fields, self.buttons, self._form, self._button = {}, [], [], None, None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = a.get("id") or a.get("action")
            self.forms[self._form] = a
        elif tag == "input":
            self.fields.append(dict(a, form=a.get("form") or self._form))
        elif tag == "button":
            self._button = dict(a, form=a.get("form") or self._form, text="")
            self.buttons.append(self._button)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "button":
            self._button = None

    def handle_data(self, data):
        if self._button is not None:
            self._button["text"] += data

    def button(self, text, value=None):
        hit = [b for b in self.buttons if text in b["text"] and (value is None or b.get("value") == value)]
        return hit[0] if hit else None

    def payload(self, button, ticked=()):
        out = {}
        for f in self.fields:
            if f["form"] == button["form"] and (f.get("type") == "hidden" or f.get("value") in ticked):
                out.setdefault(f["name"], []).append(f["value"])
        if button.get("name"):
            out.setdefault(button["name"], []).append(button["value"])
        return out


def press(c, url, text, value=None, ticked=()):
    """ღილაკი სექციაში → დადასტურების გვერდი."""
    page = Page(c.get(url).text)
    b = page.button(text, value)
    assert b, text
    assert page.forms[b["form"]] == {"method": "post", "action": BASE + "/confirm", "id": b["form"]}
    return c.post(BASE + "/confirm", data=page.payload(b, ticked), headers=H, follow_redirects=False)


def accept(c, r, typed=""):
    page = Page(r.text)
    data = page.payload(page.button("საბოლოოდ წაშლა"))
    return c.post(BASE + "/delete", data=dict(data, typed=typed), headers=H, follow_redirects=False)


def numbers(r):
    """დადასტურების გვერდი → (ოქმი, შენახული შემოწმება)."""
    return tuple(int(re.search(rf"<dt>{k}</dt><dd>(?:<b>)?(\d+)", r.text).group(1)) for k in ("ოქმი", "შენახული შემოწმება"))


@pytest.fixture
def three(db, people, token):  # noqa: F811
    for n, number in enumerate((P1, P2, P3), 1):
        send(token, number, n)
    return login(people["admin"], D.ADMIN)


def test_one_protocol_is_deleted_by_its_own_button_even_when_others_are_ticked(db, three):
    r = press(three, "/preqc", "წაშლა…", value=P2, ticked=(P1, P3))
    assert r.status_code == 200 and numbers(r) == (1, 1) and f"ოქმის {P2} Pre-QC" in r.text
    assert len(stored(db)) == 3                                                     # ჯერ მხოლოდ ნაჩვენებია
    done = accept(three, r)
    assert done.status_code == 303 and done.headers["location"].startswith("/preqc?ok=")
    assert stored(db) == [vid(1), vid(3)]
    assert "საბოლოოდ წაიშალა: 1 ოქმი" in three.get(done.headers["location"]).text


def test_only_the_ticked_protocols_are_deleted_and_the_filter_is_kept(db, three):
    r = press(three, "/preqc?v_protocol=0", "მონიშნულის წაშლა", ticked=(P1, P3))
    assert numbers(r) == (2, 2) and "<b>მონიშნული</b> ოქმები" in r.text and 'href="/preqc?v_protocol=0"' in r.text
    wrong = accept(three, r, "წაშლა 3")
    assert wrong.status_code == 422 and len(stored(db)) == 3
    done = accept(three, wrong, "წაშლა 2")                                          # შეცდომის გვერდიც იმავე სიას ინახავს
    assert done.headers["location"].startswith("/preqc?v_protocol=0&ok=") and stored(db) == [vid(2)]


def test_nothing_ticked_deletes_nothing(db, three):
    r = press(three, "/preqc", "მონიშნულის წაშლა")
    assert r.status_code == 303 and r.headers["location"].startswith("/preqc?err=") and len(stored(db)) == 3


def many(db, token, n=33):  # noqa: F811
    """ორი გვერდი (30 ოქმი თითოზე): P-ები სტატუსით, კოდით და დღით განსხვავდება."""
    send(token, P1, 1)
    row = db.get(PreqcValidation, vid(1))
    for i in range(2, n + 1):
        p = copy.deepcopy(row.payload)
        p["validation_id"], p["protocol"]["protocol_number"] = vid(i), str(6500000 + i)
        if i % 11 == 0:
            p["findings"] = [dict(p["findings"][0], code="ZZ_ONLY", official_code="ZZ-99")] if p["findings"] else p["findings"]
        at = row.checked_at + dt.timedelta(days=1 if i % 3 == 0 else 0)
        p["checked_at"] = (at + dt.timedelta(hours=4)).isoformat() + "+04:00"
        db.add(PreqcValidation(validation_id=vid(i), item_id=None, token_id=row.token_id, checked_at=at, payload=p,
                               payload_digest=format(i, "064x")))
    db.commit()


def test_filtered_deletion_removes_exactly_what_the_filter_finds_on_every_page(db, people, token):  # noqa: F811
    many(db, token)
    c = login(people["admin"], D.ADMIN)
    for query, rule in (("v_code=zz-99", lambda i: i % 11 == 0), ("v_day=2026-11-17", lambda i: i % 3 == 0),
                        ("v_protocol=65", lambda i: i > 1)):
        before = stored(db)
        hit = [v for v in before if rule(int(v[5:], 16))]
        page = c.get("/preqc?" + query).text
        assert f"გაფილტრულის წაშლა ({len(hit)} ოქმი)" in page and f"სრული სიის წაშლა ({len(before)} ოქმი)" in page
        r = press(c, "/preqc?" + query, "გაფილტრულის წაშლა")
        assert numbers(r) == (len(hit), len(hit)) and "<b>გაფილტრული</b>" in r.text
        assert accept(c, r, f"წაშლა {len(hit)}").status_code == 303
        assert stored(db) == [v for v in before if v not in hit], query
    assert stored(db) == [vid(1)]


def test_status_filter_deletes_the_same_protocols_the_list_shows(db, three):
    page = three.get("/preqc?v_status=pass").text
    shown = sorted(set(re.findall(r'form="vd-selected" aria-label="ოქმის (\d+)', page)))
    key = "pass" if shown else next(k for k in ("fail", "warn", "review") if 'form="vd-filter"' in three.get(f"/preqc?v_status={k}").text)
    shown = sorted(set(re.findall(r'aria-label="ოქმის (\d+) მონიშვნა', three.get(f"/preqc?v_status={key}").text)))
    r = press(three, f"/preqc?v_status={key}", "გაფილტრულის წაშლა")
    assert numbers(r)[0] == len(shown) and all(n in r.text for n in shown) and "სტატუსი „" in r.text


def test_full_list_is_deleted_whatever_the_filter_is(db, three):
    r = press(three, f"/preqc?v_protocol={P1}", "სრული სიის წაშლა")
    assert numbers(r) == (3, 3) and "წაიშალოს ყველა Pre-QC შედეგი?" in r.text and "ფილტრების მიუხედავად" in r.text
    assert accept(three, r, "წაშლა 3").status_code == 303 and stored(db) == []
    modes = db.scalars(select(AuditLog).where(AuditLog.action == X.AUDIT_ACTION)).all()
    assert [m.detail["mode"] for m in modes] == ["all"]
    page = three.get("/preqc").text
    assert "Validator-ის მიღებული შედეგი ჯერ არ არის" in page and "წაშლა…" not in page


def test_older_stored_checks_are_counted_before_the_confirmation(db, people, token):  # noqa: F811
    send(token, P1, 1, T2)
    row = db.get(PreqcValidation, vid(1))
    db.add(PreqcValidation(validation_id=vid(2), item_id=None, token_id=row.token_id, checked_at=row.checked_at - dt.timedelta(days=1),
                           payload=dict(copy.deepcopy(row.payload), validation_id=vid(2)), payload_digest=format(2, "064x")))
    db.commit()
    r = press(login(people["admin"], D.ADMIN), "/preqc", "წაშლა…", value=P1)
    assert numbers(r) == (1, 2)


@pytest.mark.parametrize("bad", [{"v_status": "zzz"}, {"v_day": "x"}, {"v_day": "2026-13-01"}, {"v_code": "  "}, {},
                                 {"v_protocol": "61", "v_day": "x"}])
def test_a_broken_or_empty_filter_never_means_everything(db, three, bad):
    assert Page(three.get("/preqc", params=bad).text).button("გაფილტრულის წაშლა") is None
    form = dict(bad, mode="section", back="preqc")
    r = three.post(BASE + "/confirm", data=form, headers=H, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/preqc?")
    everything = Page(press(three, "/preqc", "სრული სიის წაშლა").text)
    stolen = everything.payload(everything.button("საბოლოოდ წაშლა"))["token"]
    three.post(BASE + "/delete", data=dict(form, token=stolen, typed="წაშლა 3"), headers=H, follow_redirects=False)
    assert len(stored(db)) == 3


def test_a_change_after_the_confirmation_voids_a_filtered_deletion(db, people, token, three, extras):  # noqa: F811
    r = press(three, "/preqc?v_protocol=61", "გაფილტრულის წაშლა")
    send(token, "6100009", 9)                                                       # ფილტრში ახალი ოქმი მოხვდა
    late = accept(three, r, "წაშლა 2")
    assert late.status_code in (409, 422) and len(stored(db)) == 4
    r = press(three, "/preqc?v_protocol=61", "გაფილტრულის წაშლა")
    add_map(db, people, token, vid(1))                                              # რაოდენობა იგივეა, შინაარსი — არა
    late = accept(three, r, "წაშლა 3")
    assert late.status_code == 409 and X.CHANGED in html.unescape(late.text) and len(stored(db)) == 4
    assert accept(three, late, "წაშლა 3").status_code == 303 and stored(db) == [vid(3)]


@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER),
                                      ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)])
def test_other_roles_neither_see_nor_can_use_the_deletion(db, people, three, who, role):
    c = login(people[who], role)
    page = c.get("/preqc")
    assert page.status_code in (200, 403)
    for mark in ("preqc-results", "წაშლა…", "vd-", "მონიშვნა"):
        assert mark not in page.text, mark
    if page.status_code == 200:                                                     # სვეტების რაოდენობა საველე ხედში იგივეა
        assert 'colspan="5"' in page.text
    for form in ({"mode": "section", "back": "preqc", "v_protocol": "61"}, {"mode": "filter", "back": "preqc"}, {"n": P1, "back": "preqc"}):
        assert c.post(BASE + "/confirm", data=form, headers=H).status_code == 403
        assert c.post(BASE + "/delete", data=form, headers=H).status_code == 403
    assert len(stored(db)) == 3


def test_admin_gets_one_delete_button_and_one_checkbox_per_protocol(three):
    visible = three.get("/preqc").text
    assert visible.count('form="vd-one"') == 3 and visible.count('form="vd-selected"') == 4       # 3 მონიშვნა + ღილაკი


def test_return_address_is_never_taken_from_the_request(db, three):
    for back in ("https://evil.example.com", "//evil.example.com", "/admin", ""):
        r = three.post(BASE + "/confirm", data={"n": P1, "back": back}, headers=H)
        assert r.status_code == 200 and "evil" not in r.text and f'href="{BASE}"' in r.text
        assert 'name="back"' not in r.text
    r = three.post(BASE + "/confirm", data={"n": P1, "back": "preqc", "v_protocol": '"><script>x'}, headers=H)
    assert "<script>x" not in r.text
    assert three.post(BASE + "/confirm", data={"n": P1, "back": "preqc"}, headers={"origin": "https://evil.example.com"}).status_code == 403


def test_message_is_shown_once_and_does_not_follow_the_pager(db, people, token):  # noqa: F811
    many(db, token)
    page = login(people["admin"], D.ADMIN).get("/preqc?ok=synthetic-message").text
    assert page.count("synthetic-message") == 1 and "v_page=2" in page


def test_real_qc_is_untouched(db, people, item, token, extras):  # noqa: F811
    db.execute(insert(QcEvent).values(item_id=item.id, action="comment", comment="სინთეტიკური", at=dt.datetime(2026, 11, 1)))
    db.commit()
    for n, number in enumerate((item.protocol_number, "6300001", P2, P3), 1):
        send(token, number, n)
    c, before = login(people["admin"], D.ADMIN), qc_snapshot(db)
    assert before["qc_items"] and before["qc_events"]
    accept(c, press(c, "/preqc", "წაშლა…", value=item.protocol_number))
    accept(c, press(c, "/preqc?v_protocol=6300001", "გაფილტრულის წაშლა"))
    accept(c, press(c, "/preqc", "სრული სიის წაშლა"), "წაშლა 2")
    assert stored(db) == [] and qc_snapshot(db) == before
    assert post(token, check("6300001", 2, T1)).status_code == 409                         # წაშლილი აღარ ბრუნდება — #64-ის დაცვა
