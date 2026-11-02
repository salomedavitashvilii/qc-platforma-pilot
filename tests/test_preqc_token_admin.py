"""Admin: Pre-QC მანქანის ტოკენები — შექმნა (ერთხელ ჩანს), სია, გაუქმება. მხოლოდ სინთეტიკური მონაცემი."""
import hashlib
import json
import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import domain as D
from app.main import app
from app.models import AuditLog, PreqcApiToken, PreqcValidation
from app.services.preqc_ingest import ENDPOINT

ORIGIN = {"origin": "http://testserver"}
PAGE = "/admin/preqc-tokens"
SECRET_RE = re.compile(r'id="tok-secret".*?value="([^"]+)"', re.S)


def client(people, key, role=None):
    c = TestClient(app)
    data = {"user_id": people[key].id}
    if role:
        data["role"] = role
    assert c.post("/login/demo", data=data, headers=ORIGIN).status_code in (200, 303)
    return c


def once(c):
    m = re.search(r'name="once" value="([^"]+)"', c.get(PAGE).text)
    assert m
    return m.group(1)


def issue(c, label="workpc-1", form_once=None):
    return c.post(PAGE, data={"label": label, "once": form_once or once(c)}, headers=ORIGIN)


def payload():
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    p["protocol"]["protocol_number"] = "7300001"
    return p


def ingest(token, p):
    with TestClient(app) as c:
        return c.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})


def count(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def test_admin_issues_token_shown_once_and_stored_as_hash(db, people, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    with client(people, "admin", D.ADMIN) as c:
        page = c.get(PAGE)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
        r = issue(c)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        secret = SECRET_RE.search(r.text).group(1)
        assert len(secret) >= 40 and secret not in str(r.url) and secret not in str(r.headers)
        assert secret not in c.get(PAGE).text                          # never shown again
        assert all(secret not in v for v in c.cookies.values())
    row = db.scalar(select(PreqcApiToken))
    assert row.label == "workpc-1" and row.digest == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in json.dumps([row.label, row.digest])
    log = db.scalar(select(AuditLog).where(AuditLog.action == "preqc_token_issued"))
    assert log.entity_id == row.id and log.actor_id == people["admin"].id and secret not in json.dumps(log.detail)
    out = capsys.readouterr()
    assert secret not in caplog.text and secret not in out.out and secret not in out.err
    p = payload()
    assert ingest(secret, p).status_code == 201                       # existing API accepts the new token
    assert count(db, PreqcValidation) == 1


def test_resubmitting_the_form_does_not_issue_a_second_token(db, people):
    with client(people, "admin", D.ADMIN) as c:
        form_once = once(c)
        assert issue(c, form_once=form_once).status_code == 200
        again = issue(c, form_once=form_once)                          # browser refresh / double click
        assert again.status_code == 409 and not SECRET_RE.search(again.text)
    assert count(db, PreqcApiToken) == 1


@pytest.mark.parametrize("label", ["", " ", "x" * 65, "<script>", "a/b"])
def test_invalid_label_creates_nothing(db, people, label):
    with client(people, "admin", D.ADMIN) as c:
        r = issue(c, label=label)
        assert r.status_code == 422 and not SECRET_RE.search(r.text)
    assert count(db, PreqcApiToken) == 0


def test_revoke_blocks_api_and_is_audited(db, people):
    with client(people, "admin", D.ADMIN) as c:
        secret = SECRET_RE.search(issue(c).text).group(1)
        token_id = db.scalar(select(PreqcApiToken.id))
        r = c.post(f"{PAGE}/{token_id}/revoke", headers=ORIGIN, follow_redirects=False)
        assert r.status_code == 303 and "ok=" in r.headers["location"]
        assert c.post(f"{PAGE}/{token_id}/revoke", headers=ORIGIN, follow_redirects=False).status_code == 303
        assert c.post(f"{PAGE}/99999/revoke", headers=ORIGIN).status_code == 404
    db.expire_all()
    assert db.get(PreqcApiToken, token_id).revoked is True
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "preqc_token_revoked")) == 1
    assert ingest(secret, payload()).status_code == 401
    assert count(db, PreqcValidation) == 0


@pytest.mark.parametrize("key,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("mgr", D.FIELD_MANAGER),
                                      ("sv", D.SURVEYOR), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)])
def test_non_admin_is_denied(db, people, key, role):
    with client(people, "admin", D.ADMIN) as a:
        issue(a)
    token_id = db.scalar(select(PreqcApiToken.id))
    with client(people, key, role) as c:
        assert c.get(PAGE).status_code == 403
        assert c.post(PAGE, data={"label": "intruder", "once": "x" * 20}, headers=ORIGIN).status_code == 403
        assert c.post(f"{PAGE}/{token_id}/revoke", headers=ORIGIN).status_code == 403
        assert "/admin/preqc-tokens" not in c.get("/").text
    assert count(db, PreqcApiToken) == 1
    db.expire_all()
    assert db.get(PreqcApiToken, token_id).revoked is False


def test_anonymous_and_machine_token_are_denied(db, people):
    with client(people, "admin", D.ADMIN) as a:
        secret = SECRET_RE.search(issue(a).text).group(1)
    with TestClient(app) as c:
        assert c.get(PAGE, follow_redirects=False).status_code in (303, 401)
        r = c.post(PAGE, data={"label": "x", "once": "y" * 20}, headers={**ORIGIN, "Authorization": "Bearer " + secret},
                   follow_redirects=False)
        assert r.status_code in (303, 401, 403)                        # machine token is not a login
    assert count(db, PreqcApiToken) == 1


def test_csrf_cross_origin_post_is_rejected(db, people):
    with client(people, "admin", D.ADMIN) as c:
        form_once = once(c)
        r = c.post(PAGE, data={"label": "workpc-1", "once": form_once}, headers={"origin": "https://evil.example.com"})
        assert r.status_code == 403 and not SECRET_RE.search(r.text)
        assert c.post(PAGE, data={"label": "workpc-1", "once": form_once}).status_code == 403   # no Origin
    assert count(db, PreqcApiToken) == 0


def test_admin_nav_has_tokens_tab(db, people):
    with client(people, "admin", D.ADMIN) as c:
        assert 'href="/admin/preqc-tokens"' in c.get("/admin").text
