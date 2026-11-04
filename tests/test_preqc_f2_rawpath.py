"""F2 Receiver QA (99c5366): two P2 findings — real-HTTP regression tests. Synthetic text only.
1 raw `%0A` paths: PUT `/f2%0A` → 201; Admin POST `/f2%0A` → 200 when QCP_BASE_URL is set → now 404 before routing.
2 QCP_PREQC_F2_SINCE at the datetime range edges raised OverflowError on import → now None (fail-closed), app starts."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import config, domain as D, security
from live_http import BAD_SUFFIXES, live, raw, session_cookie  # noqa: F401
from test_preqc_access import login
from test_preqc_f2 import MARKER, VID, audits, enabled, fixture, notes, put, url, validation  # noqa: F401

VIEW = f"/preqc/received/{VID}/f2"
EXTREMES = ["0001-01-01T00:00:00+04:00", "9999-12-31T23:59:59-04:00"]


def _machine(live, token, origin):
    h = {"Authorization": "Bearer " + token, "Idempotency-Key": VID, "Content-Type": "application/json"}
    if origin:
        h["Origin"] = f"http://{live}"
    return h


def _body():
    return json.dumps(fixture.build(text=MARKER), ensure_ascii=True).encode()


@pytest.fixture(params=[False, True], ids=["no-base-url", "base-url"])
def base_url(request, live, monkeypatch):
    """Call it AFTER logging in through TestClient (whose origin is http://testserver)."""
    def configure():
        if request.param:
            monkeypatch.setattr(security, "BASE_URL", f"http://{live}")
    return configure


# ── 1. raw paths ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("origin", [False, True], ids=["no-origin", "origin"])
@pytest.mark.parametrize("suffix", BAD_SUFFIXES)
def test_put_with_a_non_canonical_path_is_404(db, enabled, validation, live, suffix, origin):
    status, body = raw(live, "PUT", url() + suffix, _machine(live, validation, origin), _body())
    assert status == 404 and MARKER not in body
    assert notes(db) == 0


def test_newline_inside_the_validation_id_is_404(db, enabled, validation, live):
    status, _ = raw(live, "PUT", f"/api/v1/preqc/validations/{VID}%0A/f2", _machine(live, validation, False), _body())
    assert status == 404 and notes(db) == 0


@pytest.mark.parametrize("suffix", BAD_SUFFIXES)
def test_admin_view_with_a_non_canonical_path_is_404(db, people, enabled, validation, live, base_url, suffix):
    assert put(fixture.build(text=MARKER), validation).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        h = {"Cookie": session_cookie(c), "Origin": f"http://{live}"}
    base_url()
    status, body = raw(live, "POST", VIEW + suffix, h)
    assert status == 404 and MARKER not in body
    assert audits(db) == []


def test_correct_requests_still_work_over_real_http(db, people, enabled, validation, live, base_url):
    status, body = raw(live, "PUT", url(), _machine(live, validation, True), _body())
    assert status == 201 and json.loads(body)["duplicate"] is False
    with login(people["admin"], D.ADMIN) as c:
        cookie = session_cookie(c)
    with login(people["op"], D.QC_OPERATOR) as c:
        op_cookie = session_cookie(c)
    base_url()
    status, body = raw(live, "POST", VIEW, {"Cookie": cookie, "Origin": f"http://{live}"})
    assert status == 200 and json.loads(body)["text"] == MARKER and len(audits(db)) == 1
    assert raw(live, "POST", VIEW, {"Cookie": cookie})[0] == 403                        # cookie without Origin: CSRF
    assert raw(live, "POST", VIEW, {"Cookie": cookie, "Origin": "http://evil.example.com"})[0] == 403
    assert raw(live, "POST", VIEW, {"Cookie": op_cookie, "Origin": f"http://{live}"})[0] == 403


def test_flag_off_view_stays_404_over_real_http(db, live):
    assert config.PREQC_F2 is False
    assert raw(live, "POST", VIEW)[0] == 404
    assert raw(live, "POST", VIEW + "%0A")[0] == 404


# ── 2. F2 cutover at the datetime range edges ─────────────────────────────────
@pytest.mark.parametrize("value", EXTREMES)
def test_since_outside_the_range_is_none(value):
    assert config._utc_naive(value) is None


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("value", EXTREMES)
def test_app_imports_with_an_out_of_range_f2_since(tmp_path, flag, value):
    env = dict(os.environ, QCP_AGENT="1", QCP_PREQC_F2=flag, QCP_PREQC_F2_SINCE=value,
               QCP_DATA_DIR=str(tmp_path), QCP_DATABASE_URL=f"sqlite:///{(tmp_path / 'boot.db').as_posix()}")
    code = "import app.main, app.config as c; print(c.PREQC_F2, c.PREQC_F2_SINCE)"
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[1], env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip().splitlines()[-1] == f"{flag == '1'} None"               # fail-closed


@pytest.mark.parametrize("value", EXTREMES)
def test_out_of_range_since_accepts_no_note(db, enabled, validation, monkeypatch, value):
    monkeypatch.setattr(config, "PREQC_F2_SINCE", config._utc_naive(value))
    assert config.PREQC_F2_SINCE is None
    assert put(fixture.build(text=MARKER), validation).status_code == 422
    assert notes(db) == 0
