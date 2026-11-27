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


def test_detail_page_redi_copies_protocol_number(db, people, monkeypatch):
    """T-056 (სალომე): ოქმის დეტალზე REDI ყველა ხედში აკოპირებს ოქმის ნომერს; ხილვადობის პირობა — უცვლელი (REDI_ITEM_URL)."""
    monkeypatch.setattr(config, "REDI_ITEM_URL", BASE)
    it = make_item(db, people, protocol="6123456")
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()                                                     # ველს მხოლოდ გაგზავნილი ოქმი უჩანს
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        html = login(people[who], role).get(f"/items/{it.id}").text
        assert 'class="qo-redi" data-copy="6123456"' in html, who
        assert f'href="{BASE.replace("&", "&amp;")}6123456"' not in html, who   # ცოცხალი REDI ბმული / URL-ის კოპირება — აღარ
    monkeypatch.setattr(config, "REDI_ITEM_URL", "")
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    assert "qo-redi" not in html and "redi-link" not in html and "redi-copy" not in html
