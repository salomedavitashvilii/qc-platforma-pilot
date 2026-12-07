# -*- coding: utf-8 -*-
"""T-073 „შეტყობინებები“ — პირველი ეტაპი, UI (სალომე, 2026-12-07; ბარათი 05_TASKS/backlog/T-073.md).

კონვერტი ზედა ზოლში — მხოლოდ აქტიური როლით ამზომველს / საველე მენეჯერს, თემის ღილაკსა და მომხმარებლის სახელს შორის;
მრიცხველი (_badge.html) — წითელი (მნიშვნელოვანი) და ლურჯი (ჩვეულებრივი) წრე, მხოლოდ წაუკითხავი, 0 → არ ჩანს, „99+“;
dialog-ის შიგთავსი (_panel.html) — კონტრაქტის ველებით, Backend-ის route-ების გარეშე (გამოგონილი ctx).
კონფიდენციალურობის ტესტები (QC-ის სახელი / შიდა მოვლენა, სხვისი ოქმი, View As-ში ჩაწერა) — Backend-ისაა.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import pathlib
import re
from types import SimpleNamespace

import pytest

from app import domain as D
from app.templating import env, local_dt
from tests.conftest import make_user
from tests.test_preqc_access import login

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")
JS = (ROOT / "app/static/js/mail.js").read_text(encoding="utf-8")
AT = dt.datetime(2026, 12, 7, 11, 47)
TITLE_A = "გაგზავნილი სტატუსი არ დავიზდა"
TITLE_B = "ინფორმაცია განახლდა არ დავიზებულ ოქმზე"


def badge(**kw):
    return env.get_template("mail/_badge.html").render(**kw)


def letter(i=1, **kw):
    d = {"id": 900 + i, "kind": "a", "important": False, "title": TITLE_A, "cadcode": f"00.00.00.000.00{i}",
         "item_url": f"/items/{i}", "comment": "ნახაზი არ არის განახლებული (დემო)", "author": "საველე მენეჯერი ა",
         "at": AT, "unread": True, "processed": False}
    d.update(kw)
    return d


def panel(letters=(), folder="inbox", counts=None, viewer=None):
    rows = list(letters)
    if counts is None:
        counts = {"inbox": len(rows), "important": 0, "unread": sum(1 for r in rows if r["unread"])}
    ctx = SimpleNamespace(role=D.SURVEYOR, viewer=viewer, user=SimpleNamespace(full_name="ამზომველი F"))
    return env.get_template("mail/_panel.html").render(ctx=ctx, folder=folder, letters=rows, counts=counts)


def li(html, letter_id):
    m = re.search(r'<li class="letter[^"]*" data-letter="%d">(.*?)</li>' % letter_id, html, re.S)
    assert m, f"წერილი {letter_id} არ ჩანს"
    return m.group(0)


# ── მრიცხველი ───────────────────────────────────────────────────────────────────────────────────────────────
def test_badge_is_empty_when_nothing_is_unread():
    assert badge(std_unread=0, imp_unread=0) == ""
    assert badge() == ""                                   # ველი არ მოვიდა → 0


def test_badge_blue_circle_for_standard_unread_only():
    html = badge(std_unread=4, imp_unread=0)
    assert re.search(r'<span class="mail-n std"[^>]*>4</span>', html)
    assert "mail-n imp" not in html                        # პირველ ეტაპზე წითელი არ არის
    assert "ჩვეულებრივი 4" in html and "წაუკითხავი" in html   # ფერს წარწერა ახლავს (ეკრანის წამკითხველი)


def test_badge_red_comes_first_and_caps_at_99():
    html = badge(std_unread=150, imp_unread=2)
    assert html.index("mail-n imp") < html.index("mail-n std")
    assert re.search(r'<span class="mail-n imp"[^>]*>2</span>', html)
    assert re.search(r'<span class="mail-n std"[^>]*>99\+</span>', html)
    assert 'title="მნიშვნელოვანი — წაუკითხავი"' in html and 'title="ჩვეულებრივი — წაუკითხავი"' in html


# ── dialog-ის შიგთავსი ─────────────────────────────────────────────────────────────────────────────────────
def test_folders_inbox_important_unread_with_contract_urls():
    html = panel([letter()], folder="unread")
    names = re.findall(r'data-folder="(\w+)"', html)
    assert names == ["inbox", "important", "unread"]
    for key in names:
        assert f'hx-get="/mail?folder={key}" hx-target="#mail-panel"' in html
    labels = re.findall(r'<span class="mail-folder-l">([^<]+)</span>', html)
    assert labels == ["Inbox", "მნიშვნელოვანი", "წაუკითხავი"]
    assert re.search(r'class="mail-folder on" data-folder="unread"[^>]*aria-current="true"', html)
    assert html.count('aria-current="true"') == 1


def test_letter_reads_title_cadcode_link_comment_author_time_in_order():
    html = li(panel([letter(1)]), 901)
    title = html.index(f'<span class="letter-title">{TITLE_A}</span>')
    link = html.index('<a class="letter-cad mono" href="/items/1">00.00.00.000.001</a>')
    comment = html.index('<p class="letter-cmt">ნახაზი არ არის განახლებული (დემო)</p>')
    author = html.index("საველე მენეჯერი ა · ")
    assert title < link < comment < author
    assert local_dt(AT) in html[author:]                    # თარიღი და დრო ავტორის გვერდით


def test_unread_processed_and_important_marks():
    html = panel([letter(1), letter(2, unread=False, processed=True, kind="b", title=TITLE_B),
                  letter(3, important=True)])
    a, b, c = li(html, 901), li(html, 902), li(html, 903)
    assert 'class="letter is-unread"' in a and ", წაუკითხავი" in a and "დამუშავდა" not in a
    assert 'class="letter"' in b and ", წაუკითხავი" not in b and '<span class="tag letter-done">დამუშავდა</span>' in b
    assert TITLE_B in b
    assert 'class="letter is-unread is-imp"' in c and '<span class="tag tag-bad">მნიშვნელოვანი</span>' in c


@pytest.mark.parametrize("folder, text", [
    ("inbox", "შეტყობინება ჯერ არ არის."),
    ("important", "მნიშვნელოვანი შეტყობინება არ არის."),          # პირველ ეტაპზე ცარიელია
    ("unread", "წაუკითხავი შეტყობინება არ არის."),
])
def test_empty_state_per_folder(folder, text):
    html = panel([], folder=folder, counts={"inbox": 0, "important": 0, "unread": 0})
    assert f'<p class="mail-empty">{text}' in html
    assert "<ul" not in html


def test_counts_and_read_all_button():
    html = panel([letter(1), letter(2, unread=False)], counts={"inbox": 2, "important": 0, "unread": 1})
    assert re.search(r'data-count="inbox">2<', html) and re.search(r'data-count="unread">1<', html)
    assert re.search(r'data-count="important" hidden>0<', html)             # 0 → არ ჩანს
    assert re.search(r'<button[^>]*data-mail-readall>ყველას წაკითხულად მონიშვნა', html)
    assert html.count("data-mail-unread") == 2                              # „წაუკითხავად მონიშვნა“ — თითო წერილზე
    none_unread = panel([letter(1, unread=False)])
    assert re.search(r'data-mail-readall hidden>', none_unread)


def test_view_as_is_read_only():
    html = panel([letter(1)], viewer=SimpleNamespace(full_name="ადმინი"))
    assert "data-mail-readall" not in html and "data-mail-unread" not in html
    assert TITLE_A in html                                                  # ნახვა — კი


def test_star_folder_and_toggle_only_with_backend_support():
    # ★ (სალომე, 2026-12-07) — შეთავაზებული გაფართოება: counts.starred + letter.starred; მის გარეშე UI ვარსკვლავს არ აჩვენებს
    plain = panel([letter(1)])
    assert "data-mail-star" not in plain and "ვარსკვლავიანი" not in plain
    counts = {"inbox": 2, "important": 0, "unread": 1, "starred": 1}
    html = panel([letter(1, starred=True), letter(2, unread=False)], counts=counts)
    assert re.findall(r'data-folder="(\w+)"', html) == ["inbox", "important", "unread", "starred"]
    assert re.search(r'data-count="starred">1<', html)
    assert 'data-mail-star aria-pressed="true"' in li(html, 901)
    assert 'data-mail-star aria-pressed="false"' in li(html, 902)
    ro = panel([letter(1, starred=True), letter(2)], counts=counts, viewer=SimpleNamespace(full_name="ადმინი"))
    assert "data-mail-star" not in ro                                         # მხოლოდ ნახვა
    assert 'class="letter-star on" role="img"' in li(ro, 901) and "letter-star" not in li(ro, 902)
    empty = panel([], folder="starred", counts={**counts, "starred": 0})
    assert '<p class="mail-empty">ვარსკვლავით მონიშნული შეტყობინება არ არის.' in empty


def test_text_is_escaped():
    html = panel([letter(1, comment="<b>x</b>", author="<i>y</i>", title="<s>z</s>")])
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "<i>y</i>" not in html and "<s>z</s>" not in html


# ── ზედა ზოლი: ვის უჩანს კონვერტი ───────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who, role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)])
def test_envelope_for_field_roles_between_theme_toggle_and_user_chip(db, people, who, role):
    html = login(people[who], role).get("/").text
    assert html.count('id="mail-btn"') == 1 and html.count('id="mail-dlg"') == 1
    assert html.index('id="theme-toggle"') < html.index('id="mail-btn"') < html.index('class="user-chip"')
    assert 'hx-get="/mail/badge" hx-trigger="load, mail-changed from:body"' in html
    assert re.search(r'<button class="icon-btn mail-btn"[^>]*aria-haspopup="dialog"', html)
    assert "/static/js/mail.js" in html
    assert "data-readonly" not in html


@pytest.mark.parametrize("who, role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN),
                                       ("coord", D.COORDINATOR)])
def test_no_envelope_for_other_roles(db, people, who, role):
    html = login(people[who], role).get("/").text
    assert 'id="mail-btn"' not in html and 'id="mail-dlg"' not in html and "/static/js/mail.js" not in html
    assert "/mail/badge" not in html


def test_dual_role_user_sees_envelope_only_in_the_field_role(db, people):
    dual = make_user(db, "ორმაგი როლი (დემო)", D.QC_OPERATOR, D.SURVEYOR)
    db.commit()
    assert 'id="mail-btn"' not in login(dual, D.QC_OPERATOR).get("/").text
    assert 'id="mail-btn"' in login(dual, D.SURVEYOR).get("/").text


def test_no_envelope_without_login(db):
    from fastapi.testclient import TestClient
    from app.main import app
    assert 'id="mail-btn"' not in TestClient(app).get("/login").text


# ── CSS / JS: dialog, ტელეფონი, კონტრაქტი, გარე რესურსი არა ─────────────────────────────────────────────────
def test_dialog_css_desktop_centre_and_phone_sheet():
    sec = CSS[CSS.index("T-073 „შეტყობინებები“"):]
    assert 'grid-template-areas: "nav list"' in sec                         # საქაღალდეები მარცხნივ (სალომე, 2026-12-07)
    phone = sec[sec.index("@media (max-width: 760px)"):]
    assert ".mail-dlg { width: 100vw; height: 100vh; height: 100dvh;" in phone
    assert 'grid-template-areas: "nav" "list"' in phone                     # ტელეფონზე — ჩანართები ზემოთ
    assert ".mail-badge:empty { display: none; }" in sec
    assert "url(" not in sec and "http" not in sec


def test_js_follows_the_contract_and_read_only_rule():
    for s in ("showModal", "'/mail?folder='", "'/mail/read-all'", "'/mail/' + encodeURIComponent(li.dataset.letter)",
              "letterUrl(li, 'read')", "letterUrl(li, 'unread')", "letterUrl(li, on ? 'star' : 'unstar')",
              "'mail-changed'", "data-readonly", "'toggle'", "e.key !== 'Tab'"):
        assert s in JS, s
    assert "http" not in JS.replace("htmx", "")                            # გარე მისამართი არა
    assert "innerHTML" not in JS.replace("swap: 'innerHTML'", "")           # ტექსტი — textContent-ით
