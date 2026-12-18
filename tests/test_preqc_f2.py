"""🔐 Pre-QC F2 receiver (`preqc.pilot.f2.v1`): full unmodified text, lossless storage, Admin-only audited view,
no leaks to logs / URLs / errors. Synthetic text only (scripts/preqc_f2_fixture.py)."""
import copy
import datetime as dt
import importlib.util
import json
import logging
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import config, domain as D
from app.main import app
from app.models import AuditLog, PreqcApiToken, PreqcF2Note, PreqcValidation
from app.services import preqc_f2
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

_spec = importlib.util.spec_from_file_location("preqc_f2_fixture", Path(__file__).parents[1] / "scripts/preqc_f2_fixture.py")
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)

VID = fixture.VALIDATION_ID
EMPTY_VID = "pqv1-" + "e" * 40                     # a validation whose v1 payload says f2.present = false
MARKER = "SYNTHETIC-F2-MARKER-ტესტიშვილი"
ORIGIN = {"origin": "http://testserver"}


def url(vid=VID):
    return f"{ENDPOINT}/{vid}/f2"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2", True)
    monkeypatch.setattr(config, "PREQC_F2_SINCE", dt.datetime(2026, 11, 1))


def _send_validation(token, p):
    with TestClient(app) as c:
        assert c.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token,
                      "Idempotency-Key": p["validation_id"]}).status_code == 201


@pytest.fixture
def validation(db):
    _, token = issue_token(db, "synthetic-f2-machine")
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    _send_validation(token, p)
    q = copy.deepcopy(p)
    q["validation_id"], q["f2"] = EMPTY_VID, {"present": False}
    q["protocol"]["protocol_number"] = "9990009"                 # its own protocol: one protocol keeps one result
    _send_validation(token, q)
    return token


def put(doc, token, vid=VID, key=None, content=None, headers=None, client=None):
    h = {"Authorization": "Bearer " + token, "Idempotency-Key": key or vid, "Content-Type": "application/json"}
    h.update(headers or {})
    body = content if content is not None else json.dumps(doc, ensure_ascii=True)
    return (client or TestClient(app)).put(url(vid), content=body, headers=h)


def reveal(client, vid=VID, headers=ORIGIN):
    return client.post(f"/preqc/received/{vid}/f2", headers=headers)


def notes(db):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(PreqcF2Note))


def audits(db):
    db.expire_all()
    return db.scalars(select(AuditLog).where(AuditLog.action == preqc_f2.AUDIT_ACTION)).all()


# ── flag ──────────────────────────────────────────────────────────────────────
def test_switched_off_by_default(db, people, validation):
    assert config.PREQC_F2 is False
    assert put(fixture.build(), validation).status_code == 404
    assert put(fixture.build(), "no-token").status_code == 404
    with login(people["admin"], D.ADMIN) as c:
        assert reveal(c).status_code == 404
        assert c.get(f"/preqc/received/{VID}").status_code == 200                # page still works, no F2 block
    assert notes(db) == 0 and audits(db) == []


# ── exact, lossless round trip ────────────────────────────────────────────────
TEXTS = {
    "georgian, CRLF, tab, emoji, RTL, zero-width": "ა\r\nბ\tგ 😀 אב ​‍﻿ " + MARKER,
    "leading and trailing whitespace kept": "  \n " + MARKER + " \t\n",
    "NUL": "before\x00after " + MARKER,
    "unpaired surrogates": "\ud800 lone high, lone low \udfff " + MARKER,
    "markup is just text": '<script>alert(1)</script>"><img src=x onerror=alert(1)>{{ 7*7 }}</pre> ' + MARKER,
}


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_text_round_trips_exactly(db, people, enabled, validation, name):
    text = TEXTS[name]
    assert put(fixture.build(text=text), validation).status_code == 201
    row = db.get(PreqcF2Note, VID)
    assert row.text_json.isascii() and json.loads(row.text_json) == text
    assert (row.nul_count, row.surrogate_count) == (text.count("\x00"), sum(0xD800 <= ord(c) <= 0xDFFF for c in text))
    with login(people["admin"], D.ADMIN) as c:
        r = reveal(c)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.content.isascii() and json.loads(r.content)["text"] == text          # \u escapes, nothing replaced
    assert preqc_f2.digest(json.loads(r.content)["text"]) == row.text_sha256


def test_largest_allowed_text_is_kept_whole(db, people, enabled, validation):
    text = ("ქ" * (preqc_f2.TEXT_MAX - len(MARKER))) + MARKER
    assert len(text) == preqc_f2.TEXT_MAX
    assert put(fixture.build(text=text), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        assert json.loads(reveal(c).content)["text"] == text


def test_text_over_the_limit_is_refused_not_cut(db, enabled, validation):
    text = "ქ" * (preqc_f2.TEXT_MAX + 1)
    assert put(fixture.build(text=text), validation).status_code == 422
    assert put(None, validation, content=b" " * (preqc_f2.BODY_MAX + 1)).status_code == 413
    assert notes(db) == 0


def test_empty_and_absent_are_distinct_states(db, enabled, validation):
    assert put(fixture.build(EMPTY_VID, text=" \n\t"), validation, vid=EMPTY_VID).status_code == 201
    row = db.get(PreqcF2Note, EMPTY_VID)
    assert (row.state, json.loads(row.text_json), row.char_count) == ("empty", " \n\t", 3)
    db.delete(row)
    db.commit()
    assert put(fixture.build(EMPTY_VID, text=None), validation, vid=EMPTY_VID).status_code == 201
    row = db.get(PreqcF2Note, EMPTY_VID)
    assert (row.state, row.text_json, row.text_sha256) == ("absent", None, None)


# ── integrity and contract consistency ────────────────────────────────────────
def _with(**kw):
    doc = fixture.build(text=MARKER)
    doc.update(kw)
    return doc


REJECTED = {
    "wrong sha": lambda: _with(text_sha256="0" * 64),
    "wrong count": lambda: _with(char_count=len(MARKER) + 1),
    "present but blank": lambda: _with(text="   ", char_count=3, text_sha256=preqc_f2.digest("   ")),
    "empty but has content": lambda: _with(state="empty"),
    "absent with text": lambda: _with(state="absent"),
    "present without text": lambda: _with(text=None),
    "extra field": lambda: _with(owner="x"),
    "wrong schema": lambda: _with(schema_version="preqc.pilot.f2.v2"),
    "text is not a string": lambda: _with(text=["a"]),
}


@pytest.mark.parametrize("name", sorted(REJECTED))
def test_rejected_documents_never_echo_the_text(db, enabled, validation, name):
    r = put(REJECTED[name](), validation)
    assert r.status_code == 422, name
    assert MARKER not in r.text and "ტესტ" not in r.text
    assert notes(db) == 0


def test_note_must_agree_with_v1_f2_present(db, enabled, validation):
    assert put(fixture.build(EMPTY_VID, text=MARKER), validation, vid=EMPTY_VID).status_code == 422
    assert put(fixture.build(text=""), validation).status_code == 422
    assert put(fixture.build(text=None), validation).status_code == 422
    assert notes(db) == 0


def test_transport_rules(db, enabled, validation):
    doc = fixture.build(text=MARKER)
    assert put(doc, validation, headers={"Content-Type": "text/plain"}).status_code == 415
    raw = json.dumps(doc, ensure_ascii=False).encode("utf-8").replace(MARKER.encode("utf-8")[:4], b"\xff\xfe\xfd\xfc")
    r = put(None, validation, content=raw)                                        # invalid UTF-8 bytes
    assert r.status_code == 422 and MARKER not in r.text
    dup = json.dumps(doc).replace('"state": "present"', '"state": "present", "state": "present"')
    assert put(None, validation, content=dup).status_code == 422
    assert put(doc, validation, key="pqv1-" + "1" * 40).status_code == 422
    assert notes(db) == 0


# ── idempotency, ownership, cutover ───────────────────────────────────────────
def test_replay_and_first_write_wins(db, enabled, validation):
    doc = fixture.build(text=MARKER)
    assert put(doc, validation).status_code == 201
    r = put(dict(reversed(list(doc.items()))), validation)
    assert r.status_code == 200 and r.json()["duplicate"] is True
    assert put(fixture.build(text=MARKER + "!"), validation).status_code == 409
    assert json.loads(db.get(PreqcF2Note, VID).text_json) == MARKER and notes(db) == 1


def test_machine_auth_and_ownership(db, people, enabled, validation):
    doc = fixture.build(text=MARKER)
    assert put(doc, "wrong-token").status_code == 401
    _, other = issue_token(db, "synthetic-other")
    assert put(doc, other).status_code == 403
    with login(people["admin"], D.ADMIN) as browser:
        assert put(doc, validation, client=browser, headers=ORIGIN).status_code == 403
    missing = "pqv1-" + "a" * 40
    assert put(fixture.build(missing, MARKER), validation, vid=missing).status_code == 404
    db.scalars(select(PreqcApiToken)).first().revoked = True
    db.commit()
    assert put(doc, validation).status_code == 401
    assert notes(db) == 0


@pytest.mark.parametrize("since", [None, dt.datetime(2026, 11, 3, 6, 15, 1)])
def test_no_backfill(db, enabled, validation, monkeypatch, since):
    monkeypatch.setattr(config, "PREQC_F2_SINCE", since)
    assert put(fixture.build(text=MARKER), validation).status_code == 422
    assert notes(db) == 0


# ── Admin-only view and audit ─────────────────────────────────────────────────
@pytest.mark.parametrize("key,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("sv", D.SURVEYOR),
                                      ("mgr", D.FIELD_MANAGER), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)])
def test_only_admin_sees_the_text(db, people, enabled, validation, monkeypatch, key, role):
    monkeypatch.setattr(config, "PREQC_FIELD_VISIBLE", True)
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people[key], role) as c:
        r = reveal(c)
    assert r.status_code == 403 and MARKER not in r.text and audits(db) == []


def test_view_needs_post_same_origin_and_login(db, people, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        assert c.get(f"/preqc/received/{VID}/f2").status_code == 405            # never a GET (prefetch, cache)
        assert reveal(c, headers={}).status_code == 403                         # no Origin → CSRF guard
        assert reveal(c, headers={"origin": "https://evil.example.com"}).status_code == 403
    with TestClient(app) as anon:
        r = anon.post(f"/preqc/received/{VID}/f2", headers=ORIGIN, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login") and MARKER not in r.text
    assert audits(db) == []


def test_pages_carry_state_but_never_the_text(db, people, item, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/preqc/received/{VID}").text + c.get("/preqc").text
    assert MARKER not in html and "ტესტიშვილი" not in html
    assert audits(db) == []                                                     # opening the page is not a view


def test_one_audit_row_per_admin_and_validation_within_the_window(db, people, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        for _ in range(3):
            assert reveal(c).status_code == 200
    rows = audits(db)
    assert len(rows) == 1
    a = rows[0]
    assert (a.actor_id, a.entity, a.detail) == (people["admin"].id, "preqc_f2:" + VID, {"validation_id": VID})
    assert MARKER not in json.dumps(a.detail, ensure_ascii=False)
    a.at = dt.datetime.now() - preqc_f2.AUDIT_WINDOW - dt.timedelta(seconds=1)  # the window has passed
    db.commit()
    with login(people["admin"], D.ADMIN) as c:
        assert reveal(c).status_code == 200
    assert len(audits(db)) == 2


def test_summaries_states(db, enabled, validation, monkeypatch):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    vs = [db.get(PreqcValidation, VID), db.get(PreqcValidation, EMPTY_VID)]
    monkeypatch.setattr(preqc_f2, "PENDING_WINDOW", dt.timedelta(days=36500))
    s = preqc_f2.summaries(db, vs)
    assert s[VID]["state"] == "present" and s[VID]["char_count"] == len(MARKER) and "text" not in s[VID]
    assert s[EMPTY_VID] == {"state": "pending"}
    monkeypatch.setattr(preqc_f2, "PENDING_WINDOW", dt.timedelta(0))
    assert preqc_f2.summaries(db, vs)[EMPTY_VID] == {"state": "none"}
    assert MARKER not in json.dumps(preqc_f2.summaries(db, vs), ensure_ascii=False)


# ── no leaks through logs or exceptions ───────────────────────────────────────
def test_text_never_reaches_logs(db, people, enabled, validation, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    doc = fixture.build(text=MARKER)
    put(_with(text_sha256="0" * 64), validation)                                 # error path
    put(doc, validation)
    put(fixture.build(text=MARKER + "?"), validation)                             # 409 path
    with login(people["admin"], D.ADMIN) as c:
        reveal(c)
    out = capsys.readouterr()
    assert MARKER not in caplog.text and MARKER not in out.out and MARKER not in out.err


class _FailingCommit:
    """A session whose commit fails with the bound text in the error, as a real IntegrityError would."""
    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def commit(self):
        raise IntegrityError("INSERT INTO preqc_f2_notes", {"text_json": MARKER}, Exception(MARKER))


def test_storage_error_hides_the_text(db, enabled, validation):
    vid_token = db.get(PreqcValidation, VID).token_id
    with pytest.raises(HTTPException) as exc:
        preqc_f2.receive(_FailingCommit(db), fixture.build(text=MARKER), VID, VID, vid_token)
    assert exc.value.status_code == 500 and MARKER not in str(exc.value.detail)
    assert exc.value.__suppress_context__ is True and exc.value.__cause__ is None


def test_failed_audit_withholds_the_text(db, people, enabled, validation):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with pytest.raises(HTTPException) as exc:
        preqc_f2.reveal(_FailingCommit(db), people["admin"], VID, None)
    assert exc.value.status_code == 503 and MARKER not in str(exc.value.detail)


@pytest.mark.parametrize("state", ["present", "empty", "absent"])
def test_fixture_matches_the_schema(state):
    text = {"present": fixture.SAMPLE, "empty": "", "absent": None}[state]
    doc = fixture.build(text=text)
    assert doc["state"] == state and preqc_f2.VALIDATOR.is_valid(doc)
    preqc_f2.check(doc)
