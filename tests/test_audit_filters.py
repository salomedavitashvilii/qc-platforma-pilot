# -*- coding: utf-8 -*-
"""Admin · აუდიტის ჟურნალის ფილტრი: სერვერზე, მთელ ისტორიაზე; დასახელებები, დეტალი, წვდომა. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import html
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl

import pytest
from sqlalchemy import func, select

from app import domain as D, templating
from app.models import AuditLog, User
from app.services import audit_view as A
from test_preqc_access import login

URL = "/admin/audit"
UTC = dt.timezone.utc


@pytest.fixture
def utc_server(monkeypatch):
    monkeypatch.setattr(templating, "LOCAL_TZ", UTC)                  # Render — UTC


def at_tbilisi(day, hour=12, minute=0):
    """თბილისის დრო → ბაზის ჩანაწერი (naive, UTC სერვერი)."""
    return dt.datetime.combine(day, dt.time(hour, minute), templating.TBILISI).astimezone(UTC).replace(tzinfo=None)


def add(db, action="login", actor=None, entity="user", entity_id=None, detail=None, ip=None, at=None):
    row = AuditLog(action=action, actor_id=actor.id if actor else None, entity=entity, entity_id=entity_id, detail=detail, ip=ip,
                   at=at or at_tbilisi(A.today()))
    db.add(row)
    db.commit()
    return row.id


def ids(page) -> list:
    return [int(x) for x in re.findall(r'id="aud-d(\d+)"', page)]


@pytest.fixture
def get(db, people, utc_server):
    c = login(people["admin"], D.ADMIN)
    db.query(AuditLog).delete()                                       # შესვლის ჩანაწერი დათვლას არ უნდა ერეოდეს
    db.commit()

    def _get(**params):                                               # _get.client — სრული URL-ისთვის
        r = c.get(URL, params=params)
        assert r.status_code == 200, r.text[:300]
        return r.text
    _get.client = c
    return _get


def test_filters_search_the_whole_history_not_the_current_page(db, people, get):
    old = [add(db, "team_created", people["admin"], "team", 7), add(db, "team_created", people["qcm"], "team", 8)]
    for n in range(130):
        add(db, "login", people["op"], "user", n + 1000)
    first = get()
    assert not set(old) & set(ids(first)) and len(ids(first)) == 50 and "სულ <b>132</b> ჩანაწერი" in first
    page = get(action="team_created")
    assert ids(page) == old[::-1]
    assert "ნაპოვნია <b>2</b> ჩანაწერი" in page and "სულ 132-დან" in page
    page = get(action="login", page=3)                                # ფილტრი გვერდებს შორის რჩება
    assert len(ids(page)) == 30 and "action=login" in page


def test_date_range_follows_the_tbilisi_day(db, people, get):
    day = dt.date(2026, 11, 20)
    before, first, last, after = (add(db, at=at_tbilisi(d, h, m)) for d, h, m in (
        (day - dt.timedelta(days=1), 23, 59), (day, 0, 0), (day, 23, 59), (day + dt.timedelta(days=1), 0, 0)))
    assert ids(get(**{"from": "2026-11-20", "to": "2026-11-20"})) == [last, first]
    assert ids(get(**{"from": "2026-11-20"})) == [after, last, first]
    assert ids(get(**{"to": "2026-11-20"})) == [last, first, before]
    assert ids(get(**{"from": "2026-11-21", "to": "2026-11-20"})) == [after, last, first]      # შებრუნებული — სწორდება


def test_quick_ranges(db, people, get):
    today = A.today()
    rows = {n: add(db, at=at_tbilisi(today - dt.timedelta(days=n))) for n in (40, 30, 29, 7, 6, 1, 0)}
    for key, days in (("today", (0,)), ("7", (0, 1, 6)), ("30", (0, 1, 6, 7, 29))):
        page = get(range=key)
        assert ids(page) == [rows[n] for n in days], key
        assert page.count('class="on" aria-current="true"') == 1
    assert ids(get(range="nonsense")) == []


def test_quick_ranges_follow_the_current_tbilisi_day_on_a_page_left_open_over_midnight(db, people, get, monkeypatch):
    """QA NO-GO #1: გვერდი დღეს გაიხსნა, დაჭერა — შუაღამის შემდეგ. ბმულში, ფორმასა და გვერდებში თარიღი არ იყინება."""
    day = dt.date(2026, 11, 20)
    monkeypatch.setattr(A, "today", lambda: day)
    old = [add(db, at=at_tbilisi(day, 1, n % 60)) for n in range(60)]
    new = add(db, at=at_tbilisi(day + dt.timedelta(days=1), 0, 5))
    page = html.unescape(get(range="today"))
    assert ids(page) == old[::-1][:50]
    quick = re.search(r'<div class="seg aud-quick".*?</div>', page, re.S).group(0)
    assert re.findall(r'data-range="([^"]*)"', quick) == ["today", "7", "30"] and "2026-" not in quick
    assert 'data-range="today"' in re.search(r"<form [^>]*>", page[page.index('id="aud-form"') - 200:]).group(0)
    nextpage = re.search(r'<a href="\?([^"]*page=2)"', page).group(1)
    assert "range=today" in nextpage and "2026-" not in nextpage

    monkeypatch.setattr(A, "today", lambda: day + dt.timedelta(days=1))                # შუაღამემ გაიარა
    links = [x for x in re.findall(r'href="\?([^"]*)"', quick)]
    assert ids(get(**dict(p.split("=", 1) for p in links[0].split("&")))) == [new]
    # „ძებნა“ იმავე ღია გვერდიდან: audit.js თარიღების ნაცვლად range-ს აგზავნის; range ძველ თარიღსაც სჯობს
    assert ids(get(**{"range": "today", "from": "2026-11-20", "to": "2026-11-20"})) == [new]
    assert ids(get(**{"range": "", "from": "2026-11-20", "to": "2026-11-20"})) == old[::-1][:50]      # ხელით არჩეული — რჩება


def test_today_is_the_tbilisi_day_not_the_server_day(monkeypatch, utc_server):
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 11, 20, 20, 30, tzinfo=UTC).astimezone(tz)        # თბილისში უკვე 21-ია, 00:30
    monkeypatch.setattr(A.dt, "datetime", Clock)
    assert A.preset_days("today") == (dt.date(2026, 11, 21),) * 2


def test_the_script_never_sends_dates_for_a_quick_range():
    js = (Path(__file__).parents[1] / "app/static/js/audit.js").read_text(encoding="utf-8")
    assert "dataset.from" not in js and "dataset.to" not in js and "new Date" not in js
    assert "e.formData.delete('from'); e.formData.delete('to');" in js and "e.formData.set('range', range);" in js


def selected(page, name):
    box = re.search(rf'<select id="af-{name}".*?</select>', page, re.S).group(0)
    return re.findall(r'<option value="([^"]*)"[^>]* selected>', box)


@pytest.mark.parametrize("zeros", ["0", "000", "0" * 20])
def test_user_id_with_leading_zeros_is_one_value_everywhere(db, people, get, zeros):
    """QA NO-GO #2: „007“ ფილტრავდა, ფორმაში კი არჩევანი იკარგებოდა."""
    uid = str(people["op"].id)
    rows = [add(db, "login", people["op"], "user", 1) for _ in range(51)]
    add(db, "login", people["qcm"], "user", 2)
    page = html.unescape(get(user=zeros + uid))
    assert ids(page) == rows[::-1][:50] and selected(page, "user") == [uid]
    assert people["op"].full_name in re.search(r'class="aud-chip-v">([^<]*)<', page).group(1)
    assert f"user={uid}&page=2" in page and f"user={zeros}{uid}" not in page
    assert page == html.unescape(get(user=uid))


def test_an_unknown_user_stays_visible_in_the_form(db, people, get):
    add(db)
    for raw, kept in (("0099999", "99999"), ("0", "0"), (str(A.INT_MAX), str(A.INT_MAX))):      # სწორი ID, ასეთი მომხმარებელი არ არის
        page = get(user=raw)
        assert ids(page) == [] and selected(page, "user") == [kept] and "ID არასწორია" not in page, raw
    assert selected(get(user="system"), "user") == ["system"] and selected(get(), "user") == []


# ── ID არასოდეს იჭრება და სხვა ID-დ არ იქცევა (QA NO-GO #3) ─────────────────────
@pytest.fixture
def two_users(db, people, get):
    """123 და 1234: მოჭრილი „…1234“ ზუსტად სხვა მომხმარებელს ემთხვეოდა. ობიექტის ID-ებიც იგივეა."""
    out = {}
    for n in (123, 1234):
        u = User(id=n, full_name=f"გამოგონილი {n}", name_key=f"gamogonili {n}", email=f"u{n}@example.com", active=True)
        db.add(u)
        db.flush()
        out[n] = add(db, "login", u, "qc_item", n)
    return out


ZEROS = (0, 1, 9, 59, 60, 61, 62, 63, 64, 96, 97, 100, 5000)          # ძველი საზღვრები: 64 და 100; 4300 — Python-ის int()


@pytest.mark.parametrize("zeros", ZEROS)
@pytest.mark.parametrize("uid", [123, 1234])
def test_a_zero_padded_user_id_of_any_length_is_the_same_user(get, two_users, uid, zeros):
    page = html.unescape(get(user="0" * zeros + str(uid)))
    assert ids(page) == [two_users[uid]] and selected(page, "user") == [str(uid)]
    assert f'aud-chip-v">გამოგონილი {uid}<' in page and "ID არასწორია" not in page
    assert "000" not in re.search(r'<div class="seg aud-quick".*?</div>', page, re.S).group(0)


@pytest.mark.parametrize("zeros", ZEROS)
@pytest.mark.parametrize("uid", [123, 1234])
def test_a_zero_padded_object_id_of_any_length_is_the_same_object(get, two_users, uid, zeros):
    assert ids(get(q="0" * zeros + str(uid))) == ids(get(q="#" + "0" * zeros + str(uid))) == [two_users[uid]]


BAD_IDS = ["x", "\xa0123", "123\u3000", "123x", "x123", "-123", "+123", "123.0", "1e2", "0x7b", "12 3", "#123", "123,1234", "%", "١٢٣", "\x00123", "123\x00",
           "12\x003", "invalid", "system1", "SYSTEM", "None", str(A.INT_MAX + 1), "1230000000000", "123" + "0" * 61, "123" + " " * 61 + "4",
           "123" + "x" * 5000, "9" * 5000, "0" * 5000 + "9" * 20]


@pytest.mark.parametrize("raw", BAD_IDS, ids=range(len(BAD_IDS)))
def test_an_invalid_user_id_finds_nobody_and_says_so(get, two_users, raw):
    check_invalid(get, "user", raw, {"action": "login"})


@pytest.mark.parametrize("name", ["q", "user", "action", "entity", "from", "to", "range"])
@pytest.mark.parametrize("raw", ["", " ", "   "])
def test_an_empty_value_is_no_filter(get, two_users, name, raw):
    page = get(**{name: raw})
    assert len(ids(page)) == 2 and 'role="alert"' not in page and "aud-chip" not in page


# ── საერთო ვალიდაცია: არავალიდური → ცარიელი შედეგი + შეტყობინება, ფილტრი რჩება (QA NO-GO #4) ─────
CHIP = {"q": "ძებნა", "user": "მომხმარებელი", "action": "მოქმედება", "entity": "ობიექტი", "from": "პერიოდი", "to": "პერიოდი",
        "range": "პერიოდი"}


class FormFields(HTMLParser):
    """რას გააგზავნის ბრაუზერი ამ ფორმიდან ცვლილების გარეშე (date / search ველი დაზიანებულ ტექსტს თავად ასუფთავებს)."""
    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.out, self.select, self.on = [], None, False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.on = self.on or a.get("id") == "aud-form"
        if not self.on:
            return
        if tag == "input":
            v = (a.get("value") or "").replace("\x00", "\ufffd")
            if a.get("type") == "search":
                v = v.replace("\r", "").replace("\n", "")
            if a.get("type") == "date" and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
                v = ""
            self.out.append((a["name"], v))
        elif tag == "select":
            self.out.append((a["name"], ""))
            self.select = a["name"]
        elif tag == "option" and "selected" in a:
            self.out[-1] = (self.select, (a.get("value") or "").replace("\x00", "\ufffd"))

    def handle_endtag(self, tag):
        if tag == "form":
            self.on = False


def chip_links(page) -> dict:
    return {name: href for href, name in re.findall(r'class="aud-chip" href="\?([^"]*)" aria-label="ფილტრის მოხსნა — ([^:]+):', page)}


def check_invalid(get, name, raw, other):
    """ერთი წესი ყველა ფილტრისთვის."""
    page = html.unescape(get(**{name: raw, **other}))
    alert = re.search(r'role="alert">([^<]*)<', page)
    assert ids(page) == [] and alert and A.MESSAGES[name] in alert.group(1), (name, raw)
    assert re.search(rf'ფილტრის მოხსნა — {CHIP[name]}: {A.INVALID_LABEL}"', page)
    other_name = next(iter(other))
    keep, drop = (parse_qsl(chip_links(page)[CHIP[n]], errors="strict") for n in (other_name, name))
    assert keep == [(name, raw)]                                       # სხვა ფილტრის მოხსნისას რჩება, უცვლელად
    assert drop == list(other.items())                                 # თავისი ნიშნით იხსნება
    sent = FormFields(html_page := get(**{name: raw, **other})).out    # „ძებნა“ ცვლილების გარეშე — ისევ არავალიდური
    again = get.client.get(URL, params=sent).text
    assert ids(again) == [] and A.MESSAGES[name] in again and html_page.count('role="alert"') == 1


# ყოველი კატეგორია, რომელიც არავალიდურია, საზღვრის მნიშვნელობებით
BROKEN = ["\x00", "\x01", "\x08", "\t", "\n", "\x0b", "\r", "\x0e", "\x1f", "\x7f", "\x80", "\x85", "\x9f", "\xad", "\u200b", "\u200e",
          "\u2028", "\u2029", "\u202e", "\u2060", "\ufeff", "\ufffd", "\ufffe", "\uffff", "\U000e0001", "\U0010ffff"]
# ველი → (სწორი მნიშვნელობა, ჩანაწერი, რომელშიც ეს მნიშვნელობა დევს)
BASE = {"action": ("login", lambda v: {"action": v}), "entity": ("qc_item", lambda v: {"entity": v}),
        "q": ("10.20.30.40", lambda v: {"ip": v}), "user": ("123", None), "from": ("2026-11-20", None), "to": ("2026-11-20", None),
        "range": ("30", None)}


@pytest.mark.parametrize("name", list(BASE))
@pytest.mark.parametrize("char", BROKEN, ids=lambda c: f"U+{ord(c):04X}")
def test_a_broken_character_never_matches_anything(db, people, get, name, char):
    """ბაზაში დევს ყველაფერი, რადაც ასეთი მნიშვნელობა ადრე შეიძლებოდა ქცეულიყო: სიმბოლოს გარეშე, ჰარით, „\ufffd“-ით და ზუსტად ის."""
    good, row = BASE[name]
    u = User(id=123, full_name="გამოგონილი", name_key="gamogonili", active=True)
    db.add(u)
    db.commit()
    bad = [char + good, good[:2] + char + good[2:], good + char]
    for v in {good, *(b.replace(char, x) for b in bad for x in ("", " ", "\ufffd", "?")), *(bad if char != "\x00" else [])}:
        if row or v == good:
            add(db, **{"action": "other", "actor": u, "entity": "thing", **(row(v) if row else {}),
                       "at": at_tbilisi(dt.date(2026, 11, 20)) if name in ("from", "to") else None})
    assert ids(get(**{name: good}))                                    # სწორი მნიშვნელობა პოულობს
    for v in bad:
        check_invalid(get, name, v, {"entity": "thing"} if name != "entity" else {"action": "other"})


@pytest.mark.parametrize("url", ["q=10.%FF20", "action=log%C3in", "entity=%E1%83", "user=%80123", "from=2026-11-2%C0", "range=%ED%A0%80"])
def test_bytes_that_are_not_utf8_are_invalid(db, people, get, url):
    add(db, "log\ufffdin", people["op"], "\ufffd", 123, ip="10.\ufffd20")
    page = get.client.get(URL + "?" + url).text
    assert ids(page) == [] and 'role="alert"' in page and A.INVALID_LABEL in page


LIMITS = [("action", "a" * 63, True), ("action", "a" * 64, True), ("action", "a" * 65, False), ("action", "a" * 5000, False),
          ("entity", "b" * 63, True), ("entity", "b" * 64, True), ("entity", "b" * 65, False),
          ("q", "გ" * 99, True), ("q", "გ" * 100, True), ("q", "გ" * 101, False), ("q", "გ " * 3000, False),
          ("q", str(A.INT_MAX), True), ("q", "#" + str(A.INT_MAX), True), ("q", str(A.INT_MAX + 1), False), ("q", "5" + "0" * 99, False),
          ("user", "0", True), ("user", str(A.INT_MAX), True), ("user", str(A.INT_MAX + 1), False),
          ("from", "2000-01-01", True), ("from", "1999-12-31", False), ("to", "2100-12-31", True), ("to", "2101-01-01", False),
          ("from", "2026-02-28", True), ("from", "2026-02-29", False), ("from", "2028-02-29", True), ("from", "20261120", False),
          ("from", "2026-W47-5", False), ("from", "2026-11-20T00:00", False), ("to", "0001-01-01", False), ("to", "9999-12-31", False),
          ("range", "today", True), ("range", "7", True), ("range", "30", True), ("range", "07", False), ("range", "31", False),
          ("range", "Today", False)]


@pytest.mark.parametrize("name,raw,ok", LIMITS, ids=lambda v: str(v)[:24].replace(" ", "_"))
def test_the_limits_of_every_filter(db, people, get, name, raw, ok):
    for cut in (raw[:63], raw[:64]):                                   # რადაც მოჭრილი იქცეოდა
        add(db, cut or "x", people["op"], cut or "x", 5)
    if ok:
        page = get(**{name: raw})
        assert 'role="alert"' not in page and A.INVALID_LABEL not in page and "aud-chip-v" in page
    else:
        check_invalid(get, name, raw, {"entity": "thing"} if name != "entity" else {"action": "other"})


def test_one_invalid_filter_empties_the_result_and_all_are_reported(db, people, get):
    add(db, "login", people["op"], "user", 5, at=at_tbilisi(dt.date(2026, 11, 20)))
    assert len(ids(get(action="login", entity="user", q="5", **{"from": "2026-11-20"}))) == 1
    assert ids(get(action="login", entity="user", q="5", **{"from": "2026-11-20", "to": "x"})) == []
    page = get(q="\x00", user="x", action="\x01", entity="\x02", **{"from": "x", "to": "y", "range": "z"})
    alert = re.search(r'role="alert">([^<]*)<', page).group(1)
    assert all(m in alert for m in A.MESSAGES.values()) and alert.count("თარიღი არასწორია") == 1
    assert page.count(f'aud-chip-v">{A.INVALID_LABEL}<') == 5


def test_a_new_value_in_the_form_replaces_the_invalid_one(db, people, get):
    """ფორმაში არავალიდურს დამალული ველი ინახავს; ხილულ ველში ჩაწერილი ახალი მნიშვნელობა მას სჯობს."""
    row = add(db, "login", people["op"], "user", 15, at=at_tbilisi(dt.date(2026, 11, 20)))
    for name, bad, new in (("q", "1\n5", "15"), ("from", "x", "2026-11-20"), ("to", "2026-13-01", "2026-11-20")):
        sent = FormFields(get(**{name: bad})).out
        k = max(n for n, (key, _) in enumerate(sent) if key == name)
        assert sent[k] == (name, "") and (name, bad) in sent
        sent[k] = (name, new)
        assert ids(get.client.get(URL, params=sent).text) == [row], name


VALID = ["ნინო", "გამოგონილი ნინო", "ნინო გამოგონილი-ტესტი", "„ბრჭყალი“", "O'Neil", "Łukasz", "ნინო_100%", "nino+1@example.com", "10.20.30.40",
         "10.20.", "2001:db8::1", "::1", "pqv1-" + "c" * 40, "15", "#15", "# 15", "0015", "  15  ", "ნინო   გამოგონილი"]


@pytest.mark.parametrize("q", VALID)
def test_valid_searches_still_work(db, people, get, q):
    people["op"].full_name, people["op"].email = "ნინო გამოგონილი-ტესტი „ბრჭყალი“ O'Neil Łukasz ნინო_100%", "nino+1@example.com"
    hits = {add(db, "login", people["op"], "user", 15, ip="10.20.30.40"),
            add(db, "login", people["op"], "preqc_f2:pqv1-" + "c" * 40, 15, ip="2001:db8::1"), add(db, "login", people["op"], "user", 15, ip="::1")}
    miss = add(db, "login", people["qcm"], "user", 16, ip="192.168.0.1")
    page = get(q=q)
    found = set(ids(page))
    assert found and found <= hits and miss not in found and 'role="alert"' not in page


def test_the_script_keeps_hand_picked_dates_and_hidden_values():
    js = (Path(__file__).parents[1] / "app/static/js/audit.js").read_text(encoding="utf-8")
    assert "getElementById('af-from')" in js and "form.elements.from" not in js        # დამალულ ველს იგივე name აქვს
    assert "if (!range) { e.formData.delete('range'); return; }" in js


def test_user_action_and_object_type(db, people, get):
    a = add(db, "user_updated", people["admin"], "user", 5)
    b = add(db, "login", people["op"], "user", people["op"].id)
    s = add(db, "login_denied", None, "user", None, {"email": "stranger@example.com"})
    f2 = add(db, "preqc_f2_view", people["admin"], "preqc_f2:pqv1-" + "a" * 40, None, {"validation_id": "pqv1-" + "a" * 40})
    tok = add(db, "preqc_token_issued", people["admin"], "preqc_token", 3)
    assert ids(get(user=people["op"].id)) == [b]
    assert ids(get(user="system")) == [s]
    assert ids(get(entity="preqc_f2")) == [f2] and ids(get(entity="preqc_token")) == [tok]
    assert ids(get(user=people["admin"].id, action="user_updated", entity="user")) == [a]
    assert ids(get(user=people["op"].id, action="user_updated")) == []
    for bad in ({"user": "x"}, {"user": "99999999999999999999"}, {"action": "no_such"}, {"entity": "%"}):
        page = get(**bad)                                             # უცნობი მნიშვნელობა „ყველად“ არ იქცევა
        assert ids(page) == [] and "ამ ფილტრით ჩანაწერი ვერ მოიძებნა" in page, bad


def test_search_by_user_object_id_and_ip(db, people, get):
    people["op"].full_name, people["op"].email = "ნინო გამოგონილი", "nino.demo@example.com"
    a = add(db, "login", people["op"], "user", 41, ip="10.20.30.15")
    b = add(db, "archived", people["admin"], "qc_item", 15, ip="10.20.99.1")
    c = add(db, "login_denied", None, "user", None, {"email": "Stranger@Example.com"}, "192.168.1.15")
    f2 = add(db, "preqc_f2_view", people["admin"], "preqc_f2:pqv1-" + "b" * 40, None, None, "::1")
    assert ids(get(q="გამოგონილი ნინო")) == [a] and ids(get(q="NINO.demo")) == [a]
    assert ids(get(q="15")) == [b] and ids(get(q="#15")) == [b]       # რიცხვი — ობიექტის ID და არა IP-ის ნაწილი
    assert ids(get(q="10.20.")) == [b, a] and ids(get(q="192.168.1.15")) == [c] and ids(get(q="::1")) == [f2]
    assert ids(get(q="stranger@example.com")) == [c]
    assert ids(get(q="pqv1-bbbb")) == [f2]
    for nothing in ("%", "_", "99999999999999999999", "' OR 1=1 --", "\x00%"):
        assert ids(get(q=nothing)) == [], nothing


def test_active_filters_are_shown_and_removed_one_by_one(db, people, get):
    add(db, "login", people["op"], "user", 1)
    page = html.unescape(get(q="1", user=people["op"].id, action="login", entity="user", range="7"))
    links = dict(re.findall(r'class="aud-chip" href="\?([^"]*)" aria-label="ფილტრის მოხსნა — ([^:]+):', page))
    links = {v: k for k, v in links.items()}
    assert set(links) == {"ძებნა", "პერიოდი", "მომხმარებელი", "მოქმედება", "ობიექტი"}
    assert "action=" not in links["მოქმედება"] and "user=" in links["მოქმედება"]
    assert "range=7" in links["მოქმედება"] and "range=" not in links["პერიოდი"] and "from=" not in links["პერიოდი"] and "to=" not in links["პერიოდი"] and "entity=user" in links["პერიოდი"]
    assert "ბოლო 7 დღე" in page and 'class="aud-clear" href="/admin/audit"' in page
    assert "aud-chip" not in get()


def test_labels_details_and_escaping(db, people, get):
    long = {"note": "<script>alert(1)</script>", "items": list(range(300)), "ბოლო": "დასასრული"}
    add(db, "user_updated", people["admin"], "user", 5, long)
    add(db, "brand_new_action", people["admin"], "brand_new_object", 1)
    page = get()
    assert "მომხმარებელი შეიცვალა" in page and "aud-edit" in page
    assert "<script>alert(1)" not in page
    full = html.unescape(re.search(r'<pre class="aud-json"[^>]*>(.*?)</pre>', page, re.S).group(1))
    assert "299" in full and '"ბოლო": "დასასრული"' in full             # დეტალი სრულად, მოუჭრელად
    assert "brand_new_action" in page and "brand_new_object" in page and "aud-none" in page
    assert html.unescape(get(action="brand_new_action")).count('<option value="brand_new_action" selected>') == 1


def test_every_label_has_a_known_tone_and_no_duplicates():
    assert {t for _, t, _ in A.ACTIONS.values()} <= {"info", "good", "edit", "warn", "bad"}
    assert sum(len(x) for x in A.GROUPS.values()) == len(A.ACTIONS)


def test_viewing_and_filtering_does_not_change_the_log(db, people, get):
    add(db, "login", people["op"], "user", 1, {"role": "admin"}, "10.0.0.1")
    snap = lambda: (db.expire_all(), [tuple(r) for r in db.execute(select(AuditLog.__table__).order_by(AuditLog.id))])[1]
    before = snap()
    for p in ({}, {"q": "10.0"}, {"range": "7"}, {"user": "system"}):
        get(**p)
    assert snap() == before and db.scalar(select(func.count(AuditLog.id))) == 1


@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER),
                                      ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)])
def test_only_an_admin_sees_the_log(db, people, who, role):
    assert login(people[who], role).get(URL, params={"q": "x"}, follow_redirects=False).status_code == 403
