# -*- coding: utf-8 -*-
"""T-071 (ლუკა, 2026-12-04): არქივირებული ოქმის აღდგენა — მხოლოდ ადმინი, მიზეზი სავალდებულოა, ოქმი ბრუნდება
previous_state-ში; ატომური; ისტორია + აუდიტი; არქივი → აღდგენა → არქივი → აღდგენა მრავალჯერ (item_archive PK = item_id).
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import AuditLog, ItemArchive, ItemDeleteRequest, QcEvent, QcItem, QcItemCode, VerdictRequest
from app.services import archive as A
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)


def _post(c, url, **data):
    return c.post(url, headers=ORIGIN, data=data, follow_redirects=False)


def _q(r):
    from urllib.parse import parse_qs, urlsplit
    loc = r.headers.get("location", "")
    return urlsplit(loc).path, parse_qs(urlsplit(loc).query)


def _restore(c, item_id, reason="შეცდომით არქივირდა"):
    return _post(c, f"/qc/archive/{item_id}/restore", reason=reason)


def _archived(db, people, proto, cad, state=D.PENDING, **fields):
    it = make_item(db, people, proto, cad)
    it.state = state
    for k, v in fields.items():
        setattr(it, k, v)
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    A.archive_direct(db, it, people["qcm"], D.QC_MANAGER, "ტესტის არქივი")
    db.commit()
    db.expire_all()
    return db.get(QcItem, it.id)


def test_flag_off_404(db, people):
    it = make_item(db, people, "7710001", "c1")
    assert _restore(login(people["admin"], D.ADMIN), it.id).status_code == 404


def test_only_admin_can_restore_reason_optional(db, people, on):
    it = _archived(db, people, "7710011", "c11")
    for who, role in (("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        assert _restore(login(people[who], role), it.id).status_code == 403, who
    # QC მენეჯერი გვერდს ხედავს, ღილაკს — არა; ადმინი — ღილაკით
    t = login(people["qcm"], D.QC_MANAGER).get("/qc/archive").text
    assert "/restore" not in t and "c11" in t
    admin = login(people["admin"], D.ADMIN)
    assert f'action="/qc/archive/{it.id}/restore"' in admin.get("/qc/archive").text
    # ლუკა 14:14Z: ადმინს მიზეზი არ სჭირდება — ცარიელიც სრულდება; მოვლენა / აუდიტი მიზეზის გარეშე
    assert 'name="reason" maxlength="1000" placeholder' in admin.get("/qc/archive").text      # required არა
    assert "ok" in _q(_restore(admin, it.id, reason="   "))[1]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.PENDING and db.get(ItemArchive, it.id) is None
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "restored")).one()
    assert ev.comment is None
    au = db.scalars(select(AuditLog).where(AuditLog.entity_id == it.id, AuditLog.action == "restored")).one()
    assert au.detail["reason"] is None
    assert not A.can_restore(D.QC_MANAGER) and A.can_restore(D.ADMIN)


def test_view_as_blocked(db, people, on):
    it = _archived(db, people, "7710021", "c21")
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert "/restore" not in a.get("/qc/archive").text
    assert _restore(a, it.id).status_code == 403
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.ARCHIVED


@pytest.mark.parametrize("state,fields", [
    (D.PENDING, {}),
    (D.AWAITING_FIELD, {"verdict": D.NEGATIVE, "first_sent_at": dt.datetime(2026, 11, 2, 10, 0)}),
    (D.CLOSED, {"verdict": D.POSITIVE, "close_reason": D.CR_POSITIVE, "first_sent_at": dt.datetime(2026, 11, 3, 9, 0),
                "closed_at": dt.datetime(2026, 11, 3, 9, 0), "checked_at": dt.datetime(2026, 11, 3, 9, 0)}),
])
def test_restore_returns_previous_state_and_keeps_everything(db, people, on, state, fields):
    it = make_item(db, people, "7710031", "c31")
    it.state = state
    for k, v in fields.items():
        setattr(it, k, v)
    db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    db.commit()
    qcm, admin = login(people["qcm"], D.QC_MANAGER), login(people["admin"], D.ADMIN)
    before = {k: getattr(db.get(QcItem, it.id), k) for k in
              ("state", "verdict", "close_reason", "first_sent_at", "operator_id", "field_manager_id", "checked_at")}
    stats_before = qcm.get("/api/stats?source=all").json()["kpi"]
    all_before = [x.id for x in qcm.get("/qc?tab=all&kind=all").context["rows"]]

    A.archive_direct(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "ტესტის არქივი")
    db.commit()
    assert it.id not in [x.id for x in qcm.get("/qc?tab=all&kind=all").context["rows"]]

    r = _restore(admin, it.id)
    assert _q(r)[0] == "/qc/archive" and "ok" in _q(r)[1]
    db.expire_all()
    got = db.get(QcItem, it.id)
    assert {k: getattr(got, k) for k in before} == before                  # previous_state, დანარჩენი უცვლელი
    assert got.code_list == ["GEO-01"] and len(got.people) == 3
    assert db.get(ItemArchive, it.id) is None                              # არქივის სიიდან ქრება
    assert "c31" not in admin.get("/qc/archive").text
    assert admin.get("/api/qc/archive").json()["archive"] == []
    # სიები და სტატისტიკა — როგორც არქივირებამდე
    assert [x.id for x in qcm.get("/qc?tab=all&kind=all").context["rows"]] == all_before
    assert qcm.get("/api/stats?source=all").json()["kpi"] == stats_before
    if state == D.PENDING:
        op = login(people["op"], D.QC_OPERATOR)
        assert it.id in [x.id for x in op.get("/qc?tab=todo&kind=all").context["rows"]]
    if state == D.AWAITING_FIELD:
        mgr = login(people["mgr"], D.FIELD_MANAGER)
        assert mgr.get(f"/items/{it.id}").status_code == 200
        assert "c31" in mgr.get("/field?tab=systematic").text

    # ისტორია + აუდიტი
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "restored")).one()
    assert (ev.from_state, ev.to_state, ev.comment, ev.actor_role) == (D.ARCHIVED, state, "შეცდომით არქივირდა", D.ADMIN)
    assert ev.data["archive"]["reason"] == "ტესტის არქივი" and ev.data["archive"]["previous_state"] == state
    au = db.scalars(select(AuditLog).where(AuditLog.entity_id == it.id, AuditLog.action == "restored")).one()
    assert au.detail["reason"] == "შეცდომით არქივირდა" and au.actor_id == people["admin"].id
    h = admin.get(f"/items/{it.id}").text
    assert D.EVENT_LABELS["restored"] in h and D.EVENT_LABELS["archived"] in h
    if state == D.AWAITING_FIELD:                                          # QC-ის შიდა მოვლენა — ველს არ უჩანს
        assert D.EVENT_LABELS["restored"] not in login(people["mgr"], D.FIELD_MANAGER).get(f"/items/{it.id}").text


def test_double_restore_and_race_with_rearchive(db, people, on):
    it = _archived(db, people, "7710041", "c41")
    admin = login(people["admin"], D.ADMIN)
    assert "ok" in _q(_restore(admin, it.id))[1]
    r = _restore(admin, it.id, reason="ორჯერ")
    assert "err" in _q(r)[1]                                               # ორმაგი აღდგენა — გასაგები შეცდომა
    # race: ოქმი ჩვენი შემოწმების შემდეგ (სხვა სესიიდან) უკვე აღდგა → UPDATE … WHERE state='archived' = 0 → rollback
    it2 = _archived(db, people, "7710042", "c42")
    arch = db.get(ItemArchive, it2.id)
    assert arch is not None and db.get(QcItem, it2.id).state == D.ARCHIVED
    from app.db import SessionLocal
    other = SessionLocal()
    try:
        A.restore(other, it2.id, people["admin"], D.ADMIN, "პარალელური")
        other.commit()
    finally:
        other.close()
    with pytest.raises(A.ArchiveError):
        A.restore(db, it2.id, people["admin"], D.ADMIN, "მეორე")              # db-ის identity map ჯერ „archived“-ს ხედავს
    db.rollback()
    db.expire_all()
    assert db.get(QcItem, it2.id).state == D.PENDING
    assert len(db.scalars(select(QcEvent).where(QcEvent.item_id == it2.id, QcEvent.action == "restored")).all()) == 1


def test_archive_restore_cycle_repeats_and_keeps_trail(db, people, on):
    it = make_item(db, people, "7710051", "c51")
    it.state, it.verdict, it.first_sent_at = D.AWAITING_FIELD, D.NEGATIVE, dt.datetime(2026, 11, 4, 12, 0)
    db.commit()
    qcm, admin = login(people["qcm"], D.QC_MANAGER), login(people["admin"], D.ADMIN)
    for n in range(3):
        assert "ok" in _q(_post(qcm, f"/items/{it.id}/archive", reason=f"არქივი {n}"))[1], n
        db.expire_all()
        assert db.get(ItemArchive, it.id).reason == f"არქივი {n}"
        assert "ok" in _q(_restore(admin, it.id, reason=f"აღდგენა {n}"))[1], n
        db.expire_all()
        assert db.get(QcItem, it.id).state == D.AWAITING_FIELD
    acts = [(e.action, e.comment) for e in db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id))]
    assert acts == [a for n in range(3) for a in (("archived", f"არქივი {n}"), ("restored", f"აღდგენა {n}"))]
    snaps = [e.data["archive"]["reason"] for e in db.scalars(select(QcEvent).where(
        QcEvent.item_id == it.id, QcEvent.action == "restored").order_by(QcEvent.id))]
    assert snaps == ["არქივი 0", "არქივი 1", "არქივი 2"]                      # ყოველი არქივის ჩანაწერი — ისტორიაში
    audit = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "qc_item", AuditLog.entity_id == it.id)
                                      .order_by(AuditLog.id))]
    assert audit == ["archived", "restored"] * 3


def test_closed_requests_stay_closed_after_restore(db, people, on):
    it = make_item(db, people, "7710061", "c61")
    op, qcm, admin = (login(people["op"], D.QC_OPERATOR), login(people["qcm"], D.QC_MANAGER),
                      login(people["admin"], D.ADMIN))
    db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, to_verdict=D.POSITIVE,
                          comment="გამოგონილი", status="pending"))
    db.commit()
    assert "ok" in _q(_post(op, f"/items/{it.id}/delete-request", reason="ორმაგი"))[1]
    rid = qcm.get("/api/qc/delete-requests").json()["requests"][0]["id"]
    assert "ok" in _q(_post(qcm, f"/qc/delete-requests/{rid}/approve", reason="დადასტურდა"))[1]
    assert "ok" in _q(_restore(admin, it.id))[1]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.PENDING
    assert db.get(ItemDeleteRequest, rid).status == "approved"
    assert db.scalars(select(VerdictRequest).where(VerdictRequest.item_id == it.id)).one().status == "rejected"
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "restored")).one()
    assert ev.data["archive"]["request_id"] == rid
    # აღდგენის შემდეგ ოპერატორს ახალი წაშლის მოთხოვნა შეუძლია (ძველი — approved, არა pending)
    assert "ok" in _q(_post(op, f"/items/{it.id}/delete-request", reason="ხელახლა"))[1]


def test_admin_archive_without_reason_qcm_still_required(db, people, on):
    a1 = make_item(db, people, "7710071", "c71")
    q1 = make_item(db, people, "7710072", "c72")
    admin, qcm = login(people["admin"], D.ADMIN), login(people["qcm"], D.QC_MANAGER)
    assert "err" in _q(_post(qcm, f"/items/{q1.id}/archive", reason=" "))[1]               # QC მენეჯერი — სავალდებულო
    assert "ok" in _q(_post(admin, f"/items/{a1.id}/archive", reason=""))[1]               # ადმინი — არა
    db.expire_all()
    assert db.get(QcItem, q1.id).state == D.PENDING and db.get(QcItem, a1.id).state == D.ARCHIVED
    arch = db.get(ItemArchive, a1.id)
    assert arch.reason == "" and arch.archived_by_role == D.ADMIN                         # NOT NULL სვეტი, migration-ის გარეშე
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == a1.id, QcEvent.action == "archived")).one()
    au = db.scalars(select(AuditLog).where(AuditLog.entity_id == a1.id, AuditLog.action == "archived")).one()
    assert ev.comment is None and au.detail["reason"] is None
    assert admin.get("/api/qc/archive").json()["archive"][0]["reason"] == ""
    assert "c71" in admin.get("/qc/archive").text
    # ოქმის გვერდის ფორმისთვის: ადმინს მიზეზი არ სჭირდება, QC მენეჯერს — სჭირდება
    from app.routes.archive import detail_context
    from app.security import Ctx
    assert detail_context(db, Ctx(people["admin"], D.ADMIN), db.get(QcItem, q1.id))["reason_required"] is False
    assert detail_context(db, Ctx(people["qcm"], D.QC_MANAGER), db.get(QcItem, q1.id))["reason_required"] is True
    # ადმინის არქივი უმიზეზოდ → აღდგენა უმიზეზოდ → ისევ არქივი (PK არ ეჯახება)
    assert "ok" in _q(_restore(admin, a1.id, reason=""))[1]
    assert "ok" in _q(_post(admin, f"/items/{a1.id}/archive", reason=""))[1]
    db.expire_all()
    assert db.get(QcItem, a1.id).state == D.ARCHIVED
