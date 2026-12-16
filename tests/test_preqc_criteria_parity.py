"""Pre-QC criteria parity with the local Validator (1.4.2): titles, categories, hide rules, counts and order come from the
Validator's own static catalogue; every finding stays itself (no merge, no drop, no invented PASS). Synthetic data only."""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import PreqcValidation
from app.services import preqc_present as P
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_map_summary import captured  # noqa: F401 — fixture

EXAMPLE = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
X, Y = "pqv1-" + "a" * 40, "pqv1-" + "b" * 40


def f(code, severity="pass", critical=False, advisory=True, official_code=None):
    return {"code": code, "severity": severity, "critical": critical, "advisory": advisory,
            "official_code": official_code, "official_title": None}


def protocol_6178868_like():
    """The Lead's case, synthetic: 41 PASS in the payload; the Validator lists 40 (GIS_CORNER's PASS is hidden)."""
    passes = [code for code in P.catalog()["code_label_ok"] if code not in ("GIS_CORNER", "TRANSACTION_SCOPE")][:40]
    findings = [f(c) for c in passes] + [f("GIS_CORNER")]
    findings.insert(3, f("TRANSACTION_SCOPE", "warn"))                         # context: never a criterion
    return findings


def test_forty_one_stored_passes_are_the_validators_forty():
    out = P.present(X, {"findings": protocol_6178868_like()})
    assert out["total"] == 42 and sum(x["severity"] == "pass" for x in out["items"]) == 41
    assert out["counts"]["pass"] == 40 and out["counts"]["warn"] == 0
    assert [(x["code"], x["hidden"]) for x in out["hidden"]] == [("TRANSACTION_SCOPE", "context"),
                                                                ("GIS_CORNER", "hidden_when_pass")]
    assert len(out["items"]) == len(protocol_6178868_like())                    # nothing dropped from the record


def test_problem_gis_corner_is_shown():
    for sev in ("warn", "unknown", "fail"):
        out = P.present(X, {"findings": [f("GIS_CORNER", sev)]})
        assert out["hidden"] == [] and out["counts"][sev] == 1


def test_titles_are_the_validators_catalogue_by_severity():
    c = P.catalog()
    assert P.title("TAG_001", "pass") == (c["code_label_ok"]["TAG_001"], "catalog")
    assert P.title("DOC_001", "fail") == (c["code_label_by_sev"]["DOC_001"]["fail"], "catalog")
    assert P.title("DOC_001", "warn") == (c["code_label"]["DOC_001"], "catalog")           # no warn wording → base label
    assert P.title("GIS_OVERLAP", "unknown") == (c["code_label_by_sev"]["GIS_OVERLAP"]["unknown"], "catalog")
    assert P.title("TAG_001", "pass")[0] != P.title("TAG_001", "fail")[0]


def test_unknown_code_gets_the_validators_fallback_not_an_invented_name():
    assert P.title("ZZZ_NEW_RULE", "pass") == ("სხვა — შემოწმება", "category_fallback")
    assert P.title("GIS_FOUND", "pass") == ("ნაკვეთი და საზღვრები — შემოწმება", "category_fallback") \
        or P.title("GIS_FOUND", "pass")[0] == P.catalog()["code_label_ok"].get("GIS_FOUND")


def test_categories_follow_the_validator():
    assert P.category("DOC_001") == {"key": "docs", "label": "დოკუმენტები და ფოტოები"}
    assert P.category("GIS_OVERLAP")["key"] == "layers" and P.category("GIS_BLD_OUT")["key"] == "bld"
    assert P.category("TAG_001")["key"] == "parcel" and P.category("ZZZ")["key"] == "other"


def test_repeated_codes_stay_separate_findings():
    out = P.present(X, {"findings": [f("SLR_001"), f("SLR_001"), f("SLR_001", "fail", True, False)]})
    assert [x["uid"] for x in out["items"]] == [f"{X}#0", f"{X}#1", f"{X}#2"]
    assert out["counts"]["pass"] == 2 and out["counts"]["fail"] == 1


def test_order_and_counts_match_the_validator():
    findings = [f("A_PASS"), f("DOC_002", "fail"), f("GIS_GAP", "warn"), f("DOC_001", "fail", True, False),
                f("GIS_TOPO", "unknown", False, False), f("SIG_001", "fail", True, True)]
    out = P.present(X, {"findings": findings})
    assert [x["code"] for x in out["shown"]["fail"]] == ["DOC_001", "DOC_002", "SIG_001"]     # blocking first, then stored order
    assert out["counts"] == {"fail": 3, "warn": 1, "unknown": 1, "pass": 1, "blocking": 1, "manual_blocking": 0}
    assert [x["severity"] for x in out["items"]] == [g["severity"] for g in findings]          # stored order untouched


def test_old_payloads_still_render():
    out = P.present(X, {"findings": [{"code": "DOC_001", "severity": "fail", "critical": None, "advisory": None,
                                      "official_code": None, "official_title": None}]})
    assert out["counts"]["fail"] == 1 and out["counts"]["blocking"] == 0
    assert P.present(X, {"findings": []})["counts"]["pass"] == 0 and P.present(X, {})["total"] == 0
    assert P.present(X, {"findings": [{"code": "DOC_001", "severity": "weird"}]})["counts"]["unknown"] == 1


def test_catalogue_is_static_text_only():
    c = P.catalog()
    assert c["source"]["validator_version"] == "1.4.2" and len(c["code_label"]) == 59
    blob = json.dumps({k: c[k] for k in ("code_label", "code_label_ok", "code_label_by_sev", "code_location", "categories")},
                      ensure_ascii=False)
    assert not any(ch.isdigit() and blob[i:i + 11].isdigit() for i, ch in enumerate(blob))   # no 11-digit personal numbers


# ── through the Receiver: what is sent is what is stored and shown; X and Y never mix ──

def _send(token, doc):
    with TestClient(app) as c:
        return c.post(ENDPOINT, json=doc, headers={"Authorization": "Bearer " + token, "Idempotency-Key": doc["validation_id"]})


@pytest.fixture
def two(db, item, preqc_kept_history):
    _, token = issue_token(db, "synthetic-criteria")
    x = copy.deepcopy(EXAMPLE)
    x["protocol"]["protocol_number"] = item.protocol_number
    x["validation_id"], x["checked_at"], x["findings"] = X, "2026-11-02T10:15:00+04:00", protocol_6178868_like()
    x["result"]["counts"] = {"fail": 0, "warn": 1, "unknown": 0}
    x["result"].update(status="pass", score=100, blocking=False)
    y = copy.deepcopy(EXAMPLE)
    y["protocol"]["protocol_number"] = item.protocol_number
    y["validation_id"] = Y
    for doc in (x, y):
        assert _send(token, doc).status_code == 201
    return x, y


@pytest.mark.usefixtures("preqc_kept_history")
def test_receiver_keeps_every_finding_in_order(db, two):
    x, _ = two
    db.expire_all()
    assert db.get(PreqcValidation, X).payload["findings"] == x["findings"]


@pytest.mark.usefixtures("preqc_kept_history")
def test_pages_get_each_validations_own_criteria(db, people, item, two, captured):
    x, y = two
    with login(people["admin"], D.ADMIN) as c:
        for path in (f"/preqc/received/{X}", f"/preqc/received/{Y}", f"/preqc/validator/{item.id}"):
            assert c.get(path).status_code == 200
    for kw in captured:
        pres = kw["preqc_present"]
        assert set(pres) == {X, Y}
        assert pres[X]["counts"]["pass"] == 40 and pres[X]["total"] == len(x["findings"])
        assert pres[Y]["total"] == len(y["findings"]) and pres[Y]["counts"]["fail"] == 1
        assert all(i["uid"].startswith(X + "#") for i in pres[X]["items"])
        assert all(i["uid"].startswith(Y + "#") for i in pres[Y]["items"])
