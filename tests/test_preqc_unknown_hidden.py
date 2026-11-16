# -*- coding: utf-8 -*-
"""Pre-QC (2026-11-16): UNKNOWN (ავტომატურად ვერ შემოწმდა) ამზომველს არასოდეს უჩანს — არც TRUSTED-ით, არც დამტკიცებით;
რუკას თავისთავად არ მალავს, map.json-ში მისი კოდი არ მიდის; აქტიურ REVIEW რიგში — მხოლოდ მიმდინარე ვალიდაცია.
FAIL/WARN-ის TRUSTED/REVIEW წესი უცვლელია. მხოლოდ გამოგონილი მონაცემი."""
import pytest

from app import domain as D
from app.models import PreqcValidation
from app.security import Ctx
from app.services import preqc_review as R, preqc_stats
from test_preqc_access import login
from test_preqc_ingest import field_client, sent_case
from test_preqc_map_summary import VID, enabled, put_map, token, fixture  # noqa: F401 — fixtures
from test_preqc_review import approve, finding, original, payload, receive

pytestmark = pytest.mark.usefixtures("preqc_case_refs")
UNK = "SYNTHUNKNOWNMARK"
WARN = "SYNTHTRUSTEDWARN"


def sample(protocol, n=81, at="2026-11-03T10:15:00+04:00"):
    p = payload(protocol, n=n, checked_at=at, findings=[
        finding("GIS_GAP", "warn", WARN, "QB-02"),                       # TRUSTED WARN — ჩანს
        finding("GIS_GAP", "unknown", UNK, "QB-03"),                      # TRUSTED წესი, UNKNOWN — არ ჩანს
        finding("GIS_OVERLAP", "warn", "SYNTHREVIEWWARN", "QC-03"),       # REVIEW WARN — რიგში, დამტკიცებამდე არ ჩანს
    ])
    p["result"] = {"status": "warn", "score": 77, "blocking": False, "counts": {"fail": 0, "warn": 2, "unknown": 1}}
    return p


@pytest.fixture
def vid(db, people, item):
    sent_case(db, item)
    v, = receive(db, sample(item.protocol_number))
    return v


def test_trusted_unknown_never_reaches_the_surveyor(db, people, item, vid):
    c = login(people["sv"], D.SURVEYOR)
    for path in ("/preqc", f"/preqc/validator/{item.id}", f"/preqc/received/{vid}"):
        html = c.get(path).text
        assert UNK not in html and "QB-03" not in html and 'data-preqc-outcome="unknown"' not in html, path
    assert WARN in c.get(f"/preqc/validator/{item.id}").text                          # TRUSTED WARN — უცვლელად
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, vid))
    assert [f["severity"] for f in v.payload["findings"]] == ["warn"]
    assert v.payload["result"]["counts"]["unknown"] == 0
    assert preqc_stats.compute(db, Ctx(people["sv"], D.SURVEYOR), {})["unknown_checks"] == 0
    assert UNK in login(people["admin"], D.ADMIN).get(f"/preqc/validator/{item.id}").text      # Admin — შიდა დიაგნოსტიკა


def test_unknown_is_not_in_the_queue_and_approval_would_not_publish_it(db, people, item, vid):
    rows = R.suspicious(db, "pending")["rows"]
    assert [r["code"] for r in rows] == ["GIS_OVERLAP"]                              # REVIEW WARN — რიგში; UNKNOWN — არა
    stored = db.get(PreqcValidation, vid).payload["findings"][1]
    assert R._state(R.rule_of(R.rules(db), "GIS_GAP"), stored, db.get(PreqcValidation, vid).checked_at,
                    [{"id": 1, "code": "GIS_GAP", "op": "approve", "text": None}])[:2] == ("approved", False)


def test_review_warn_still_needs_approval(db, people, item, vid):
    sv = login(people["sv"], D.SURVEYOR)
    assert "SYNTHREVIEWWARN" not in sv.get(f"/preqc/validator/{item.id}").text
    assert approve(login(people["admin"], D.ADMIN), vid, 2, text=original(db, vid, 2)).status_code == 303
    assert "SYNTHREVIEWWARN" in sv.get(f"/preqc/validator/{item.id}").text


def test_only_unknown_hidden_keeps_score_and_status(db, people, item, vid):
    approve(login(people["admin"], D.ADMIN), vid, 2, text=original(db, vid, 2))      # FAIL/WARN — აღარაფერი დამალული
    r = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, vid)).payload["result"]
    assert (r["status"], r["score"], r["counts"]["unknown"], r["blocking"]) == ("warn", 77, 0, False)


def test_unknown_alone_does_not_hide_the_map_and_its_code_is_not_linked(db, people, item, token, enabled):
    assert put_map(fixture.build(), token).status_code == 201
    sent_case(db, item)
    admin = login(people["admin"], D.ADMIN)
    for i in (0, 1):                                    # DOC_001 FAIL, GIS_OVERLAP WARN — დამტკიცება: დამალული მხოლოდ UNKNOWN რჩება
        assert approve(admin, VID, i, text=original(db, VID, i)).status_code == 303
    with field_client(people) as c:
        page = c.get(f"/preqc/validator/{item.id}").text
        doc = c.get(f"/preqc/received/{VID}/map.json")
    assert 'id="pq-map"' in page and doc.status_code == 200                           # UNKNOWN GIS_GAP რუკას არ მალავს
    assert {l["code"] for l in doc.json()["links"]} == {"GIS_OVERLAP"}                # GIS_GAP (UNKNOWN) — ბმული არ მიდის
    with login(people["admin"], D.ADMIN) as a:
        assert "GIS_GAP" in {l["code"] for l in a.get(f"/preqc/received/{VID}/map.json").json()["links"]}


def test_superseded_validation_leaves_the_active_queue(db, people, item, vid):
    newer, = receive(db, sample(item.protocol_number, n=82, at="2026-11-04T10:15:00+04:00"))
    rows = R.suspicious(db, "pending")["rows"]
    assert {r["validation_id"] for r in rows} == {newer}
