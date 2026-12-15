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


# ── 1. ფილტრი (2026-12-15): ინიღბება მხოლოდ პირადი მნიშვნელობა, ტექსტი რჩება ──────────────────────────────────
@pytest.mark.parametrize("raw, masked", [
    ("მესაკუთრის პირადი ნომერი 01001012345, ნახაზი სწორია", f"მესაკუთრის პირადი ნომერი {T.PID_MASK}, ნახაზი სწორია"),
    ("პ/ნ 010 010 123 45 — გადაამოწმეთ", f"პ/ნ {T.PID_MASK} — გადაამოწმეთ"),
    ("ტელ. +995-599-123-456 დარეკეთ", f"ტელ. {T.PHONE_MASK} დარეკეთ"),
    ("დაუკავშირდით 599 12 34 56 ნომერზე", f"დაუკავშირდით {T.PHONE_MASK} ნომერზე"),
    ("მობ: 599123456", f"მობ: {T.PHONE_MASK}"),
    ("მეილი synth.person@example.com წერილისთვის", f"მეილი {T.EMAIL_MASK} წერილისთვის"),
    ("გაურკვეველი 599123456 ჩანაწერი", f"გაურკვეველი {T.NUMBER_MASK} ჩანაწერი"),   # ტიპი უცნობია — უსაფრთხო ნიღაბი
    # Duet QA (2026-12-15): გამყოფის გარეშე, წერტილით მიწერილი
    ("ტელ.599123456", f"ტელ.{T.PHONE_MASK}"),
    ("პ.ნ.01001012345", f"პ.ნ.{T.PID_MASK}"),
    ("ტელ.+995599123456.", f"ტელ.{T.PHONE_MASK}."),
    # Duet QA: სამუშაო წარწერა ახლოს — ნიღბვას არ აუქმებს, თუ ნომერი უშუალოდ მას არ მოსდევს
    ("საქმე, მესაკუთრე 01001012345", f"საქმე, მესაკუთრე {T.PID_MASK}"),
    ("საქმე მესაკუთრის 599123456", f"საქმე მესაკუთრის {T.NUMBER_MASK}"),
    ("ოქმი 1234567, დამკვეთი 599123456", f"ოქმი 1234567, დამკვეთი {T.NUMBER_MASK}"),
    ("განაცხადი მომზადდა, ტელ 599 12 34 56", f"განაცხადი მომზადდა, ტელ {T.PHONE_MASK}"),
    ("ოქმი 1234567 01001012345", f"ოქმი 1234567 {T.PID_MASK}"),
    ("განაცხადის ავტორის პ/ნ 01001012345", f"განაცხადის ავტორის პ/ნ {T.PID_MASK}"),
    ("განცხადების ავტორი 01001012345", f"განცხადების ავტორი {T.PID_MASK}"),
    # Duet QA: 00995, წერტილით დაჯგუფება, ქალაქის ტელეფონი
    ("ტელ 00995 599 12 34 56", f"ტელ {T.PHONE_MASK}"),
    ("დარეკეთ 599.12.34.56 ან 599.123.456", f"დარეკეთ {T.PHONE_MASK} ან {T.PHONE_MASK}"),
    ("ოფისი (032) 2 12 34 56", f"ოფისი {T.PHONE_MASK}"),
    ("ოფისი +995 32 2 12 34 56, 032-212-34-56", f"ოფისი {T.PHONE_MASK}, {T.PHONE_MASK}"),
])
def test_personal_numbers_phones_and_emails_are_masked_in_place_rest_of_text_stays(raw, masked):
    assert T.scrub({"headline": "SYNTH", "message": raw}) == {"headline": "SYNTH", "message": masked}


@pytest.mark.parametrize("kept", [
    "ს/კ 512345678 — კომპანიის ჩანაწერი",
    "საიდენტიფიკაციო კოდი: 505123456",
    "განცხადების N 882512345678 და განაცხადი 512345678",
    "ოქმის ნომერი 51234567890",
    "საქმე №599123456",
])
def test_labelled_work_identifiers_are_never_masked(kept):
    assert T.scrub({"message": kept}) == {"message": kept}


def test_person_or_phone_label_still_masks_after_a_work_word():
    assert T.scrub({"message": "ოქმის ავტორის პირადი ნომერი 01001012345"})["message"].endswith(T.PID_MASK)
    assert T.scrub({"message": "ოქმი, ტელ. 599123456"})["message"].endswith(T.PHONE_MASK)


def test_person_names_stay_even_when_they_are_the_surveyor():
    proto = {"surveyor_name": "სინთეტიკური ამზომველი", "surveyor_names": ["სინთ გვარი"]}
    assert T.scrub({"message": "აზომა: სინთეტიკური ამზომველი"}, proto) == {"message": "აზომა: სინთეტიკური ამზომველი"}
    assert T.scrub({"message": "სინთ გვარი-ს ნახაზი"}, proto) == {"message": "სინთ გვარი-ს ნახაზი"}


def test_cadastral_codes_dates_areas_kept_cleaned_cut_to_limit_and_idempotent():
    msg = "ნაკვეთი 202.51.12.40.001.001 და 01.18.04.001.002; 16.11.2026; ფართი 1234.56 მ²; 0.42 მ; 12345678901.5 მ²"
    t = T.scrub({"message": msg, "headline": "  SYNTH\x07  ✅ სათაური  ", "extra": "იგნორირდება"})
    assert t["message"] == msg
    assert t["headline"] == "SYNTH სათაური" and "extra" not in t
    assert T.scrub(t) == t
    long = T.scrub({"headline": "ა" * 300, "location": "ბ" * 300, "recommendation": "გ" * 1200})
    assert (len(long["headline"]), len(long["location"]), len(long["recommendation"])) == (200, 200, 1000)
    masked = T.scrub({"message": "პ/ნ 01001012345, ტელ. 599123456, synth@example.com, 599123456"})
    assert T.scrub(masked) == masked
    # Duet QA: 5-ით დაწყებული წერტილოვანი საკადასტრო კოდი ტელეფონად არ ითვლება
    assert T.scrub({"message": "ნაკვეთი 512.34.56.78.001"}) == {"message": "ნაკვეთი 512.34.56.78.001"}


def test_cut_to_limit_never_leaves_a_personal_number_open_and_stays_idempotent():
    # 13-ნიშნა (არა პ/ნ) რიცხვი ლიმიტზე ჭრით 11-ნიშნა ხდება — ისიც უნდა დაინიღბოს (Duet QA)
    t = T.scrub({"message": "ა" * 1488 + " 0100101234567"})
    assert t["message"].endswith(T.PID_MASK) and "01001012345" not in t["message"]
    assert len(t["message"]) <= 1500 and T.scrub(t) == t
    assert T.scrub({"message": "   "}) is None and T.scrub("text") is None and T.scrub(None) is None


# ── 2. მიღება: სქემა, შენახვამდე გაწმენდა, idempotency, ძველი payload ───────────────────────────────────────
def test_received_text_is_scrubbed_before_storage_and_resend_is_idempotent(db, people, item):
    sent_case(db, item)
    _, token = issue_token(db, "synthetic-text")
    leak = with_text(finding("GIS_OVERLAP", "warn", "SYNTHOFFB", "QC-03"), message="მესაკუთრე 01001012345")
    p = text_payload(item.protocol_number, extra=[leak])
    assert post(copy.deepcopy(p), token).status_code in (200, 201)
    stored = db.get(PreqcValidation, p["validation_id"]).payload["findings"]
    assert stored[0]["text"]["message"] == TRUST_MSG                                      # საკადასტრო კოდი — უცვლელი
    assert stored[2]["text"] == {"message": "მესაკუთრე " + T.PID_MASK}                    # ტექსტი რჩება, ნომერი — არა
    assert "01001012345" not in str(stored)                                               # პირადი ნომერი — არსად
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
    assert TRUST_MSG in detail                                                             # საკადასტრო კოდიც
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
    assert "01.18.04.001.002" in page                                                      # საკადასტრო კოდი — სრულად
    assert "<script>alert(1)</script>" not in page and '<img src=x onerror="alert(1)">' not in page
    assert "SYNTHHIDDENMESSAGE" not in page and "SYNTHHIDDENLOCATION" not in page
