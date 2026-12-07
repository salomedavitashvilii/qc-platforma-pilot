# -*- coding: utf-8 -*-
"""T-073 „შეტყობინებები“ — UI (D-017 ერთიანი დემო, 2026-12-07; სპეციფიკაცია 08_WORKSPACES/desktop/PLAN-20261207-combined-demo.md §2).

კონვერტი ზედა ზოლში — ყველა როლს, თემის ღილაკსა და მომხმარებლის სახელს შორის; მრიცხველი (_badge.html) — წითელი
(მნიშვნელოვანი) და ლურჯი (ჩვეულებრივი) წრე, მხოლოდ წაუკითხავი, 0 → არ ჩანს, „99+“; dialog — საქაღალდეები მარცხნივ
(Inbox / მნიშვნელოვანი / წაუკითხავი / ვარსკვლავიანი); წერილი (_letter.html) — ოქმის, სიის / შენიშვნის, სტატისტიკის,
ადმინის; ადმინის შეტყობინების ფორმა (_compose.html). Backend-ის route-ების გარეშე, გამოგონილი ctx-ით.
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
ADMIN_VIEW = SimpleNamespace(full_name="ადმინი")


@pytest.fixture(autouse=True)
def _mail_on(monkeypatch):
    """კონვერტი მხოლოდ QCP_MAIL=1-ზე (services/mail.ENABLED; Production-ში გამორთულია)."""
    from app.services import mail
    monkeypatch.setattr(mail, "ENABLED", True)


def badge(**kw):
    return env.get_template("mail/_badge.html").render(**kw)


def letter(i=1, **kw):
    d = {"id": 900 + i, "kind": "sv_rejected", "important": False, "title": TITLE_A, "cadcode": f"00.00.00.000.00{i}",
         "item_url": f"/items/{i}", "comment": "ნახაზი არ არის განახლებული (დემო)", "author": "საველე მენეჯერი ა",
         "at": AT, "unread": True, "processed": False, "starred": False}
    d.update(kw)
    return d


def panel(letters=(), folder="inbox", counts=None, viewer=None):
    rows = list(letters)
    if counts is None:
        counts = {"inbox": len(rows), "important": sum(1 for r in rows if r["important"]),
                  "unread": sum(1 for r in rows if r["unread"]), "starred": sum(1 for r in rows if r.get("starred"))}
    ctx = SimpleNamespace(role=D.SURVEYOR, viewer=viewer, user=SimpleNamespace(full_name="ამზომველი F"))
    return env.get_template("mail/_panel.html").render(ctx=ctx, folder=folder, letters=rows, counts=counts)


def compose(**kw):
    base = {"roles": [(D.SURVEYOR, "ამზომველი"), (D.FIELD_MANAGER, "საველე მენეჯერი"), (D.QC_OPERATOR, "კონტროლის ოპერატორი")],
            "teams": [(7, "გუნდი ა (დემო)"), (8, "გუნდი ბ (დემო)")],
            "users": [(31, "ამზომველი F", "ამზომველი"), (32, "საველე მენეჯერი ა", "საველე მენეჯერი")]}
    base.update(kw)
    return env.get_template("mail/_compose.html").render(**base)


def li(html, letter_id):
    m = re.search(r'<li class="letter[^"]*" data-letter="%d">(.*?)</li>' % letter_id, html, re.S)
    assert m, f"წერილი {letter_id} არ ჩანს"
    return m.group(0)


# ── მრიცხველი ───────────────────────────────────────────────────────────────────────────────────────────────
def test_badge_is_empty_when_nothing_is_unread():
    assert badge(std_unread=0, imp_unread=0) == ""
    assert badge() == ""                                   # ველი არ მოვიდა → 0


def test_badge_blue_circle_for_standard_unread():
    html = badge(std_unread=4, imp_unread=0)
    assert re.search(r'<span class="mail-n std"[^>]*>4</span>', html)
    assert "mail-n imp" not in html
    assert "ჩვეულებრივი 4" in html and "წაუკითხავი" in html   # ფერს წარწერა ახლავს (ეკრანის წამკითხველი)


def test_badge_red_comes_first_and_caps_at_99():
    html = badge(std_unread=150, imp_unread=2)
    assert html.index("mail-n imp") < html.index("mail-n std")
    assert re.search(r'<span class="mail-n imp"[^>]*>2</span>', html)
    assert re.search(r'<span class="mail-n std"[^>]*>99\+</span>', html)
    assert 'title="მნიშვნელოვანი — წაუკითხავი"' in html and 'title="ჩვეულებრივი — წაუკითხავი"' in html


# ── საქაღალდეები და წერილები ─────────────────────────────────────────────────────────────────────────────────
def test_four_folders_with_contract_urls():
    html = panel([letter()], folder="unread")
    names = re.findall(r'data-folder="(\w+)"', html)
    assert names == ["inbox", "important", "unread", "starred"]
    for key in names:
        assert f'hx-get="/mail?folder={key}" hx-target="#mail-panel"' in html
    for label in ("Inbox", "მნიშვნელოვანი", "წაუკითხავი", "ვარსკვლავიანი"):
        assert label in html
    assert "★" not in html                                                 # ვარსკვლავი — SVG ხატულა, არა სიმბოლო
    assert re.search(r'class="mail-folder on" data-folder="unread"[^>]*aria-current="true"', html)
    assert html.count('aria-current="true"') == 1


def test_item_letter_reads_title_cadcode_link_comment_author_time_in_order():
    html = li(panel([letter(1)]), 901)
    title = html.index(f'<span class="letter-title">{TITLE_A}</span>')
    link = html.index('<a class="letter-cad mono" href="/items/1">00.00.00.000.001</a>')
    comment = html.index('<p class="letter-cmt">ნახაზი არ არის განახლებული (დემო)</p>')
    author = html.index("საველე მენეჯერი ა · ")
    assert title < link < comment < author
    assert local_dt(AT) in html[author:]                    # თარიღი და დრო ავტორის გვერდით


def test_unread_processed_and_important_marks():
    html = panel([letter(1), letter(2, unread=False, processed=True, kind="fm_update", title=TITLE_B),
                  letter(3, important=True)])
    a, b, c = li(html, 901), li(html, 902), li(html, 903)
    assert 'class="letter is-unread"' in a and ", წაუკითხავი" in a and "დამუშავდა" not in a
    assert 'class="letter"' in b and ", წაუკითხავი" not in b and '<span class="tag letter-done">დამუშავდა</span>' in b
    assert TITLE_B in b
    assert 'class="letter is-unread is-imp"' in c and '<span class="tag tag-bad">მნიშვნელოვანი</span>' in c


def test_list_letter_links_to_the_list_instead_of_an_item():
    up = letter(4, kind="sporadic_assigned", important=True, title="გაგინაწილდათ 12 სპორადული ოქმი", cadcode=None, item_url=None,
                link_url="/qc?tab=todo&kind=sporadic", link_label="გასავლელის სია", comment=None, author="სისტემა")
    html = li(panel([up]), 904)
    assert '<a class="letter-link" href="/qc?tab=todo&amp;kind=sporadic">გასავლელის სია</a>' in html
    assert "letter-cad" not in html and "<p class=\"letter-cmt\">" not in html
    assert re.search(r'<span class="letter-meta">გასავლელის სია · <span class="mono">', html)


def test_stats_letter_renders_accessible_tables_with_totals():
    stats = [{"caption": "ჯგუფების მიხედვით", "cols": ["გუნდი", "პასუხგაუცემელი", "დასავიზებელი"],
              "rows": [["გუნდი ა (დემო)", 3, 0], ["გუნდი ბ (დემო)", 1200, 2]], "total": ["სულ", 1203, 2]},
             {"caption": "QC ოპერატორები", "cols": ["ოპერატორი", "გასავლელი", "პასუხი მოვიდა — ჯერ არ გაუვლია"],
              "rows": [], "total": None}]
    st = letter(5, kind="fm_stats", important=True, title="სპორადულების სტატისტიკა — 09:00", cadcode=None,
                item_url=None, comment=None, author="სისტემა", stats=stats)
    html = li(panel([st]), 905)
    assert html.count('<table class="letter-table">') == 2
    assert "<caption>ჯგუფების მიხედვით</caption>" in html
    assert '<th scope="col">გუნდი</th><th scope="col" class="num">პასუხგაუცემელი</th>' in html
    assert '<th scope="row">გუნდი ა (დემო)</th><td class="num">3</td><td class="num">0</td>' in html   # 0 იწერება 0-ად
    assert '<td class="num">1 200</td>' in html                                                     # |num — ათასები
    assert '<tfoot><tr><th scope="row">სულ</th><td class="num">1 203</td>' in html
    assert '<td colspan="3" class="muted">მონაცემი არ არის</td>' in html                           # ცარიელი სექცია


def test_admin_broadcast_letter_shows_text_and_signature():
    bc = letter(6, kind="broadcast", important=True, title="საიტზე ცვლილებებია (დემო)", cadcode=None, item_url=None,
                comment="ხვალიდან ახალი ფილტრი.\nდეტალები — დახმარებაში.", author="ადმინისტრაცია")
    html = li(panel([bc]), 906)
    assert '<p class="letter-cmt">ხვალიდან ახალი ფილტრი.\nდეტალები — დახმარებაში.</p>' in html
    assert "ადმინისტრაცია · " in html and "tag-bad" in html


@pytest.mark.parametrize("folder, text", [
    ("inbox", "შეტყობინება ჯერ არ არის."),
    ("important", "მნიშვნელოვანი შეტყობინება არ არის."),
    ("unread", "წაუკითხავი შეტყობინება არ არის."),
    ("starred", "ვარსკვლავით მონიშნული შეტყობინება არ არის."),
])
def test_empty_state_per_folder(folder, text):
    html = panel([], folder=folder, counts={"inbox": 0, "important": 0, "unread": 0, "starred": 0})
    assert f'<p class="mail-empty">{text}' in html
    assert "<ul" not in html


def test_counts_read_all_and_star_toggle():
    html = panel([letter(1, starred=True), letter(2, unread=False)],
                 counts={"inbox": 2, "important": 0, "unread": 1, "starred": 1})
    assert re.search(r'data-count="inbox">2<', html) and re.search(r'data-count="unread">1<', html)
    assert re.search(r'data-count="starred">1<', html) and re.search(r'data-count="important" hidden>0<', html)
    assert re.search(r'<button[^>]*data-mail-readall>ყველას წაკითხულად მონიშვნა', html)
    assert html.count("data-mail-unread") == 2                              # „წაუკითხავად მონიშვნა“ — თითო წერილზე
    assert 'data-mail-star aria-pressed="true"' in li(html, 901)
    assert 'data-mail-star aria-pressed="false"' in li(html, 902)
    assert re.search(r'data-mail-readall hidden>', panel([letter(1, unread=False)]))


def test_view_as_is_read_only():
    html = panel([letter(1, starred=True), letter(2)], viewer=ADMIN_VIEW)
    assert "data-mail-readall" not in html and "data-mail-unread" not in html and "data-mail-star" not in html
    assert 'class="letter-star on" role="img"' in li(html, 901) and "letter-star" not in li(html, 902)
    assert TITLE_A in html                                                  # ნახვა — კი


def test_text_is_escaped():
    html = panel([letter(1, comment="<b>x</b>", author="<i>y</i>", title="<s>z</s>")])
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html
    assert "<i>y</i>" not in html and "<s>z</s>" not in html


# ── ადმინის შეტყობინების ფორმა ────────────────────────────────────────────────────────────────────────────
def test_compose_form_has_title_text_and_four_ways_to_pick_recipients():
    html = compose()
    assert 'hx-post="/mail/broadcast" hx-target="#mail-panel"' in html
    assert re.search(r'<input id="mc-title" type="text" name="title" required', html)
    assert re.search(r'<textarea id="mc-text" name="text" required', html)
    assert 'name="audience" value="all"' in html and 'name="audience" value="selected" checked' in html
    assert html.count('name="role"') == 3 and html.count('name="team"') == 2 and html.count('name="user"') == 2
    assert "data-mail-filter" in html and "data-mail-people" in html
    assert "„ადმინისტრაცია“" in html                                        # ველს ხელმოწერა — ადმინისტრაცია
    assert html.count("btn-primary") == 1 and "style=" not in html


def test_compose_refills_after_error_and_reports_success():
    err = compose(error="აირჩიეთ ადრესატი.", form={"title": "ტესტი", "text": "ტექსტი", "audience": "selected",
                                                   "role": [D.SURVEYOR], "team": ["8"], "user": [32]})
    assert '<div class="notice err" role="alert">⚠ აირჩიეთ ადრესატი.</div>' in err
    assert 'value="ტესტი"' in err and ">ტექსტი</textarea>" in err
    assert re.search(r'value="%s" checked' % D.SURVEYOR, err) and 'value="8" checked' in err and 'value="32" checked' in err
    assert 'value="7" checked' not in err and 'value="31" checked' not in err
    ok = compose(sent=12, form=None)
    assert "✓ შეტყობინება გაეგზავნა 12 მომხმარებელს." in ok
    every = compose(form={"audience": "all"})
    assert 'name="audience" value="all" checked' in every


# ── ზედა ზოლი: კონვერტი ყველა როლს ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who, role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR),
                                       ("qcm", D.QC_MANAGER), ("admin", D.ADMIN), ("coord", D.COORDINATOR),
                                       ("head", D.HEAD_OF_SERVICE)])
def test_envelope_for_every_role_between_theme_toggle_and_user_chip(db, people, who, role):
    html = login(people[who], role).get("/").text
    assert html.count('id="mail-btn"') == 1 and html.count('id="mail-dlg"') == 1
    assert html.index('id="theme-toggle"') < html.index('id="mail-btn"') < html.index('class="user-chip"')
    assert 'hx-get="/mail/badge" hx-trigger="load, mail-changed from:body"' in html
    assert re.search(r'<button class="icon-btn mail-btn"[^>]*aria-haspopup="dialog"', html)
    assert "/static/js/mail.js" in html and "data-readonly" not in html
    assert ("data-mail-compose" in html) == (role == D.ADMIN)                # „ახალი შეტყობინება“ — მხოლოდ ადმინს


def test_dual_role_user_has_the_envelope_in_both_roles(db, people):
    dual = make_user(db, "ორმაგი როლი (დემო)", D.QC_OPERATOR, D.SURVEYOR)
    db.commit()
    for role in (D.QC_OPERATOR, D.SURVEYOR):                                # შიგთავსი — აქტიური როლით (Backend)
        assert 'id="mail-btn"' in login(dual, role).get("/").text


def test_no_envelope_without_login(db):
    from fastapi.testclient import TestClient
    from app.main import app
    assert 'id="mail-btn"' not in TestClient(app).get("/login").text


# ── CSS / JS: dialog, ტელეფონი, კონტრაქტი, გარე რესურსი არა ─────────────────────────────────────────────────
def test_dialog_css_desktop_centre_and_phone_sheet():
    sec = CSS[CSS.index("T-073 „შეტყობინებები“"):]
    assert 'grid-template-areas: "nav list"' in sec                         # საქაღალდეები მარცხნივ
    phone = sec[sec.index("@media (max-width: 760px)"):]
    assert ".mail-dlg { width: 100vw; height: 100vh; height: 100dvh;" in phone
    assert 'grid-template-areas: "nav" "list"' in phone                     # ტელეფონზე — ჩანართები ზემოთ
    assert ".mail-badge:empty { display: none; }" in sec
    assert ".mail-compose:has(input[name=audience][value=all]:checked) .mc-pick { display: none; }" in sec
    assert "url(" not in sec and "http" not in sec


def test_js_follows_the_contract_and_read_only_rule():
    for s in ("showModal", "'/mail?folder='", "'/mail/read-all'", "'/mail/' + encodeURIComponent(li.dataset.letter)",
              "letterUrl(li, 'read')", "letterUrl(li, 'unread')", "letterUrl(li, on ? 'star' : 'unstar')",
              "get('/mail/compose')", "[data-mail-compose-form]", "[data-mail-filter]", "'mail-changed'",
              "data-readonly", "'toggle'", "e.key !== 'Tab'"):
        assert s in JS, s
    assert "http" not in JS.replace("htmx", "")                            # გარე მისამართი არა
    assert "innerHTML" not in JS.replace("swap: 'innerHTML'", "")           # ტექსტი — textContent-ით
