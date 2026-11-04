"""QC item → Pre-QC link: who gets it, what the probed page exposes. Synthetic data only.
Browser behaviour (which state shows which link) stays in the Playwright run."""
from pathlib import Path

import pytest

from app import config, domain as D
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import VID, enabled, fixture, put_map, token  # noqa: F401 — fixtures

ROOT = Path(__file__).parents[1]
BLOCK = 'id="pq-bridge"'
SCRIPT = "js/preqc-bridge.js"


def test_admin_item_page_has_the_block_without_preqc_data(db, people, item, token, enabled):
    assert put_map(fixture.build(), token).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/items/{item.id}").text
    assert BLOCK in html and SCRIPT in html and f'data-probe-url="/preqc/validator/{item.id}"' in html
    assert f'data-protocol="{item.protocol_number}"' in html
    assert "map.json" not in html and VID not in html and "/f2" not in html            # nothing read before the script asks


@pytest.mark.parametrize("role", [D.QC_OPERATOR, D.QC_MANAGER])
def test_qc_roles_get_no_block_and_no_access(db, people, item, role):
    key = {D.QC_OPERATOR: "op", D.QC_MANAGER: "qcm"}[role]
    with login(people[key], role) as c:
        html = c.get(f"/items/{item.id}").text
        probe = c.get(f"/preqc/validator/{item.id}")
    assert BLOCK not in html and SCRIPT not in html and "pq-bridge" not in html
    assert probe.status_code == 403


def test_field_role_gets_no_block(db, people, item):
    sent_case(db, item)
    with field_client(people) as c:
        html = c.get(f"/items/{item.id}").text
    assert BLOCK not in html and SCRIPT not in html


def test_probed_page_tells_the_link_kind_only_to_admin_and_holds_no_f2_text(db, people, item, token, enabled, monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2", True)
    assert put_map(fixture.build(), token).status_code == 201
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert 'data-link-kind="unique"' in html and f'data-latest-protocol="{item.protocol_number}"' in html
    assert '"coordinates"' not in html
    sent_case(db, item)
    with field_client(people) as c:
        field = c.get(f"/preqc/validator/{item.id}").text
    assert "data-link-kind" not in field and "data-latest-protocol" not in field


def test_ambiguous_number_is_stated_on_the_probed_page(db, people, item, token, enabled):
    from app.models import QcItem
    twin = QcItem(**{col.name: getattr(item, col.name) for col in QcItem.__table__.columns if col.name != "id"} | {"cadcode": "000.00.00.00.400.999"})
    db.add(twin); db.commit()
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert 'data-link-kind="ambiguous"' in html


def test_script_writes_text_only_and_never_asks_for_f2_text():
    js = (ROOT / "app/static/js/preqc-bridge.js").read_text(encoding="utf-8")
    for banned in ("innerHTML", "insertAdjacentHTML", "document.write", "eval(", "http://", "https://", "localStorage", "sessionStorage", "console.", "POST", "/f2"):
        assert banned not in js
    assert "credentials: 'same-origin'" in js and "DOMParser" in js


def test_shortcuts_exist_only_after_the_cadcode_matches():
    js = (ROOT / "app/static/js/preqc-bridge.js").read_text(encoding="utf-8")
    body = js.split("function confirmed(", 1)[1].split("function numberOnly(", 1)[0]
    assert "#pq-map" in body and "#pq-f2" in body
    assert js.count("#pq-map") == 1 and js.count("#pq-f2") == 1                         # no other path shows them
    assert "parcels[0].properties.cadcode === box.dataset.cadcode) confirmed(" in js
