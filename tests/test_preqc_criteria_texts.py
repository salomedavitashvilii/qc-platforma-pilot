"""Pre-QC criterion texts: a title says what was checked and with what result, and never contradicts its status.
PASS never states a defect, UNKNOWN never states a defect or a success; the official QC code keeps its exact name as
secondary detail. The Validator's own wording always wins; platform texts fill only its gaps. Synthetic data only."""
import copy
import re

import pytest

from app import domain as D
from app.services import preqc_present as P
from app.services.preqc_ingest import issue_token
from test_preqc_access import login
from test_preqc_criteria_parity import EXAMPLE, _send

# Official names exactly as the Validator's qc_codes.CODES has them (static catalogue text, no case data).
DOC_04 = "სავალდებულო ხელმოწერა აკლია ან არასათანადოდაა შესრულებული"
SLR_01 = "SLR განაცხადის მიბმა არ არის ან არასწორია"
GEO_05 = "ნახაზი არ ემთხვევა GIS-ის მონაცემებს"
SEVS = ("pass", "fail", "warn", "unknown")
Z = "pqv1-" + "c" * 40


def codes():
    """Every criterion the catalogue knows; context records (TRANSACTION_SCOPE) are never shown as criteria."""
    c = P.catalog()
    return sorted((set(c["code_label"]) | set(c["code_label_ok"]) | set(c["code_label_by_sev"])) - set(c["context_codes"]))


def defect_texts(code):
    """What the Validator says when this rule finds a problem."""
    c = P.catalog()
    by = c["code_label_by_sev"].get(code) or {}
    out = {by.get("fail"), by.get("warn")}
    if c["code_label"].get(code) != c["code_label_ok"].get(code):          # *_OK rules: base label is the success
        out.add(c["code_label"].get(code))
    return {P._clean(t) for t in out if t}


# ── titles ──

def test_pass_title_never_states_the_defect():
    for code in codes():
        t, _ = P.title(code, "pass")
        assert t not in defect_texts(code), code


def test_unknown_title_never_states_a_defect_or_a_success():
    c = P.catalog()
    for code in codes():
        t, source = P.title(code, "unknown")
        if source == "catalog" and P._own_label(code, "unknown"):
            continue                                                       # the Validator's own UNKNOWN wording
        assert t not in defect_texts(code), code
        assert t != P._clean(c["code_label_ok"].get(code) or ""), code


def test_reported_cases_read_as_their_status():
    assert P.title("SIG_001", "pass") == ("ხელმოწერები არსებობს", "catalog")
    assert P.title("SLR_001", "pass") == ("SLR-REG დაკავშირებულია", "catalog")
    assert P.title("GIS_AREA_MATCH", "pass") == ("ფართობი ემთხვევა (ოქმი/GIS)", "catalog")
    assert P.title("TAG_001", "unknown") == ("TAG ვერ შემოწმდა", "platform_pending")
    assert P.title("SIG_001", "unknown") == ("ხელმოწერები ვერ შემოწმდა", "platform_pending")
    assert P.title("GIS_EASEMENT", "pass")[1] == "platform_pending"
    assert P.title("GIS_FOUND", "warn") == ("GIS: გეომეტრია ვერ წაიკითხა", "platform_pending")


def test_the_validators_own_wording_always_wins():
    c = P.catalog()
    for code in codes():
        for sev in SEVS:
            own = P._own_label(code, sev)
            if own:
                assert P.title(code, sev) == (P._clean(own), "catalog"), (code, sev)


def test_platform_texts_only_fill_real_gaps():
    w = P.wording()
    assert w["status"] == "pending_approval"
    known = set(codes())
    for sev in ("pass", "warn", "unknown"):
        for code, text in w[sev].items():
            assert code in known, code
            assert not P._own_label(code, sev), (code, sev)                # never shadows the Validator
            assert text and not re.search(r"[A-Z]{3}-\d\d", text)          # no official code inside a title
    assert all("ვერ შემოწმდა" in t or "ვერ შესრულდა" in t for t in w["unknown"].values())
    assert all("ვერ" not in t for t in w["pass"].values())


def test_fail_and_warn_keep_the_validators_defect_wording():
    assert P.title("SIG_001", "fail") == ("ხელმოწერა აკლია", "catalog")
    assert P.title("DOC_001", "warn") == (P.catalog()["code_label"]["DOC_001"], "catalog")
    assert P.title("SIG_001", "warn") == ("ხელმოწერები დასაზუსტებელია", "catalog")


# ── official code: exact, secondary, labelled by what the status means ──

def test_official_name_is_kept_exactly_and_labelled_by_status():
    for sev in SEVS:
        o = P.official("DOC-04", DOC_04, sev)
        assert (o["code"], o["name"]) == ("DOC-04", DOC_04)
        assert o["defect_found"] is (sev in ("fail", "warn"))
        assert o["label"] == P.wording()["official_label"][sev]
    assert "არ დაფიქსირდა" in P.official("DOC-04", DOC_04, "pass")["label"]
    assert "არ დადასტურებულა" in P.official("DOC-04", DOC_04, "unknown")["label"]
    assert P.official(None, None, "pass") is None


def test_present_carries_official_beside_the_title_never_as_it():
    doc = {"findings": [{"code": "SIG_001", "severity": "pass", "critical": True, "advisory": False,
                         "official_code": "DOC-04", "official_title": DOC_04}]}
    item = P.present(Z, doc)["items"][0]
    assert item["title"] == "ხელმოწერები არსებობს" and item["official"]["name"] == DOC_04
    assert (item["official_code"], item["official_title"]) == ("DOC-04", DOC_04)   # unchanged for existing readers


# ── the rendered page: a PASS card's main text is the check, not the defect name ──

def finding(code, sev, oc=None, name=None, critical=False):
    return {"code": code, "severity": sev, "critical": critical, "advisory": False,
            "official_code": oc, "official_title": name}


@pytest.fixture
def mixed(db, item):
    _, token = issue_token(db, "synthetic-texts")
    z = copy.deepcopy(EXAMPLE)
    z["protocol"]["protocol_number"] = item.protocol_number
    z["validation_id"], z["checked_at"] = Z, "2026-11-05T10:00:00+04:00"
    z["findings"] = [finding("SIG_001", "pass", "DOC-04", DOC_04), finding("SLR_001", "pass", "SLR-01", SLR_01),
                     finding("GIS_AREA_MATCH", "pass", "GEO-05", GEO_05),
                     finding("SIG_001", "fail", "DOC-04", DOC_04, critical=True),
                     finding("SIG_001", "warn", "DOC-04", DOC_04), finding("TAG_001", "unknown", "GEO-05", GEO_05)]
    z["result"].update(status="fail", score=60, blocking=True, counts={"fail": 1, "warn": 1, "unknown": 1})
    z["gis"] = {"status": "partial", "fail_codes": [], "warn_codes": [], "unknown_codes": []}
    assert _send(token, z).status_code == 201
    return z


def card_names(html, outcome):
    cards = html.split('id="pq-history"')[0].split(f'data-preqc-outcome="{outcome}"')[1:]
    return [re.search(r'<div class="pq-name">(.*?)</div>', c, re.S).group(1).strip() for c in cards]


def test_pass_cards_lead_with_the_check_not_the_defect_name(db, people, item, mixed):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/preqc/received/{Z}").text
    names = card_names(html, "pass")
    assert names == ["ხელმოწერები არსებობს", "SLR-REG დაკავშირებულია", "ფართობი ემთხვევა (ოქმი/GIS)"]
    assert not any(n in (DOC_04, SLR_01, GEO_05) or DOC_04 in n or SLR_01 in n or GEO_05 in n for n in names)
    assert card_names(html, "fail") == ["ხელმოწერა აკლია"]
    assert card_names(html, "warn") == ["ხელმოწერები დასაზუსტებელია"]
    assert card_names(html, "unknown") == ["TAG ვერ შემოწმდა"]
    assert DOC_04 in html and "DOC-04" in html                             # the official name is still on the page
