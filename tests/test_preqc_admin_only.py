"""Pre-QC Validator-ის შედეგები — ნაგულისხმევად მხოლოდ Admin (QCP_PREQC_FIELD_VISIBLE არ არის ჩართული).
მხოლოდ სინთეტიკური მონაცემი."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.security import Ctx
from app.services import preqc_ingest
from test_preqc_ingest import field_client, send, sent_case, setup  # noqa: F401 — fixture

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def admin_only(monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", False)


@pytest.fixture
def received(db, people, item, setup, admin_only):
    sent_case(db, item)
    p, t = setup
    assert send(p, t).status_code == 201          # receiving still works
    return p


def test_default_is_admin_only():
    env = {k: v for k, v in os.environ.items() if k != "QCP_PREQC_FIELD_VISIBLE"}
    out = subprocess.run([sys.executable, "-c", "import app.config as c; print(c.PREQC_FIELD_VISIBLE)"],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False"


@pytest.mark.parametrize("key", ["sv", "sv2", "other", "mgr", "mgr2"])
def test_field_roles_see_nothing(db, people, item, received, key):
    p = received
    with field_client(people, key) as c:
        listing = c.get("/preqc")
        assert listing.status_code == 200
        section = listing.text.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]
        assert "/preqc/validator/" not in section and "40/100" not in section
        assert c.get(f"/preqc/validator/{item.id}").status_code == 404
        assert c.get(f"/preqc/received/{p['validation_id']}").status_code == 404     # existence not revealed
        api = c.get(f"/api/items/{item.id}")
        assert p["validation_id"] not in api.text and "preqc" not in api.text.lower()
    role = D.SURVEYOR if key.startswith("sv") or key == "other" else D.FIELD_MANAGER
    assert preqc_ingest.history(db, item.id, Ctx(people[key], role)) == []


def test_admin_still_sees_everything(db, people, item, received):
    p = received
    with field_client(people, "admin") as c:
        assert f'/preqc/received/{p["validation_id"]}' in c.get("/preqc").text
        assert c.get(f'/preqc/received/{p["validation_id"]}').status_code == 200
        r = c.get(f"/preqc/validator/{item.id}")
        assert r.status_code == 200 and "40/100" in r.text
    assert len(preqc_ingest.history(db, item.id, Ctx(people["admin"], D.ADMIN))) == 1


@pytest.mark.parametrize("key", ["op", "qcm"])
def test_qc_roles_still_denied(db, people, item, received, key):
    with field_client(people, key) as c:
        assert c.get("/preqc").status_code == 403
        assert c.get(f"/preqc/validator/{item.id}").status_code == 403


@pytest.mark.usefixtures("preqc_case_refs")
def test_enabling_restores_field_visibility(db, people, item, received, monkeypatch):
    monkeypatch.setattr(preqc_ingest, "PREQC_FIELD_VISIBLE", True)
    with field_client(people, "mgr") as c:
        assert c.get(f"/preqc/validator/{item.id}").status_code == 200
    with field_client(people, "other") as c:                       # other surveyor: still never
        assert c.get(f"/preqc/validator/{item.id}").status_code == 404
