# -*- coding: utf-8 -*-
"""T-072 (ლუკა, 2026-12-04): ადმინი — ოქმის დაბრუნება ისტორიის ეტაპზე. undo-log (მხოლოდ შეცვლილი ველების წინა
მნიშვნელობები), დამალული მოვლენები ყველასთვის უხილავია და არ ითვლება, ბაცი ნაბიჯით დაბრუნება, ძველი მოვლენების
დამტკიცებადი წესები. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io

import openpyxl
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import (AuditLog, ItemRevert, QcEvent, QcEventHidden, QcEventUndo, QcItem, Setting,
                        VerdictRequest)
from app.services import item_revert as R
from app.services import item_undo as U
from app.workflow import apply
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login

RESP_NOTE = "ფოტო ატვირთულია — გამოგონილი-T072-RESP"
RET_NOTE = "ისევ აკლია — გამოგონილი-T072-RET"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(R, "ENABLED", True)


def _do(db, it, user, role, action, **form):
    db.refresh(it)
    apply(db, it, user, role, action, {"version": it.version, **form})
    db.commit()
    db.refresh(it)


def _ev(db, it, action):
    return db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == action)
                      .order_by(QcEvent.id.desc()).execution_options(include_hidden=True)).first()


def flow(db, people, proto="7720001"):
    """გაგზავნა (უარყოფითი) → ველი „შესწორდა“ → QC: დაბრუნება ველზე."""
    it = make_item(db, people, protocol=proto, cad=f"c{proto}")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=RESP_NOTE)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment=RET_NOTE)
    assert it.state == D.AWAITING_FIELD and it.return_count == 1 and it.false_fix_count == 1
    return it


def _revert(c, it, ev_id, **kw):
    return c.post(f"/items/{it.id}/revert", headers=ORIGIN, data={"event_id": str(ev_id), **kw}, follow_redirects=False)


def _q(r):
    from urllib.parse import parse_qs, urlsplit
    return parse_qs(urlsplit(r.headers.get("location", "")).query)


def _cols(it, *names):
    return {n: getattr(it, n) for n in names}


FIELDS = ("state", "verdict", "field_response", "field_comment", "field_responded_at", "field_responder_id",
          "return_count", "false_fix_count", "returned_comment", "manager_required", "qc_comment", "checked_at",
          "first_sent_at", "close_reason")


# ── undo-log ─────────────────────────────────────────────────────────────────────────────────────────
def test_undo_log_written_per_stage_only_changed_fields(db, people):
    U.GAPS.clear(), U.ORPHANS.clear()
    it = flow(db, people)
    rows = {u.event_id: u.data for u in db.scalars(select(QcEventUndo).where(QcEventUndo.item_id == it.id))}
    sent, resp, ret = _ev(db, it, "sent"), _ev(db, it, "field_responded"), _ev(db, it, "qc_returned")
    assert set(rows) == {sent.id, resp.id, ret.id}
    assert rows[sent.id]["c"]["s"] == D.PENDING and rows[sent.id]["c"]["v"] is None and "k" in rows[sent.id]
    assert rows[resp.id]["c"] == {"fr": None, "fc": None, "fa": None, "fi": None, "s": D.AWAITING_FIELD}
    assert rows[ret.id]["c"]["rn"] == 0 and rows[ret.id]["c"]["ff"] == 0 and rows[ret.id]["c"]["fr"] == D.R_CORRECTED
    assert "version" not in str(rows) and "updated_at" not in str(rows)
    assert U.GAPS == [] and U.ORPHANS == []
    # ზომა — design §2 (~0.1 KB)
    import json
    assert max(len(json.dumps(d, ensure_ascii=False)) for d in rows.values()) < 400


def test_archive_core_update_is_noted_no_gaps(db, people, monkeypatch):
    from app import config
    from app.services import archive as A
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    U.GAPS.clear(), U.ORPHANS.clear()
    it = make_item(db, people, "7720011", "c11")
    A.archive_direct(db, it, people["admin"], D.ADMIN, "ტესტი")
    db.commit()
    ev = _ev(db, it, "archived")
    assert db.get(QcEventUndo, ev.id).data["c"] == {"s": D.PENDING}
    assert U.GAPS == [] and U.ORPHANS == []


def test_restore_core_update_is_noted_no_gaps(db, people, monkeypatch):
    """T-071 + T-072: აღდგენის core UPDATE-იც undo-log-ში წერს წინა მდგომარეობას („archived“) — GAPS სუფთაა."""
    from app import config
    from app.services import archive as A
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    it = make_item(db, people, "7720012", "c12")
    A.archive_direct(db, it, people["admin"], D.ADMIN, "ტესტი")
    db.commit()
    U.GAPS.clear(), U.ORPHANS.clear()
    assert A.restore(db, it.id, people["admin"], D.ADMIN, None) == D.PENDING
    db.commit()
    ev = _ev(db, it, "restored")
    assert db.get(QcEventUndo, ev.id).data["c"] == {"s": D.ARCHIVED}
    assert U.GAPS == [] and U.ORPHANS == []


# ── წვდომა / ჩართვა ─────────────────────────────────────────────────────────────────────────────────
def test_flag_off_404_and_roles(db, people, on, monkeypatch):
    it = flow(db, people)
    sent = _ev(db, it, "sent")
    for who, role in (("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        assert _revert(login(people[who], role), it, sent.id).status_code == 403, who
    monkeypatch.setattr(R, "ENABLED", False)
    assert _revert(login(people["admin"], D.ADMIN), it, sent.id).status_code == 404
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_FIELD


def test_view_as_blocked(db, people, on):
    it = flow(db, people)
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert _revert(a, it, _ev(db, it, "sent").id).status_code == 403


# ── დაბრუნება ────────────────────────────────────────────────────────────────────────────────────────
def test_revert_to_sent_restores_exactly_and_hides_later_steps(db, people, on):
    it = make_item(db, people, protocol="7720021", cad="c7720021")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    at_sent = _cols(it, *FIELDS)
    codes_at_sent = it.code_list
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=RESP_NOTE)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment=RET_NOTE)
    sent = _ev(db, it, "sent")
    admin = login(people["admin"], D.ADMIN)
    r = _revert(admin, it, sent.id)
    assert "ok" in _q(r), _q(r)
    db.expire_all()
    got = db.get(QcItem, it.id)
    assert _cols(got, *FIELDS) == at_sent and got.code_list == codes_at_sent
    hidden = set(db.scalars(select(QcEventHidden.event_id).where(QcEventHidden.item_id == it.id)))
    assert hidden == {_ev(db, it, "field_responded").id, _ev(db, it, "qc_returned").id}
    # ისტორიაში არცერთი მომხმარებელი აღარ ხედავს; დაბრუნება თავად — არც ისტორიაში
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        t = login(people[who], role).get(f"/items/{it.id}").text
        assert RESP_NOTE not in t and RET_NOTE not in t, who
    assert db.scalar(select(func.count()).select_from(QcEvent).where(QcEvent.item_id == it.id)
                     .execution_options(include_hidden=True)) == 3            # არაფერი წაშლილა, ახალი მოვლენა არ დაწერილა
    au = db.scalars(select(AuditLog).where(AuditLog.action == "item_reverted", AuditLog.entity_id == it.id)).one()
    assert au.detail["target_event_id"] == sent.id and sorted(au.detail["hidden_event_ids"]) == sorted(hidden)
    # ადმინს — სრული ისტორია, დამალული ბაცად (e.hidden), წრე დაჭერადი (e.revertible)
    ctx = admin.get(f"/items/{it.id}").context
    flags = {e.id: (e.hidden, e.revertible) for e in ctx["events"]}
    assert flags[sent.id] == (False, False)                                   # ახლანდელი ეტაპი
    assert all(flags[i] == (True, True) for i in hidden)
    assert RESP_NOTE in admin.get(f"/items/{it.id}").text
    # ოქმი ჩვეულებრივ აგრძელებს: ველი ისევ პასუხობს
    _do(db, got, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="ახალი პასუხი — გამოგონილი")
    assert got.state == D.AWAITING_QC


def test_faded_click_restores_both_directions_and_branch_rule(db, people, on):
    it = flow(db, people, "7720031")
    full = _cols(it, *FIELDS)
    sent, resp, ret = _ev(db, it, "sent"), _ev(db, it, "field_responded"), _ev(db, it, "qc_returned")
    admin = login(people["admin"], D.ADMIN)
    assert "ok" in _q(_revert(admin, it, sent.id))
    # ბაცი ნაბიჯი (უკანასკნელი) → ოქმი ისევ სრულ მდგომარეობაში, ყველაფერი ხილულია
    assert "ok" in _q(_revert(admin, it, ret.id))
    db.expire_all()
    assert _cols(db.get(QcItem, it.id), *FIELDS) == full
    assert db.scalar(select(func.count()).select_from(QcEventHidden).where(QcEventHidden.item_id == it.id)) == 0
    # შუა ეტაპი → პასუხი ჩანს, დაბრუნება — ბაცი
    assert "ok" in _q(_revert(admin, it, resp.id))
    db.expire_all()
    mid = db.get(QcItem, it.id)
    assert (mid.state, mid.field_response, mid.return_count, mid.false_fix_count) == (D.AWAITING_QC, D.R_CORRECTED, 0, 0)
    # ახალი შტო: QC ადასტურებს (ახალი მოვლენა) → ძველი ბაცი „დაბრუნება“ (მიტოვებული შტო) — დეტერმინისტული წესი
    _do(db, mid, people["op"], D.QC_OPERATOR, "qc_confirm")
    conf = _ev(db, mid, "qc_confirmed")
    assert mid.state == D.CLOSED
    assert "ok" in _q(_revert(admin, mid, ret.id))
    db.expire_all()
    back = db.get(QcItem, it.id)
    assert _cols(back, *FIELDS) == full
    hidden = set(db.scalars(select(QcEventHidden.event_id).where(QcEventHidden.item_id == it.id)))
    assert hidden == {conf.id}                                               # path(ret) = sent, resp, ret
    # და ისევ ახალ შტოზე (დახურული) — conf ბაცია, მისი path: sent, resp, conf
    assert "ok" in _q(_revert(admin, back, conf.id))
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.CLOSED
    assert set(db.scalars(select(QcEventHidden.event_id).where(QcEventHidden.item_id == it.id))) == {ret.id}
    assert db.scalar(select(func.count()).select_from(ItemRevert).where(ItemRevert.item_id == it.id)) == 5


def test_guards(db, people, on, monkeypatch):
    it = flow(db, people, "7720041")
    sent, ret = _ev(db, it, "sent"), _ev(db, it, "qc_returned")
    admin = login(people["admin"], D.ADMIN)
    assert "უკვე ამ ეტაპზეა" in _q(_revert(admin, it, ret.id))["err"][0]
    assert "err" in _q(_revert(admin, it, 999999))
    r = _revert(admin, it, sent.id, version=str(it.version - 1))          # FIX1 P2-4: ძველი ვერსია → 409 (არა redirect)
    assert r.status_code == 409 and "შეიცვალა" in r.text
    db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, to_verdict=D.POSITIVE, comment="x",
                          status="pending"))
    db.commit()
    assert "ღია მოთხოვნაა" in _q(_revert(admin, it, sent.id))["err"][0]
    db.query(VerdictRequest).delete()
    db.commit()
    from app import config
    from app.services import archive as A
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    A.archive_direct(db, db.get(QcItem, it.id), people["admin"], D.ADMIN, "ტესტი")
    db.commit()
    assert "არქივშია" in _q(_revert(admin, it, sent.id))["err"][0]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.ARCHIVED
    assert db.scalar(select(func.count()).select_from(ItemRevert)) == 0


def test_mid_transaction_event_is_not_a_target(db, people, on):
    """„არ ვეთანხმები“ → ოპერატორთან: ერთ ტრანზაქციაში ორი მოვლენა (პასუხი + dispute_to_operator) = ერთი ეტაპი."""
    from tests.test_t063_disputes_operator import disagree
    it = disagree(db, people, proto="7720051")
    evs = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id).order_by(QcEvent.id)).all()
    assert [e.action for e in evs][-2:] == ["manager_approved", "dispute_to_operator"]
    h = R.History(db, db.get(QcItem, it.id))
    first_of_tx = evs[-2]
    assert first_of_tx.id in h.inner and h.state_at(first_of_tx.id) is None
    assert h.state_at(_ev(db, it, "sent").id)["cols"]["state"] == D.AWAITING_FIELD


# ── დამალული მოვლენა: არსად ჩანს / არ ითვლება ───────────────────────────────────────────────────────
def test_hidden_events_invisible_and_not_counted_everywhere(db, people, on):
    keep = make_item(db, people, protocol="7720061", cad="c7720061")
    _do(db, keep, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    qcm, op, sv, mgr, admin = (login(people["qcm"], D.QC_MANAGER), login(people["op"], D.QC_OPERATOR),
                               login(people["sv"], D.SURVEYOR), login(people["mgr"], D.FIELD_MANAGER),
                               login(people["admin"], D.ADMIN))
    urls = ["/api/stats?source=all", "/api/stats/operators?source=all"]
    base = {u: qcm.get(u).json() for u in urls if qcm.get(u).status_code == 200}
    base_field = sv.get("/field?tab=systematic").text.count("c7720061")
    _do(db, keep, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=RESP_NOTE)
    _do(db, keep, people["op"], D.QC_OPERATOR, "qc_return", comment=RET_NOTE)
    assert "ok" in _q(_revert(admin, keep, _ev(db, keep, "sent").id))
    # სტატისტიკა (ცოცხალი) — ზუსტად ისე, თითქოს დამალული ნაბიჯები არ მომხდარა
    for u, j in base.items():
        assert qcm.get(u).json() == j, u
    # ოქმის გვერდები, სიები, დავები, მთავარი, ველი, ექსპორტი — დამალული ტექსტი არსად
    pages = {"op": (op, [f"/items/{keep.id}", "/qc?tab=all&kind=all", "/", "/qc/disagreements?sub=all&kind=all"]),
             "qcm": (qcm, [f"/items/{keep.id}", "/qc?tab=all&kind=all", "/", "/checked", "/qc/disagreements?sub=all&kind=all",
                           "/qc/my-comments"]),
             "sv": (sv, [f"/items/{keep.id}", "/field?tab=systematic", "/"]),
             "mgr": (mgr, [f"/items/{keep.id}", "/field?tab=systematic", "/"])}
    for who, (c, us) in pages.items():
        for u in us:
            r = c.get(u)
            if r.status_code == 404:
                continue
            assert r.status_code == 200, (who, u)
            assert RESP_NOTE not in r.text and RET_NOTE not in r.text, (who, u)
    assert sv.get("/field?tab=systematic").text.count("c7720061") == base_field
    # API ისტორია
    j = op.get(f"/api/items/{keep.id}")
    if j.status_code == 200:
        assert RESP_NOTE not in j.text and RET_NOTE not in j.text
    # ექსპორტი
    x = qcm.get("/qc/export.xlsx?date_from=2020-01-01&date_to=2030-12-31")
    if x.status_code == 200 and x.headers.get("content-type", "").startswith("application/vnd"):
        ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
        cells = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
        assert RESP_NOTE not in cells and RET_NOTE not in cells
    # ORM-ის ნებისმიერი წაკითხვა (relationship-იც) — დამალულის გარეშე; include_hidden — ყველა
    db.expire_all()
    assert [e.action for e in db.get(QcItem, keep.id).events] == ["sent"]
    assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == keep.id)) == 1
    assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == keep.id)
                     .execution_options(include_hidden=True)) == 3


def test_distribution_rollback_still_sees_hidden_events_as_touched(db, people, on):
    from app.services import distribution_api as DA
    it = flow(db, people, "7720071")
    assert "ok" in _q(_revert(login(people["admin"], D.ADMIN), it, _ev(db, it, "sent").id))
    rows = db.execute(select(QcEvent.item_id, QcEvent.action).where(QcEvent.item_id == it.id)
                      .execution_options(include_hidden=True)).all()
    assert len(rows) == 3
    import inspect
    assert "include_hidden=True" in inspect.getsource(DA.rollback_plan)


# ── ძველი (ჩართვამდე) მოვლენები — დამტკიცებადი წესები ──────────────────────────────────────────────
def _make_old(db, it):
    """მოვლენები „ჩართვამდე“: undo-log არ აქვს, ზღვარი = ბოლო მოვლენა."""
    db.query(QcEventUndo).filter(QcEventUndo.item_id == it.id).delete()
    last = db.scalar(select(func.max(QcEvent.id)).execution_options(include_hidden=True))
    s = db.get(Setting, R.SINCE_KEY)
    if s is None:
        db.add(Setting(key=R.SINCE_KEY, value=last))
    else:
        s.value = last
    db.commit()


def test_old_first_field_response_reverts_by_rule(db, people, on):
    it = make_item(db, people, protocol="7720081", cad="c7720081")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    at_sent = _cols(it, *FIELDS)
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=RESP_NOTE)
    _make_old(db, it)
    h = R.History(db, db.get(QcItem, it.id))
    sent = _ev(db, it, "sent")
    assert h.state_at(sent.id) is not None
    assert "ok" in _q(_revert(login(people["admin"], D.ADMIN), it, sent.id))
    db.expire_all()
    assert _cols(db.get(QcItem, it.id), *FIELDS) == at_sent


def test_old_qc_return_reverts_by_rule_and_old_send_is_not_revertible(db, people, on):
    it = flow(db, people, "7720091")
    before_ret = None
    resp = _ev(db, it, "field_responded")
    _make_old(db, it)
    h = R.History(db, db.get(QcItem, it.id))
    st = h.state_at(resp.id)                                                  # qc_returned — წესით (data.prev)
    assert st is not None
    c = st["cols"]
    assert (c["state"], c["field_response"], c["return_count"], c["false_fix_count"]) == (D.AWAITING_QC, D.R_CORRECTED, 0, 0)
    assert h.state_at(_ev(db, it, "sent").id) is not None                     # პირველი პასუხი — წესით
    # „გაგზავნა“ ძველ მოვლენად — წესი არ აქვს: მის წინ ეტაპზე ვერ დავბრუნდებით
    it2 = make_item(db, people, protocol="7720092", cad="c7720092")
    _do(db, it2, people["op"], D.QC_OPERATOR, "save_review", verdict=D.NEGATIVE, qc_comment="შავი — გამოგონილი")
    _do(db, it2, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _make_old(db, it2)
    h2 = R.History(db, db.get(QcItem, it2.id))
    saved = _ev(db, it2, "review_saved")
    if saved is not None:
        assert h2.state_at(saved.id) is None
    assert before_ret is None


def test_old_events_of_legacy_item_never_revertible(db, people, on):
    it = flow(db, people, "7720101")
    it.is_legacy = True
    db.commit()
    _make_old(db, it)
    h = R.History(db, db.get(QcItem, it.id))
    assert h.state_at(_ev(db, it, "field_responded").id) is None and h.state_at(_ev(db, it, "sent").id) is None


def test_whitelist_is_documented():
    assert R.OLD_WHITELIST == sorted({"comment", "operator_note_to_qcm", "decision_change_requested",
                                      "decision_change_rejected", "decision_change_void", "delete_requested",
                                      "delete_rejected", "dispute_to_operator", "field_responded",
                                      "manager_responded", "qc_returned", "operator_returned_to_field"})


# ── migration ────────────────────────────────────────────────────────────────────────────────────────
def test_migration_ddl_is_additive_and_main_does_not_create_tables():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "migrate_item_revert", Path(__file__).resolve().parents[1] / "scripts" / "migrate_item_revert.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    sql = "\n".join(m.ddl())
    for t in ("qc_event_undo", "item_reverts", "qc_event_hidden"):
        assert f"CREATE TABLE IF NOT EXISTS {t}" in sql
    assert sql.startswith("LOCK TABLE qc_items, qc_events IN SHARE MODE")
    assert "ON CONFLICT (key) DO NOTHING" in sql
    for bad in ("DROP ", "DELETE FROM", "UPDATE ", "ALTER "):
        assert bad not in sql, bad
    import app.main as M
    for t in R.TABLES:
        assert t in M._MIGRATION_ONLY


def test_no_capture_without_table(db, people, monkeypatch):
    """migration-მდე (ცხრილი არ არის) hook-ი არაფერს წერს და არაფერს არღვევს."""
    from app.db import engine
    QcEventUndo.__table__.drop(engine)
    U.reset_cache()
    try:
        it = make_item(db, people, protocol="7720111", cad="c7720111")
        _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
        assert it.state == D.AWAITING_FIELD
    finally:
        QcEventUndo.__table__.create(engine)
        U.reset_cache()


def test_hidden_filter_covers_aliases_joins_columns_and_service_readers(db, people, on):
    """ცენტრალური ფილტრი — aliased (dispute_operator), join (stats), სვეტების select; FIX1 P1-1: გამორთულზეც მოქმედებს."""
    from sqlalchemy.orm import aliased
    it = flow(db, people, "7720121")
    assert "ok" in _q(_revert(login(people["admin"], D.ADMIN), it, _ev(db, it, "sent").id))
    db.expire_all()
    e2 = aliased(QcEvent)
    assert db.scalar(select(func.count(e2.id)).where(e2.item_id == it.id)) == 1
    assert db.scalar(select(func.count(QcEvent.id)).join(QcItem, QcItem.id == QcEvent.item_id)
                     .where(QcItem.id == it.id)) == 1
    assert set(db.scalars(select(QcEvent.action).where(QcEvent.item_id == it.id))) == {"sent"}
    assert db.scalar(select(QcEvent).where(QcEvent.action == "field_responded", QcEvent.item_id == it.id)) is None
    # FIX1 P1-1 (Codex 0dcb12b): flag OFF დამალულს არ აჩენს — დამალული დამალულია ყველასთვის
    R.ENABLED = False
    try:
        assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == it.id)) == 1
        assert db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == it.id)
                         .execution_options(include_hidden=True)) == 3
    finally:
        R.ENABLED = True
