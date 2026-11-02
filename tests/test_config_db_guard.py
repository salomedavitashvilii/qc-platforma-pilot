"""🔐 აგენტის რეჟიმში სერვერული ბაზა: მხოლოდ ლოკალური PostgreSQL და მხოლოდ `qcp_test*` (ქსელთან კავშირი არ მყარდება)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def resolved(url, agent=True):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "QCP_AGENT", "QCP_DATABASE_URL")}
    env["QCP_DATABASE_URL"] = url
    env["QCP_SESSION_SECRET"] = "synthetic-session-secret-0123456789abcdef"
    if agent:
        env["QCP_AGENT"] = "1"
    out = subprocess.run([sys.executable, "-c", "import app.config as c; print(c.DATABASE_URL)"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://qcp@127.0.0.1:5433/qcp_test_pilot",
    "postgresql://qcp@localhost/qcp_test_other",
])
def test_local_qcp_test_database_allowed(url):
    assert resolved(url) == "postgresql+psycopg://" + url.split("://", 1)[1]   # psycopg v3 driver


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://qcp@db.example.com:5432/qcp_test_pilot",   # remote host
    "postgresql+psycopg://qcp@127.0.0.1:5432/qcp_pilot",             # wrong name
    "postgresql+psycopg://qcp@127.0.0.1:5432/postgres",
    "mysql://qcp@127.0.0.1/qcp_test_pilot",                                    # other engine
    "not a url",
])
def test_other_server_databases_fall_back_to_local_sqlite(url):
    got = resolved(url)                                  # agent-safe DATA_DIR (demo or temp), never the server
    assert got.startswith("sqlite:///") and got.endswith("/platform.db")


def test_non_agent_mode_unchanged():
    url = "postgresql+psycopg://qcp@db.example.com:5432/qcp_pilot"
    assert resolved(url, agent=False) == url
    assert resolved("postgres://qcp@db.example.com/qcp_pilot", agent=False) == \
        "postgresql+psycopg://qcp@db.example.com/qcp_pilot"


def run_config(env_extra, expr):
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDECODE", "QCP_AGENT", "QCP_DATABASE_URL", "QCP_SESSION_SECRET", "QCP_COOKIE_SECURE",
                        "QCP_BASE_URL")}
    env.update(env_extra)
    return subprocess.run([sys.executable, "-c", f"import app.config as c; print({expr})"],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)


SERVER = "postgresql+psycopg://qcp@db.example.com/qcp_pilot"


def test_server_database_requires_session_secret_from_environment():
    out = run_config({"QCP_DATABASE_URL": SERVER}, "c.SESSION_SECRET")
    assert out.returncode != 0 and "QCP_SESSION_SECRET is required" in out.stderr
    out = run_config({"QCP_DATABASE_URL": SERVER, "QCP_SESSION_SECRET": "short"}, "c.SESSION_SECRET")
    assert out.returncode != 0 and "at least 32" in out.stderr


@pytest.mark.parametrize("extra,secure", [
    ({"QCP_DATABASE_URL": SERVER, "QCP_SESSION_SECRET": "s" * 40}, "True"),
    ({"QCP_BASE_URL": "https://qc.example.com"}, "True"),
    ({}, "False"),
    ({"QCP_DATABASE_URL": SERVER, "QCP_SESSION_SECRET": "s" * 40, "QCP_COOKIE_SECURE": "0"}, "False"),
])
def test_cookie_secure_default(extra, secure):
    out = run_config(extra, "c.COOKIE_SECURE")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == secure
