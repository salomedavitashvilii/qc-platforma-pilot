# -*- coding: utf-8 -*-
"""ოქმის წაშლის მოთხოვნა / არქივირება (2026-11-17): უფლებები, მიზეზი, ერთი აქტიური მოთხოვნა, ატომური დამტკიცება,
მონაცემი და ისტორია რჩება, არქივი აქტიურ პლატფორმაში არსად ჩანს, ხელახალი იმპორტი იბლოკება. გამოგონილი მონაცემი."""
import datetime as dt
import io

import openpyxl
import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import AuditLog, ItemArchive, ItemDeleteRequest, QcEvent, QcItem, QcItemCode
from app.services import archive as A
from app.services import sporadic
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, _team, _xlsx, login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)


def _post(c, url, **data):
    return c.post(url, headers=ORIGIN, data=data, follow_redirects=False)


def _q(r):
    from urllib.parse import parse_qs, urlsplit
    loc = r.headers.get("location", "")
    return urlsplit(loc).path, parse_qs(urlsplit(loc).query)


def test_flag_off_everything_404(db, people):
    it = make_item(db, people)
    c = login(people["op"], D.QC_OPERATOR)
    assert _post(c, f"/items/{it.id}/delete-request", reason="x").status_code == 404
    assert login(people["qcm"], D.QC_MANAGER).get("/api/qc/delete-requests").status_code == 404


def test_request_reject_approve_and_audit(db, people, on):
    it = make_item(db, people, "8000001", "c1")
    it.draft_saved_at = dt.datetime.now()                               # შენახულიც — „გასავლელია“
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    op, qcm = login(people["op"], D.QC_OPERATOR), login(people["qcm"], D.QC_MANAGER)
    assert "err" in _q(_post(op, f"/items/{it.id}/delete-request", reason="  "))[1]          # მიზეზი სავალდებულოა
    assert _post(login(people["op2"], D.QC_OPERATOR), f"/items/{it.id}/delete-request", reason="x").status_code == 404
    r = _post(op, f"/items/{it.id}/delete-request", reason="ორმაგი ჩანაწერი")
    assert "ok" in _q(r)[1]
    assert "err" in _q(_post(op, f"/items/{it.id}/delete-request", reason="კიდევ"))[1]       # ერთი აქტიური მოთხოვნა
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.PENDING                     # მოთხოვნა მდგომარეობას არ ცვლის
    j = qcm.get("/api/qc/delete-requests").json()
    assert j["pending"] == 1 and j["requests"][0]["reason"] == "ორმაგი ჩანაწერი"
    assert qcm.get("/api/qc/delete-requests/count").json() == {"pending": 1}
    rid = j["requests"][0]["id"]
    # 2026-11-18 (სალომე): განხილვის მიზეზი არასავალდებულოა — ცარიელითაც სრულდება; ავტორი / დრო ინახება
    assert "ok" in _q(_post(qcm, f"/qc/delete-requests/{rid}/reject", reason=""))[1]
    assert "err" in _q(_post(qcm, f"/qc/delete-requests/{rid}/reject", reason="ორჯერ"))[1]   # ერთხელ
    db.expire_all()
    rq = db.get(ItemDeleteRequest, rid)
    assert rq.status == "rejected" and rq.decision_reason is None and rq.decided_by_id == people["qcm"].id \
        and rq.decided_at is not None and rq.requested_by_id == people["op"].id
    assert db.get(QcItem, it.id).state == D.PENDING                     # უარყოფა ოქმს არ ცვლის
    _post(op, f"/items/{it.id}/delete-request", reason="ხელახლა")
    rid2 = qcm.get("/api/qc/delete-requests").json()["requests"][0]["id"]
    assert "ok" in _q(_post(qcm, f"/qc/delete-requests/{rid2}/approve", reason="დადასტურდა"))[1]
    assert "err" in _q(_post(qcm, f"/qc/delete-requests/{rid2}/approve", reason="ორჯერ"))[1]   # ორმაგი დამტკიცება
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert it.state == D.ARCHIVED and it.code_list == ["GEO-01"] and it.people              # მონაცემი რჩება
    arch = db.get(ItemArchive, it.id)
    assert arch.reason == "დადასტურდა" and arch.request_id == rid2 and arch.previous_state == D.PENDING
    acts = [e.action for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id))]
    assert acts == ["delete_requested", "delete_rejected", "delete_requested", "archived"]
    audit = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "qc_item", AuditLog.entity_id == it.id)
                                      .order_by(AuditLog.id))]
    assert audit == acts
    a = qcm.get("/api/qc/archive").json()["archive"][0]
    assert (a["protocol"], a["request_reason"], a["reason"], a["direct"]) == ("8000001", "ხელახლა", "დადასტურდა", False)


def test_direct_archive_rules_and_blocked_cases(db, people, on):
    p = make_item(db, people, "8000011", "c1")
    sent = make_item(db, people, "8000012", "c2")
    sent.state, sent.first_sent_at, sent.verdict = D.AWAITING_FIELD, dt.datetime.now(), D.NEGATIVE
    leg = make_item(db, people, "8000013", "c3")
    leg.is_legacy = True
    db.commit()
    assert _post(login(people["op"], D.QC_OPERATOR), f"/items/{p.id}/archive", reason="x").status_code == 403
    # 2026-11-18 (სალომე): ნებისმიერი მდგომარეობა (გაგზავნილიც) — QC მენეჯერი / ადმინი პირდაპირ
    assert "ok" in _q(_post(login(people["admin"], D.ADMIN), f"/items/{sent.id}/archive", reason="გაგზავნილი"))[1]
    # 2026-11-18 (სალომე): ისტორიული გასავლელი ოქმიც არქივირდება (ადრე — აკრძალული იყო)
    assert "ok" in _q(_post(login(people["qcm"], D.QC_MANAGER), f"/items/{leg.id}/archive", reason="ისტორიული"))[1]
    c = login(people["admin"], D.ADMIN)
    # T-071 (ლუკა 2026-12-04 14:14Z): ადმინს მიზეზი არ სჭირდება; QC მენეჯერს — სავალდებულო (უცვლელი)
    assert "err" in _q(_post(login(people["qcm"], D.QC_MANAGER), f"/items/{p.id}/archive", reason=""))[1]
    assert "ok" in _q(_post(c, f"/items/{p.id}/archive", reason="ტესტის ჩანაწერი"))[1]
    assert "err" in _q(_post(c, f"/items/{p.id}/archive", reason="ორჯერ"))[1]               # უკვე არქივშია
    db.expire_all()
    assert db.get(QcItem, sent.id).state == D.ARCHIVED and db.get(QcItem, leg.id).state == D.ARCHIVED
    assert db.get(ItemArchive, sent.id).previous_state == D.AWAITING_FIELD
    assert db.get(ItemArchive, p.id).request_id is None


def test_approval_blocked_when_item_is_no_longer_pending(db, people, on):
    """2026-11-18: მდგომარეობის შეცვლა შუალედში აღარ ბლოკავს (ნებისმიერი მდგომარეობა); ბლოკავს მხოლოდ უკვე არქივი."""
    it = make_item(db, people, "8000021", "c1")
    req = A.request(db, it, people["op"], D.QC_OPERATOR, "მიზეზი")
    db.commit()
    it.state, it.first_sent_at, it.verdict = D.AWAITING_FIELD, dt.datetime.now(), D.NEGATIVE   # გაიგზავნა შუალედში
    db.commit()
    r = _post(login(people["qcm"], D.QC_MANAGER), f"/qc/delete-requests/{req.id}/approve", reason="ok")
    assert "ok" in _q(r)[1]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.ARCHIVED and db.get(ItemArchive, it.id).previous_state == D.AWAITING_FIELD
    it2 = make_item(db, people, "8000022", "c2")
    req2 = A.request(db, it2, people["op"], D.QC_OPERATOR, "მიზეზი")
    db.commit()
    it2.state = D.ARCHIVED                                                   # უკვე არქივშია (სხვამ)
    db.commit()
    r = _post(login(people["qcm"], D.QC_MANAGER), f"/qc/delete-requests/{req2.id}/approve", reason="ok")
    assert "უკვე არქივირებულია" in _q(r)[1]["err"][0]
    db.expire_all()
    assert db.get(ItemDeleteRequest, req2.id).status == "pending" and db.get(ItemArchive, it2.id) is None


def test_archived_item_is_invisible_in_the_active_platform(db, people, on, tmp_path):
    keep = make_item(db, people, "8000031", "202.40.01.01.001.001")
    gone = make_item(db, people, "8000032", "202.40.01.01.002.001")
    gone.assigned_at = keep.assigned_at = dt.datetime.now()
    db.commit()
    A.archive_direct(db, gone, people["qcm"], D.QC_MANAGER, "ტესტი")
    db.commit()
    op = login(people["op"], D.QC_OPERATOR)
    for url in ("/qc", "/qc?tab=all", "/qc?tab=saved", "/qc?tab=all&state=pending", "/", "/qc?tab=todo&protocol=800003"):
        t = op.get(url).text
        assert listed(t, "8000031") or url in ("/", "/qc?tab=saved"), url
        assert not listed(t, "8000032") and "8000032" not in t, url
    assert "8000032" not in op.get("/api/items").text and op.get(f"/items/{gone.id}").status_code == 404
    nxt = op.get("/qc/next", follow_redirects=False).headers["location"]
    assert f"/items/{gone.id}" not in nxt
    ws = openpyxl.load_workbook(io.BytesIO(op.get("/qc/export.xlsx?date_from=2020-01-01&date_to=2020-12-31"
                                                  "&state=pending_unsaved&state=pending_saved").content)).active
    assert "8000032" not in {ws.cell(i, 1).value for i in range(2, ws.max_row + 1)}
    s = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all").json()
    assert s["kpi"]["pending"] == 1                                     # გასავლელში — მხოლოდ აქტიური
    qcm = login(people["qcm"], D.QC_MANAGER)
    d = qcm.get(f"/items/{gone.id}")                                    # QC მენეჯერი — ნახვით
    assert d.status_code == 200
    db.expire_all()
    assert db.get(QcItem, gone.id).state == D.ARCHIVED
    from app.workflow import available_actions
    # ლუკა, 2026-12-01: არქივშიც QC მენეჯერს / ადმინს მხოლოდ ამზომველის შეცვლა შეუძლია (სხვა არაფერი)
    assert available_actions(db, db.get(QcItem, gone.id), people["qcm"], D.QC_MANAGER) == ["set_surveyors"]
    assert available_actions(db, db.get(QcItem, gone.id), people["op"], D.QC_OPERATOR) == []
    # ხელახალი იმპორტი — იბლოკება გასაგები მიზეზით, დუბლიკატი არ იქმნება
    _team(db, people)
    recs = sporadic.read_file(_xlsx(tmp_path / "s.xlsx", [(8000032, "202.40.01.01.002.001", people["sv"].full_name)]))
    pv = sporadic.prepare_list(db, recs, {"operators": {str(people["op"].id): 0}})
    assert pv["counts"]["archived"] == 1 and pv["problems"][0]["reason"] == sporadic.P_EXISTS_ARCHIVED
    assert db.scalar(select(func.count()).select_from(QcItem).where(QcItem.protocol_number == "8000032")) == 1


def test_main_does_not_create_migration_only_tables():
    import app.main as M
    from app.db import Base
    created = [t.name for t in Base.metadata.sorted_tables if t.name not in M._MIGRATION_ONLY]
    assert "item_archive" not in created and "item_delete_requests" not in created and "qc_items" in created


def test_migration_ddl_allows_archived_and_creates_tables():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("migrate_archive",
                                                  Path(__file__).resolve().parents[1] / "scripts" / "migrate_archive.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    sql = "\n".join(m.ddl())
    assert "CREATE TABLE IF NOT EXISTS item_delete_requests" in sql and "CREATE TABLE IF NOT EXISTS item_archive" in sql
    assert "uq_delete_request_pending" in sql and "WHERE status = 'pending'" in sql
    assert "'archived'" in sql and "ADD CONSTRAINT ck_item_state" in sql and "DELETE FROM" not in sql


def test_approve_without_reason_archives_and_keeps_history(db, people, on):
    """2026-11-18: დამტკიცება მიზეზის გარეშე — არქივის ჩანაწერს მოთხოვნის მიზეზი; გადაწყვეტილების მიზეზი ცარიელი;
    ავტორი, გადაწყვეტილება, დრო — ისტორიაში. პირდაპირი არქივი — მიზეზი ისევ სავალდებულოა."""
    it = make_item(db, people, "8000009", "c9")
    op, qcm = login(people["op"], D.QC_OPERATOR), login(people["qcm"], D.QC_MANAGER)
    _post(op, f"/items/{it.id}/delete-request", reason="დუბლიკატი")
    rid = qcm.get("/api/qc/delete-requests").json()["requests"][0]["id"]
    assert "ok" in _q(_post(qcm, f"/qc/delete-requests/{rid}/approve", reason="   "))[1]
    db.expire_all()
    rq, arch = db.get(ItemDeleteRequest, rid), db.get(ItemArchive, it.id)
    assert rq.status == "approved" and rq.decision_reason is None and rq.decided_by_id == people["qcm"].id
    assert arch.reason == "დუბლიკატი" and arch.request_id == rid and db.get(QcItem, it.id).state == D.ARCHIVED
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "archived")).one()
    assert ev.actor_id == people["qcm"].id and ev.at is not None
    it2 = make_item(db, people, "8000010", "c10")
    assert "err" in _q(_post(qcm, f"/items/{it2.id}/archive", reason=""))[1]                 # პირდაპირი — სავალდებულო
