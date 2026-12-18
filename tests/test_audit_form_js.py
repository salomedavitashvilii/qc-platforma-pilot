# -*- coding: utf-8 -*-
"""აუდიტის ფილტრი: ფორმის ქცევა ნამდვილი `audit.js`-ით (Node, ბრაუზერის გარეშე — tests/js/audit_form.cjs).
სერვერის გვერდი → მომხმარებლის მოქმედება → რას აგზავნის ფორმა → ისევ სერვერი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import json
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.services import audit_view as A
from test_audit_filters import URL, add, at_tbilisi, get, ids, utc_server  # noqa: F401  (fixtures)

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node არ არის — CI-ში ეშვება")
HARNESS = Path(__file__).parent / "js" / "audit_form.cjs"
DAY = dt.date(2026, 11, 20)


class Tree(HTMLParser):
    """`.aud` ბარათის ფორმა → ხე; NUL-ს ბრაუზერის მსგავსად U+FFFD ცვლის."""
    VOID = {"input", "br", "img", "link", "meta", "path", "circle", "rect"}

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.root, self.stack = None, []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "").replace("\x00", "\ufffd") for k, v in attrs}
        if not self.stack and (self.root or a.get("id") != "aud-form"):
            return
        node = {"tag": tag, "attrs": a, "text": "", "children": []}
        if self.stack:
            self.stack[-1]["children"].append(node)
        else:
            self.root = node
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID and self.stack:
            self.stack.pop()

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1]["tag"] == tag:
            self.stack.pop()

    def handle_data(self, data):
        if self.stack:
            self.stack[-1]["text"] += data


def play(page, *actions) -> dict:
    r = subprocess.run([NODE, str(HARNESS)], input=json.dumps({"tree": Tree(page).root, "actions": actions}), capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    out["q"] = {k: v for k, v in (out["sent"] or []) if v}           # ცარიელი ველი ფილტრი არ არის; ბოლო მნიშვნელობა მოქმედებს
    return out


@pytest.fixture
def go(get, monkeypatch):  # noqa: F811
    """go(URL-ის პარამეტრები, მოქმედებები…) → (გაგზავნილი არაცარიელი პარამეტრები, პასუხის გვერდი)."""
    monkeypatch.setattr(A, "today", lambda: DAY)

    def _go(state, *actions):
        out = play(get(**state), *actions)
        return out["q"], get.client.get(URL, params=out["sent"]).text
    return _go


@pytest.fixture
def log(db, people, get):  # noqa: F811
    """ჩანაწერი ყოველ დღეზე, 11–20 ნოემბერი."""
    return {d: add(db, "login", people["op"], "user", d, at=at_tbilisi(dt.date(2026, 11, d))) for d in range(11, 21)}


def days(log, page):
    back = {v: k for k, v in log.items()}
    return sorted(back[i] for i in ids(page))


# ── გაგზავნა ცვლილების გარეშე: ზუსტად იგივე ფილტრი ──────────────────────────
STATES = [{}, {"range": "today"}, {"range": "7"}, {"range": "30"}, {"from": "2026-11-12"}, {"to": "2026-11-12"},
          {"from": "2026-11-12", "to": "2026-11-14"}, {"from": "2026-11-14", "to": "2026-11-12"},
          {"range": "today", "from": "bogus"}, {"range": "7", "to": "bogus"}, {"range": "today", "from": "2026-11-12", "to": "bogus"},
          {"from": "2026-11-12", "to": "bogus"}, {"from": "bogus", "to": "2026-11-14"}, {"from": "bogus", "to": "2026-02-30"},
          {"range": "bogus"}, {"range": "bogus", "from": "2026-11-12"}, {"range": "bogus", "from": "x", "to": "y"},
          {"from": "2026-11-12\n"}, {"range": "to\x00day", "to": "2026-\x0011-12"},
          {"q": "#15", "user": "system", "action": "login", "entity": "user", "range": "7"},
          {"q": "1\n5", "user": "12x", "action": "a\u200bb", "entity": "b" * 65, "range": "today", "from": "bogus"}]


@pytest.mark.parametrize("state", STATES, ids=lambda s: "&".join(f"{k}={v}" for k, v in s.items())[:60].encode("unicode_escape").decode() or "empty")
def test_submitting_an_untouched_form_changes_nothing(go, get, log, state):
    sent, page = go(state, ["submit"])
    assert sent == state
    assert ids(page) == ids(get(**state)) and page.count(A.INVALID_LABEL) == get(**state).count(A.INVALID_LABEL)


def test_the_two_reported_cases(go, log):
    """QA NO-GO #5."""
    sent, page = go({"range": "today", "from": "bogus"}, ["submit"])
    assert sent == {"range": "today", "from": "bogus"} and ids(page) == [] and "თარიღი არასწორია" in page
    sent, page = go({"from": "2026-11-12", "to": "bogus"}, ["set", "af-to", "2026-11-14"], ["submit"])
    assert sent == {"from": "2026-11-12", "to": "2026-11-14"} and days(log, page) == [12, 13, 14]


# ── ერთი ველის შეცვლა სხვას არ ეხება ─────────────────────────────────────────
@pytest.mark.parametrize("state,field,value,sent", [
    ({"from": "bogus", "to": "2026-11-14"}, "af-from", "2026-11-12", {"from": "2026-11-12", "to": "2026-11-14"}),
    ({"from": "x", "to": "y"}, "af-from", "2026-11-12", {"from": "2026-11-12", "to": "y"}),
    ({"from": "x", "to": "y"}, "af-to", "2026-11-12", {"from": "x", "to": "2026-11-12"}),
    ({"from": "2026-11-12", "to": "2026-11-14"}, "af-to", "2026-11-11", {"from": "2026-11-12", "to": "2026-11-11"}),
    ({"from": "2026-11-14", "to": "2026-11-12"}, "af-to", "2026-11-16", {"from": "2026-11-14", "to": "2026-11-16"}),
    ({"from": "2026-11-12", "to": "2026-11-14"}, "af-from", "", {"to": "2026-11-14"}),
    # სწრაფი → ხელით: მეორე თარიღი ის რჩება, რაც ჩანს
    ({"range": "7"}, "af-from", "2026-11-18", {"from": "2026-11-18", "to": "2026-11-20"}),
    ({"range": "7"}, "af-to", "2026-11-16", {"from": "2026-11-14", "to": "2026-11-16"}),
    ({"range": "today", "from": "bogus"}, "af-from", "2026-11-12", {"from": "2026-11-12"}),
    ({"range": "today", "from": "bogus"}, "af-to", "2026-11-12", {"from": "bogus", "to": "2026-11-12"}),
    ({"range": "today", "from": "2026-11-12", "to": "bogus"}, "af-to", "2026-11-14", {"from": "2026-11-12", "to": "2026-11-14"}),
    ({"range": "bogus", "to": "2026-11-14"}, "af-from", "2026-11-12", {"from": "2026-11-12", "to": "2026-11-14"}),
])
def test_changing_one_date_keeps_the_other(go, log, state, field, value, sent):
    other = {"q": "1\t5", "action": "log\x7fin"}                       # სხვა არავალიდური ფილტრებიც უცვლელი რჩება
    assert go(state, ["set", field, value], ["submit"])[0] == sent
    assert go({**state, **other}, ["set", field, value], ["submit"])[0] == {**sent, **other}


@pytest.mark.parametrize("state", [s for s in STATES if not set(s) & {"action", "q"}], ids=range(len(STATES) - 2))
def test_changing_another_filter_keeps_the_period(go, log, state):
    assert go(state, ["set", "af-action", "login"], ["submit"])[0] == {**state, "action": "login"}
    assert go(state, ["set", "af-q", "15"], ["submit"])[0] == {**state, "q": "15"}


def test_two_wrong_dates_are_corrected_one_at_a_time(go, log):
    sent, page = go({"from": "x", "to": "y"}, ["set", "af-to", "2026-11-13"], ["submit"])
    assert ids(page) == [] and "თარიღი არასწორია" in page
    sent, page = go(sent, ["set", "af-from", "2026-11-12"], ["submit"])
    assert sent == {"from": "2026-11-12", "to": "2026-11-13"} and days(log, page) == [12, 13] and 'role="alert"' not in page


def test_a_date_changed_and_changed_back_is_untouched(go):
    back = ["set", "af-to", "2026-11-11"], ["set", "af-to", "2026-11-20"], ["submit"]
    assert go({"range": "7"}, *back)[0] == {"range": "7"}


# ── სწრაფი პერიოდი ↔ ხელით არჩეული ─────────────────────────────────────────
@pytest.mark.parametrize("state", STATES, ids=range(len(STATES)))
def test_a_quick_range_replaces_only_the_period(go, log, state):
    """აშკარა მოქმედება: მთელი პერიოდი იცვლება (არავალიდურიც), სხვა ფილტრები — არა."""
    rest = {k: v for k, v in state.items() if k not in A.PERIOD}
    sent, page = go(state, ["quick", "7"])
    assert sent == {**rest, "range": "7"}
    if not rest:
        assert days(log, page) == list(range(14, 21))


def test_quick_range_after_unsent_dates_and_text(go, log):
    typed = ["set", "af-from", "2026-11-11"], ["half", "af-to"], ["set", "af-q", "19"]
    sent, page = go({"from": "2026-11-12"}, *typed, ["quick", "30"])                 # ნახევრად აკრეფილი თარიღი არ აჩერებს
    assert sent == {"q": "19", "range": "30"} and days(log, page) == [19]


def test_quick_to_manual_to_quick(go, log):
    sent, _ = go({}, ["quick", "30"])
    sent, _ = go(sent, ["quick", "7"])
    sent, page = go(sent, ["set", "af-from", "2026-11-19"], ["submit"])
    assert sent == {"from": "2026-11-19", "to": "2026-11-20"} and days(log, page) == [19, 20]
    sent, page = go(sent, ["quick", "today"])
    assert sent == {"range": "today"} and days(log, page) == [20]


@pytest.mark.parametrize("actions", [(["quick", "today"],), (["submit"],)])
def test_a_page_left_open_over_midnight(get, log, monkeypatch, actions):  # noqa: F811
    monkeypatch.setattr(A, "today", lambda: DAY - dt.timedelta(days=1))
    page = get(range="today")
    assert days(log, page) == [19]
    monkeypatch.setattr(A, "today", lambda: DAY)
    sent = play(page, *actions)["sent"]
    assert days(log, get.client.get(URL, params=sent).text) == [20]


# ── მომხმარებლის ველი: მნიშვნელობა მხოლოდ არჩევით ან გასუფთავებით იცვლება ────────
def test_the_user_field_changes_only_by_a_choice(go, people, log):
    op = str(people["op"].id)
    name = people["op"].full_name
    look = ["focus", "af-user"], ["key", "af-user", "ArrowDown"], ["key", "af-user", "Escape"], ["focus", "af-user"], ["blur", "af-user"]
    for value in (op, "system", "12x", "99999"):
        assert go({"user": value}, *look, ["submit"])[0] == {"user": value}
        assert go({"user": value}, ["focus", "af-user"], ["type", "af-user", "ოპერ"], ["blur", "af-user"], ["submit"])[0] == {"user": value}
        assert go({"user": value}, ["focus", "af-user"], ["type", "af-user", ""], ["blur", "af-user"], ["submit"])[0] == {}
        for pick in (["key", "af-user", "Enter"], ["mouse", "af-user", name]):
            sent = go({"user": value, "range": "today", "from": "bogus"}, ["focus", "af-user"], ["type", "af-user", name], pick, ["submit"])[0]
            assert sent == {"user": op, "range": "today", "from": "bogus"}
