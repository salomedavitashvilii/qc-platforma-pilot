"""Hosted UI Preview (scripts/preview_start.py): refuses any non-preview database, Google, SMTP and docs; builds a new
synthetic SQLite database in the system temp folder; revokes the seed's machine token; the user list stays behind the
PIN. The server runs in a separate process on loopback, so this test session's own database is never touched."""
import importlib.util
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("preview_start", ROOT / "scripts/preview_start.py")
PS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PS)

PIN = "pv-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
SECRET = "s" * 8 + "0123456789abcdef0123456789abcdef"
HOSTED = {"RENDER": "true", "QCP_DEMO_PIN": PIN, "QCP_SESSION_SECRET": SECRET,
          "QCP_BASE_URL": "https://qcp-preview.example.com"}


def clean_env(**extra):
    """The parent test session sets QCP_* for its own database; the preview child must not inherit any of it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("QCP_") and k not in ("DATABASE_URL", "RENDER")}
    env.update(PYTHONWARNINGS="ignore", PYTHONIOENCODING="utf-8", **extra)
    return env


# ── plan: refused before anything is imported or written ──

@pytest.mark.parametrize("key", PS.FORBIDDEN)
def test_production_like_settings_are_refused(key, tmp_path):
    with pytest.raises(PS.Refused) as e:
        PS.plan(dict(HOSTED, **{key: "x"}), "0.0.0.0", tmp_path)
    assert key in str(e.value) and "x" not in str(e.value).split(key)[-1]          # name only, never the value


@pytest.mark.parametrize("key", PS.OWNED)
def test_database_and_files_are_chosen_by_the_script_only(key, tmp_path):
    with pytest.raises(PS.Refused):
        PS.plan(dict(HOSTED, **{key: "postgresql://prod.example.com/qcp"}), "0.0.0.0", tmp_path)


@pytest.mark.parametrize("change", [{"QCP_DEMO_PIN": ""}, {"QCP_DEMO_PIN": "short-pin"}, {"QCP_DEMO_PIN": "a" * 40},
                                    {"QCP_SESSION_SECRET": "too-short"}, {"QCP_BASE_URL": "http://qcp-preview.example.com"}])
def test_hosted_needs_a_strong_pin_secret_and_https(change, tmp_path):
    with pytest.raises(PS.Refused) as e:
        PS.plan(dict(HOSTED, **change), "0.0.0.0", tmp_path)
    assert PIN not in str(e.value) and SECRET not in str(e.value)


def test_hosted_plan_is_isolated(tmp_path):
    values, hosted = PS.plan(HOSTED, "0.0.0.0", tmp_path)
    assert hosted and values["QCP_DATABASE_URL"] == "sqlite:///" + (tmp_path / "platform.db").as_posix()
    assert values["QCP_AGENT"] == "1" and values["QCP_DEMO_LOGIN"] == "1" and values["QCP_COOKIE_SECURE"] == "1"
    assert all(Path(values[k]).parent == tmp_path for k in ("QCP_DISTRIBUTOR_DB", "QCP_QC_WORKBOOK"))
    assert "QCP_DEMO_PIN" not in values and "QCP_SESSION_SECRET" not in values        # read from env, never rewritten


def test_render_env_without_a_render_url_counts_as_hosted(tmp_path):
    with pytest.raises(PS.Refused):
        PS.plan({"RENDER": "true"}, "127.0.0.1", tmp_path)


def test_local_loopback_runs_without_a_pin(tmp_path):
    values, hosted = PS.plan({}, "127.0.0.1", tmp_path)
    assert not hosted and "QCP_COOKIE_SECURE" not in values


def test_a_parent_test_database_is_refused_not_reused():
    r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/preview_start.py"), "--seed-only"], cwd=ROOT,
                       env=dict(clean_env(), QCP_DATABASE_URL=os.environ.get("QCP_DATABASE_URL", "sqlite:///x.db")),
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode != 0 and "QCP_DATABASE_URL" in r.stderr and not r.stdout.strip()


# ── a real run: seed, isolation and the PIN gate over HTTP ──

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def preview():
    port = free_port()
    p = subprocess.Popen([sys.executable, "-B", str(ROOT / "scripts/preview_start.py"), "--port", str(port)], cwd=ROOT,
                         env=clean_env(QCP_DEMO_PIN=PIN), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8")
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            if p.poll() is not None:
                pytest.fail("preview exited: " + p.stderr.read()[-500:])
            try:
                if requests.get(base + "/api/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        else:
            pytest.fail("preview did not start")
        yield base, p
    finally:
        p.terminate()
        p.wait(timeout=30)


def preview_db():
    dirs = sorted(Path(tempfile.gettempdir()).glob("qcp-preview-*/platform.db"), key=lambda x: x.stat().st_mtime)
    assert dirs, "no preview database in the system temp folder"
    return dirs[-1]


def test_database_is_new_synthetic_and_in_temp(preview):
    db = preview_db()
    assert Path(tempfile.gettempdir()).resolve() in db.resolve().parents
    with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as c:
        assert c.execute("SELECT count(*) FROM preqc_validations").fetchone()[0] == 11
        assert c.execute("SELECT count(*) FROM preqc_api_tokens WHERE revoked = 0").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM settings WHERE key = 'demo_dataset'").fetchone()[0] == 1


def test_receiver_accepts_nothing_from_outside(preview):
    base, _ = preview
    doc = {"schema_version": "preqc.pilot.validation.v1"}
    for headers in ({}, {"Authorization": "Bearer guessed-token", "Idempotency-Key": "pqv1-" + "0" * 40}):
        r = requests.post(base + "/api/v1/preqc/validations", json=doc, headers=headers, timeout=10)
        assert r.status_code == 401


def test_users_stay_behind_the_pin(preview):
    base, _ = preview
    s = requests.Session()
    assert 'name="user_id"' not in s.get(base + "/login", timeout=10).text
    r = s.post(base + "/login/pin", data={"pin": "wrong-" + PIN}, allow_redirects=False, timeout=10)
    assert r.status_code == 303 and "err=pin" in r.headers["location"]
    assert 'name="user_id"' not in s.get(base + "/login", timeout=10).text
    r = s.post(base + "/login/pin", data={"pin": PIN}, allow_redirects=False, timeout=10)
    assert r.status_code == 303 and "err" not in r.headers["location"]
    assert 'name="user_id"' in s.get(base + "/login", timeout=10).text


def test_hosted_mode_starts_with_secure_cookies_and_no_secret_in_logs():
    port = free_port()
    p = subprocess.Popen([sys.executable, "-B", str(ROOT / "scripts/preview_start.py"), "--host", "127.0.0.1",
                          "--port", str(port)], cwd=ROOT, env=clean_env(**HOSTED), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8")
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(240):
            assert p.poll() is None, p.stderr.read()[-500:]
            try:
                if requests.get(base + "/api/health", timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        assert 'name="user_id"' not in requests.get(base + "/login", timeout=10).text
        r = requests.post(base + "/login/pin", data={"pin": PIN}, allow_redirects=False, timeout=10,
                          headers={"Origin": HOSTED["QCP_BASE_URL"]})
        assert r.status_code == 303 and "secure" in r.headers.get("set-cookie", "").lower()
    finally:
        p.terminate()
        out, err = p.communicate(timeout=30)
    assert "Preview ready (hosted)" in out
    assert PIN not in out + err and SECRET not in out + err


def test_no_api_docs_and_no_secret_in_the_output(preview):
    base, p = preview
    assert requests.get(base + "/docs", timeout=10).status_code == 404
    assert requests.get(base + "/openapi.json", timeout=10).status_code == 404
    p.terminate()
    out, err = p.communicate(timeout=30)
    assert "Preview ready (local)" in out and "machine tokens revoked" in out
    assert PIN not in out + err and "Bearer" not in out + err
