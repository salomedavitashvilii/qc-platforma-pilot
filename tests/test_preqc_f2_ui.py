"""Pre-QC F2 on the detail page: Admin and flag only, summary states, the text never in the page. Synthetic data only.
Browser behaviour stays in QA's Playwright run."""
import copy
import json
from pathlib import Path

import pytest

from app import domain as D
from app.services import preqc_f2
from app.services.preqc_ingest import issue_token
from test_preqc_access import login
from test_preqc_f2 import EMPTY_VID, MARKER, VID, _send_validation, enabled, fixture, put  # noqa: F401 — fixtures
from test_preqc_ingest import field_client, sent_case

ROOT = Path(__file__).parents[1]
BLOCK = 'id="pq-f2"'
ASSET = "js/preqc-f2.js"
JS = (ROOT / "app/static/js/preqc-f2.js")


@pytest.fixture
def validation(db):
    """Two validations on different protocols, so each page's newest snapshot is the one under test."""
    _, token = issue_token(db, "synthetic-f2-ui")
    p = json.loads((ROOT / "tests/preqc-example.json").read_text(encoding="utf-8"))
    _send_validation(token, p)
    q = copy.deepcopy(p)
    q["validation_id"], q["f2"] = EMPTY_VID, {"present": False}
    q["protocol"]["protocol_number"] = "9990009"
    _send_validation(token, q)
    return token


def page(people, vid=VID):
    with login(people["admin"], D.ADMIN) as c:
        r = c.get(f"/preqc/received/{vid}")
    assert r.status_code == 200
    return r.text


def test_flag_off_shows_nothing_new(db, people, validation):
    html = page(people)
    assert BLOCK not in html and ASSET not in html and "F2 შენიშვნა</dt>" in html
    assert "QC-ში არ იგზავნება" in html                                           # the old wording stays while the flag is off


def test_present_note_offers_the_button_but_not_the_text(db, people, validation, enabled):
    assert put(fixture.build(text=MARKER + " სინთეტიკური"), validation).status_code == 201
    html = page(people)
    assert BLOCK in html and ASSET in html and f'data-reveal-url="/preqc/received/{VID}/f2"' in html
    assert "F2-ის ჩვენება" in html and MARKER not in html
    assert "QC-ში არ იგზავნება" not in html                                       # with the feature on that would be false


@pytest.mark.parametrize("state,vid,text,message", [("empty", EMPTY_VID, "", "F2 ცარიელია."),
                                                     ("absent", EMPTY_VID, None, "Validator-მა F2 არ გადმოსცა.")])
def test_note_without_text_shows_a_message_and_no_script(db, people, validation, enabled, state, vid, text, message):
    assert put(fixture.build(vid, text), validation, vid=vid).status_code == 201
    html = page(people, vid)
    assert message in html and BLOCK in html and ASSET not in html and "data-reveal-url" not in html


def test_pending_and_none_are_neutral(db, people, validation, enabled, monkeypatch):
    import datetime as dt
    monkeypatch.setattr(preqc_f2, "PENDING_WINDOW", dt.timedelta(days=36500))
    html = page(people)
    assert "F2 ჯერ არ მიღებულა." in html and ASSET not in html
    monkeypatch.setattr(preqc_f2, "PENDING_WINDOW", dt.timedelta(0))
    html = page(people)
    assert "ამ შემოწმებას F2-ის ტექსტი არ ახლავს." in html and ASSET not in html


def test_map_and_f2_flags_are_independent(db, people, validation, enabled):
    assert put(fixture.build(), validation).status_code == 201
    html = page(people)
    assert ASSET in html and "leaflet.js" not in html and 'id="pq-map"' not in html


def test_field_role_gets_no_block_and_no_text(db, people, item, validation, enabled):
    p = json.loads((ROOT / "tests/preqc-example.json").read_text(encoding="utf-8"))
    assert p["validation_id"] == VID
    sent_case(db, item)
    with field_client(people) as c:
        r = c.get(f"/preqc/validator/{item.id}")
        denied = c.post(f"/preqc/received/{VID}/f2", headers={"origin": "http://testserver"})
    assert BLOCK not in r.text and ASSET not in r.text and denied.status_code == 403


def test_script_is_text_only_and_requests_on_demand():
    js = JS.read_text(encoding="utf-8")
    for banned in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "eval(", "http://", "https://",
                   "localStorage", "sessionStorage", "console.", "setAttribute('title'", "dataset.text", "history."):
        assert banned not in js
    assert "method: 'POST'" in js and "credentials: 'same-origin'" in js and "cache: 'no-store'" in js
    assert "text: displayText(doc.text)" in js


def test_permission_and_failure_states_are_handled():
    js = JS.read_text(encoding="utf-8")
    for fragment in ("r.status === 403", "r.status === 404", "r.status === 503", "r.redirected", "'pagehide'",
                     "aria-busy", "F2-ის ნახვა", "ავტომატური კავშირი არ არის დადგენილი"):
        assert fragment in js
    assert "text.slice" not in js and "text.substr" not in js and "displayText(doc.text)" in js  # the text is never cut


def test_map_script_tells_access_denied_and_missing_apart():
    js = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
    for fragment in ("r.status === 403", "r.status === 404", "r.redirected", "რუკის ნახვის უფლება არ გაქვთ", "ამ შემოწმებას რუკა არ ახლავს"):
        assert fragment in js
