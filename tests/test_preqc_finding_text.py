# -*- coding: utf-8 -*-
"""Pre-QC: Validator-ის ხარვეზის ტექსტი (2026-11-16) — `finding.text`, მეორე ფილტრი მიღებისას, ჩვენება კატალოგის ნაცვლად.
მხოლოდ გამოგონილი მონაცემი: სახელები, ნომრები, კოდები — სინთეტიკური."""
import copy

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import PreqcValidation
from app.services import preqc_text as T
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import sent_case
from test_preqc_review import approve, field_pages, finding, original, payload

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

TRUST_HEAD = "SYNTHTEXT ნაკვეთებს შორის სიცარიელეა"          # GIS_GAP — TRUSTED (ველზე ჩანს)
TRUST_MSG = "SYNTHTEXT მეზობელთან 0.42 მ სიცარიელე ჩრდილოეთ მხარეს, ნაკვეთი 01.18.04.001.002"
TRUST_REC = "SYNTHTEXT გადაამოწმეთ საზღვარი ორთოფოტოზე და შეასწორეთ ნახაზი."
REVIEW_MSG = "SYNTHTEXTREVIEWONLY დოკუმენტი აკლია"                 # DOC_001 — REVIEW (ველზე არ ჩანს)


def with_text(f, **text):
    f = dict(f)
    f["text"] = text
    return f


def text_payload(protocol, n=7, extra=()):
    fs = [with_text(finding("GIS_GAP", "warn", "SYNTHOFF", "QB-02"), headline=TRUST_HEAD, message=TRUST_MSG,
                    recommendation=TRUST_REC, location="ნაკვეთის საზღვარი"),
          with_text(finding("DOC_001", "fail", "SYNTHOFFA", "QA-01", critical=True), message=REVIEW_MSG),
          *extra]
    return payload(protocol, n=n, findings=fs)


def post(p, token):
    with TestClient(app) as m:
        return m.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})


# ── 1. ფილტრი ────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["პირადი ნომერი 01001012345", "ტელ. 599 12 34 56 7", "ტელ. +995-599-123-456",
                                 "მეილი synth.person@example.com"])
def test_personal_numbers_phones_and_emails_drop_the_whole_text(bad):
    assert T.scrub({"headline": "SYNTH", "message": bad}) is None


def test_surveyor_name_from_payload_drops_text_but_other_words_stay():
    proto = {"surveyor_name": "სინთეტიკური ამზომველი", "surveyor_names": ["სინთ გვარი"]}
    assert T.scrub({"message": "აზომა: სინთეტიკური  ამზომველი"}, proto) is None
    assert T.scrub({"message": "სინთ გვარი-ს ნახაზი"}, proto) is None
    assert T.scrub({"message": "ნაკვეთის საზღვარი"}, proto) == {"message": "ნაკვეთის საზღვარი"}


def test_cadastral_codes_masked_dates_areas_kept_and_idempotent():
    t = T.scrub({"message": "ნაკვეთი 202.51.12.40.001.001 და 01.18.04.001.002; 16.11.2026; ფართი 1234.56 მ²; 0.42 მ",
                 "headline": "  SYNTH\x07  ✅ სათაური  ", "extra": "იგნორირდება"})
    assert t["message"] == f"ნაკვეთი {T.CAD_MASK} და {T.CAD_MASK}; 16.11.2026; ფართი 1234.56 მ²; 0.42 მ"
    assert t["headline"] == "SYNTH სათაური" and "extra" not in t
    assert T.scrub(t) == t
    assert T.scrub({"message": "   "}) is None and T.scrub("text") is None and T.scrub(None) is None


# ── 2. მიღება: სქემა, შენახვამდე გაწმენდა, idempotency, ძველი payload ───────────────────────────────────────
def test_received_text_is_scrubbed_before_storage_and_resend_is_idempotent(db, people, item):
    sent_case(db, item)
    _, token = issue_token(db, "synthetic-text")
    leak = with_text(finding("GIS_OVERLAP", "warn", "SYNTHOFFB", "QC-03"), message="მესაკუთრე 01001012345")
    p = text_payload(item.protocol_number, extra=[leak])
    assert post(copy.deepcopy(p), token).status_code in (200, 201)
    stored = db.get(PreqcValidation, p["validation_id"]).payload["findings"]
    assert stored[0]["text"]["message"].endswith(T.CAD_MASK) and "01.18.04" not in str(stored)
    assert "text" not in stored[2] and "01001012345" not in str(stored)                 # პირადი ნომერი — არსად
    assert post(copy.deepcopy(p), token).status_code == 200                              # იგივე → იგივე digest


@pytest.mark.parametrize("text", [{"message": "x", "owner": "სინთ"}, {"message": "x" * 1501}, {}, {"message": 5}])
def test_schema_rejects_unknown_fields_too_long_or_empty_text(db, people, item, text):
    _, token = issue_token(db, "synthetic-text")
    p = payload(item.protocol_number, n=8, findings=[with_text(finding("GIS_GAP", "warn", None, None), **text)])
    assert post(p, token).status_code == 422


def test_payload_without_text_is_unchanged(db, people, item):
    _, token = issue_token(db, "synthetic-text")
    p = payload(item.protocol_number, n=9)
    assert post(copy.deepcopy(p), token).status_code in (200, 201)
    assert db.get(PreqcValidation, p["validation_id"]).payload == p


# ── 3. ჩვენება: Admin, ამზომველი, REVIEW ─────────────────────────────────────────────────────────────────
@pytest.fixture
def text_case(db, people, item):
    sent_case(db, item)
    _, token = issue_token(db, "synthetic-text")
    p = text_payload(item.protocol_number)
    assert post(p, token).status_code in (200, 201)
    return p["validation_id"]


def test_surveyor_sees_validator_text_for_trusted_finding_only(db, people, item, text_case):
    c = login(people["sv"], D.SURVEYOR)
    detail = c.get(f"/preqc/validator/{item.id}").text
    assert TRUST_HEAD in detail and TRUST_REC in detail and "ნაკვეთის საზღვარი" in detail
    assert TRUST_MSG.split(",")[0] in detail and T.CAD_MASK in detail
    for path, r in field_pages(c, item, text_case).items():
        assert r.status_code == 200, path
        assert REVIEW_MSG not in r.text, path                                            # REVIEW — ტექსტიც დამალულია


def test_admin_sees_text_in_suspicious_queue_and_after_approval_field_sees_it(db, people, item, text_case):
    admin = login(people["admin"], D.ADMIN)
    assert REVIEW_MSG in admin.get("/admin/preqc-suspicious").text
    assert approve(admin, text_case, 1, text=original(db, text_case, 1)).status_code == 303   # ფორმის ნაგულისხმევი ტექსტი
    assert db.get(PreqcValidation, text_case) is not None
    assert REVIEW_MSG in login(people["sv"], D.SURVEYOR).get(f"/preqc/validator/{item.id}").text


def test_admin_edited_text_replaces_validator_message(db, people, item, text_case):
    admin = login(people["admin"], D.ADMIN)
    assert approve(admin, text_case, 1, text="SYNTHADMIN დამტკიცებული ტექსტი").status_code == 303
    page = login(people["sv"], D.SURVEYOR).get(f"/preqc/validator/{item.id}").text
    assert "SYNTHADMIN დამტკიცებული ტექსტი" in page and REVIEW_MSG not in page


def test_message_and_location_without_headline_are_visible_escaped_and_filtered(db, people, item):
    sent_case(db, item)
    _, token = issue_token(db, "synthetic-location")
    message = "SYNTHMESSAGE <script>alert(1)</script>"
    location = 'SYNTHLOCATION <img src=x onerror="alert(1)"> 01.18.04.001.002'
    p = payload(item.protocol_number, n=95, findings=[
        with_text(finding("GIS_GAP", "warn", None, None), message=message, location=location),
        with_text(finding("DOC_001", "fail", None, None, critical=True),
                  message="SYNTHHIDDENMESSAGE", location="SYNTHHIDDENLOCATION")])
    assert post(copy.deepcopy(p), token).status_code == 201
    page = login(people["sv"], D.SURVEYOR).get(f"/preqc/validator/{item.id}").text
    assert "data-preqc-message" in page and "data-preqc-location" in page
    assert "SYNTHMESSAGE &lt;script&gt;" in page and "SYNTHLOCATION &lt;img" in page
    assert T.CAD_MASK in page and "01.18.04.001.002" not in page
    assert "<script>alert(1)</script>" not in page and '<img src=x onerror="alert(1)">' not in page
    assert "SYNTHHIDDENMESSAGE" not in page and "SYNTHHIDDENLOCATION" not in page
