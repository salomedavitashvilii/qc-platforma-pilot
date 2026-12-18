# -*- coding: utf-8 -*-
"""Pre-QC „საეჭვო ხარვეზები“ (REVIEW): საველე ხედის სერვერული ფილტრი, Admin-ის approve/reject, ისტორია, version,
ხელახალი ვალიდაცია, ძველი შედეგები, სტატუსი/ქულა/სტატისტიკა, რუკა, შენიშვნები, view-as. მხოლოდ გამოგონილი მონაცემი."""
import copy
import datetime as dt
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import AuditLog, PreqcValidation
from app.security import Ctx
from app.services import preqc_review as R, preqc_stats
from app.services.preqc_ingest import ENDPOINT, issue_token
from test_preqc_access import login
from test_preqc_ingest import sent_case

pytestmark = pytest.mark.usefixtures("preqc_case_refs")
SAME = {"origin": "http://testserver"}
BASE = json.loads((Path(__file__).parent / "preqc-example.json").read_text(encoding="utf-8"))

# official_title — უნიკალური ნიშნები გაჟონვის საძიებლად (გამოგონილი)
HIDDEN_A = "SYNTHREVIEWHIDDENAAA"      # DOC_001 FAIL critical — REVIEW
HIDDEN_B = "SYNTHREVIEWHIDDENBBB"      # GIS_OVERLAP WARN — REVIEW
HIDDEN_C = "SYNTHREVIEWHIDDENCCC"      # უცნობი წესი FAIL critical — ნაგულისხმევად REVIEW
HIDDEN_D = "SYNTHREVIEWHIDDENDDD"      # EVD_QUALITY FAIL — DISABLED
SHOWN = "SYNTHREVIEWSHOWNTRUST"        # GIS_GAP WARN — TRUSTED
HIDDEN = (HIDDEN_A, HIDDEN_B, HIDDEN_C, HIDDEN_D)


def finding(code, sev, title, official, critical=False):
    return {"code": code, "severity": sev, "critical": critical, "advisory": False,
            "official_code": official, "official_title": title}


def payload(protocol, n=1, checked_at="2026-11-03T10:15:00+04:00", findings=None):
    p = copy.deepcopy(BASE)
    p["validation_id"] = "pqv1-" + format(n, "040x")
    p["protocol"]["protocol_number"] = protocol
    p["checked_at"] = checked_at
    p["findings"] = findings if findings is not None else [
        finding("DOC_001", "fail", HIDDEN_A, "QA-01", critical=True),
        finding("GIS_GAP", "warn", SHOWN, "QB-02"),
        finding("GIS_OVERLAP", "warn", HIDDEN_B, "QC-03"),
        finding("SYNTH_NEW_RULE", "fail", HIDDEN_C, "QD-04", critical=True),
        finding("EVD_QUALITY", "fail", HIDDEN_D, "QE-05"),
        finding("NOTE_001", "pass", None, None),
    ]
    p["result"] = {"status": "fail", "score": 40, "blocking": True,
                   "counts": {s: sum(f["severity"] == s for f in p["findings"]) for s in ("fail", "warn", "unknown")}}
    p["gis"] = {"status": "checked", "fail_codes": [], "warn_codes": ["GIS_GAP", "GIS_OVERLAP"], "unknown_codes": []}
    return p


def receive(db, *payloads):
    _, token = issue_token(db, "synthetic-review")
    with TestClient(app) as machine:
        for p in payloads:
            r = machine.post(ENDPOINT, json=p, headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})
            assert r.status_code in (200, 201), r.text
    return [p["validation_id"] for p in payloads]


@pytest.fixture
def case(db, people, item):
    sent_case(db, item)
    vid, = receive(db, payload(item.protocol_number))
    return vid


def field_pages(c, item, vid):
    return {path: c.get(path) for path in ("/preqc", f"/preqc/validator/{item.id}", f"/preqc/received/{vid}",
                                           "/preqc/stats", "/notes/preqc", f"/notes/preqc/{vid}")}


def view_as(admin_client, user, role):
    r = admin_client.post("/view-as/start", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return admin_client


def approve(c, vid, index, version=0, text="", status="pending"):
    return c.post(f"/admin/preqc-suspicious/{vid}.{index}/approve", data={"version": version, "text": text, "status": status},
                  headers=SAME, follow_redirects=False)


def reject(c, vid, index, version=0, reason="", status="pending"):
    return c.post(f"/admin/preqc-suspicious/{vid}.{index}/reject", data={"version": version, "reason": reason, "status": status},
                  headers=SAME, follow_redirects=False)


def original(db, vid, index):
    return R._original(db.get(PreqcValidation, vid).payload["findings"][index])[0]


# ── 1. საველე ხედი: დამალული ხარვეზი არსად ჩანს ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("view_as", D.SURVEYOR)])
def test_pending_disabled_and_unknown_rules_never_reach_field_roles(db, people, item, case, who, role):
    c = view_as(login(people["admin"], D.ADMIN), people["sv"], role) if who == "view_as" else login(people[who], role)
    pages = field_pages(c, item, case)
    for path, r in pages.items():
        assert r.status_code == 200, path
        for marker in HIDDEN + ("QA-01", "QC-03", "QD-04", "QE-05", "SYNTH_NEW_RULE"):
            assert marker not in r.text, (path, marker)
    detail = pages[f"/preqc/validator/{item.id}"].text
    assert SHOWN in detail and "QB-02" in detail                          # TRUSTED შედეგი ჩვეულებრივ ჩანს
    assert "40/100" not in detail and "ქულა დაზუსტდება" in detail          # ქულა დამალული ხარვეზებს შეიცავს
    assert "pq-block" not in detail                                       # blocking მხოლოდ დამალული FAIL-იდან იყო
    note = pages[f"/notes/preqc/{case}"].json()
    assert [x["code"] for x in note["rules"]] == ["GIS_GAP", "NOTE_001"]
    assert note["score"] is None and note["counts"] == {"fail": 0, "warn": 1, "unknown": 0} and note["status"] is None


def test_admin_sees_the_original_payload_unchanged(db, people, item, case):
    before = copy.deepcopy(db.get(PreqcValidation, case).payload)
    with login(people["admin"], D.ADMIN) as c:
        html = c.get(f"/preqc/received/{case}").text
        assert all(m in html for m in (HIDDEN_A, HIDDEN_B, HIDDEN_C, SHOWN)) and "40/100" in html
        assert approve(c, case, 0, text="შესწორებული ტექსტი").status_code == 303
        assert reject(c, case, 2).status_code == 303
    db.expire_all()
    assert db.get(PreqcValidation, case).payload == before                 # payload არასოდეს იცვლება


def test_field_stats_count_only_visible_status(db, people, item, case):
    st = preqc_stats.compute(db, Ctx(people["sv"], D.SURVEYOR), {})
    assert st["checks"] == 1 and st["by_status"]["fail"] == 0              # შენახული fail დამალული FAIL-ებიდანაა
    admin = preqc_stats.compute(db, Ctx(people["admin"], D.ADMIN), {})
    assert admin["by_status"]["fail"] == 1


# ── 2. approve / reject / ტექსტი / ისტორია / version ────────────────────────────────────────────────────────
def test_approve_publishes_one_finding_with_edited_text_and_history(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        r = approve(c, case, 0, text="გთხოვთ, <b>ატვირთოთ</b> პირადობის ფოტო")
        assert r.status_code == 303 and "ok=" in r.headers["location"] and "status=pending" in r.headers["location"]
    with login(people["sv"], D.SURVEYOR) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert HIDDEN_A in html and "QA-01" in html                            # დადასტურებული ხარვეზი ჩანს
    assert "გთხოვთ, &lt;b&gt;ატვირთოთ&lt;/b&gt; პირადობის ფოტო" in html and "<b>ატვირთოთ</b>" not in html
    assert HIDDEN_B not in html and HIDDEN_C not in html                   # დანარჩენი ისევ დამალულია
    assert "pq-block" in html                                              # ხილული კრიტიკული FAIL → blocking
    v = R.for_ctx(db, Ctx(people["sv"], D.SURVEYOR), [db.get(PreqcValidation, case)])[0]
    assert v.payload["result"] == {"status": "fail", "score": None, "blocking": True,
                                   "counts": {"fail": 1, "warn": 1, "unknown": 0}}
    rows = R.suspicious(db, "approved")["rows"]
    assert len(rows) == 1 and rows[0]["final_text"].startswith("გთხოვთ") and rows[0]["original_text"] == original(db, case, 0)
    assert [h["action"] for h in rows[0]["history"]] == ["created", "edited", "approved"]
    assert rows[0]["decided_by"] == people["admin"].full_name
    log = db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all()
    assert len(log) == 1 and log[0].actor_id == people["admin"].id and log[0].detail["op"] == "approve"


def test_approve_with_unchanged_text_stores_no_edit(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        assert approve(c, case, 2, text=original(db, case, 2)).status_code == 303
    row, = R.suspicious(db, "approved")["rows"]
    assert row["edited_text"] is None and [h["action"] for h in row["history"]] == ["created", "approved"]
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, case))
    from app.services import preqc_present
    shown = preqc_present.present(case, v.payload)["items"]
    assert [x["review_text"] for x in shown if x["code"] == "GIS_OVERLAP"] == [None]


def test_reject_keeps_finding_hidden_and_does_not_block_others(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        assert reject(c, case, 0, reason="ცრუ ხარვეზი").status_code == 303
        assert approve(c, case, 2, text="ზედდება მეზობელთან").status_code == 303     # იმავე ოქმის სხვა ხარვეზი
    with login(people["sv"], D.SURVEYOR) as c:
        html = c.get(f"/preqc/validator/{item.id}").text
    assert HIDDEN_A not in html and HIDDEN_B in html and "ზედდება მეზობელთან" in html
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, case))
    assert v.payload["result"]["blocking"] is False and v.payload["result"]["counts"] == {"fail": 0, "warn": 2, "unknown": 0}
    rej, = R.suspicious(db, "rejected")["rows"]
    assert rej["reason"] == "ცრუ ხარვეზი" and [h["action"] for h in rej["history"]] == ["created", "rejected"]
    assert R.suspicious(db, "pending")["counts"] == {"pending": 1, "approved": 1, "rejected": 1}


def test_repeat_and_stale_version_change_nothing(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        assert "ok=" in approve(c, case, 0, text="ერთი").headers["location"]
        again = approve(c, case, 0, text="ორი")                                  # ორმაგი დაჭერა (იგივე version=0)
        assert again.status_code == 303 and "err=" in again.headers["location"]
        assert "err=" in reject(c, case, 0, version=1).headers["location"]        # უკვე გადაწყვეტილია
        assert "err=" in approve(c, case, 2, version=99, text="x").headers["location"]   # მოძველებული version
        assert "err=" in approve(c, case, 2, text="   ").headers["location"]     # ცარიელი ტექსტი
        assert "err=" in approve(c, case, 2, text="x" * (R.TEXT_MAX + 1)).headers["location"]
        assert approve(c, case, 99, text="x").status_code == 404
        assert approve(c, "pqv1-" + "f" * 40, 0, text="x").status_code == 404
        assert c.post(f"/admin/preqc-suspicious/{case}.4/approve", data={"version": 0, "text": "x"}, headers=SAME,
                      follow_redirects=False).headers["location"].count("err=") == 1   # DISABLED — არ დადასტურდება
    assert len(db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all()) == 1


def test_concurrent_duplicate_is_rolled_back(db, people, item, case):
    """იგივე version-ით მეორე ჩანაწერი (ორი ერთდროული მოთხოვნა) — მეორე უქმდება."""
    from app.security import audit
    audit(db, people["admin"], R.ACTION, R.ENTITY, 0,
          {"vid": case, "index": 0, "code": "DOC_001", "op": "approve", "text": None, "reason": None, "rev": 0})
    db.commit()
    with pytest.raises(ValueError):
        R.decide(db, people["admin"], f"{case}.0", "reject", 0)


@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR),
                                      ("qcm", D.QC_MANAGER), ("view_as", D.SURVEYOR)])
def test_non_admin_cannot_read_or_decide(db, people, item, case, who, role):
    c = view_as(login(people["admin"], D.ADMIN), people["sv"], role) if who == "view_as" else login(people[who], role)
    assert c.get("/admin/preqc-suspicious").status_code in (403, 303)
    assert c.get("/admin/preqc-rules.json").status_code in (403, 303)
    assert approve(c, case, 0, text="x").status_code in (403, 303)
    assert reject(c, case, 0).status_code in (403, 303)
    assert c.post("/admin/preqc-rules/DOC_001", data={"tier": "trusted", "expected": "review"}, headers=SAME,
                  follow_redirects=False).status_code in (403, 303)
    assert db.scalars(select(AuditLog).where(AuditLog.action.in_((R.ACTION, R.RULE_ACTION)))).all() == []


def test_cross_origin_post_is_refused(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        r = c.post(f"/admin/preqc-suspicious/{case}.0/approve", data={"version": 0, "text": "x"},
                   headers={"origin": "http://evil.example.com"}, follow_redirects=False)
    assert r.status_code == 403 and db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all() == []


# ── 3. ხელახალი ვალიდაცია / ძველი შედეგები / წესის დონე ────────────────────────────────────────────────────
@pytest.mark.usefixtures("preqc_kept_history")
def test_revalidation_needs_a_new_review(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        assert approve(c, case, 0, text="დადასტურებული").status_code == 303
    newer, = receive(db, payload(item.protocol_number, n=2, checked_at="2026-11-04T10:15:00+04:00"))
    ctx = Ctx(people["sv"], D.SURVEYOR)
    new = R.one_for_ctx(db, ctx, db.get(PreqcValidation, newer))
    old = R.one_for_ctx(db, ctx, db.get(PreqcValidation, case))
    assert "DOC_001" not in [f["code"] for f in new.payload["findings"]]  # ახალ შედეგზე დამტკიცება არ გადავიდა
    assert "DOC_001" in [f["code"] for f in old.payload["findings"]]
    pending = {r["id"] for r in R.suspicious(db, "pending")["rows"]}
    assert f"{newer}.0" in pending and f"{case}.0" not in pending
    same, = receive(db, payload(item.protocol_number))                     # იგივე შიგთავსი → იგივე id, გადაწყვეტილება რჩება
    assert same == case and R.suspicious(db, "approved")["total"] == 1


def test_promoting_a_rule_does_not_publish_historical_results(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        r = c.post("/admin/preqc-rules/DOC_001", data={"tier": "trusted", "expected": "review"}, headers=SAME)
        assert r.status_code == 200 and r.json()["tier"] == "trusted"
        assert c.post("/admin/preqc-rules/DOC_001", data={"tier": "disabled", "expected": "review"},
                      headers=SAME).status_code == 409                       # მოძველებული expected
        assert {x["code"]: x["tier"] for x in c.get("/admin/preqc-rules.json").json()["rules"]}["DOC_001"] == "trusted"
    ctx = Ctx(people["sv"], D.SURVEYOR)
    old = R.one_for_ctx(db, ctx, db.get(PreqcValidation, case))
    assert "DOC_001" not in [f["code"] for f in old.payload["findings"]]  # ძველი შედეგი დამალული რჩება
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat(timespec="seconds")
    newer, = receive(db, payload(item.protocol_number, n=3, checked_at=future))
    new = R.one_for_ctx(db, ctx, db.get(PreqcValidation, newer))
    assert "DOC_001" in [f["code"] for f in new.payload["findings"]]      # ახალ ვალიდაციაზე ავტომატურად
    assert db.scalars(select(AuditLog).where(AuditLog.action == R.RULE_ACTION)).one().detail == \
        {"code": "DOC_001", "from": "review", "to": "trusted"}


def test_demoting_a_rule_hides_it_immediately(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        assert c.post("/admin/preqc-rules/GIS_GAP", data={"tier": "review", "expected": "trusted"}, headers=SAME).status_code == 200
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, case))
    assert "GIS_GAP" not in [f["code"] for f in v.payload["findings"]]


def test_nothing_hidden_keeps_the_validator_result(db, people, item):
    sent_case(db, item)
    clean = [finding("GIS_GAP", "warn", SHOWN, "QB-02"), finding("NOTE_001", "pass", None, None)]
    vid, = receive(db, payload(item.protocol_number, n=5, findings=clean))
    stored = db.get(PreqcValidation, vid).payload["result"]
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, vid))
    assert v.payload["result"] == stored and stored["score"] == 40          # დამალული არაფერია → Validator-ის შედეგი


def test_critical_unknown_is_never_shown_and_gives_no_review_status(db, people, item):
    # 2026-11-16 (სალომე): UNKNOWN ველზე არასოდეს ჩანს — ადრე კრიტიკული UNKNOWN ამზომველს „review“ სტატუსს აძლევდა
    sent_case(db, item)
    f = [finding("GIS_TOPO", "unknown", SHOWN, "QB-02", critical=True), finding("DOC_001", "fail", HIDDEN_A, "QA-01", True)]
    vid, = receive(db, payload(item.protocol_number, n=6, findings=f))
    v = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, vid))
    assert v.payload["result"]["status"] is None and v.payload["result"]["score"] is None
    assert v.payload["findings"] == [] and v.payload["result"]["counts"]["unknown"] == 0


def test_map_hidden_from_field_roles_while_an_issue_is_hidden(db, people, item, case, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "PREQC_MAP", True)
    with login(people["sv"], D.SURVEYOR) as c:
        assert c.get(f"/preqc/received/{case}/map.json").status_code == 404


def test_existing_sender_payload_is_still_accepted(db, people, item):
    vid, = receive(db, copy.deepcopy(BASE))                               # Desktop-ის არსებული ფორმატი, ცვლილების გარეშე
    assert db.get(PreqcValidation, vid) is not None


# ── 4. ინტეგრაცია UI-სთან (admin/preqc_suspicious.html) ─────────────────────────────────────────────────────
def test_admin_page_renders_real_rows_and_flows(db, people, item, case):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/admin/preqc-suspicious").text
        assert 'href="/admin/preqc-suspicious"' in html                     # Admin-ის ჩანართი
        for i in (0, 2, 3):                                                  # pending: DOC_001, GIS_OVERLAP, უცნობი წესი
            assert f'action="/admin/preqc-suspicious/{case}.{i}/approve"' in html
        assert f"{case}.1/" not in html and f"{case}.4/" not in html and f"{case}.5/" not in html   # trusted / disabled / pass
        assert 'name="version" value="0"' in html and "data-once" in html
        r = approve(c, case, 0, text="შესწორებული")
        follow = c.get(r.headers["location"]).text
        assert "ხარვეზი დადასტურდა" in follow
        approved = c.get("/admin/preqc-suspicious?status=approved").text
        assert "შესწორებული" in approved and "გადაწყვეტილების ისტორია (3)" in approved and "/approve" not in approved
        assert ">განსახილველი <span class=\"cnt\">2</span>" in c.get("/admin/preqc-suspicious").text


def test_two_parallel_sessions_store_exactly_one_decision(db, people, item, case, monkeypatch):
    """ორი ცალკე კავშირი ერთდროულად (ორი ადმინი / ორმაგი დაჭერა): ორივე pending-ს კითხულობს — ინახება ზუსტად ერთი.
    PostgreSQL-ზე მეორე FOR UPDATE-ზე ელოდება; SQLite-ზე ჩაწერის რიგი + შემოწმება."""
    import threading
    from app.db import SessionLocal
    real_audit, gate = R.audit, threading.Barrier(2)

    def slow_audit(*a, **kw):
        try:
            gate.wait(timeout=2)            # ორივე ერთად მივიდეს ჩაწერამდე, თუ ჩაკეტვა ამას არ უშლის ხელს
        except threading.BrokenBarrierError:
            pass
        return real_audit(*a, **kw)
    monkeypatch.setattr(R, "audit", slow_audit)
    results = []

    def run(op):
        with SessionLocal() as s:
            try:
                results.append(R.decide(s, s.get(type(people["admin"]), people["admin"].id), f"{case}.0", op, 0,
                                        text="ტექსტი"))
            except ValueError as e:
                results.append(e)
    threads = [threading.Thread(target=run, args=(op,)) for op in ("approve", "reject")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(results) == 2 and sum(isinstance(r, ValueError) for r in results) == 1
    db.expire_all()
    assert len(db.scalars(select(AuditLog).where(AuditLog.action == R.ACTION)).all()) == 1


def test_decisions_survive_a_restart(db, people, item, case):
    """გადაწყვეტილება მეხსიერებაში არ ინახება: ახალი კავშირი (სერვერის გადატვირთვა) იგივეს ხედავს."""
    from app.db import SessionLocal, engine
    R.decide(db, people["admin"], f"{case}.0", "approve", 0, text="შესწორებული ტექსტი")
    db.close()
    engine.dispose()
    with SessionLocal() as s:
        rows = R.suspicious(s, "approved")["rows"]
        assert [(r["id"], r["edited_text"]) for r in rows] == [(f"{case}.0", "შესწორებული ტექსტი")]
        sv = R.one_for_ctx(s, Ctx(s.get(type(people["sv"]), people["sv"].id), D.SURVEYOR),
                           s.get(PreqcValidation, case))
        assert any(f.get("_text") == "შესწორებული ტექსტი" for f in sv.payload["findings"])


def test_baseline_follows_desktop_v7_where_both_agree(db):
    """შეუთანხმებელი წესი — review: GIS_PROTO_* (Desktop: REVIEW), TAG_001 (Desktop: TRUSTED, აუდიტი: გათიშული);
    Desktop v7-ის REVIEW კოდები Admin-ის რიგში ჩანს (აღარ არის disabled)."""
    table = R.rules(db)
    for code in ("GIS_PROTO_PARCEL", "GIS_PROTO_BLD", "TAG_001", "SIG_001", "SIGN_BEFORE_TAG", "PHOTO_DATE",
                 "GIS_AREA_MATCH", "SLR_001", "GIS_REMEASURE_SAME_PERSON"):
        assert R.rule_of(table, code)["tier"] == R.REVIEW, code
    for code in ("NOTE_001", "GIS_GAP", "GIS_TOPO", "DOC_002", "REG_PURPOSE"):
        assert R.rule_of(table, code)["tier"] == R.TRUSTED, code
    for code in ("REPORT_FIELD", "REPORT_FIELD_OK", "GIS_WINDBREAK", "REPORT_CTRL_INFO"):
        assert R.rule_of(table, code)["tier"] == R.DISABLED, code


def test_promotion_does_not_publish_an_already_received_future_dated_validation(db, people, item):
    sent_case(db, item)
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=20)).isoformat()
    vid, = receive(db, payload(item.protocol_number, n=9, checked_at=future))
    R.set_rule(db, people["admin"], "DOC_001", R.TRUSTED, R.REVIEW)
    sv = R.one_for_ctx(db, Ctx(people["sv"], D.SURVEYOR), db.get(PreqcValidation, vid))
    assert "DOC_001" not in {f["code"] for f in sv.payload["findings"]}
    assert ("DOC_001" in {r["code"] for r in R.suspicious(db, "pending")["rows"] if r["validation_id"] == vid})


def test_note_rule_codes_follow_the_current_field_view(db, people, item, case):
    """შენიშვნაში მითითებული წესი, რომელიც მოგვიანებით დაიმალა (წესი გაითიშა), შენიშვნების სიაში აღარ ჩანს."""
    from app.services import feedback
    R.decide(db, people["admin"], f"{case}.0", "approve", 0, text="ტექსტი")
    sv = Ctx(people["sv"], D.SURVEYOR)
    feedback.create(db, sv, "preqc", "bug", "სინთეტიკური შენიშვნა", validation_id=case, rules=["DOC_001"])
    db.commit()
    assert feedback.listing(db, sv, {})[0]["rules"] == ["DOC_001"]
    R.set_rule(db, people["admin"], "DOC_001", R.DISABLED, R.REVIEW)
    assert feedback.listing(db, sv, {})[0]["rules"] == []
    assert feedback.listing(db, Ctx(people["admin"], D.ADMIN), {})[0]["rules"] == ["DOC_001"]
