# -*- coding: utf-8 -*-
"""T-049 (საბოლოო, 2026-11-27): QC ოპერატორის გასავლელი რიგის ხედი (qo_ws) — საინფორმაციო ბლოკი.

- საკადასტრო კოდი ერთიანი ტექსტით (სეგმენტების / .ws-cad-ის გარეშე) + კოპირების ღილაკი;
- ოქმის ნომერს ცალკე copy აიქონი არ აქვს; REDI ღილაკი მხოლოდ ოქმის ნომერს აკოპირებს (ბმული / REDI URL არ არის);
- სხვა ხედები (queue-ის გარეშე, სხვა როლი) — REDI ბმული და მისი copy უცვლელია.
მხოლოდ გამოგონილი მონაცემი.
"""
import re

from app import config
from app import domain as D
from tests.conftest import make_item
from tests.test_preqc_access import login

BASE = "https://redi.example.com/view?ITEM_ID="
CAD = "999.36.11.36.008.176"


def _info(html: str) -> str:
    s = html.index('<section class="card qo-info"')
    return html[s:html.index("</section>", s)]


def _qo(db, people, monkeypatch, surveyors=("sv", "sv2")):
    monkeypatch.setattr(config, "REDI_ITEM_URL", BASE)
    it = make_item(db, people, protocol="6190049", cad=CAD, surveyors=surveyors)
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}?back=%2Fqc%3Ftab%3Dtodo&queue=1").text
    return it, html


def test_cadcode_single_text_with_copy(db, people, monkeypatch):
    _, html = _qo(db, people, monkeypatch)
    info = _info(html)
    assert re.search(r'<h1 class="qo-cad[^"]*" id="qo-cad">.*?' + re.escape(CAD) + r"</h1>", info, re.S)
    assert "ws-cad" not in info and "<span>999</span>" not in info            # კუბიკები / სეგმენტები აღარ არის
    assert f'class="copy-btn qo-cad-copy" data-copy="{CAD}"' in info


def test_redi_copies_protocol_number_only(db, people, monkeypatch):
    _, html = _qo(db, people, monkeypatch)
    info = _info(html)
    assert 'class="qo-redi" data-copy="6190049" data-copy-ok="ნომერი დაკოპირდა"' in info
    assert BASE not in html and "redi-link" not in info and "redi-copy" not in info
    assert 'aria-label="REDI ბმულის კოპირება"' not in info


def test_protocol_number_has_no_copy_icon(db, people, monkeypatch):
    _, html = _qo(db, people, monkeypatch)
    line = _info(html).split('<div class="qo-proto-line">', 1)[1].split("</div>", 1)[0]
    assert "ოქმი 6190049" in line and "copy-btn" not in line and "i-copy" not in line


def test_state_and_kind_together(db, people, monkeypatch):
    _, html = _qo(db, people, monkeypatch)
    pair = _info(html).split('<span class="qo-pair">', 1)[1].split("</span></span>", 1)[0]
    assert 'class="chip' in pair and "გასავლელი" in pair and pair.rstrip().endswith("სისტემური")


def test_three_surveyors_one_edit_button(db, people, monkeypatch):
    _, html = _qo(db, people, monkeypatch, surveyors=("sv", "sv2", "other"))
    info = _info(html)
    assert info.count('class="qo-sv-name"') == 3
    assert info.count('data-open-dialog="qo-sv-dlg"') == 1 and 'id="qo-sv-dirty" hidden' in info


def test_other_views_share_header_redi_copies_number(db, people, monkeypatch):
    """T-056: რიგის გარეთ / ადმინს — იგივე T-049 სათაური; REDI აკოპირებს ოქმის ნომერს (REDI-ზე არ გადადის)."""
    it, _ = _qo(db, people, monkeypatch)
    url = f'{BASE}6190049'
    for who, role in (("op", D.QC_OPERATOR), ("admin", D.ADMIN)):
        html = login(people[who], role).get(f"/items/{it.id}").text
        assert "qo-info" in html and 'class="qo-uni"' in html and 'class="qo-ws"' not in html, who
        assert 'class="qo-redi" data-copy="6190049"' in html, who
        assert f'href="{url}"' not in html and "redi-copy" not in html, who
