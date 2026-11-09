"""Pre-QC history navigation on the page: selected vs newest wording, a link per check, marks only for real data,
Admin only. Backend's context is covered by test_preqc_selected_validation. Browser behaviour stays in QA's Playwright run."""
import copy
import json
import re

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.models import PreqcValidation
from app.services.preqc_ingest import ENDPOINT
from test_preqc_f2 import EMPTY_VID, _send_validation
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import put_map, token  # noqa: F401 — fixture
from test_preqc_selected_validation import X, Y, admin_get, attach, enabled, f2_fixture, map_fixture  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

SELECTED = "არჩეული შემოწმება"
NEWEST = "უახლესი შემოწმება ·"
BACK = "უახლეს შემოწმებაზე დაბრუნება"
DETAILS = "დეტალების ნახვა"
MAP_MARK = "რუკა ✓"
F2_MARK = "F2 ✓"


def received(vid):
    return f"/preqc/received/{vid}"


def put_f2(t, vid, doc):
    with TestClient(app) as c:
        return c.put(f"{ENDPOINT}/{vid}/f2", content=json.dumps(doc, ensure_ascii=True),
                     headers={"Authorization": "Bearer " + t, "Idempotency-Key": vid, "Content-Type": "application/json"})


def row(html, vid):
    """The history row that links to this validation."""
    rows = re.findall(r'<li class="pq-history-row">.*?</li>', html, re.S)
    found = [r for r in rows if f'href="{received(vid)}"' in r]
    assert len(found) == 1
    return found[0]


def test_older_check_is_called_selected_and_links_back_to_the_newest(db, people, item, token, enabled):
    html = admin_get(people, received(X))
    assert SELECTED in html and NEWEST not in html
    assert f'<a class="pq-act" href="{received(Y)}">{BACK}</a>' in html
    assert "სხვა შემოწმებები (1)" in html and "წინა შემოწმებები" not in html    # Y is newer than the opened X
    assert '<span class="tag">უახლესი</span>' in row(html, Y)
    assert "data-latest-status" not in html and 'data-link-kind="unique"' in html  # only the newest may fill data-latest-*


@pytest.mark.parametrize("path", ["received", "protocol"])
def test_newest_check_keeps_its_wording_and_has_no_way_back(db, people, item, token, enabled, path):
    html = admin_get(people, received(Y) if path == "received" else f"/preqc/validator/{item.id}")
    assert NEWEST in html and SELECTED not in html and BACK not in html
    assert "წინა შემოწმებები (1)" in html and 'class="pq-selected"' not in html
    assert DETAILS in row(html, X) and '<span class="tag">უახლესი</span>' not in html
    assert f'href="{received(Y)}"' not in html                                   # the opened check is not in its own list


@pytest.mark.parametrize("map_,f2", [(True, True), (True, False), (False, True), (False, False)])
def test_marks_appear_only_for_the_data_that_check_really_has(db, people, item, token, enabled, map_, f2):
    attach(token, X, map_, f2)
    x_row = row(admin_get(people, received(Y)), X)
    assert (MAP_MARK in x_row) is map_ and (F2_MARK in x_row) is f2
    y_row = row(admin_get(people, received(X)), Y)                                # Y has neither; X's marks stay on X
    assert MAP_MARK not in y_row and F2_MARK not in y_row


def test_empty_map_and_f2_get_no_mark(db, people, item, token, enabled):
    payload = copy.deepcopy(db.get(PreqcValidation, X).payload)
    payload["validation_id"], payload["f2"] = EMPTY_VID, {"present": False}
    _send_validation(token, payload)
    assert put_map(map_fixture.build(EMPTY_VID, status="unavailable", reason="timeout"), token, EMPTY_VID).status_code == 201
    assert put_f2(token, EMPTY_VID, f2_fixture.build(EMPTY_VID, "")).status_code == 201
    empty_row = row(admin_get(people, received(Y)), EMPTY_VID)
    assert MAP_MARK not in empty_row and F2_MARK not in empty_row


@pytest.mark.parametrize("map_,f2,hint", [(True, True, "რუკა და F2 სხვა შემოწმებას ახლავს"), (True, False, "რუკა სხვა შემოწმებას ახლავს"),
                                          (False, True, "F2 სხვა შემოწმებას ახლავს"), (False, False, "ამ ოქმის სხვა შემოწმებები: 1")])
def test_newest_page_tells_when_another_check_holds_the_map_or_f2(db, people, item, token, enabled, map_, f2, hint):
    attach(token, X, map_, f2)
    assert f'<a href="#pq-history">{hint}</a>' in admin_get(people, f"/preqc/validator/{item.id}")


def test_flags_off_keep_the_links_but_show_no_marks(db, people, item, token, enabled, monkeypatch):
    attach(token, X)
    monkeypatch.setattr(config, "PREQC_MAP", False)
    monkeypatch.setattr(config, "PREQC_F2", False)
    html = admin_get(people, received(Y))
    assert DETAILS in row(html, X) and MAP_MARK not in html and F2_MARK not in html and "სხვა შემოწმებას ახლავს" not in html


def test_other_roles_get_no_links_marks_or_hints(db, people, item, token, enabled):
    attach(token, X)
    sent_case(db, item)
    with field_client(people) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert "წინა შემოწმებები (1)" in html                                         # the history itself stays as it was
    for hidden in ("/preqc/received/", DETAILS, MAP_MARK, F2_MARK, "სხვა შემოწმებას ახლავს", 'id="pq-history"', SELECTED, BACK):
        assert hidden not in html
