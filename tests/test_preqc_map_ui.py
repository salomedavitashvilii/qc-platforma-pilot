"""Pre-QC map M2.0 on the detail page: which state renders what, for whom; the page carries no geometry.
Synthetic data only. Browser behaviour stays in QA's Playwright run."""
import datetime as dt
import re
from pathlib import Path

import pytest

from app import config, domain as D
from app.services import preqc_map
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import OLDER, VID, enabled, fixture, put_map, token  # noqa: F401 — fixtures

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

ROOT = Path(__file__).parents[1]
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
APPROVED_SOURCES = ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                    "https://nv.napr.gov.ge/geoserver/wms")      # Esri + NAPR WMS: use confirmed 2026-11-06                 # an XML identifier, never requested
BLOCK = 'id="pq-map"'
ASSETS = ("vendor/leaflet/leaflet.js", "vendor/leaflet/leaflet.css", "js/preqc-map.js")
REASONS = {"no_tag": "ოქმს TAG არ აქვს", "not_found": "ნაკვეთი GIS-ში ვერ მოიძებნა", "timeout": "GIS-მა დროულად არ უპასუხა",
           "validator_unavailable": "ლოკალური Validator გამორთული იყო", "too_large": "ნახაზი დასაშვებ ზომას აღემატება",
           "malformed": "მიღებული ნახაზი გაუმართავი იყო", "expired": "ნახაზი დროულად ვერ აიღეს"}


def page(people, item=None):
    with login(people["admin"], D.ADMIN) as c:
        return c.get(f"/preqc/validator/{item.id}" if item else f"/preqc/received/{VID}").text


def assert_live(html):
    assert BLOCK in html and "has-map" in html and f'data-json-url="/preqc/received/{VID}/map.json"' in html
    assert all(a in html for a in ASSETS)
    assert '"coordinates"' not in html and "000.00.00.00.000.00" not in html       # geometry stays in map.json


def assert_quiet(html, text):
    assert BLOCK in html and text in html and "has-map" not in html and "data-json-url" not in html
    assert not any(a in html for a in ASSETS)


def test_flag_off_page_has_no_map_at_all(db, people, item, token):
    assert config.PREQC_MAP is False
    for html in (page(people), page(people, item)):
        assert BLOCK not in html and "has-map" not in html and not any(a in html for a in ASSETS) and "pq-tally" in html


@pytest.mark.parametrize("status", ["complete", "core"])
def test_stored_map_is_drawn_on_both_pages(db, people, item, token, enabled, status):
    assert put_map(fixture.build(status=status), token).status_code == 201
    assert_live(page(people))
    assert_live(page(people, item))


@pytest.mark.parametrize("reason,text", REASONS.items())
def test_unavailable_shows_the_reason_without_a_map(db, people, item, token, enabled, reason, text):
    assert put_map(fixture.build(status="unavailable", reason=reason), token).status_code == 201
    assert_quiet(page(people), text)


def test_pending_and_absent_are_neutral(db, people, item, token, enabled, monkeypatch):
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(days=36500))
    assert_quiet(page(people), "რუკა ჯერ არ მიღებულა")
    monkeypatch.setattr(preqc_map, "PENDING_WINDOW", dt.timedelta(0))
    assert_quiet(page(people), "ამ შემოწმებას რუკა არ ახლავს")


def test_only_the_latest_validation_gets_the_map_block(db, people, item, token, enabled):
    assert put_map(fixture.build(), token).status_code == 201
    html = page(people, item)
    assert html.count(BLOCK) == 1 and html.count("has-map") == 1 and "preqc_history" not in html
    assert f"{OLDER}/map.json" not in html


def test_field_role_of_the_case_gets_the_map_markup_and_assets(db, people, item, token, enabled):
    assert put_map(fixture.build(), token).status_code == 201
    sent_case(db, item)
    with field_client(people) as c:
        r = c.get(f"/preqc/validator/{item.id}")
    assert r.status_code == 200 and BLOCK in r.text and all(a in r.text for a in ASSETS)
    # 2026-11-16: the sample's only field-visible issue was an UNKNOWN — now never shown; the map stays (UNKNOWN does not hide it)
    assert 'data-preqc-outcome="unknown"' not in r.text


def test_cards_expose_their_code_and_official_card_stays_clean():
    template = (ROOT / "app/templates/items/_defect.html").read_text(encoding="utf-8")
    pre_qc, official = template.split("{%- else -%}", 1)
    assert 'data-preqc-code="{{ internal_code }}"' in pre_qc and "preqc" not in official


def test_script_writes_text_only_and_stays_on_the_site():
    js = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
    assert sorted(re.findall(r"https?://[^'\"\s]+", js)) == sorted(APPROVED_SOURCES + (SVG_NAMESPACE,))   # any other fails
    for source in APPROVED_SOURCES + (SVG_NAMESPACE,):
        js = js.replace(source, "")
    for banned in ("innerHTML", "insertAdjacentHTML", "bindPopup", "document.write", "eval(", "http://", "https://", "localStorage", "console."):
        assert banned not in js
    assert "preqc.pilot.map.v1" in js and "credentials: 'same-origin'" in js


def test_contract_wording_and_scope():
    js = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
    for text in ("ავტომატური გამოთვლა — ხარვეზს არ უკავშირდება", "ობიექტი კონკრეტულ ბარათს ვერ მივაწერეთ",
                 "ნაჩვენებია ნაკვეთი და ზედდებები; ზუსტი პინები ვერ მივიღეთ", "ზედდებიანი მეზობელი", "'GAP'"):
        assert text in js
    assert "ნაპრალი" not in js and "კონტექსტური" not in js
    for out_of_scope in ("preqc_f2", "/f2"):
        assert out_of_scope not in js


def test_external_layers_are_only_the_approved_esri_and_napr_ones():
    """Exactly these two sources (use confirmed 2026-11-06). A new tile, WMS or image source, here or in any other page
    script, fails. Only a tile or view coordinate leaves the page: no protocol, TAG or cadcode, no referrer."""
    js = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
    assert re.findall(r"L\.(tileLayer(?:\.wms)?|imageOverlay|videoOverlay|svgOverlay)\(([^,]+),", js) == [
        ("tileLayer", "ESRI"), ("tileLayer", "ESRI + '?blankTile=false'"), ("tileLayer.wms", "NAPR_WMS")]
    assert "layers: 'cite:LR_PARCELS_transparent'" in js and js.count("referrerPolicy: 'no-referrer'") == 3
    assert "maxNativeZoom: 18, maxZoom: 20" in js and "minZoom: 19, maxNativeZoom: 19, maxZoom: 20" in js
    assert "reg.addTo(map)" in js and "checked: true" not in js.split("id: 'pq-map-reg'")[1].split("onchange")[0]   # WMS off
    assert "id: 'pq-map-ortho'" in js                                                     # orthophoto has its own switch
    others = [q for q in (ROOT / "app/static/js").glob("*.js") if q.name != "preqc-map.js"]
    for path in others + list((ROOT / "app/templates").rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        assert not any(mark in text for mark in ("arcgisonline", "nv.napr.gov.ge", "tileLayer", "imageOverlay")), path.name


def test_touch_targets_cover_every_touch_screen():
    css = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")
    block = css.split("@media (max-width: 760px), (pointer: coarse) {\n  .pq-map-layer", 1)[1].split("}\n}", 1)[0]
    assert ".pq-map-obj" in block and ".pq-act" in block and ".pq-map-canvas.leaflet-touch .leaflet-bar a" in block and "44px" in block


def test_map_gets_the_protocol_status_and_sits_beside_f2(db, people, item, token, enabled, monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2", True)
    assert put_map(fixture.build(), token).status_code == 201
    html = page(people)
    assert 'data-result-status="' in html and 'data-result-label="' in html
    assert html.index('id="pq-f2"') < html.index('<h4 class="label">შემოწმების შედეგები') < html.index(BLOCK)   # F2 და ბარათები მარცხნივ, რუკა მარჯვნივ


def test_filters_details_and_colours_come_from_the_contract():
    js = (ROOT / "app/static/js/preqc-map.js").read_text(encoding="utf-8")
    for text in ("'pin-overlap'", "'pin-gap'", "data-status", "ამ ფილტრით ობიექტი არ არის", "ფილტრების გასუფთავება", "მთელი ხედი",
                 "დაკავშირებული ხარვეზი", "c.dataset.preqcOutcome", "panel.dataset.resultStatus"):
        assert text in js
