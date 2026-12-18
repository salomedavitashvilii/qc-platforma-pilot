"""Pre-QC UI marks: blocking, unlinked, result counts and the Validator filter form (synthetic data only)."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import sent_case

pytestmark = pytest.mark.usefixtures("preqc_case_refs", "trust_all_preqc_rules")

BLOCK_MARK = 'class="tag pq-block"'
UNLINKED_MARK = 'class="tag pq-unlinked"'
NOTE = "Validator-ის Hard Gate — QC-ში ინფორმაციულია: ოფიციალურ QC პროცესს არ ცვლის და არ აჩერებს"
UNLINKED_PROTOCOL = "9999991"


def payload(n, protocol, status, score, blocking, counts, checked_at="2026-11-03T10:15:00+04:00"):
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    p["validation_id"] = "pqv1-" + format(n, "040x")
    p["protocol"]["protocol_number"] = protocol
    p["checked_at"] = checked_at
    p["result"] = {"status": status, "score": score, "blocking": blocking,
                   "counts": dict(zip(("fail", "warn", "unknown"), counts))}
    return p


def receive_all(db, *payloads):
    _, token = issue_token(db, "synthetic-ui-marks")
    with TestClient(app) as machine:
        for p in payloads:
            assert machine.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token,
                                "Idempotency-Key": p["validation_id"]}).status_code == 201


def validator_rows(html):
    section = html.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]
    body = section.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return section, {row.split('class="mono">', 1)[1].split("</a>", 1)[0].rsplit(">", 1)[1]: row
                     for row in body.split("<tr")[1:]}


@pytest.fixture
def results(db, people, item):
    sent_case(db, item)
    linked = payload(1, item.protocol_number, "fail", 40, True, (1, 2, 3))
    unlinked = payload(2, UNLINKED_PROTOCOL, "warn", 82, False, (0, 4, 0))
    receive_all(db, linked, unlinked)
    return linked, unlinked


def test_admin_list_marks_blocking_unlinked_and_counts(results, people, item):
    with login(people["admin"], D.ADMIN) as c:
        section, rows = validator_rows(c.get("/preqc").text)
    linked, unlinked = rows[item.protocol_number], rows[UNLINKED_PROTOCOL]
    assert BLOCK_MARK in linked and UNLINKED_MARK not in linked
    assert UNLINKED_MARK in unlinked and BLOCK_MARK not in unlinked
    assert NOTE in section
    for text in ("FAIL 1", "WARN 2", "UNKNOWN 3"):
        assert text in linked
    for text in ("FAIL 0", "WARN 4", "UNKNOWN 0"):
        assert text in unlinked


def test_zero_count_has_no_status_colour(results, people):
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    row = rows[UNLINKED_PROTOCOL]
    assert 'pq-status pq-warn" title="გაფრთხილება">WARN 4' in row
    assert 'class="tag" title="საჭიროა გასწორება">FAIL 0' in row


def test_blocking_note_only_when_something_blocks(db, people, item):
    sent_case(db, item)
    receive_all(db, payload(1, item.protocol_number, "warn", 82, False, (0, 1, 0)))
    with login(people["mgr"]) as c:
        html = c.get("/preqc").text
        detail = c.get(f"/preqc/validator/{item.id}").text
    assert BLOCK_MARK not in html and NOTE not in html
    assert BLOCK_MARK not in detail and NOTE not in detail


def test_detail_explains_blocking(results, people, item):
    with login(people["mgr"]) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert BLOCK_MARK in html and NOTE in html


def test_admin_detail_marks_unlinked_only(results, people):
    linked, unlinked = results
    with login(people["admin"], D.ADMIN) as c:
        unlinked_html = c.get("/preqc/received/" + unlinked["validation_id"]).text
        linked_html = c.get("/preqc/received/" + linked["validation_id"]).text
    assert UNLINKED_MARK in unlinked_html and "დაუკავშირებელი ოქმი." in unlinked_html
    assert UNLINKED_MARK not in linked_html and "დაუკავშირებელი ოქმი." not in linked_html


@pytest.mark.usefixtures("preqc_kept_history")
def test_older_unlinked_snapshot_is_marked_in_history(db, people):
    newer = payload(1, UNLINKED_PROTOCOL, "warn", 82, False, (0, 1, 0), "2026-11-04T10:00:00Z")
    older = payload(2, UNLINKED_PROTOCOL, "fail", 40, True, (1, 0, 0), "2026-11-03T10:00:00Z")
    receive_all(db, newer, older)
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc/received/" + newer["validation_id"]).text
    latest, previous = html.split("წინა შემოწმებები (1)", 1)
    # link state is per protocol number at read time — shown once, at the top (not per stored snapshot)
    assert UNLINKED_MARK in latest and "იმპორტირებული არ არის" in latest
    assert BLOCK_MARK in previous and NOTE in previous


@pytest.mark.parametrize("key,role", [("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)])
def test_field_roles_see_blocking_but_no_unlinked_mark(results, people, item, key, role):
    with login(people[key], role) as c:
        section, rows = validator_rows(c.get("/preqc").text)
        detail = c.get(f"/preqc/validator/{item.id}").text
    assert BLOCK_MARK in rows[item.protocol_number] and NOTE in section
    assert UNLINKED_PROTOCOL not in section and UNLINKED_MARK not in section
    assert UNLINKED_MARK not in detail and "დაუკავშირებელი ოქმი." not in detail


@pytest.mark.parametrize("key", ["op", "qcm", "coord", "head"])
def test_denied_roles_never_get_the_marks(results, people, item, key):
    with login(people[key]) as c:
        for path in ("/preqc", f"/preqc/validator/{item.id}", "/preqc/received/" + results[0]["validation_id"]):
            response = c.get(path)
            assert response.status_code == 403
            assert "pq-" not in response.text and NOTE not in response.text
        for path in ("/", "/about"):
            text = c.get(path).text
            assert "pq-" not in text and NOTE not in text and UNLINKED_PROTOCOL not in text


def test_validator_filter_uses_shared_form_layout_and_keeps_its_fields(results, people, item):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc?v_protocol=" + item.protocol_number).text
        filtered = validator_rows(html)[1]
    form = html.split('class="filter-form"', 1)[1].split("</form>", 1)[0]
    assert '<div class="filters">' in form and '<div class="filters-actions">' in form
    assert 'id="v-protocol" type="text" name="v_protocol"' in form
    assert 'id="v-code" type="text" name="v_code"' in form
    assert 'id="v-day" type="date" name="v_day"' in form
    assert 'id="v-status" name="v_status"' in form
    assert list(filtered) == [item.protocol_number]


def test_about_names_preqc_stage(people):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/about").text
    row = html.split("<td>Pre-QC ინტეგრაცია</td>", 1)[1].split("</tr>", 1)[0]
    assert "საპილოტე ტესტირება" in row and "პროტოტიპი" not in row


def test_about_shows_case_count_not_python_method(people, item):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/about").text
    assert '<dt>შემთხვევა (ოქმი + კოდი)</dt><dd class="right">1</dd>' in html
    assert "built-in method" not in html
