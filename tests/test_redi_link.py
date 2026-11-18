# -*- coding: utf-8 -*-
"""REDI ბმული ოქმის გვერდზე (2026-11-17): ოქმის ნომერი → REDI ახალ ჩანართში (target=_blank, rel=noopener); მხოლოდ
ციფრებიანი ნომერი; გამორთვა — ცარიელი QCP_REDI_ITEM_URL. მხოლოდ გამოგონილი მონაცემი."""
from app import config
from app import domain as D
from app.templating import redi_url
from app.workflow import apply
from tests.conftest import make_item
from tests.test_preqc_access import login

BASE = "https://api.napr.gov.ge/lr/redi?pid=101&bid=gl_wf_frames:12916&FRAME=REDI.VIEW.PAGE&MENU=VIEW&ITEM_ID="


def test_url_only_for_digit_protocols(monkeypatch):
    monkeypatch.setattr(config, "REDI_ITEM_URL", BASE)
    assert redi_url("6100001") == BASE + "6100001" and redi_url(" 6100001 ") == BASE + "6100001"
    assert redi_url("D-123") is None and redi_url("12&x=1") is None and redi_url(None) is None
    monkeypatch.setattr(config, "REDI_ITEM_URL", "")
    assert redi_url("6100001") is None


def test_detail_page_links_to_redi_in_new_tab(db, people, monkeypatch):
    monkeypatch.setattr(config, "REDI_ITEM_URL", BASE)
    it = make_item(db, people, protocol="6123456")
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()                                                     # ველს მხოლოდ გაგზავნილი ოქმი უჩანს
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        html = login(people[who], role).get(f"/items/{it.id}").text
        assert f'href="{BASE.replace("&", "&amp;")}6123456" target="_blank" rel="noopener noreferrer"' in html, who
    monkeypatch.setattr(config, "REDI_ITEM_URL", "")
    assert "redi-link" not in login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text


def test_copy_fallback_has_exact_url(db, people, monkeypatch):
    """სათადარიგო: „REDI ბმულის კოპირება“ — ზუსტად იგივე URL, რაც ბმულში (data-copy), cookie / ტოკენის გარეშე."""
    monkeypatch.setattr(config, "REDI_ITEM_URL", BASE)
    it = make_item(db, people, protocol="6184831")
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    url = f'{BASE.replace("&", "&amp;")}6184831'
    assert f'href="{url}" target="_blank"' in html and f'data-copy="{url}"' in html
    assert 'aria-label="REDI ბმულის კოპირება"' in html
    monkeypatch.setattr(config, "REDI_ITEM_URL", "")
    assert "redi-copy" not in login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
