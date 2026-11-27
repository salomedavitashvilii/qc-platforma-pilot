# -*- coding: utf-8 -*-
"""T-056: T-049-ის სათაური და „ოქმის ინფორმაცია“ ოქმის ყველა სხვა ხედზე (.qo-uni). ფორმები, უფლებები, ბიზნესლოგიკა,
API და DB უცვლელია. მხოლოდ გამოგონილი მონაცემი."""
import re

from app import config
from app import domain as D
from app.workflow import apply
from tests.conftest import make_item
from tests.test_preqc_access import login

CAD = "999.36.11.36.008.177"
ORIGIN = {"origin": "http://testserver"}


def _sent(db, people, protocol="6156001", managers=("mgr",)):
    it = make_item(db, people, protocol=protocol, cad=CAD, managers=managers)
    apply(db, it, people["op"], D.QC_OPERATOR, "send",
          {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "ხარვეზი X"})
    db.commit()
    return it


def _info(html):
    s = html.index('<section class="card qo-info"')
    return html[s:html.index("</section>", s)]


def test_queue_g0_unchanged(db, people, monkeypatch):
    monkeypatch.setattr(config, "REDI_ITEM_URL", "https://redi.example.com/v?ID=")
    it = make_item(db, people, protocol="6156000", cad=CAD)
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}?back=%2Fqc%3Ftab%3Dtodo&queue=1").text
    assert 'class="qo-ws"' in html and 'class="qo-uni"' not in html
    assert "qo-more" not in html and 'id="qo-sv-dlg"' in html and "data-qo-guard" in html
    assert "ვერსია " + str(it.version) not in html                                  # ვერსია — მხოლოდ ადმინს


def test_qc_views_share_header_and_keep_forms(db, people):
    it = make_item(db, people, protocol="6156002", cad=CAD)
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        html = login(people[who], role).get(f"/items/{it.id}").text
        info = _info(html)
        assert 'class="qo-uni"' in html and 'class="qo-ws"' not in html, who
        assert re.search(r'<h1 class="qo-cad[^"]*" id="qo-cad">.*?' + re.escape(CAD) + "</h1>", info, re.S), who
        assert f'data-copy="{CAD}"' in info and "ოქმი 6156002" in info, who
        assert "qo-sv-edit" not in info and "data-saved=" not in info, who         # ✎ dialog — მხოლოდ რიგში (G0)
        assert "სრული ინფორმაცია" in info and "ბლოკი" in info, who                 # ძველი ველები — ჩაკეცილად
        assert 'name="version" value="%d"' % it.version in html, who               # კონკურენტული დაცვა უცვლელი
        assert 'id="review-form"' in html, who                                      # QC შეფასების ფორმა რჩება
        assert "QC ოპერატორი" in info, who


def test_version_badge_only_for_active_admin(db, people):
    it = make_item(db, people, protocol="6156003", cad=CAD)
    badge = f"ვერსია {it.version}</span>"
    assert badge in login(people["admin"], D.ADMIN).get(f"/items/{it.id}").text
    for who, role in (("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)):
        assert badge not in login(people[who], role).get(f"/items/{it.id}").text, who


def test_field_views_anonymous_and_collapsed_communication(db, people):
    it = _sent(db, people, managers=("mgr", "mgr2"))                                 # mgr2 — CC
    op_name = people["op"].full_name
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("mgr2", D.FIELD_MANAGER)):
        html = login(people[who], role).get(f"/items/{it.id}").text
        assert 'class="qo-uni"' in html and "qo-info" in html, who
        assert op_name not in html and "QC ოპერატორი</dt>" not in html, who          # ვინაობა არც დამალულ HTML-ში
        assert "ვერსია " not in _info(html), who
        if 'name="action" value="comment"' in html:
            assert '<details class="card qo-comm">' in html, who                     # კომუნიკაცია — ჩაკეცილი
    cc = login(people["mgr2"], D.FIELD_MANAGER).get(f"/items/{it.id}").text
    assert "(CC)" in cc


def test_coordinator_readonly_and_head_404(db, people):
    it = _sent(db, people, protocol="6156004")
    html = login(people["coord"], D.COORDINATOR).get(f"/items/{it.id}").text
    assert "qo-info" in html and 'id="review-form"' not in html and "ვერსია " not in _info(html)
    assert login(people["head"], D.HEAD_OF_SERVICE).get(f"/items/{it.id}").status_code == 404


def test_view_as_shows_viewed_role_header_and_blocks_post(db, people):
    it = _sent(db, people, protocol="6156005")
    c = login(people["admin"], D.ADMIN)
    assert c.post("/view-as/start", data={"user_id": str(people["sv"].id), "role": D.SURVEYOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    html = c.get(f"/items/{it.id}").text
    assert "qo-info" in html and people["op"].full_name not in html and "ვერსია " not in _info(html)
    r = c.post(f"/items/{it.id}/action", data={"action": "comment", "comment": "x", "version": it.version},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code in (303, 403) and not any(e.action == "comment" for e in it.events)


def test_closed_item_has_no_work_forms(db, people):
    it = _sent(db, people, protocol="6156006")
    apply(db, it, people["sv"], D.SURVEYOR, "field_respond", {"version": it.version, "response": D.R_CORRECTED})
    apply(db, it, people["op"], D.QC_OPERATOR, "qc_confirm", {"version": it.version})
    db.commit()
    assert it.state == D.CLOSED
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text            # დასრულებული — ველს პასუხის ფორმა აღარ აქვს
    assert "qo-info" in html and 'value="field_respond"' not in html
    assert "qo-info" in login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text


def test_quick_peek_contract(db, people):
    """სწრაფი ნახვა (app.js) კითხულობს .qo-info → .qo-cad / .qo-proto / .qo-flags / :scope > .qo-kv და .stepper / .timeline."""
    it = _sent(db, people, protocol="6156007")
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    info = _info(html)
    for cls in ('class="qo-cad', 'class="qo-proto"', 'class="qo-flags"', '<dl class="qo-kv">'):
        assert cls in info, cls
    assert 'class="stepper"' in html and 'class="timeline' in html
    js = open("app/static/js/app.js", encoding="utf-8").read()
    assert "doc.querySelector('.qo-info')" in js and "':scope > .qo-kv'" in js


def test_quick_peek_full_info_six_fields_and_primary_manager(db, people):
    """Codex NO-GO 52d886c: სწრაფი ნახვა იღებს .qo-more-ის ექვს ველს (სერვერის პირობებით); „(პასუხისმგებელი)“ + CC."""
    import datetime as dt
    it = _sent(db, people, protocol="6156008", managers=("mgr", "mgr2"))
    it.field_status, it.protocol_creator_name = "საველე X", "შემდგენი Y"
    it.assigned_at = dt.datetime(2026, 11, 1, 9, 0)
    it.first_sent_at = it.checked_at + dt.timedelta(hours=1)
    db.commit()
    js = open("app/static/js/app.js", encoding="utf-8").read()
    assert "'.qo-more > .qo-kv > div'" in js
    qcm = _info(login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text)
    more = qcm[qcm.index('<details class="qo-more">'):]
    for label in ("ბლოკი", "ზონა / სექტორი", "საველე წარმოება", "ოქმის შემდგენი", "დაინიშნა", "პირველად გაიგზავნა"):
        assert f"{label}" in more, label
    assert "(პასუხისმგებელი)" in qcm and "(CC)" in qcm
    field = _info(login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text)
    assert "დაინიშნა" not in field and "ოქმის შემდგენი" in field                     # show_operator — ველს არა
    assert "(პასუხისმგებელი)" in field


def test_queue_keeps_t049_manager_label(db, people):
    it = make_item(db, people, protocol="6156009", cad=CAD, managers=("mgr", "mgr2"))
    info = _info(login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}?back=%2Fqc%3Ftab%3Dtodo&queue=1").text)
    assert "(პასუხისმგებელი)" not in info and "(CC)" in info


def test_quick_peek_is_read_only():
    """Codex (ab1ab6b, Edge): სწრაფ ნახვაში გადმოტანილ ბარათებში ფორმები აღარ ხვდება — ყველა ნაწილი ro()-ს გადის."""
    js = open("app/static/js/app.js", encoding="utf-8").read()
    peek = js[js.index("function openPeek"):js.index(".catch(function (e)", js.index("function openPeek"))]
    assert "querySelectorAll('form, dialog, button, input, select, textarea')" in peek
    assert "parts.push(ro(c))" in peek and "ro(tl)" in peek and "parts.push(ro(n))" in peek
    assert "c.outerHTML" not in peek and "tl.outerHTML" not in peek and "parts.push(n.outerHTML)" not in peek
