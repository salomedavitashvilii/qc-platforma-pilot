# -*- coding: utf-8 -*-
"""
S4 — საწარმოოს რეჟიმი (T-023 S-01, S-08): ცვლადების გარეშე დემო შესვლა და დეველოპერული გვერდები
(/docs, /redoc, /openapi.json, საცდელი დიზაინი) გამორთულია; ლოკალური run_local.py ორივეს რთავს.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routes import auth, stats

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = {"origin": "http://testserver"}

_PROD_CHECK = """
from fastapi.testclient import TestClient
from app import config
from app.main import app
c = TestClient(app)
refused = c.post('/login/demo', data={'user_id': '1', 'role': 'admin'}, follow_redirects=False)
if not config.DEMO_LOGIN:
    assert refused.status_code == 303 and refused.headers['location'].endswith('err=demo_off')
codes = [c.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")]
print(config.DEMO_LOGIN, config.DEV_PAGES, codes)
"""


def _clean_env(tmp):
    env = {k: v for k, v in os.environ.items() if k not in ("QCP_DEMO_LOGIN", "QCP_API_DOCS", "QCP_DEV_PAGES")}
    env.update(QCP_AGENT="1", QCP_DATA_DIR=tmp,
               QCP_DATABASE_URL=f"sqlite:///{Path(tmp, 'prod.db').as_posix()}")
    return env


def _run(code, env):
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                       text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().splitlines()[-1]


def test_production_defaults_off():
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        assert _run(_PROD_CHECK, _clean_env(tmp)) == "False False [404, 404, 404, 404]"


def test_run_local_enables_demo_and_docs():
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        code = ("import os, runpy; runpy.run_path('scripts/run_local.py', run_name='s4'); "
                "print(os.environ['QCP_DEMO_LOGIN'], os.environ['QCP_API_DOCS'])")
        assert _run(code, _clean_env(tmp)) == "1 1"


def test_demo_off_hides_people_and_refuses_login(db, people, monkeypatch):
    monkeypatch.setattr(auth, "DEMO_LOGIN", False)
    c = TestClient(app)
    page = c.get("/login").text
    assert "ოპერატორი ერთი" not in page and "/login/demo" not in page
    r = c.post("/login/demo", data={"user_id": str(people["op"].id), "role": "qc_operator"},
               headers=ORIGIN, follow_redirects=False)
    assert r.headers["location"].endswith("err=demo_off")
    assert c.get("/api/me").status_code == 401


def test_dev_preview_hidden_when_off(db, people, monkeypatch):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(people["op"].id), "role": "qc_operator"},
           headers=ORIGIN, follow_redirects=False)
    assert c.get("/stats/tabler-preview").status_code == 200
    monkeypatch.setattr(stats, "DEV_PAGES", False)
    assert c.get("/stats/tabler-preview").status_code == 404


@pytest.mark.parametrize("flags,enabled", [
    ({"QCP_API_DOCS": "0", "QCP_DEV_PAGES": "1"}, False),
    ({"QCP_API_DOCS": "1", "QCP_DEV_PAGES": "0"}, True),
    ({"QCP_DEV_PAGES": "1"}, True),
    ({"QCP_DEV_PAGES": "0"}, False),
    ({"QCP_API_DOCS": "unexpected", "QCP_DEV_PAGES": "1"}, False),
    ({"QCP_API_DOCS": "", "QCP_DEV_PAGES": "1"}, False),
])
def test_primary_flag_precedence_and_compatibility(flags, enabled):
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        env = _clean_env(tmp)
        env.update(flags)
        code = _PROD_CHECK.replace("print(config.DEMO_LOGIN, config.DEV_PAGES, codes)",
            "assert config.API_DOCS is config.DEV_PAGES; print(config.DEV_PAGES, codes)")
        codes = [200]*4 if enabled else [404]*4
        assert _run(code, env) == f"{enabled} {codes}"


@pytest.mark.parametrize("launcher", ["scripts/run_local.py", "scripts/portable/run_portable.py"])
@pytest.mark.parametrize("flags,want", [({}, "1 1"),
    ({"QCP_DEMO_LOGIN": "0", "QCP_API_DOCS": "0", "QCP_DEV_PAGES": "1"}, "0 0"),
    ({"QCP_DEMO_LOGIN": "0", "QCP_DEV_PAGES": "0"}, "0 0")])
def test_local_launcher_defaults_and_explicit_opt_out(launcher, flags, want):
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        env = _clean_env(tmp)
        env.update(flags)
        code = (f"import os,runpy;runpy.run_path({launcher!r},run_name='s4');"
                "print(os.environ['QCP_DEMO_LOGIN'],os.environ['QCP_API_DOCS'])")
        assert _run(code, env) == want


@pytest.mark.parametrize("flags,want", [({}, "1 1 True"),
    ({"QCP_DEMO_LOGIN": "0", "QCP_API_DOCS": "0", "QCP_DEV_PAGES": "1"}, "0 0 True"),
    ({"QCP_DEMO_LOGIN": "0", "QCP_DEV_PAGES": "0"}, "0 0 True")])
def test_lan_launcher_flag_resolution_without_network(flags, want):
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        env = _clean_env(tmp)
        env.update(flags)
        code = """
import os,runpy,uvicorn
ns=runpy.run_path('scripts/serve_lan.py',run_name='s4')
ns['main'].__globals__['addresses']=lambda: []
uvicorn.run=lambda *a,**k: print(os.environ['QCP_DEMO_LOGIN'],os.environ['QCP_API_DOCS'],bool(os.environ.get('QCP_DEMO_PIN')))
ns['main']()
"""
        assert _run(code, env) == want


@pytest.mark.skipif(shutil.which("powershell") is None, reason="Windows PowerShell is not available (Linux CI)")
@pytest.mark.parametrize("flags,want", [({}, "1 1"),
    ({"QCP_API_DOCS": "0", "QCP_DEV_PAGES": "1"}, "1 0"),
    ({"QCP_DEV_PAGES": "0"}, "1 0")])
def test_agent_flag_block_without_launching_agent(flags, want):
    script = (ROOT / "scripts/team/agent.ps1").read_text(encoding="ascii")
    start = script.index("$env:QCP_DEMO_LOGIN = '1'")
    end = script.index("# app\\config.py", start)
    block = script[start:end] + '; Write-Output "$env:QCP_DEMO_LOGIN $env:QCP_API_DOCS"'
    with tempfile.TemporaryDirectory(prefix="qcp-s4-") as tmp:
        env = _clean_env(tmp)
        env.update(flags)
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", block],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == want
