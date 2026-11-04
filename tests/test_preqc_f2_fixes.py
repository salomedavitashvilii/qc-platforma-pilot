"""F2-R follow-up (the two M1 QA finding classes, applied to F2): synthetic data only.
1 QCP_PREQC_F2=0 → the F2 view POST is 404 for everyone, anonymous included (was 303 / 403)
2 validation_id, text_sha256 and the paths are matched as whole strings (the schema's `$` lets a final "\n" through)"""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.services import preqc_f2
from test_preqc_access import login
from test_preqc_f2 import MARKER, ORIGIN, VID, audits, enabled, fixture, notes, put, url, validation  # noqa: F401

VIEW = f"/preqc/received/{VID}/f2"


# ── 1. flag off → 404 before CSRF and login ───────────────────────────────────
@pytest.mark.parametrize("headers", [ORIGIN, {}, {"origin": "https://evil.example.com"}],
                         ids=["same-origin", "no-origin", "cross-origin"])
def test_flag_off_view_is_404_for_anonymous(db, headers):
    assert config.PREQC_F2 is False
    with TestClient(app) as anon:
        r = anon.post(VIEW, headers=headers, follow_redirects=False)
    assert r.status_code == 404


@pytest.mark.parametrize("key,role", [("admin", D.ADMIN), ("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)])
def test_flag_off_view_is_404_for_every_role(db, people, key, role):
    with login(people[key], role) as c:
        assert c.post(VIEW, headers=ORIGIN, follow_redirects=False).status_code == 404
    assert audits(db) == []


def test_flag_on_keeps_csrf_and_login(db, people, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with TestClient(app) as anon:                                              # no cookie: CSRF lets it through to login
        for headers in (ORIGIN, {}):
            r = anon.post(VIEW, headers=headers, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"].startswith("/login")
    with login(people["op"], D.QC_OPERATOR) as c:
        assert c.post(VIEW, headers=ORIGIN).status_code == 403
    with login(people["admin"], D.ADMIN) as c:
        assert c.post(VIEW, follow_redirects=False).status_code == 403          # cookie without Origin → CSRF guard
        r = c.post(VIEW, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["text"] == MARKER and len(audits(db)) == 1


# ── 2. whole-string identifiers ───────────────────────────────────────────────
def test_validation_id_with_a_trailing_newline_is_rejected():
    doc = fixture.build(text=MARKER)
    doc["validation_id"] += "\n"
    with pytest.raises(HTTPException) as exc:
        preqc_f2.check(doc)
    assert (exc.value.status_code, exc.value.detail) == (422, "Malformed identifier")


def test_sha_with_a_trailing_newline_is_rejected_as_malformed():
    doc = fixture.build(text=MARKER)
    doc["text_sha256"] += "\n"
    with pytest.raises(HTTPException) as exc:
        preqc_f2.check(doc)
    assert (exc.value.status_code, exc.value.detail) == (422, "Malformed identifier")


def test_paths_are_whole_strings():
    assert preqc_f2.PATH_RE.fullmatch(url()) and not preqc_f2.PATH_RE.fullmatch(url() + "\n")
    assert preqc_f2.PATH_RE.match(url() + "\n")                              # what the old .match() let through
    assert preqc_f2.VIEW_PATH_RE.fullmatch(VIEW) and not preqc_f2.VIEW_PATH_RE.fullmatch(VIEW + "\n")


def test_endpoint_rejects_a_newline_id_and_stores_nothing(db, enabled, validation):
    doc = fixture.build(text=MARKER)
    doc["validation_id"] += "\n"
    r = put(doc, validation)
    assert r.status_code == 422 and MARKER not in r.text and notes(db) == 0


def test_well_formed_note_is_unaffected(db, people, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        assert c.post(VIEW, headers=ORIGIN).json()["text"] == MARKER
