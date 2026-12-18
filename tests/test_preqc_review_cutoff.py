# -*- coding: utf-8 -*-
"""Pre-QC REVIEW — საწყისი რიგის ერთჯერადი არქივი (cutoff): pending → archived, არაფერი იშლება, საველე ხედი უცვლელია,
archived-ს approve/reject ვერ ააქტიურებს, ახალი შემოწმებები (და ნებისმიერი v7) რიგში ხვდება. მხოლოდ გამოგონილი მონაცემი."""
import copy
import datetime as dt

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, PreqcValidation, Setting
from app.services import preqc_review as R
from test_preqc_access import login
from test_preqc_review import SAME, approve, payload, receive, reject

pytestmark = pytest.mark.usefixtures("preqc_case_refs", "preqc_kept_history")
OLD = "2026-11-03T10:15:00+04:00"            # v6, REVIEW-მდე
PENDING_IN_SAMPLE = 3                        # DOC_001, GIS_OVERLAP, SYNTH_NEW_RULE (EVD_QUALITY — disabled, GIS_GAP — trusted)


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def iso(t):
    return t.replace(microsecond=0).isoformat() + "Z"


def versioned(protocol, n, checked_at, ruleset):
    p = payload(protocol, n=n, checked_at=checked_at)
    p["source"]["ruleset_version"] = ruleset
    return p


def counts(db):
    db.expire_all()
    d = R.suspicious(db)
    return dict(d["counts"], archived=d["archived"])


def set_cutoff(people):
    with login(people["admin"], D.ADMIN) as c:
        return c.post("/admin/preqc-suspicious/cutoff", headers=SAME, follow_redirects=False)


def cutoff_rows(db):
    return db.scalars(select(AuditLog).where(AuditLog.action == R.CUTOFF_ACTION)).all()


@pytest.fixture
def old(db, people, item):
    from test_preqc_ingest import sent_case
    sent_case(db, item)
    vid, = receive(db, versioned(item.protocol_number, 1, OLD, 6))
    return vid


def test_cutoff_archives_existing_pending_without_touching_data(db, people, item, old):
    before_payload = copy.deepcopy(db.get(PreqcValidation, old).payload)
    audit_before = db.scalars(select(AuditLog.id)).all()
    assert counts(db) == {"pending": PENDING_IN_SAMPLE, "approved": 0, "rejected": 0, "archived": 0}
    r = set_cutoff(people)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    assert counts(db) == {"pending": 0, "approved": 0, "rejected": 0, "archived": PENDING_IN_SAMPLE}
    v = db.get(PreqcValidation, old)
    assert v.payload == before_payload                                         # payload უცვლელია
    assert db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all() == []   # ყალბი გადაწყვეტილება არ ჩაწერილა
    new_audit = [a for a in db.scalars(select(AuditLog)).all() if a.id not in audit_before and a.action != "login"]
    assert [a.action for a in new_audit] == [R.CUTOFF_ACTION] and new_audit[0].detail["archived"] == PENDING_IN_SAMPLE
    st = db.get(Setting, R.CUTOFF_KEY).value
    assert st["archived"] == PENDING_IN_SAMPLE and st["by"] == people["admin"].id
    assert R._parse(st["before"]) >= v.checked_at
    with login(people["admin"], D.ADMIN) as c:
        page = c.get("/admin/preqc-suspicious?status=archived")
        assert page.status_code == 200 and "/approve" not in page.text and "ძველი რიგი დაარქივებულია" in page.text
        assert "ძველი რიგის დაარქივება" not in c.get("/admin/preqc-suspicious").text


def test_cutoff_is_set_once_and_never_moves(db, people, item, old):
    assert set_cutoff(people).status_code == 303
    first = dict(db.get(Setting, R.CUTOFF_KEY).value)
    receive(db, versioned(item.protocol_number, 2, iso(now() + dt.timedelta(hours=1)), 6))
    r = set_cutoff(people)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    db.expire_all()
    assert db.get(Setting, R.CUTOFF_KEY).value == first and len(cutoff_rows(db)) == 1
    with pytest.raises(ValueError):
        R.set_cutoff(db, people["admin"])                                      # სერვისის დონეზეც


@pytest.mark.parametrize("who,role", [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("mgr", D.FIELD_MANAGER),
                                      ("sv", D.SURVEYOR), ("coord", D.COORDINATOR)])
def test_only_admin_can_set_cutoff(db, people, item, old, who, role):
    with login(people[who], role) as c:
        assert c.post("/admin/preqc-suspicious/cutoff", headers=SAME, follow_redirects=False).status_code == 403
    assert db.get(Setting, R.CUTOFF_KEY) is None and cutoff_rows(db) == []


def test_cutoff_requires_same_origin(db, people, item, old):
    with login(people["admin"], D.ADMIN) as c:
        assert c.post("/admin/preqc-suspicious/cutoff", headers={"origin": "http://evil.example"},
                      follow_redirects=False).status_code == 403
    assert db.get(Setting, R.CUTOFF_KEY) is None


def test_archived_cannot_be_approved_or_rejected(db, people, item, old):
    set_cutoff(people)
    with login(people["admin"], D.ADMIN) as c:
        for r in (approve(c, old, 0, text="x"), reject(c, old, 2, reason="y"), approve(c, old, 0, status="archived")):
            assert r.status_code == 303 and "err=" in r.headers["location"]
    assert db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all() == []
    assert counts(db)["archived"] == PENDING_IN_SAMPLE


def test_field_view_is_identical_before_and_after_cutoff(db, people, item, old):
    def snapshot():
        out = {}
        for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
            with login(people[who], role) as c:
                out[who] = (c.get(f"/notes/preqc/{old}").json(), c.get(f"/preqc/validator/{item.id}").status_code)
        row = db.get(PreqcValidation, old)
        out["issue_hidden"] = R.issue_hidden(db, row)
        out["field"] = R.field_payload(row.payload, old, row.checked_at, R.rules(db), R.decisions(db, [old]), R.cutoff(db))
        return out
    db.expire_all()
    before = snapshot()
    set_cutoff(people)
    db.expire_all()
    after = snapshot()
    assert after == before
    note = after["sv"][0]                                     # archived: blocking/status/counts არ ერევა, ქულა არ ჩანს
    assert note["score"] is None and note["status"] is None and note["counts"] == {"fail": 0, "warn": 1, "unknown": 0}
    assert after["field"]["result"]["blocking"] is False


def test_decisions_made_before_cutoff_stay(db, people, item, old):
    with login(people["admin"], D.ADMIN) as c:
        assert "ok=" in approve(c, old, 0, text="დადასტურებული ტექსტი").headers["location"]
        assert "ok=" in reject(c, old, 2, reason="ცრუ").headers["location"]
    set_cutoff(people)
    assert counts(db) == {"pending": 0, "approved": 1, "rejected": 1, "archived": 1}
    assert db.get(Setting, R.CUTOFF_KEY).value["archived"] == 1


def test_new_checks_after_cutoff_enter_the_queue_and_are_decidable(db, people, item, old):
    set_cutoff(people)
    later = iso(now() + dt.timedelta(minutes=5))
    v7, = receive(db, versioned(item.protocol_number, 7, later, 7))
    assert counts(db) == {"pending": PENDING_IN_SAMPLE, "approved": 0, "rejected": 0, "archived": PENDING_IN_SAMPLE}
    rows = R.suspicious(db)["rows"]
    assert {r["validation_id"] for r in rows} == {v7}
    with login(people["admin"], D.ADMIN) as c:
        assert "ok=" in approve(c, v7, 0, text="შესწორებული ტექსტი").headers["location"]      # edit + approve
        assert "ok=" in reject(c, v7, 2, reason="ცრუ").headers["location"]
    assert counts(db) == {"pending": 1, "approved": 1, "rejected": 1, "archived": PENDING_IN_SAMPLE}
    with login(people["sv"], D.SURVEYOR) as c:
        assert "შესწორებული ტექსტი" in c.get(f"/preqc/received/{v7}").text


@pytest.mark.parametrize("checked,ruleset,state", [
    # 2026-11-16: OLD-ზე (03.11) ადრე შემოწმებული, გვიან ატვირთული — ჩანაცვლებულია: ინახება, მაგრამ აქტიურ რიგში აღარ არის
    ("2026-11-01T09:00:00+04:00", 7, "superseded"),
    ("2026-11-02T09:00:00+04:00", 8, "superseded"),
    ("2026-11-02T09:00:00+04:00", 6, "archived"),     # ძველი v6 შემოწმება, ზღვრის შემდეგ ატვირთული → ისტორია
    ("2026-11-02T09:00:00+04:00", None, "archived"),  # ruleset უცნობია → ძველად ითვლება
    ("FUTURE", 6, "pending"),                         # ახალი შემოწმება (თუნდაც v6) ზღვრის შემდეგ → რიგში
])
def test_late_upload_and_wrong_clock(db, people, item, old, checked, ruleset, state):
    set_cutoff(people)
    if checked == "FUTURE":
        checked = iso(now() + dt.timedelta(minutes=5))
    receive(db, versioned(item.protocol_number, 9, checked, ruleset))
    c = counts(db)
    if state == "superseded":
        assert c["pending"] == 0 and c["archived"] == PENDING_IN_SAMPLE                 # მხოლოდ OLD-ის არქივი
        assert db.get(PreqcValidation, versioned(item.protocol_number, 9, checked, ruleset)["validation_id"])
        return
    assert c[state] == (2 if state == "archived" else 1) * PENDING_IN_SAMPLE
    assert c["pending" if state == "archived" else "archived"] == (0 if state == "archived" else PENDING_IN_SAMPLE)


def test_cutoff_covers_a_future_dated_old_validation(db, people, item, old):
    receive(db, versioned(item.protocol_number, 3, "2030-01-01T00:00:00Z", 6))      # v6 მომავალი თარიღით, უკვე მიღებული
    set_cutoff(people)
    assert counts(db)["pending"] == 0 and counts(db)["archived"] == 2 * PENDING_IN_SAMPLE


def test_removing_the_setting_restores_pending(db, people, item, old):
    set_cutoff(people)
    db.delete(db.get(Setting, R.CUTOFF_KEY))
    db.commit()
    assert counts(db) == {"pending": PENDING_IN_SAMPLE, "approved": 0, "rejected": 0, "archived": 0}


def test_preview_counts_only_what_will_be_archived(db, people, item, old):
    receive(db, versioned(item.protocol_number, 4, "2026-11-04T09:00:00+04:00", 7))   # v7 უკვე რიგშია — არ დაარქივდება
    assert R.cutoff_preview(db) == PENDING_IN_SAMPLE
    with login(people["admin"], D.ADMIN) as c:
        assert f"დაარქივდება {PENDING_IN_SAMPLE} განსახილველი" in c.get("/admin/preqc-suspicious").text
    assert set_cutoff(people).status_code == 303
    assert counts(db) == {"pending": PENDING_IN_SAMPLE, "approved": 0, "rejected": 0, "archived": PENDING_IN_SAMPLE}
    assert db.get(Setting, R.CUTOFF_KEY).value["archived"] == PENDING_IN_SAMPLE
