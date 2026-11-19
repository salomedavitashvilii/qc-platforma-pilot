# -*- coding: utf-8 -*-
"""(1) ოქმის გვერდზე „კოდები“ ამზომველს და საველე მენეჯერს არ უჩანს (View As-შიც), QC როლებს — ჩანს; მონაცემი უცვლელია.
(2) QC კომენტარის ციტატა: „> “-ით დაწყებული ხაზები → span.cq; ტექსტი escape-დება; ციტატის გარეშე = linkify. გამოგონილი."""
import datetime as dt

from markupsafe import Markup
from sqlalchemy import select

from app import domain as D
from app.models import DefectCode, QcItemCode
from app.templating import linkify, qc_text
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login

COMMENT = "> ამზომველის ფრაზა\n> მეორე ხაზი\nპასუხი: <script>alert(1)</script> https://example.com/a"


def _sent_item(db, people):
    db.add(DefectCode(code="GEO-01", name="გეომეტრიის შეუსაბამობა", group="g", severity="Critical"))
    it = make_item(db, people, "8200001", "q1")
    it.verdict, it.state, it.first_sent_at, it.qc_comment = D.NEGATIVE, D.AWAITING_FIELD, dt.datetime.now(), COMMENT
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    return it


def _view_as(people, who, role):
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people[who].id), "role": role}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    return a


def test_codes_hidden_for_field_roles_only(db, people):
    it = _sent_item(db, people)
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        r = login(people[who], role).get(f"/items/{it.id}")
        assert r.status_code == 200, who
        assert "GEO-01" not in r.text and "გეომეტრიის შეუსაბამობა" not in r.text and 'class="defects"' not in r.text, who
        assert "<dt>კოდები</dt>" not in r.text, who
        assert 'class="cq"' in r.text, who                                     # კომენტარი (ციტატით) ჩანს
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert "GEO-01" in login(people[who], role).get(f"/items/{it.id}").text, who
    assert "GEO-01" not in _view_as(people, "sv", D.SURVEYOR).get(f"/items/{it.id}").text
    assert "GEO-01" in _view_as(people, "op", D.QC_OPERATOR).get(f"/items/{it.id}").text
    assert db.scalars(select(QcItemCode.code).where(QcItemCode.item_id == it.id)).all() == ["GEO-01"]   # მონაცემი უცვლელია


def test_quote_render_escapes_and_groups():
    out = str(qc_text(COMMENT))
    assert out.startswith('<span class="cq">ამზომველის ფრაზა\nმეორე ხაზი</span>')
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert '<a class="text-link" href="https://example.com/a"' in out
    assert str(qc_text("ტექსტი\n> <b>x</b>")) == 'ტექსტი<span class="cq">&lt;b&gt;x&lt;/b&gt;</span>'
    assert str(qc_text("> ა\n\n> ბ")) == '<span class="cq">ა</span><span class="cq">ბ</span>'   # ცარიელი ხაზი = ორი ციტატა


def test_plain_and_old_comments_unchanged():
    for s in ("ჩვეულებრივი კომენტარი\nმეორე ხაზი", ">5 სმ სხვაობა", "a > b", "", None):
        assert qc_text(s) == linkify(s)
    assert isinstance(qc_text("> x"), Markup)


def test_history_code_decisions_hide_codes_for_field_roles(db, people):
    from app.models import QcEvent
    it = _sent_item(db, people)
    db.add(QcEvent(item_id=it.id, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER, action="qcm_stand",
                   comment="განმარტება ამზომველს", data={"code_decisions": {"GEO-01": "stand", "DOC-03": "stand",
                                                                            "ATR-03": "field_right"}}))
    db.commit()
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        h = login(people[who], role).get(f"/items/{it.id}").text
        assert not any(c in h for c in ("GEO-01", "DOC-03", "ATR-03")), who
        assert "ხარვეზი დადასტურდა <span class=\"muted\">(2)</span>" in h and "ხარვეზი არ დადასტურდა" in h, who
        assert "განმარტება ამზომველს" in h, who                                  # შინაარსი / ისტორია რჩება
    h = _view_as(people, "sv", D.SURVEYOR).get(f"/items/{it.id}").text
    assert "DOC-03" not in h and "ATR-03" not in h
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        h = login(people[who], role).get(f"/items/{it.id}").text
        assert "DOC-03" in h and "ATR-03" in h and "QC ოპერატორი სწორია · ამზომველის ხარვეზი" in h, who
    assert "ATR-03" in _view_as(people, "op", D.QC_OPERATOR).get(f"/items/{it.id}").text
