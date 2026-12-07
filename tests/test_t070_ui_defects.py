# -*- coding: utf-8 -*-
"""T-070 (INF-009 + სალომეს ვიზუალური შემოწმება, 2026-12-04): Production-ის UI ხარვეზები ოქმების სიებში.
P1 #1 — „გასავლელის“ ლურჯი კოდი რიგის რეჟიმში ხსნის (&queue=1); #A1 — „არ დათანხმებული — ოპერატორთან“ QC როლებისთვის;
#5 — „ვისთანაა“ ტექსტით; #4 — 3+ ამზომველი ტექსტადაც; #6 — ერთი მთავარი ღილაკი; #7/#8 — htmx შეცდომა / რაოდენობა;
#A2 / #9 / #2 — CSS. მხოლოდ გამოგონილი მონაცემი."""
import pathlib
import re

from app import domain as D
from tests.conftest import make_item
from tests.test_preqc_access import login
from tests.test_t069_operator_disputed_tab import three

CSS = (pathlib.Path(__file__).resolve().parents[1] / "app/static/css/app.css").read_text(encoding="utf-8")
JS = (pathlib.Path(__file__).resolve().parents[1] / "app/static/js/app.js").read_text(encoding="utf-8")
OP_LABEL = "არ დათანხმებული — ოპერატორთან"
QCM_LABEL = "არ დათანხმებული — QC მენეჯერთან"


def row(html, item_id):
    m = re.search(r'<tr[^>]*data-id="%d"[^>]*>(.*?)</tr>' % item_id, html, re.S)
    assert m, f"სტრიქონი {item_id} არ ჩანს"
    return m.group(1)


def cad_href(html, item_id):
    m = re.search(r'<a class="cad-link" href="([^"]+)"', row(html, item_id))
    assert m
    return m.group(1)


def test_todo_cad_link_opens_queue_mode(db, people):
    it = make_item(db, people, protocol="7700001")
    op = login(people["op"], D.QC_OPERATOR)
    todo = op.get("/qc?tab=todo").text
    assert cad_href(todo, it.id).endswith("&queue=1")
    m = re.search(r'<tr[^>]*data-id="%d"[^>]*data-href="([^"]+)"' % it.id, todo)
    assert m and m.group(1) == cad_href(todo, it.id)                     # ბმული = სტრიქონი
    assert "queue=1" not in cad_href(op.get("/qc?tab=all").text, it.id)  # სხვა ჩანართი — რიგის გარეშე


def test_state_chip_says_with_operator_for_qc_roles_only(db, people):
    at_op, ret, stood = three(db, people)
    op = login(people["op"], D.QC_OPERATOR).get("/qc?tab=disputed&kind=all").text
    for it in (at_op, ret):
        assert OP_LABEL in row(op, it.id) and QCM_LABEL not in row(op, it.id)
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        for url in ("/qc?tab=disputed&kind=all", "/checked"):
            html = c.get(url).text
            assert OP_LABEL in row(html, at_op.id) and OP_LABEL in row(html, ret.id), (who, url)
            assert QCM_LABEL in row(html, stood.id) and OP_LABEL not in row(html, stood.id), (who, url)
    # ველის როლები: ოპერატორის / QC მენეჯრის გაყოფა არასოდეს
    fld = login(people["sv"], D.SURVEYOR)
    for tab in ("systematic", "sporadic", "disagree"):
        html = fld.get(f"/field?tab={tab}").text
        assert "ოპერატორთან" not in html and "QC მენეჯერთან" not in html, tab


def test_disputes_show_who_holds_the_item_in_text(db, people):
    at_op, ret, stood = three(db, people)
    html = login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements?sub=all&kind=all").text
    assert "<th>ვისთანაა</th>" in html
    who = lambda i: re.search(r'class="dsp-who">([^<]*)</td>', row(html, i.id)).group(1)
    assert who(at_op) == "ოპერატორთან" and who(ret) == "ოპერატორთან" and who(stood) == "QC მენეჯერთან"
    assert 'class="tag' not in row(html, at_op.id).replace('class="tag kind-', "")   # ნიშნები (tag) — არა


def test_three_surveyors_names_also_as_text(db, people):
    it = make_item(db, people, protocol="7700002", surveyors=("sv", "sv2", "other"))
    html = login(people["op"], D.QC_OPERATOR).get("/qc?tab=todo").text
    r = row(html, it.id)
    assert 'class="sv-more"' in r and "+1</button>" in r
    assert '<span class="sv-rest">, სხვა ამზომველი</span>' in r
    assert ".sv-rest { display: none; }" in CSS and ".proto-wrap .sv-rest { display: inline; }" in CSS
    assert "(max-width: 1100px), (hover: none)" in CSS
    assert re.search(r"\.sv-more \{[^}]*min-width: 24px; height: 24px", CSS)     # ≥ 24px (SC 2.5.8)


def test_operator_list_has_one_primary_button(db, people):
    make_item(db, people, protocol="7700003")
    html = login(people["op"], D.QC_OPERATOR).get("/qc?tab=todo").text
    assert html.count("btn btn-primary") == 1 and '<span aria-hidden="true">▶</span> შემდეგი ოქმი' in html


def test_filter_error_state_and_count_live_region(db, people):
    make_item(db, people, protocol="7700004")
    for who, role, url in (("op", D.QC_OPERATOR, "/qc?tab=all"), ("sv", D.SURVEYOR, "/field?tab=systematic")):
        html = login(people[who], role).get(url).text
        assert re.search(r'<p class="sr-only" role="status" data-results-status></p>', html), url
        assert re.search(r'<div class="notice err" role="alert" data-results-err hidden>', html), url
        assert "data-results-count>" in html, url
    assert "htmx:responseError" in JS and "[data-results-err]" in JS and "[data-results-status]" in JS


def test_css_names_wrap_chips_wrap_and_visible_focus():
    m = re.search(r"\.proto-wrap \.ell \{([^}]*)\}", CSS)
    assert m and "ellipsis" not in m.group(1) and "white-space: normal" in m.group(1)           # #A2
    assert "table.data.cards .chip, table.data.cards .vchip, table.data.cards .resp { white-space: normal; }" in CSS   # #2
    assert ".proto-wrap table.data.cards td.cad-cell { white-space: normal; flex-wrap: wrap;" in CSS                 # #3
    assert '#qh-sv:focus-visible ~ .qh-seg [for="qh-sv"]' in CSS                                                    # #9


def test_p3_list_markup(db, people):
    it = make_item(db, people, protocol="7700005")
    html = login(people["op"], D.QC_OPERATOR).get("/qc?tab=todo").text
    assert re.search(r'class="kchip on"\s*aria-current="true"', html)                     # არჩეული სახეობა
    assert '<i class="sw crit"></i>არ დათანხმებული' in html                               # წითელი — ლეგენდაში
    assert 'class="sr-only presence-who"' in row(html, it.id)                              # „ახლა ხსნის“ — ტექსტით
    assert re.search(r'title="სტატუსის პირველი გაგზავნა">—</td>', row(html, it.id))        # ცარიელი თარიღი — „—“
    assert 'role="status"' not in html.split('class="daybar"')[1][:40] if 'class="daybar"' in html else True
    assert 'aria-label="სტატუსი">სტატუსი' not in html                                     # ხილული ტექსტი = სახელი
    chk = login(people["qcm"], D.QC_MANAGER).get("/checked").text
    assert "/static/js/presence.js" in chk
    dsp = login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements?sub=all").text
    assert '<nav class="wtabs" aria-label="სახეობა">' in dsp and 'aria-current="page" href="/qc/disagreements?kind=all' in dsp


def test_p3_css_targets_and_focus():
    assert "@media (hover: none) { .peek { opacity: 1; } }" in CSS
    assert ":is(.qo-ws, .qo-uni) .qo-cad-copy { width: 44px; height: 44px; }" in CSS
    assert ".qh-proto a, .qh-all-link { display: inline-flex; align-items: center; min-height: 44px; }" in CSS
    assert "select:focus-visible { outline: 2px solid var(--accent);" in CSS
    assert "input::placeholder, textarea::placeholder { color: var(--muted); }" in CSS
    assert "search.id = 'sv-search-' + n" in JS


def test_no_inline_styles_on_item_and_disputes_pages():
    tpl = pathlib.Path(__file__).resolve().parents[1] / "app/templates"
    for rel in ("items/detail.html", "qc/disputes.html"):
        assert 'style="' not in (tpl / rel).read_text(encoding="utf-8"), rel
    for cls in (".u-mt12 {", ".u-my8 {", ".u-g120 {", ".verdicts.v3 {"):
        assert cls in CSS, cls


def test_mark_scroll_measures_after_layout():
    # T-070 P3: სიის ჩატვირთვისას იძულებითი reflow-ის ნაცვლად ResizeObserver; ძველი ბრაუზერისთვის — სარეზერვო გზა
    assert "new ResizeObserver(function (entries) { entries.forEach(function (en) { markScroll(en.target); }); })" in JS
    assert "if (scrollRO) { scrollRO.observe(w); scrollWatched.add(w); } else markScroll(w);" in JS
    # T-070-F1 (Codex P3): htmx-ით ჩანაცვლებულ (DOM-იდან მოხსნილ) .table-wrap-ზე დაკვირვება წყდება
    assert "if (!w.isConnected) { scrollRO.unobserve(w); scrollWatched.delete(w); }" in JS
