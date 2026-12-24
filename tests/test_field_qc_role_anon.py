# -*- coding: utf-8 -*-
"""🔐 P1 (2026-11-21, სალომე): ამზომველი და საველე მენეჯერი QC-ის მონაწილეობას ხედავენ მხოლოდ როგორც „ხარისხის
კონტროლი“ — არა „QC ოპერატორი“ / „QC მენეჯერი“, არა სახელი / ID, არა QC მენეჯერ ⇄ ოპერატორის შიდა გადამისამართება.
ყველა GET (HTML, HTMX, JSON, Excel) + ელფოსტა, ორივე ველის როლით. QC-ის ხედი — უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
import json

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import EmailMessage, QcEvent
from tests.conftest import make_item
from tests.conftest import inflight_return  # T-064
from tests.test_decision_change import _do
from tests.test_field_operator_identity import FIELD, bodies, login, urls, world  # noqa: F401  (fixture)

ROLE_WORDS = ("QC ოპერატორ", "QC მენეჯერ", "QC-ის ოპერატორ", "QC-ის მენეჯერ")
QCM_SYNTH = "Levan Qcm-Synthetic"                        # world-ის QC მენეჯრის გამოგონილი სახელი (როლის სიტყვის გარეშე)
# ✅ სალომე, 2026-12-24: QC მენეჯერის როლით შესრულებული მოქმედება ველს — „სახელი · QC მენეჯერი“, მხოლოდ ამ ფორმით
QCM_SIGN = f"{QCM_SYNTH} · {D.ROLE_SHORT[D.QC_MANAGER]}"
QCM_NAME = "ზურაბ ქვრივიშვილი"                          # world-ის ოპერატორი; QC მენეჯერი — conftest
INTERNAL = "შიდა: გადაამოწმე GEO კოდი"
FIELD_NOTE = "ამზომველს: ატვირთეთ ახალი ფოტო"


@pytest.fixture()
def world2(db, people, world):
    op = world["op"]
    people["qcm"].full_name = QCM_SYNTH                  # conftest-ის სახელი („QC მენეჯერი“) როლის სიტყვას ემთხვევა
    it = make_item(db, people, protocol="6107004", cad="202.51.12.40.704.001")
    it.operator_id = op.id
    db.commit()
    _do(db, it, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="საზღვარი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    _do(db, it, op, D.QC_OPERATOR, "operator_dispute_stand", comment="რჩება")      # T-063: ჯერ ოპერატორი
    inflight_return(db, it, people["qcm"], INTERNAL)
    _do(db, it, op, D.QC_OPERATOR, "operator_return_to_field", comment=FIELD_NOTE, notify="on")
    assert it.state == D.AWAITING_FIELD
    world["items"].append(it)
    return world


def _api_without_qcm_author(url, text):
    """API (Codex QA P2, 2026-12-24): QC მენეჯერის როლით შესრულებული მოქმედების `author` — სახელით (role: qc_manager);
    მხოლოდ ეს ველი ამოიღება შემოწმებამდე — სხვაგან QC მენეჯრის სახელი ისევ გაჟონვაა."""
    if not url.startswith("/api/items/"):
        return text
    try:
        d = json.loads(text)
    except ValueError:
        return text
    if isinstance(d, dict) and isinstance(d.get("history"), list):
        d["history"] = [{k: v for k, v in h.items() if not (k == "author" and h.get("role") == D.QC_MANAGER)}
                        for h in d["history"]]
    return json.dumps(d, ensure_ascii=False)


def _role_hits(text):
    text = " ".join(text.split()).replace(QCM_SIGN, "")   # QC მენეჯერის საკუთარი მოქმედება — დასაშვები ფორმა
    return [w for w in ROLE_WORDS if w in text]


@pytest.mark.parametrize("who,role", [(w[0], r) for w, r in FIELD])
def test_field_sees_only_quality_control(db, people, world2, who, role):
    op, items = world2["op"], world2["items"]
    c = login(people[who], role)
    targets, _ = urls(items, op, db)
    bad = {}
    for u in targets:
        for hx in (False, True):
            r = c.get(u, headers={"hx-request": "true"} if hx else {}, follow_redirects=True)
            t = _api_without_qcm_author(u, bodies(r))
            f = _role_hits(t) + [x for x in (INTERNAL, people["qcm"].full_name)
                                 if x in " ".join(t.split()).replace(QCM_SIGN, "")]
            if f:
                bad[f"{u}{' [hx]' if hx else ''} ({r.status_code})"] = f
    for m in db.scalars(select(EmailMessage).where(EmailMessage.to_user_id == people[who].id)):
        f = _role_hits(f"{m.subject} {m.html} {m.text}") + [x for x in (INTERNAL,) if x in (m.html or "") + (m.text or "")]
        f += [QCM_SYNTH] if QCM_SYNTH in f"{m.subject} {m.html} {m.text}".replace(QCM_SIGN, "") else []
        if f:
            bad[f"email #{m.id} {m.kind}"] = f
    page = c.get(f"/items/{items[-1].id}").text
    assert FIELD_NOTE in page and D.QC_ANON_LABEL in page                 # ოფიციალური შენიშვნა — ჩანს, ავტორი ანონიმური
    assert D.FIELD_EVENT_LABELS["operator_returned_to_field"] in page    # „ხარისხის კონტროლი: დაბრუნდა შენიშვნით“
    assert people["sv"].full_name in page                                 # ამზომველის მონაწილეობა — რჩება
    assert QCM_SIGN in " ".join(c.get(f"/items/{items[1].id}").text.split())   # qcm_stand — QC მენეჯერი სახელით
    assert not bad, bad


def test_qc_views_unchanged(db, people, world2):
    it = world2["items"][-1]
    qcm = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert D.EVENT_LABELS["operator_returned_to_field"] in qcm and INTERNAL in qcm
    assert D.EVENT_LABELS["qcm_returned_to_operator"] in qcm
    acts = [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id))]
    assert "qcm_returned_to_operator" in acts and "operator_returned_to_field" in acts   # მოვლენები არ იშლება


def test_no_field_visible_event_label_names_a_qc_role():
    """ველისთვის ხილული ყველა მოვლენის წარწერა (scope.QC_INTERNAL_EVENTS-ის გარდა) — QC-ის როლის გარეშე; ახალი
    მოვლენა ველის ანონიმური წარწერის გარეშე ამ ტესტს ჩააგდებს."""
    from app import scope
    bad = {k: v for k, v in D.FIELD_EVENT_LABELS.items()
           if k not in scope.QC_INTERNAL_EVENTS and any(w in v for w in ROLE_WORDS)}
    assert not bad, bad
    assert "ხარისხის კონტროლ" in D.FIELD_STATE_LABELS[D.AWAITING_QCM] and not any(w in D.FIELD_STATE_LABELS[D.AWAITING_QCM] for w in ROLE_WORDS)
