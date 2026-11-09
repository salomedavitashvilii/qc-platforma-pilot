"""Release RC1 integration: Map (M1…guard headers) + M2.0 UI + F2 receiver + Help guide on ONE code base.
What no single branch could test: both features on the same validation and page, the flag defaults of the release
(everything new that is risky stays off), and the guide next to them. Synthetic data only."""
import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.routes import preqc as preqc_routes
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case

ROOT = Path(__file__).parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MAP_FX, F2_FX = _load("preqc_map_fixture"), _load("preqc_f2_fixture")
VID = MAP_FX.VALIDATION_ID
ORIGIN = {"origin": "http://testserver"}
MARKER = "SYNTHETIC-RC1-F2"


@pytest.fixture
def all_on(monkeypatch):
    since = dt.datetime(2026, 11, 1)
    for name, value in (("PREQC_MAP", True), ("PREQC_MAP_SINCE", since), ("PREQC_F2", True), ("PREQC_F2_SINCE", since)):
        monkeypatch.setattr(config, name, value)


@pytest.fixture
def token(db, item):
    _, t = issue_token(db, "synthetic-rc1")
    p = json.loads((ROOT / "tests" / "preqc-example.json").read_text(encoding="utf-8"))
    p["protocol"]["protocol_number"] = item.protocol_number
    with TestClient(app) as c:
        assert c.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + t, "Idempotency-Key": VID}).status_code == 201
    return t


@pytest.fixture
def captured(monkeypatch):
    seen, original = [], preqc_routes.render

    def spy(request, ctx, template, **kw):
        seen.append(kw)
        return original(request, ctx, template, **kw)
    monkeypatch.setattr(preqc_routes, "render", spy)
    return seen


def put(token, kind, doc):
    with TestClient(app) as c:
        return c.put(f"{ENDPOINT}/{VID}/{kind}", content=json.dumps(doc, ensure_ascii=True),
                     headers={"Authorization": "Bearer " + token, "Idempotency-Key": VID, "Content-Type": "application/json"})


# ── release defaults: the risky features are OFF ─────────────────────────────
def test_release_defaults_keep_map_and_f2_off(db, people, item, token, captured):
    assert (config.PREQC_MAP, config.PREQC_F2, config.PREQC_MAP_SINCE, config.PREQC_F2_SINCE) == (False, False, None, None)
    assert put(token, "map", MAP_FX.build()).status_code == 404
    assert put(token, "f2", F2_FX.build(text=MARKER)).status_code == 404
    with login(people["admin"], D.ADMIN) as c:
        page = c.get(f"/preqc/received/{VID}")
        assert page.status_code == 200
        assert c.get(f"/preqc/received/{VID}/map.json").status_code == 404
        assert c.post(f"/preqc/received/{VID}/f2", headers=ORIGIN).status_code == 404
        assert c.get("/help").status_code == 200                                     # the guide is on
    assert captured[0]["preqc_map"] is None and captured[0]["preqc_f2"] is None
    assert "/static/js/preqc-map.js" not in page.text and MARKER not in page.text


def test_app_imports_with_no_new_variables(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("QCP_PREQC_")}
    env.update(QCP_AGENT="1", QCP_DATA_DIR=str(tmp_path),
               QCP_DATABASE_URL=f"sqlite:///{(tmp_path / 'rc1.db').as_posix()}")
    code = "import app.main, app.config as c; print(c.PREQC_MAP, c.PREQC_F2, c.PREQC_MAP_SINCE, c.PREQC_F2_SINCE)"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip().splitlines()[-1] == "False False None None"


# ── both features on the same validation and page ────────────────────────────
def test_map_and_f2_together_for_admin(db, people, item, token, all_on, captured, monkeypatch):
    assert put(token, "map", MAP_FX.build()).status_code == 201
    assert put(token, "f2", F2_FX.build(text=MARKER)).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        received, validator = c.get(f"/preqc/received/{VID}"), c.get(f"/preqc/validator/{item.id}")
        assert received.status_code == 200 and validator.status_code == 200
        assert c.get(f"/preqc/received/{VID}/map.json").json()["status"] == "complete"
        assert c.post(f"/preqc/received/{VID}/f2", headers=ORIGIN).json()["text"] == MARKER
    for kw in captured:
        assert kw["preqc_map"][VID]["status"] == "complete"
        assert kw["preqc_f2"][VID]["state"] == "present" and "text" not in kw["preqc_f2"][VID]
    assert MARKER not in received.text and MARKER not in validator.text               # the text only via the POST
    assert "preqc-map.js" in received.text                                           # M2.0 map block is rendered


@pytest.mark.usefixtures("preqc_case_refs")
def test_field_role_gets_the_map_of_its_case_but_never_f2(db, people, item, token, all_on, captured):
    assert put(token, "map", MAP_FX.build()).status_code == 201
    assert put(token, "f2", F2_FX.build(text=MARKER)).status_code == 201
    sent_case(db, item)
    with field_client(people) as c:
        page = c.get(f"/preqc/validator/{item.id}")
        assert c.get(f"/preqc/received/{VID}/map.json").status_code == 200
        assert c.post(f"/preqc/received/{VID}/f2", headers=ORIGIN).status_code == 403
        assert c.get("/help").status_code == 200
    assert page.status_code == 200 and captured[0]["preqc_map"] is not None and captured[0]["preqc_f2"] is None
    assert MARKER not in page.text and "preqc-map.js" in page.text


@pytest.mark.parametrize("key,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("coord", D.COORDINATOR),
                                      ("head", D.HEAD_OF_SERVICE)])
def test_other_roles_reach_neither_feature_but_have_the_guide(db, people, item, token, all_on, key, role):
    assert put(token, "map", MAP_FX.build()).status_code == 201
    assert put(token, "f2", F2_FX.build(text=MARKER)).status_code == 201
    with login(people[key], role) as c:
        assert c.get(f"/preqc/received/{VID}/map.json").status_code == 403
        r = c.post(f"/preqc/received/{VID}/f2", headers=ORIGIN)
        assert r.status_code == 403 and MARKER not in r.text
        guide = c.get("/help")
    assert guide.status_code == 200 and D.ROLE_LABELS[role] in guide.text


def test_guard_and_guide_coexist(db, people):
    """The path guard (Map/F2) sits before routing for the new Help pages too; the guide still renders normally."""
    from app.path_guard import non_canonical
    assert non_canonical("/help\n") and not non_canonical("/help")
    with login(people["admin"], D.ADMIN) as c:
        r = c.get("/help/print")
    assert r.status_code == 200 and r.headers["x-frame-options"] == "DENY"
