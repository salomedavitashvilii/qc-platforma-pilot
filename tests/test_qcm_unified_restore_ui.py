# -*- coding: utf-8 -*-
"""QC მენეჯერის ერთიანი ფორმა — UI: სერვერის შეცდომის შემდეგ ექვსივე ველი შევსებულია (decision, surveyor_comment, marks,
operator_comment, manager_required, notify). მხოლოდ გამოგონილი მონაცემი."""
import re

from app import domain as D
from test_preqc_access import login
from test_qcm_code_decisions import disputed, post, state


def _checked(html, name, value):
    m = re.search(r'<input[^>]*name="%s"[^>]*value="%s"[^>]*>' % (name, value), html)
    return bool(m) and " checked" in m.group(0)


def test_server_error_keeps_all_six_fields(db, people):
    iid = disputed(db, people, "7810101")
    with login(people["qcm"], D.QC_MANAGER) as c:
        r = post(c, db, iid, action="qcm_submit", decision="qcm_stand", surveyor_comment="ახსნა <ამზომველს>",
                 marks=["correct", "wrong_defect"], operator_comment="შენიშვნა \"ოპერატორს\"",   # „სწორია“ + სხვა → შეცდომა
                 manager_required="on", notify="on")
    assert r.status_code == 200 and state(db, iid)[0] == D.AWAITING_QCM
    h = r.text
    assert _checked(h, "decision", "qcm_stand") and not _checked(h, "decision", "qcm_field_right")
    assert ">ახსნა &lt;ამზომველს&gt;</textarea>" in h                                     # escape-ით
    assert _checked(h, "marks", "correct") and _checked(h, "marks", "wrong_defect") and not _checked(h, "marks", "missed_defect")
    assert 'value="შენიშვნა &#34;ოპერატორს&#34;"' in h
    assert _checked(h, "manager_required", "on")
    if 'name="notify"' in h:
        assert _checked(h, "notify", "on")


def test_fresh_form_is_empty(db, people):
    iid = disputed(db, people, "7810102")
    with login(people["qcm"], D.QC_MANAGER) as c:
        h = c.get(f"/items/{iid}").text
    assert not any(_checked(h, "decision", v) for v in ("qcm_stand", "qcm_field_right", "qcm_both_right"))
    assert not _checked(h, "marks", "correct") and not _checked(h, "manager_required", "on")
