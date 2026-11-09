"""Pre-QC: /preqc/received/{id} shows exactly that validation — a newer check of the same protocol (Y) never hides
an older one's (X) map/F2. The protocol page keeps showing the newest. Admin only. Synthetic data only."""
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, domain as D
from app.main import app
from app.services.preqc_ingest import ENDPOINT
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import OLDER, VID, captured, fixture as map_fixture, put_map, token  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

_spec = importlib.util.spec_from_file_location("preqc_f2_fixture", Path(__file__).parents[1] / "scripts/preqc_f2_fixture.py")
f2_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(f2_fixture)

X, Y = OLDER, VID                                   # X — checked 2026-11-02, Y — the protocol's newest (2026-11-03)
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture
def enabled(monkeypatch):
    for name in ("PREQC_MAP", "PREQC_F2"):
        monkeypatch.setattr(config, name, True)
        monkeypatch.setattr(config, name + "_SINCE", dt.datetime(2026, 11, 1))


def put_f2(t, vid):
    with TestClient(app) as c:
        return c.put(f"{ENDPOINT}/{vid}/f2", content=json.dumps(f2_fixture.build(vid), ensure_ascii=True),
                     headers={"Authorization": "Bearer " + t, "Idempotency-Key": vid, "Content-Type": "application/json"})


def attach(t, vid, map_=True, f2=True):
    if map_:
        assert put_map(map_fixture.build(vid), t, vid).status_code == 201
    if f2:
        assert put_f2(t, vid).status_code == 201


def admin_get(people, path):
    with login(people["admin"], D.ADMIN) as c:
        r = c.get(path)
    assert r.status_code == 200
    return r.text


def map_url(vid):
    return f'data-json-url="/preqc/received/{vid}/map.json"'


def f2_url(vid):
    return f'data-reveal-url="/preqc/received/{vid}/f2"'


@pytest.mark.parametrize("map_,f2", [(True, True), (True, False), (False, True), (False, False)])
def test_opened_validation_shows_its_own_map_and_f2(db, people, item, token, enabled, map_, f2):
    attach(token, X, map_, f2)
    html = admin_get(people, f"/preqc/received/{X}")
    assert (map_url(X) in html) is map_ and (f2_url(X) in html) is f2
    assert 'id="pq-map"' in html and 'id="pq-f2"' in html                      # the blocks render in every state
    assert map_url(Y) not in html and f2_url(Y) not in html
    assert f'<dd class="mono">{X}</dd>' in html.split("წინა შემოწმებები")[0]   # the opened snapshot is the main one


def test_newer_validation_does_not_hide_the_older_ones_map_and_f2(db, people, item, token, enabled):
    attach(token, X)
    newest = admin_get(people, f"/preqc/received/{Y}")
    assert map_url(X) not in newest and f2_url(X) not in newest and map_url(Y) not in newest
    protocol_page = admin_get(people, f"/preqc/validator/{item.id}")             # unchanged: the newest (Y) is shown
    assert map_url(X) not in protocol_page and f2_url(X) not in protocol_page
    assert f'<dd class="mono">{Y}</dd>' in protocol_page.split("წინა შემოწმებები")[0]
    older = admin_get(people, f"/preqc/received/{X}")
    assert map_url(X) in older and f2_url(X) in older


def test_context_tells_the_page_which_snapshot_is_open(db, people, item, token, enabled, captured):
    attach(token, X)
    with login(people["admin"], D.ADMIN) as c:
        for path in (f"/preqc/received/{X}", f"/preqc/received/{Y}", f"/preqc/validator/{item.id}"):
            assert c.get(path).status_code == 200
    (x, y, page) = captured
    assert [s.validation_id for s in x["preqc_history"]] == [X, Y] and x["received"].validation_id == X
    assert x["preqc_latest_id"] == Y and x["preqc_selected_is_latest"] is False
    assert [s.validation_id for s in y["preqc_history"]] == [Y, X] and y["preqc_selected_is_latest"] is True
    assert [s.validation_id for s in page["preqc_history"]] == [Y, X] and page["preqc_selected_is_latest"] is True
    for kw in (x, y, page):                                                      # every snapshot keeps its own state, by id
        assert kw["preqc_map"][X]["status"] == "complete" and kw["preqc_f2"][X]["state"] == "present"
        assert kw["preqc_map"][Y]["status"] != "complete" and kw["preqc_f2"][Y]["state"] != "present"


def test_flags_off_hide_map_and_f2_on_the_opened_validation(db, people, item, token, enabled, monkeypatch):
    attach(token, X)
    monkeypatch.setattr(config, "PREQC_MAP", False)
    monkeypatch.setattr(config, "PREQC_F2", False)
    html = admin_get(people, f"/preqc/received/{X}")
    assert 'id="pq-map"' not in html and 'id="pq-f2"' not in html


def test_other_roles_open_neither_the_page_nor_the_data(db, people, item, token, enabled):
    attach(token, X)
    sent_case(db, item)
    with field_client(people) as c:
        r = c.post(f"/preqc/received/{X}/f2", headers=ORIGIN)
        assert r.status_code == 403 and f2_fixture.SAMPLE not in r.text
        r = c.get(f"/preqc/received/{X}")                                       # its own record: yes, without F2 text
        assert r.status_code == 200 and f2_fixture.SAMPLE not in r.text and 'id="pq-f2"' not in r.text
        assert c.get(f"/preqc/received/{X}/map.json").status_code == 200       # the map of its own case: yes
        page = c.get(f"/preqc/validator/{item.id}").text
    assert f2_url(X) not in page and 'id="pq-f2"' not in page and f2_fixture.SAMPLE not in page


def test_unknown_validation_is_404(db, people, token, enabled):
    with login(people["admin"], D.ADMIN) as c:
        assert c.get("/preqc/received/pqv1-" + "f" * 40).status_code == 404
