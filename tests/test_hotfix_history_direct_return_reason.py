# -*- coding: utf-8 -*-
"""HOTFIX 2026-12-09 (ისტორია): QC მენეჯრის / ადმინის პირდაპირი „დაბრუნების“ მიზეზი ისტორიაშიც ჩანს (ოქმის გვერდის
„ისტორია“, API, „რეაგირების ისტორია“) — ნეიტრალური წარწერის ნაცვლად; ველს QC-ის სახელები დაფარულია. ოპერატორის
მოთხოვნის შიდა მიზეზი — არა. ბაზაში არაფერი იცვლება. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import json

import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcEvent, QcItem
from app.services import decision_change as C, legacy_privacy as LP, response_history
from tests.conftest import ctx as mk_ctx, make_item, make_user
from tests.test_decision_change import _do
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}
REASON = ("ოქმი ხელის მოწერის გარეშეა დასრულებული 7501. ამის გარდა, დაკავშირებული ოქმის შენიშვნაში უნდა ეწეროს "
          "კონკრეტულად რა გაასწორეთ.")
LABEL = "არ არის გასწორებული — დაბრუნება."


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _history_html(html):
    return html.split("<h2>ისტორია</h2>", 1)[1]


def _scenario(db, people, n, legacy=True, reason=REASON, **extra):
    """ისტორიული იმპორტი (ველის პასუხით) → პლატფორმაზე „QC-მ დაადასტურა“ → QC მენეჯრის პირდაპირი დაბრუნება."""
    it = make_item(db, people, protocol=f"750100{n}", cad=f"202.51.12.40.750.00{n}")
    it.is_legacy, it.verdict, it.state = legacy, D.NEGATIVE, D.AWAITING_QC
    it.field_response, it.first_sent_at = D.R_CORRECTED, dt.datetime(2026, 10, 23, 16, 58)
    db.add(QcEvent(item_id=it.id, action="legacy_import", approx=True, comment="იმპორტი"))
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    r = login(people["qcm"], D.QC_MANAGER).post(f"/items/{it.id}/decision-change/direct",
                                                data={"to": C.RETURN, "reason": reason, **extra}, headers=SAME,
                                                follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    db.expire_all()
    return db.get(QcItem, it.id)


def _ev(db, it):
    return db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed"))


@pytest.mark.parametrize("legacy", [True, False], ids=["legacy", "new"])
def test_direct_return_reason_in_history_for_field_roles(db, people, legacy):
    it = _scenario(db, people, 1 if legacy else 2, legacy)
    ev = _ev(db, it)
    assert ev.comment == LABEL                                          # ბაზა — უცვლელი
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[key], role)
        page = c.get(f"/items/{it.id}")
        assert page.status_code == 200, key
        hist = _history_html(page.text)
        assert REASON in hist and LABEL not in hist, key                # ① ისტორია — მიზეზი
        assert "QC-ის შენიშვნა — რა დარჩა გასასწორებელი" in page.text      # ბარათი (PR #41) — უცვლელად
        api = c.get(f"/api/items/{it.id}").json()["history"]            # ② API
        assert any(h["comment"] == REASON for h in api) and not any(h["comment"] == LABEL for h in api), key
        rh = response_history.history(db, mk_ctx(people[key], role), it)  # ③ რეაგირების ისტორია
        assert any(x["kind"] == "qc_return" and x["comment"] == REASON for x in rh), key
        # ✅ სალომე, 2026-12-24: QC მენეჯერის როლით შესრულებული დაბრუნება — ავტორი სახელით და როლით
        sign = f"{people['qcm'].full_name} · {D.ROLE_SHORT[D.QC_MANAGER]}"
        assert sign in " ".join(hist.split()), key
        assert any(x["kind"] == "qc_return" and x["author"] == sign for x in rh), key


def test_qc_staff_names_inside_reason_masked_for_field_only(db, people):
    qcm = make_user(db, "თამარ კვარაცხელია", D.QC_MANAGER)
    db.commit()
    it = _scenario(db, people, 3, True, reason="ხელმოწერა აკლია 7501 — თამარ კვარაცხელიამ შეამოწმა.")
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[key], role)
        hist = _history_html(c.get(f"/items/{it.id}").text)
        assert "ხელმოწერა აკლია 7501" in hist and "კვარაცხელია" not in hist and LP.MASK in hist, key
        api = json.dumps(c.get(f"/api/items/{it.id}").json(), ensure_ascii=False)
        assert "კვარაცხელია" not in api and "ხელმოწერა აკლია 7501" in api, key
    qhtml = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "თამარ კვარაცხელიამ შეამოწმა" in qhtml and qcm.id                # QC — სრული ტექსტი


def test_surveyor_note_keeps_priority_in_history(db, people):
    it = _scenario(db, people, 4, True, surveyor_note="ამზომველს — ცალკე განმარტება 7501")
    hist = _history_html(login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text)
    assert "ამზომველს — ცალკე განმარტება 7501" in hist and REASON not in hist


def test_operator_request_internal_reason_never_in_field_history(db, people):
    it = make_item(db, people, protocol="7501005", cad="202.51.12.40.750.005")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია 7501")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა 7501")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შიდა მიზეზი 7501", to=C.RETURN)
    C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    assert not db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id)).direct
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[key], role)
        assert "შიდა მიზეზი 7501" not in c.get(f"/items/{it.id}").text, key
        assert "შიდა მიზეზი 7501" not in json.dumps(c.get(f"/api/items/{it.id}").json(), ensure_ascii=False), key


@pytest.mark.parametrize("legacy", [True, False], ids=["legacy", "new"])
def test_direct_return_reason_in_history_for_qc_and_admin(db, people, legacy):
    """HOTFIX 2026-12-10: ადმინი / QC მენეჯერი / QC ოპერატორი — ისტორიის ბარათზე სრული მიზეზი, წარწერის ნაცვლად."""
    it = _scenario(db, people, 6 if legacy else 7, legacy)
    assert _ev(db, it).comment == LABEL                                 # ბაზა — უცვლელი
    for key, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)):
        c = login(people[key], role)
        page = c.get(f"/items/{it.id}")
        assert page.status_code == 200, key
        hist = _history_html(page.text)
        assert REASON in hist and LABEL not in hist, key
        api = c.get(f"/api/items/{it.id}").json()["history"]
        assert any(h["comment"] == REASON for h in api) and not any(h["comment"] == LABEL for h in api), key


def test_operator_request_reason_not_substituted_for_qc(db, people):
    """ოპერატორის მოთხოვნით შეცვლა (direct = False) — ჩანაცვლება არ ხდება (მხოლოდ პირდაპირი ფორმა)."""
    it = make_item(db, people, protocol="7501008", cad="202.51.12.40.750.008")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია 7501")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა 7501")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შიდა მიზეზი 7508", to=C.RETURN)
    C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    ev = _ev(db, it)
    out = LP.events_for(D.ADMIN, [ev], db, it)
    assert out[0] is ev


def test_qc_and_admin_see_full_reason_and_surveyor_note(db, people):
    """PR #43 QA P2: surveyor_note-ით პირდაპირი დაბრუნება — QC / ადმინს სრული მიზეზიც და განმარტებაც; ველს — უცვლელად."""
    NOTE = "ამზომველს — ცალკე განმარტება 7509"
    it = _scenario(db, people, 9, True, surveyor_note=NOTE)
    for key, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)):
        c = login(people[key], role)
        hist = _history_html(c.get(f"/items/{it.id}").text)
        assert REASON in hist and NOTE in hist and LABEL not in hist, key
        api = c.get(f"/api/items/{it.id}").json()["history"]
        assert any(REASON in (h["comment"] or "") and NOTE in (h["comment"] or "") for h in api), key
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[key], role)
        hist = _history_html(c.get(f"/items/{it.id}").text)
        assert NOTE in hist and REASON not in hist, key
        assert REASON not in json.dumps(c.get(f"/api/items/{it.id}").json(), ensure_ascii=False), key


ALL_ROLES = (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR), ("sv", D.SURVEYOR),
             ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE))


@pytest.mark.parametrize("with_note", [False, True], ids=["no_note", "surveyor_note"])
def test_p1_role_allowlist_matrix(db, people, with_note):
    """PR #43 QA P1: სრული მიზეზი მხოლოდ allowlist-ს (ადმინი / QC მენეჯერი / QC ოპერატორი); ველი — უცვლელად;
    კოორდინატორი და სხვა როლები — PR #43-მდე არსებული ქცევა (ჩანაცვლება არა)."""
    assert set(r for _, r in ALL_ROLES) == set(D.ROLES)               # ახალი როლი → ამ მატრიცის განახლება
    assert LP.QC_RETURN_REASON_ROLES == {D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR}
    NOTE = "ამზომველს — ცალკე განმარტება 7510"
    extra = {"surveyor_note": NOTE} if with_note else {}
    it = _scenario(db, people, 10 + with_note, True, **extra)
    ev = _ev(db, it)
    for key, role in ALL_ROLES:
        c = login(people[key], role)
        page, api = c.get(f"/items/{it.id}"), c.get(f"/api/items/{it.id}")
        hist = _history_html(page.text) if page.status_code == 200 and "<h2>ისტორია</h2>" in page.text else ""
        api_hist = json.dumps(api.json().get("history", []), ensure_ascii=False) if api.status_code == 200 else ""
        if role in (D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR):
            assert page.status_code == 200 and api.status_code == 200, key
            assert REASON in hist and REASON in api_hist and LABEL not in hist, key
            if with_note:
                assert NOTE in hist and NOTE in api_hist, key
        elif role in (D.SURVEYOR, D.FIELD_MANAGER):                     # PR #41/#42 — უცვლელად
            assert page.status_code == 200 and api.status_code == 200, key
            if with_note:
                assert NOTE in hist and REASON not in hist and REASON not in api.text, key
            else:
                assert REASON in hist and REASON in api_hist, key
        else:                                                           # კოორდინატორი / სამსახურის უფროსი
            assert LP.events_for(role, [ev], db, it)[0] is ev, key      # ჩანაცვლება არა — PR #43-მდე
            assert REASON not in hist and REASON not in api_hist, key
            assert "შიდა მიზეზი" not in api_hist, key
