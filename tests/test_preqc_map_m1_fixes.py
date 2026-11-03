"""M1 independent QA findings (QA-M1.md, 2026-11-03) — regression tests for the four fixes. Synthetic data only.
1 captured_at out of range in UTC → 422 (was 500) · 2 QCP_PREQC_MAP_SINCE out of range → None, app starts (fail-closed)
3 flag off → map.json 404 for everyone, anonymous included (was 303) · 4 codes with a trailing newline → 422 (was 201)"""
import copy
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.services import preqc_map
from test_preqc_access import login
from test_preqc_map import ENDPOINT, MAP_URL, READ_URL, VID, enabled, fixture, maps, put, validation  # noqa: F401

EXTREMES = ["0001-01-01T00:00:00+04:00", "9999-12-31T23:59:59-04:00"]


# ── 1. captured_at → 422, never 500 ───────────────────────────────────────────
@pytest.mark.parametrize("value", EXTREMES)
def test_captured_at_outside_the_utc_range_is_422(db, enabled, validation, value):
    doc = fixture.build()
    doc["captured_at"] = value
    r = put(doc, validation)
    assert r.status_code == 422 and value not in r.text
    assert maps(db) == 0


@pytest.mark.parametrize("value", EXTREMES)
def test_check_itself_raises_422_not_overflow(value):
    doc = fixture.build(status="unavailable")
    doc["captured_at"] = value
    with pytest.raises(HTTPException) as exc:
        preqc_map.check(doc)
    assert exc.value.status_code == 422


def test_ordinary_offsets_still_convert():
    assert str(preqc_map.captured_utc("2026-11-03T10:20:00+04:00")) == "2026-11-03 06:20:00"
    assert str(preqc_map.captured_utc("2026-11-03T06:20:00Z")) == "2026-11-03 06:20:00"


# ── 2. cutover setting: out of range → None, the app still starts ─────────────
@pytest.mark.parametrize("value", EXTREMES + ["0001-01-01T00:00:00+00:01", "0001-01-01T00:00:00-12:00x"])
def test_since_outside_the_range_is_none(value):
    assert config._utc_naive(value) is None


@pytest.mark.parametrize("flag", ["0", "1"])
def test_app_imports_with_an_out_of_range_since(tmp_path, flag):
    env = dict(os.environ, QCP_AGENT="1", QCP_PREQC_MAP=flag, QCP_PREQC_MAP_SINCE=EXTREMES[0],
               QCP_DATA_DIR=str(tmp_path), QCP_DATABASE_URL=f"sqlite:///{(tmp_path / 'boot.db').as_posix()}")
    out = subprocess.run([sys.executable, "-c", "import app.config as c; print(c.PREQC_MAP_SINCE)"],
                         cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.strip() == "None"                                         # fail-closed: no map accepted


# ── 3. flag off → 404 before authentication ───────────────────────────────────
def test_flag_off_map_json_is_404_for_anonymous_and_every_role(db, people):
    assert config.PREQC_MAP is False
    with TestClient(app) as anon:
        r = anon.get(READ_URL, follow_redirects=False)
    assert r.status_code == 404
    for key, role in (("admin", D.ADMIN), ("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        with login(people[key], role) as c:
            assert c.get(READ_URL, follow_redirects=False).status_code == 404


def test_flag_on_still_requires_login_and_admin(db, people, enabled):
    with TestClient(app) as anon:
        r = anon.get(READ_URL, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    with login(people["op"], D.QC_OPERATOR) as c:
        assert c.get(READ_URL).status_code == 403


# ── 4. codes are matched as whole strings ─────────────────────────────────────
def _parcel(d):
    d["features"][0]["properties"]["cadcode"] += "\n"


def _overlap_and_its_links(d):
    # every reference moves together, so the only thing wrong is the newline itself
    for f in d["features"]:
        if f["properties"]["cadcode"] == "000.00.00.00.000.002":
            f["properties"]["cadcode"] += "\n"
    for link in d["links"]:
        if link["ref"] == "000.00.00.00.000.002":
            link["ref"] += "\n"


def _gap_pin_and_link(d):
    d["features"][3]["properties"]["cadcode"] += "\n"
    d["links"][2]["ref"] += "\n"


@pytest.mark.parametrize("mutate", [_parcel, _overlap_and_its_links, _gap_pin_and_link], ids=lambda f: f.__name__)
def test_trailing_newline_in_a_code_is_422(db, enabled, validation, mutate):
    doc = fixture.build()
    mutate(doc)
    r = put(doc, validation)
    assert r.status_code == 422 and maps(db) == 0


def test_qa_reproduction_000_01_001_newline(db, enabled, validation):
    doc = fixture.build()
    for f in doc["features"]:
        if f["properties"]["cadcode"] == "000.00.00.00.000.002":
            f["properties"]["cadcode"] = "000.01.001\n"
    for link in doc["links"]:
        if link["ref"] == "000.00.00.00.000.002":
            link["ref"] = "000.01.001\n"
    assert put(doc, validation).status_code == 422


def test_validation_id_and_path_are_whole_strings(db, enabled, validation):
    doc = copy.deepcopy(fixture.build())
    doc["validation_id"] = VID + "\n"
    with pytest.raises(HTTPException) as exc:
        preqc_map.check(doc)
    assert exc.value.status_code == 422
    # (Starlette's TestClient hands the app the path without a decoded "%0A", so an HTTP-level case proves nothing
    #  here; the guard is the fullmatch itself — under a real server QA checks it end to end.)
    assert preqc_map.PATH_RE.fullmatch(MAP_URL) and not preqc_map.PATH_RE.fullmatch(MAP_URL + "\n")
    assert preqc_map.PATH_RE.match(MAP_URL + "\n")                           # what the old .match() let through
    assert maps(db) == 0


def test_plain_codes_are_still_accepted(db, enabled, validation):
    doc = fixture.build()
    for f in doc["features"]:
        if f["properties"]["cadcode"] == "000.00.00.00.000.002":
            f["properties"]["cadcode"] = "000.01.001"
    for link in doc["links"]:
        if link["ref"] == "000.00.00.00.000.002":
            link["ref"] = "000.01.001"
    assert put(doc, validation).status_code == 201
