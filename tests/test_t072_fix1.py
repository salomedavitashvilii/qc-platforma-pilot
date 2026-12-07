# -*- coding: utf-8 -*-
"""T-072 FIX1 — Codex NO-GO 0dcb12b (06_QA/reports/T-072-0dcb12b.md): 2×P1, 2×P2. ყველა ტესტი 0dcb12b-ზე ვარდება.
🔐 მხოლოდ გამოგონილი მონაცემი (PID — ყალბი, 11 ციფრი)."""
import json

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import (Attachment, AuditLog, DistPoolItem, DistPoolUpload, ItemDeleteRequest, ItemPerson,
                        ItemPersonPid, ItemRevert, QcEvent, QcEventUndo, QcItem)
from app.services import item_revert as R
from tests.conftest import make_item
from tests.test_t072_item_revert import RESP_NOTE, RET_NOTE, _do, _ev, _q, _revert, flow
from tests.test_workflow_2026_11 import login

FAKE_PID = "01001001001"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(R, "ENABLED", True)


# ── P1-1: flag OFF დამალულს არ აჩენს ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("flag", [True, False])
def test_hidden_stays_hidden_in_both_flag_states(db, people, on, monkeypatch, flag):
    it = flow(db, people, "7721001" if flag else "7721002")
    resp = _ev(db, it, "field_responded")
    att = Attachment(item_id=it.id, event_id=resp.id, uploaded_by_id=people["sv"].id, filename="photo.jpg",
                     stored_name="t072-fix1.jpg", content_type="image/jpeg", size=4)
    db.add(att)
    db.commit()
    (config.UPLOAD_DIR / str(it.id)).mkdir(parents=True, exist_ok=True)
    (config.UPLOAD_DIR / str(it.id) / "t072-fix1.jpg").write_bytes(b"fake")
    qcm, sv, admin = (login(people["qcm"], D.QC_MANAGER), login(people["sv"], D.SURVEYOR),
                      login(people["admin"], D.ADMIN))
    assert sv.get(f"/attachments/{att.id}").status_code == 200              # ჯერ ხილულია
    assert "ok" in _q(_revert(admin, it, _ev(db, it, "sent").id))
    monkeypatch.setattr(R, "ENABLED", flag)                                  # flag OFF / ON — დამალვა იგივეა
    for c in (sv, qcm, login(people["mgr"], D.FIELD_MANAGER), login(people["op"], D.QC_OPERATOR)):
        t = c.get(f"/items/{it.id}").text
        assert RESP_NOTE not in t and RET_NOTE not in t
    assert RESP_NOTE not in sv.get("/field?tab=systematic").text
    for c in (sv, qcm, admin):
        assert c.get(f"/attachments/{att.id}").status_code == 404
    r = qcm.get("/api/stats/operators?source=all")
    if r.status_code == 200:
        assert RESP_NOTE not in r.text
    db.expire_all()
    assert [e.action for e in db.get(QcItem, it.id).events] == ["sent"]      # ჩვეულებრივი QC reader
    assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == it.id)) == 1
    assert db.scalar(select(func.count(Attachment.id)).where(Attachment.item_id == it.id)) == 0
    assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == it.id)
                     .execution_options(include_hidden=True)) == 3


def test_no_hidden_table_normal_behaviour(db, people, monkeypatch):
    """migration-მდე (qc_event_hidden არ არის) — ფილტრი არაფერს ამატებს, ყველაფერი ჩვეულებრივ მუშაობს."""
    from app.db import engine
    from app.models import QcEventHidden
    it = flow(db, people, "7721003")
    db.close()
    QcEventHidden.__table__.drop(engine)
    R.reset_cache()
    try:
        assert not R.hiding_active(db)
        assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == it.id)) == 3
        assert login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").status_code == 200
    finally:
        db.close()
        QcEventHidden.__table__.create(engine)
        R.reset_cache()


# ── P1-2: ამზომველის ჩანაცვლება — PID-ით მიბმული → ბლოკი; სხვა → ზუსტი აღდგენა (source-ით) ─────────────
def _replace_sv(db, it, people, pid):
    sv = db.scalars(select(ItemPerson).where(ItemPerson.item_id == it.id, ItemPerson.kind == D.P_SURVEYOR,
                                             ItemPerson.user_id == people["sv2"].id)).one()
    sv.source = "pool"
    if pid:
        db.add(ItemPersonPid(item_person_id=sv.id, personal_id=FAKE_PID))
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    from app.workflow import available_actions
    act = "set_surveyors" if "set_surveyors" in available_actions(db, it, people["admin"], D.ADMIN) else "edit"
    _do(db, it, people["admin"], D.ADMIN, act, surveyors=[str(people["sv"].id), str(people["other"].id)],
        qc_comment="ფოტო აკლია — გამოგონილი")
    assert people["sv2"].id not in {p.user_id for p in db.get(QcItem, it.id).people}
    return _ev(db, it, "sent")


def test_pid_bound_surveyor_stage_is_not_revertible(db, people, on):
    it = make_item(db, people, "7721011", "c7721011")
    sent = _replace_sv(db, it, people, pid=True)
    fl = R.timeline_flags(db, db.get(QcItem, it.id))["flags"][sent.id]
    assert fl["revertible"] is False and fl["reason"] == R.PID_BLOCK
    admin = login(people["admin"], D.ADMIN)
    r = _revert(admin, it, sent.id)
    assert _q(r)["err"][0] == R.PID_BLOCK
    assert f'title="{R.PID_BLOCK}"' in admin.get(f"/items/{it.id}").text       # UI: წრე — მიზეზი title-ში
    assert db.scalar(select(func.count()).select_from(ItemRevert)) == 0
    # 🔐 PID არსად: undo JSON, audit, მოვლენები
    blob = json.dumps([u.data for u in db.scalars(select(QcEventUndo))] +
                      [a.detail for a in db.scalars(select(AuditLog))] +
                      [e.data for e in db.scalars(select(QcEvent).execution_options(include_hidden=True))],
                      ensure_ascii=False, default=str)
    assert FAKE_PID not in blob


def test_unbound_surveyor_restored_exactly_with_source(db, people, on):
    it = make_item(db, people, "7721012", "c7721012")
    sent = _replace_sv(db, it, people, pid=False)
    assert "ok" in _q(_revert(login(people["admin"], D.ADMIN), it, sent.id))
    db.expire_all()
    svs = {p.user_id: p.source for p in db.get(QcItem, it.id).people if p.kind == D.P_SURVEYOR}
    assert svs == {people["sv"].id: "auto", people["sv2"].id: "pool"}


# ── P2-3: აუზის assigned_to_id — ორივე მიმართულებით ──────────────────────────────────────────────────
def test_revert_syncs_pool_operator_both_directions(db, people, on):
    it = make_item(db, people, "7721021", "c7721021")
    up = DistPoolUpload(upload_key="u-t072-fix1", idempotency_key="k-t072-fix1")
    db.add(up)
    db.flush()
    pi = DistPoolItem(upload_id=up.id, cadcode="c7721021", cad_key="c7721021", protocol_number="7721021",
                      block_key="b", status="assigned", qc_item_id=it.id, assigned_to_id=people["op"].id)
    db.add(pi)
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["qcm"], D.QC_MANAGER, "reassign", operator_id=str(people["op2"].id))
    db.refresh(pi)
    assert pi.assigned_to_id == people["op2"].id
    sent, moved = _ev(db, it, "sent"), _ev(db, it, "reassigned")
    admin = login(people["admin"], D.ADMIN)
    assert "ok" in _q(_revert(admin, it, sent.id))
    db.expire_all()
    assert db.get(QcItem, it.id).operator_id == people["op"].id
    assert db.get(DistPoolItem, pi.id).assigned_to_id == people["op"].id
    assert "ok" in _q(_revert(admin, it, moved.id))                         # ბაცი ნაბიჯი — უკან
    db.expire_all()
    assert db.get(QcItem, it.id).operator_id == people["op2"].id
    assert db.get(DistPoolItem, pi.id).assigned_to_id == people["op2"].id


# ── P2-4: guard — ცხრილით (არა flag-ით); ვერსია — კონტროლირებადი 4xx ───────────────────────────────────
def test_pending_delete_request_blocks_with_archive_flag_off(db, people, on, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", False)
    it = flow(db, people, "7721031")
    db.add(ItemDeleteRequest(item_id=it.id, requested_by_id=people["op"].id, reason="x", status="pending"))
    db.commit()
    assert "ღია მოთხოვნაა" in _q(_revert(login(people["admin"], D.ADMIN), it, _ev(db, it, "sent").id))["err"][0]
    assert db.scalar(select(func.count()).select_from(ItemRevert)) == 0


@pytest.mark.parametrize("bad", ["abc", "1.5", "-3", "0", "٣"])
def test_invalid_version_is_400(db, people, on, bad):
    it = flow(db, people, "7721041")
    r = _revert(login(people["admin"], D.ADMIN), it, _ev(db, it, "sent").id, version=bad)
    assert r.status_code == 400 and "ვერსია" in r.text
    assert db.scalar(select(func.count()).select_from(ItemRevert)) == 0


def test_stale_version_is_409_and_current_version_works(db, people, on):
    it = flow(db, people, "7721042")
    admin = login(people["admin"], D.ADMIN)
    r = _revert(admin, it, _ev(db, it, "sent").id, version=str(it.version - 1))
    assert r.status_code == 409 and "შეიცვალა" in r.text
    assert "ok" in _q(_revert(admin, it, _ev(db, it, "sent").id, version=str(it.version)))


def test_request_writers_take_the_item_lock():
    """ღია მოთხოვნის შემქმნელები იმავე საკეტს იღებენ, რასაც revert (PG-ზე ერთი მეორეს ელოდება)."""
    import inspect
    from app.services import archive, decision_change
    for fn in (archive.request, decision_change.request):           # FIX2 P2-2: საკეტი — პირველი შემოწმება
        src = inspect.getsource(fn)
        assert "item_lock.lock_item(db, item.id)" in src
        assert src.index("item_lock.lock_item(") < src.index("item.operator_id") if "item.operator_id" in src             else src.index("item_lock.lock_item(") < src.index("can_request(")
    assert "with_for_update()" in inspect.getsource(R.revert)


def test_pg_revert_waits_for_request_lock_then_sees_pending(db, people, on, monkeypatch):
    """PG16: წაშლის მოთხოვნის ტრანზაქცია ოქმს ბლოკავს → revert ელოდება (lock_timeout); commit-ის შემდეგ — ღია მოთხოვნა."""
    from sqlalchemy import text
    from app.db import SessionLocal, engine
    from app.services import archive as A
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL-only concurrency case (QCP_TEST_FULL_PG=1)")
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    it = flow(db, people, "7721051")
    sent_id = _ev(db, it, "sent").id
    s1, s2 = SessionLocal(), SessionLocal()
    try:
        A.request(s1, s1.get(QcItem, it.id), s1.get(type(people["op"]), people["op"].id), D.QC_OPERATOR, "მიზეზი")
        s2.execute(text("SET LOCAL lock_timeout = '300ms'"))
        from sqlalchemy.exc import OperationalError
        with pytest.raises(OperationalError):
            R.revert(s2, s2.get(QcItem, it.id), s2.get(type(people["admin"]), people["admin"].id), D.ADMIN, sent_id)
        s2.rollback()
        s1.commit()
        with pytest.raises(R.RevertError, match="ღია მოთხოვნაა"):
            R.revert(s2, s2.get(QcItem, it.id), s2.get(type(people["admin"]), people["admin"].id), D.ADMIN, sent_id)
        s2.rollback()
    finally:
        s1.close()
        s2.close()
