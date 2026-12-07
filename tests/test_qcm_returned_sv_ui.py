# -*- coding: utf-8 -*-
"""QCM-RETURNED-SV — UI (სალომე, 2026-12-01). მხოლოდ გამოგონილი მონაცემი.
1) მენიუს badge „არ დათანხმებულები“ (QC მენეჯერი) ოპერატორთან დაბრუნებულს არ ითვლის (operator_return.to_decide_clause).
2) ოქმის გვერდი: „ამზომველების შეცვლა“ (set_surveyors) + ✎ „ამზომველებთან“ — მხოლოდ QC მენეჯერს / ადმინს;
   ოპერატორს და საველე მხარეს არ უჩანს.
3) /qc/disagreements: QC მენეჯერს / ადმინს ქვეჩანართი „ოპერატორთან“; ოპერატორთან მყოფ ოქმზე — „ნახვა →“."""
import re

import pytest

from app import domain as D
from tests.test_preqc_access import login
from tests.test_qcm_returned_queue_and_surveyors import two  # noqa: F401 — fixture

BADGE = re.compile(r'href="/qc/disagreements"[^\n]*?<span class="nav-label">[^<]*</span>(?:<span class="cnt hot"[^>]*>(\d+)</span>)?</a>')


def _badge(html):
    m = BADGE.search(html)
    assert m, "მენიუში „არ დათანხმებულები“ ვერ მოიძებნა"
    return int(m.group(1) or 0)


def test_qcm_nav_badge_excludes_item_waiting_at_operator(db, people, two):
    assert _badge(login(people["qcm"], D.QC_MANAGER).get("/").text) == 1


def test_qcm_nav_badge_counts_it_again_when_operator_inactive(db, people, two):
    people["op"].active = False
    db.commit()
    assert _badge(login(people["qcm"], D.QC_MANAGER).get("/").text) == 2


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_locked_item_shows_surveyor_box_and_pencil(db, people, two, who, role):
    html = login(people[who], role).get(f"/items/{two[0]}").text
    assert 'id="sv-box"' in html and 'value="set_surveyors"' in html
    assert 'data-open-details="sv-box"' in html
    assert 'value="edit"' not in html            # „რედაქტირება“ დაბლოკილია — მხოლოდ ამზომველები


@pytest.mark.parametrize("who,role", [("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_surveyor_box_hidden_from_operator_and_field(db, people, two, who, role):
    r = login(people[who], role).get(f"/items/{two[0]}")
    assert 'value="set_surveyors"' not in r.text
    assert 'id="sv-box"' not in r.text and "data-open-details" not in r.text


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_disputes_subtab_and_view_label_for_qcm(db, people, two, who, role):
    # ლუკა, 2026-12-01: QC მენეჯერს / ადმინს ქვეჩანართი „ოპერატორთან“ აღარ აქვს; ჩანს მხოლოდ გადასაწყვეტი
    c = login(people[who], role)
    main = c.get("/qc/disagreements?kind=all").text
    assert "/qc/disagreements?sub=returned" not in main and not listed(main, "7970001")
    sub = c.get("/qc/disagreements?kind=all&sub=returned").text
    assert not listed(sub, "7970001") and listed(sub, "7970002") and "ოპერატორთანაა" not in sub
    # სალომე (2026-12-03): მოქმედების სვეტი („გადაწყვეტილების მიღება →“) მოიხსნა — ოქმი იხსნება საკადასტრო კოდის ბმულით
    assert listed(main, "7970002") and "გადაწყვეტილების მიღება →" not in main and 'class="cad-link"' in main


def test_operator_disputes_labels_unchanged(db, people, two):
    html = login(people["op"], D.QC_OPERATOR).get("/qc/disagreements?kind=all&sub=returned").text
    # სალომე (2026-12-03): ღილაკი „ხელახლა განხილვა →“ და სტრიქონის ნიშნები მოიხსნა; ქვე-ჩანართი „ხელახლა გასავლელი“ რჩება
    # T-070 #5: „ოპერატორთან“ ახლა „ვისთანაა“ სვეტის ტექსტია — ნიშანი (tag) კი არ ბრუნდება
    assert "ხელახლა გასავლელი" in html and listed(html, "7970001") and "ხელახლა განხილვა →" not in html and 'class="tag tag-warn"' not in html


# --- req2 (ლუკა, 2026-12-01): ამზომველის შეცვლა ნებისმიერ მდგომარეობაში — დახურული და არქივიც ---------------------------
from tests.test_qcm_returned_sv_req2 import _item  # noqa: E402
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

HINT_SV = "იცვლება მხოლოდ ამზომველი; ოქმი ახალ ამზომველზე გადადის."
HINT_EDIT = "ამზომველის შეცვლისას ოქმი ახალ ამზომველზე გადადის."


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_closed_item_surveyors_via_edit_box(db, people, who, role):
    it = _item(db, people, "7980101", D.CLOSED)
    html = login(people[who], role).get(f"/items/{it.id}").text
    assert 'id="edit-box"' in html and 'data-open-details="edit-box"' in html and HINT_EDIT in html
    assert 'id="sv-box"' not in html                 # დუბლი ფორმა არა — ამზომველები „რედაქტირებაშია“


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_archived_item_shows_surveyor_box(db, people, who, role):
    it = _item(db, people, "7980102", D.ARCHIVED)
    html = login(people[who], role).get(f"/items/{it.id}").text
    assert 'id="sv-box"' in html and 'value="set_surveyors"' in html and HINT_SV in html
    assert 'data-open-details="sv-box"' in html and 'value="edit"' not in html


def test_pending_item_pencil_targets_review_form(db, people):
    it = _item(db, people, "7980103", D.PENDING)
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert 'data-open-details="review-form"' in html and 'id="review-form"' in html and 'id="sv-box"' not in html


@pytest.mark.parametrize("state", [D.CLOSED, D.ARCHIVED])
@pytest.mark.parametrize("who,role", [("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_closed_archived_hidden_from_operator_and_field(db, people, who, role, state):
    it = _item(db, people, "79802" + str(len(state)).zfill(2), state)
    html = login(people[who], role).get(f"/items/{it.id}").text
    assert 'value="set_surveyors"' not in html and 'id="sv-box"' not in html and "data-open-details" not in html
    assert HINT_EDIT not in html and HINT_SV not in html


def test_disputes_has_no_operator_subtab_for_qcm(db, people, two):
    # T-064 (ლუკა, 2026-12-02): QC მენეჯერს ქვე-ჩანართები აქვს (review — ნაგულისხმევი / operator / all); ძველი
    # „დაბრუნებული“ (sub=returned) — არა
    r = login(people["qcm"], D.QC_MANAGER).get("/qc/disagreements?kind=all")
    assert r.context["sub"] == "review" and "sub=returned" not in r.text
