# -*- coding: utf-8 -*-
"""⏸ „დაზუსტება“ დროებით დამალულია (2026-11-11): ახალი არჩევა / ცვლილება / „დამატებითი კითხვა“ — არა,
სერვერზეც (ძველი ფორმა / პირდაპირი მოთხოვნა). არსებული ოქმები, მათი სტატუსი და ისტორია — უცვლელი,
სიებში ჩანს, ოპერატორი ძველ დაზუსტებას ასრულებს. მხოლოდ გამოგონილი მონაცემი."""
import re

import pytest

from app import domain as D
from app import workflow
from app.models import Setting, VerdictRequest
from app.workflow import WorkflowError, apply, available_actions
from conftest import make_item
from test_preqc_access import login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

OFF = workflow.CLARIFICATION_OFF


def act(db, item, user, role, action, **form):
    form.setdefault("version", item.version)
    apply(db, item, user, role, action, form)
    db.commit()
    db.refresh(item)


def legacy_clarification(db, people, answered=True, protocol="7100001"):
    """ოქმი, რომელსაც „დაზუსტება“ დამალვამდე გაეგზავნა (სინთეტიკური ისტორია)."""
    it = make_item(db, people, protocol=protocol)
    with workflow.clarification_allowed():
        act(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.CLARIFICATION, qc_comment="რომელი შენობაა? (სინთ.)")
    if answered:
        act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ANSWER, comment="ძირითადი (სინთ.)")
    return it


def test_flag_is_off_and_choices_exclude_clarification():
    assert workflow.CLARIFICATION_ENABLED is False
    assert D.CLARIFICATION not in workflow.verdict_choices() and D.CLARIFICATION in D.VERDICTS   # domain უცვლელია
    assert set(workflow.verdict_choices()) == {D.POSITIVE, D.NEGATIVE, D.RECOMMENDATION}


# ── სერვერი: ძველი ფორმა / პირდაპირი მოთხოვნა ──
@pytest.mark.parametrize("action", ["send", "save_review"])
def test_send_or_save_with_clarification_is_refused(db, people, action):
    it = make_item(db, people)
    with pytest.raises(WorkflowError, match=OFF):
        act(db, it, people["op"], D.QC_OPERATOR, action, verdict=D.CLARIFICATION, qc_comment="x")
    db.rollback()
    db.refresh(it)
    assert it.verdict is None and it.state == D.PENDING


def test_change_and_request_to_clarification_are_refused(db, people):
    it = make_item(db, people)
    act(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    with pytest.raises(WorkflowError, match=OFF):
        act(db, it, people["qcm"], D.QC_MANAGER, "change_verdict", new_verdict=D.CLARIFICATION, comment="მიზეზი")
    db.rollback()
    with pytest.raises(WorkflowError, match=OFF):
        act(db, it, people["op"], D.QC_OPERATOR, "request_verdict_change", new_verdict=D.CLARIFICATION, comment="მიზეზი")
    db.rollback()
    db.refresh(it)
    assert it.verdict == D.NEGATIVE and db.query(VerdictRequest).count() == 0


def test_old_pending_request_to_clarification_can_only_be_rejected(db, people):
    it = make_item(db, people)
    act(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    with workflow.clarification_allowed():
        act(db, it, people["op"], D.QC_OPERATOR, "request_verdict_change", new_verdict=D.CLARIFICATION, comment="ძველი")
    with pytest.raises(WorkflowError, match=OFF):
        act(db, it, people["qcm"], D.QC_MANAGER, "approve_verdict_change", comment="კი")
    db.rollback()
    db.refresh(it)
    assert it.verdict == D.NEGATIVE and db.query(VerdictRequest).one().status == "pending"   # არაფერი შეიცვალა
    act(db, it, people["qcm"], D.QC_MANAGER, "reject_verdict_change", comment="დაზუსტება გამორთულია")
    assert db.query(VerdictRequest).one().status == "rejected"


def test_clarify_again_is_hidden_and_refused(db, people):
    it = legacy_clarification(db, people)
    acts = available_actions(db, it, people["op"], D.QC_OPERATOR)
    assert "resolve_clarification" in acts and "clarify_again" not in acts
    with pytest.raises(WorkflowError):                  # მოქმედება აღარ არის დაშვებული — სერვერი უარყოფს
        act(db, it, people["op"], D.QC_OPERATOR, "clarify_again", comment="კიდევ?")
    db.rollback()
    db.refresh(it)
    assert it.verdict == D.CLARIFICATION and it.state == D.AWAITING_QC


# ── არსებული ოქმები: არ იკარგება, სტატუსი არ იცვლება, სრულდება ──
def test_existing_clarification_keeps_status_and_can_be_resolved(db, people):
    it = legacy_clarification(db, people)
    assert it.verdict == D.CLARIFICATION and it.state == D.AWAITING_QC                      # ავტომატურად არ იცვლება
    act(db, it, people["op"], D.QC_OPERATOR, "resolve_clarification", new_verdict=D.NEGATIVE, qc_comment="ატვირთეთ")
    assert it.verdict == D.NEGATIVE and it.clarified and it.checked_at is not None


def test_field_can_still_answer_an_existing_question(db, people):
    it = legacy_clarification(db, people, answered=False)
    assert it.state == D.AWAITING_FIELD
    act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ANSWER, comment="პასუხი (სინთ.)")
    assert it.state == D.AWAITING_QC and it.verdict == D.CLARIFICATION


@pytest.mark.parametrize("who,role,path", [("op", D.QC_OPERATOR, "/qc"), ("sv", D.SURVEYOR, "/field"),
                                           ("mgr", D.FIELD_MANAGER, "/field"), ("admin", D.ADMIN, "/qc")])
def test_existing_clarification_items_stay_in_lists(db, people, who, role, path):
    it = legacy_clarification(db, people, answered=False)
    with login(people[who], role) as c:
        html = c.get(path + "?tab=sent").text if path == "/qc" else c.get(path).text
        detail = c.get(f"/items/{it.id}")
    assert listed(html, it.protocol_number)
    assert detail.status_code == 200 and "დაზუსტება" in detail.text                      # სტატუსი ჭეშმარიტად ჩანს


# ── UI: არჩევის ადგილები ყველა როლისთვის ──
def _options(html, name):
    m = re.search(r'<select[^>]*name="%s"[^>]*>(.*?)</select>' % name, html, flags=re.S)
    return m.group(1) if m else ""


@pytest.mark.parametrize("who,role", [("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR),
                                      ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE),
                                      ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_no_clarification_option_for_any_role(db, people, who, role):
    it = make_item(db, people)
    with login(people[who], role) as c:
        pages = {p: c.get(p) for p in ("/", "/qc", "/checked", "/field", "/stats", f"/items/{it.id}")}
    for p, r in pages.items():
        if r.status_code != 200:
            continue
        h = r.text
        assert 'value="clarification"' not in h, p                                   # არჩევა / ფილტრი / რადიო
        assert "დაზუსტების პროცესში" not in h and "(+დაზუსტება)" not in h, p
        assert 'name="resp_clarification"' not in h, p


def test_send_form_and_change_form_have_no_clarification(db, people):
    it = make_item(db, people)
    with login(people["op"], D.QC_OPERATOR) as c:
        h = c.get(f"/items/{it.id}").text
    assert 'name="verdict" value="negative"' in h and 'value="clarification"' not in h
    act(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="x")
    with login(people["qcm"], D.QC_MANAGER) as c:
        h = c.get(f"/items/{it.id}").text
    assert 'name="new_verdict" value="positive"' in h and 'value="clarification"' not in h


def test_direct_http_send_with_clarification_is_refused(db, people):
    it = make_item(db, people)
    with login(people["op"], D.QC_OPERATOR) as c:
        r = c.post(f"/items/{it.id}/action", data={"action": "send", "version": it.version, "verdict": D.CLARIFICATION,
                                                   "qc_comment": "x", "back": "/qc"},
                   headers={"Origin": "http://testserver"}, follow_redirects=False)
    db.expire_all()
    assert db.get(type(it), it.id).verdict is None and r.status_code in (200, 303, 400, 409)


def test_admin_settings_keep_stored_clarification_responses(db, people):
    row = db.get(Setting, "allowed_responses") or Setting(key="allowed_responses")
    row.value = {D.NEGATIVE: [D.R_CORRECTED], D.RECOMMENDATION: [D.R_ACKNOWLEDGE], D.CLARIFICATION: [D.R_ANSWER]}
    db.add(row)
    db.commit()
    with login(people["admin"], D.ADMIN) as c:
        assert 'name="resp_clarification"' not in c.get("/admin/settings").text
        c.post("/admin/settings", data={"resp_negative": [D.R_CORRECTED, D.R_DISAGREE], "resp_recommendation": [D.R_ACKNOWLEDGE],
                                         "default_pct": "70", "per_operator": "450", "preqc_lag_days": "2"},
               headers={"Origin": "http://testserver"}, follow_redirects=False)
    db.expire_all()
    v = db.get(Setting, "allowed_responses").value
    assert v[D.CLARIFICATION] == [D.R_ANSWER] and v[D.NEGATIVE] == [D.R_CORRECTED, D.R_DISAGREE]


def test_reenabling_restores_everything(monkeypatch):
    monkeypatch.setattr(workflow, "CLARIFICATION_ENABLED", True)
    assert workflow.verdict_choices() == D.VERDICTS
