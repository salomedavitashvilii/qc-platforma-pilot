# -*- coding: utf-8 -*-
"""Pre-QC: თითო ოქმზე ერთი შედეგი — უახლესი შემოწმების დრო (checked_at), ტოლობისას უდიდესი validation_id.
2026-12-16-დან ახალი ძველს შლის, დაგვიანებული ძველი აღარ ინახება (409). `preqc_kept_history` — მანამდე მიღებული ისტორია.
მხოლოდ გამოგონილი მონაცემი."""
import copy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import domain as D
from app.main import app
from app.models import AuditLog, PreqcValidation
from app.security import Ctx
from app.services import preqc_ingest as I, preqc_review as R, preqc_stats
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import sent_case
from test_preqc_review import approve, finding, original, payload

pytestmark = pytest.mark.usefixtures("preqc_case_refs")
T1, T2, T3 = "2026-11-16T09:00:00+04:00", "2026-11-16T10:00:00+04:00", "2026-11-16T11:00:00+04:00"


def gaps(n, tag):
    """n ცალი TRUSTED ხარვეზი (GIS_GAP WARN) — ამზომველს უჩანს; tag — ვალიდაციის საძიებო ნიშანი."""
    return [finding("GIS_GAP", "warn", f"SYNTHLATEST{tag}{k}", "QB-02") for k in range(n)]


def check(protocol, n, at, k, score, tag):
    p = payload(protocol, n=n, checked_at=at, findings=gaps(k, tag) or [finding("NOTE_001", "pass", None, None)])
    p["result"] = {"status": "warn" if k else "pass", "score": score, "blocking": False,
                   "counts": {"fail": 0, "warn": k, "unknown": 0}}
    p["gis"] = {"status": "checked", "fail_codes": [], "warn_codes": ["GIS_GAP"] if k else [], "unknown_codes": []}
    return p


def send(db, *ps):
    _, token = issue_token(db, "synthetic-latest")
    with TestClient(app) as m:
        return [m.post(ENDPOINT, json=copy.deepcopy(p), headers={"Authorization": "Bearer " + token,
                                                                 "Idempotency-Key": p["validation_id"]}).status_code for p in ps]


def current(db, protocol):
    return db.scalars(select(PreqcValidation.validation_id).where(
        I.payload_protocol() == protocol, I.current_only())).all()


@pytest.fixture
def three(db, people, item, preqc_kept_history):
    """6182550-ის მსგავსი: სამი შემოწმება — 4, 2, 0 ხარვეზი."""
    sent_case(db, item)
    ps = [check(item.protocol_number, 31, T1, 4, 41, "A"), check(item.protocol_number, 32, T2, 2, 72, "B"),
          check(item.protocol_number, 33, T3, 0, 100, "C")]
    assert send(db, *ps) == [201, 201, 201]
    return ps


def test_three_checks_only_the_last_is_current_everywhere(db, people, item, three):
    assert current(db, item.protocol_number) == [three[2]["validation_id"]]
    assert db.scalar(select(func.count()).select_from(PreqcValidation)) == 3               # ისტორია არ იშლება
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        lst = c.get("/preqc").text.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]
        assert "100/100" in lst and "72/100" not in lst and "41/100" not in lst, who
        assert "SYNTHLATESTA" not in lst and "SYNTHLATESTB" not in lst, who
        top = c.get(f"/preqc/validator/{item.id}").text
        assert top.index("100/100") < top.index("72/100"), who                           # მიმდინარე ზემოთ, დანარჩენი — ისტორია
        s = preqc_stats.compute(db, Ctx(people[who], role), {})
        assert s["checks"] == 1 and s["by_status"]["pass"] == 1 and s["by_status"]["warn"] == 0, who


def test_identical_resend_is_idempotent(db, people, item, three):
    assert send(db, three[2], three[1]) == [200, 200]
    assert db.scalar(select(func.count()).select_from(PreqcValidation)) == 3
    assert current(db, item.protocol_number) == [three[2]["validation_id"]]


def test_each_new_check_replaces_the_previous_one(db, people, item):
    sent_case(db, item)
    ps = [check(item.protocol_number, 31, T1, 4, 41, "A"), check(item.protocol_number, 32, T2, 2, 72, "B"),
          check(item.protocol_number, 33, T3, 0, 100, "C")]
    assert send(db, *ps) == [201, 201, 201]
    assert db.scalars(select(PreqcValidation.validation_id)).all() == [ps[2]["validation_id"]]
    page = login(people["sv"], D.SURVEYOR).get(f"/preqc/validator/{item.id}").text
    assert "100/100" in page and "72/100" not in page and "41/100" not in page


def test_late_older_payload_never_replaces_the_newer_result(db, people, item):
    sent_case(db, item)
    newer, older = check(item.protocol_number, 41, T3, 0, 100, "N"), check(item.protocol_number, 42, T1, 4, 41, "O")
    assert send(db, newer) == [201]
    assert send(db, older) == [409]                                                        # ბოლოს მოვიდა, მაგრამ ადრე შემოწმდა
    assert db.get(PreqcValidation, older["validation_id"]) is None
    assert current(db, item.protocol_number) == [newer["validation_id"]]
    lst = login(people["sv"], D.SURVEYOR).get("/preqc").text
    assert "100/100" in lst and "SYNTHLATESTO" not in lst.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]


@pytest.mark.parametrize("order,codes", [((0, 1), [201, 201]), ((1, 0), [201, 409])])
def test_same_check_time_tie_break_is_deterministic(db, people, item, order, codes):
    sent_case(db, item)
    ps = [check(item.protocol_number, 51, T2, 1, 90, "X"), check(item.protocol_number, 52, T2, 3, 60, "Y")]
    assert send(db, *(ps[k] for k in order)) == codes
    assert db.scalars(select(PreqcValidation.validation_id)).all() == [max(p["validation_id"] for p in ps)]


def test_old_review_decision_does_not_carry_to_the_new_check(db, people, item):
    sent_case(db, item)
    old = payload(item.protocol_number, n=61, checked_at=T1, findings=[finding("DOC_001", "fail", "SYNTHOLDDOC", "QA-01", critical=True)])
    new = payload(item.protocol_number, n=62, checked_at=T2, findings=[finding("DOC_001", "fail", "SYNTHNEWDOC", "QA-01", critical=True)])
    assert send(db, old) == [201]
    admin = login(people["admin"], D.ADMIN)
    assert approve(admin, old["validation_id"], 0, text=original(db, old["validation_id"], 0)).status_code == 303
    decided = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == R.ACTION))
    assert send(db, new) == [201]
    queue = R.suspicious(db, "pending")
    assert [r["validation_id"] for r in queue["rows"]] == [new["validation_id"]]          # ახალს — ახალი შეფასება
    assert "SYNTHNEWDOC" not in login(people["sv"], D.SURVEYOR).get(f"/preqc/validator/{item.id}").text
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == R.ACTION)) == decided   # ძველი — უცვლელი
    assert R.suspicious(db, "approved")["rows"] == []                                     # ჩანაცვლებული შედეგი სიაშიც აღარ არის


def test_newer_result_closed_to_the_role_never_lets_an_older_one_look_current(db, people, item, monkeypatch):
    sent_case(db, item)
    older = check(item.protocol_number, 71, T1, 4, 41, "V")
    newer = check(item.protocol_number, 72, T2, 0, 100, "H")
    assert send(db, older) == [201]
    real = I.preqc_identity.payload_refs
    monkeypatch.setattr(I.preqc_identity, "payload_refs", lambda proto: set())             # ახალს მფლობელი არ დაუდასტურდა
    assert send(db, newer) == [201]
    monkeypatch.setattr(I.preqc_identity, "payload_refs", real)
    c = login(people["sv"], D.SURVEYOR)
    lst = c.get("/preqc").text.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]
    assert "41/100" not in lst and "SYNTHLATESTV" not in lst                               # ძველი „მიმდინარედ“ არ ჩანს
    assert c.get(f"/preqc/validator/{item.id}").status_code == 404
    assert preqc_stats.compute(db, Ctx(people["sv"], D.SURVEYOR), {})["checks"] == 0
    assert "100/100" in login(people["admin"], D.ADMIN).get("/preqc").text
