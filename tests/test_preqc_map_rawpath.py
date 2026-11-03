"""Map Integration QA (e06bf08, real uvicorn): PUT `/map%0A` with a valid token and body returned 201.
Raw-HTTP regression tests: non-canonical paths are 404 before routing; correct PUT / Admin GET are unchanged."""
import json

import pytest

from app import domain as D
from live_http import BAD_SUFFIXES, live, raw, session_cookie  # noqa: F401
from test_preqc_access import login
from test_preqc_map import ENDPOINT, MAP_URL, READ_URL, VID, enabled, fixture, maps, validation  # noqa: F401


def _headers(live, token, origin):
    h = {"Authorization": "Bearer " + token, "Idempotency-Key": VID, "Content-Type": "application/json"}
    if origin:
        h["Origin"] = f"http://{live}"
    return h


@pytest.mark.parametrize("origin", [False, True], ids=["no-origin", "origin"])
@pytest.mark.parametrize("suffix", BAD_SUFFIXES)
def test_put_with_a_non_canonical_path_is_404(db, enabled, validation, live, suffix, origin):
    status, body = raw(live, "PUT", MAP_URL + suffix, _headers(live, validation, origin),
                       json.dumps(fixture.build()).encode())
    assert status == 404 and "000.00" not in body
    assert maps(db) == 0


@pytest.mark.parametrize("origin", [False, True], ids=["no-origin", "origin"])
def test_newline_inside_the_validation_id_is_404(db, enabled, validation, live, origin):
    status, _ = raw(live, "PUT", f"{ENDPOINT}/{VID}%0A/map", _headers(live, validation, origin),
                    json.dumps(fixture.build()).encode())
    assert status == 404 and maps(db) == 0


@pytest.mark.parametrize("origin", [False, True], ids=["no-origin", "origin"])
def test_correct_put_still_works_over_real_http(db, enabled, validation, live, origin):
    status, body = raw(live, "PUT", MAP_URL, _headers(live, validation, origin), json.dumps(fixture.build()).encode())
    assert status == 201 and json.loads(body) == {"validation_id": VID, "duplicate": False}
    assert maps(db) == 1


def test_admin_get_canonical_vs_non_canonical(db, people, enabled, validation, live):
    assert raw(live, "PUT", MAP_URL, _headers(live, validation, False), json.dumps(fixture.build()).encode())[0] == 201
    with login(people["admin"], D.ADMIN) as c:
        cookie = {"Cookie": session_cookie(c)}
    status, body = raw(live, "GET", READ_URL, cookie)
    assert status == 200 and json.loads(body)["status"] == "complete"
    for suffix in BAD_SUFFIXES:
        status, body = raw(live, "GET", READ_URL + suffix, cookie)
        assert status == 404 and "coordinates" not in body, suffix
    with login(people["op"], D.QC_OPERATOR) as c:
        assert raw(live, "GET", READ_URL, {"Cookie": session_cookie(c)})[0] == 403


def test_ordinary_pages_are_unaffected(db, people, live):
    with login(people["admin"], D.ADMIN) as c:
        cookie = {"Cookie": session_cookie(c)}
    assert raw(live, "GET", "/preqc", cookie)[0] == 200
    assert raw(live, "GET", "/static/css/app.css")[0] == 200
    assert raw(live, "GET", "/preqc%0A", cookie)[0] == 404
