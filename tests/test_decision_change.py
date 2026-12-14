# -*- coding: utf-8 -*-
"""QC გადაწყვეტილების შეცვლა (2026-11-17, services/decision_change): მოთხოვნა — ოქმის QC ოპერატორი, მიზეზით; განხილვა —
QC მენეჯერი / ადმინი; პირდაპირ — QC მენეჯერი საკუთარ გადაწყვეტილებაზე; განხილვამდე ძველი ძალაშია; მხოლოდ ბოლო
გადაწყვეტილება; ველის ახალი პასუხი → მოთხოვნა ბათილი; მთვლელები / სტატისტიკა — მიმდინარე შედეგით, ორმაგად არა;
ერთი ღია მოთხოვნა (ბაზის unique); სრული ისტორია; View As — მხოლოდ ნახვა; ფუნქცია გამორთული → 404.
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import config
from app import domain as D
from app.models import AuditLog, DecisionChangeRequest, EmailMessage, QcEvent, QcItem
from app.services import decision_change as C
from app.services import stats as S
from app.workflow import apply
from tests.conftest import make_item
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _do(db, it, user, role, action, **form):
    db.refresh(it)
    apply(db, it, user, role, action, {"version": it.version, **form})
    db.commit()
    db.refresh(it)


def returned_item(db, people, proto="7900001", by="op"):
    """გამოგზავნილი უარყოფითი → ველი: „შესწორდა“ → AWAITING_QC (გადასამოწმებელი)."""
    it = make_item(db, people, protocol=proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_QC
    return it


def confirmed(db, people, proto="7900001", by="op"):
    it = returned_item(db, people, proto)
    role = D.QC_OPERATOR if by.startswith("op") else D.QC_MANAGER
    _do(db, it, people[by], role, "qc_confirm")
    assert it.state == D.CLOSED and it.close_reason == D.CR_CORRECTED
    return it


def returned(db, people, proto="7900002", by="op"):
    it = returned_item(db, people, proto)
    role = D.QC_OPERATOR if by.startswith("op") else D.QC_MANAGER
    _do(db, it, people[by], role, "qc_return", comment="ისევ აკლია — გამოგონილი")
    assert it.state == D.AWAITING_FIELD and it.return_count == 1 and it.false_fix_count == 1
    return it


def post(c, url, **form):
    return c.post(url, data=form, headers=SAME, follow_redirects=False)


def events(db, it, action):
    return db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == action)
                      .order_by(QcEvent.id)).all()


def snapshot(db, it):
    db.expire_all()
    i = db.get(QcItem, it.id)
    return (i.state, i.close_reason, i.return_count, i.false_fix_count, i.field_response, i.corrected_confirmed)


def test_operator_requests_old_decision_stays_until_review(db, people):
    it = confirmed(db, people)
    before = snapshot(db, it)
    c = login(people["op"], D.QC_OPERATOR)
    r = post(c, f"/items/{it.id}/decision-change", reason="")
    assert "err=" in r.headers["location"] and db.scalar(select(DecisionChangeRequest.id)) is None   # მიზეზი სავალდებულოა
    r = post(c, f"/items/{it.id}/decision-change", reason="ფოტოზე ხარვეზი ისევ ჩანს")
    assert "ok=" in r.headers["location"]
    assert snapshot(db, it) == before                                         # ძველი გადაწყვეტილება ძალაშია
    req = C.pending(db, it.id)
    assert (req.from_decision, req.to_decision, req.requested_by_id) == ("confirm", "return", people["op"].id)
    assert "err=" in post(c, f"/items/{it.id}/decision-change", reason="მეორე").headers["location"]   # ერთი ღია
    ev, = events(db, it, "decision_change_requested")
    assert ev.comment == "ფოტოზე ხარვეზი ისევ ჩანს" and ev.data["request_id"] == req.id
    with login(people["sv"], D.SURVEYOR) as s:                                # QC-ის შიდა მოვლენა ველს არ უჩანს
        assert "ფოტოზე ხარვეზი ისევ ჩანს" not in s.get(f"/items/{it.id}").text


def test_only_item_operator_can_request(db, people):
    it = confirmed(db, people)
    for who, role in (("op2", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR), ("qcm", D.QC_MANAGER),
                      ("coord", D.COORDINATOR)):
        r = post(login(people[who], role), f"/items/{it.id}/decision-change", reason="x")
        assert r.status_code in (303, 403, 404) and "ok=" not in r.headers.get("location", ""), who
    assert db.scalar(select(DecisionChangeRequest.id)) is None


def test_db_unique_one_pending_per_item(db, people):
    it = confirmed(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "პირველი")
    db.commit()
    db.add(DecisionChangeRequest(item_id=it.id, decision_event_id=C.pending(db, it.id).decision_event_id,
                                 from_decision="confirm", to_decision="return", requested_by_id=people["op"].id,
                                 requested_by_role=D.QC_OPERATOR, reason="მეორე", status="pending"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_approve_confirm_to_return_reopens_like_qc_return(db, people):
    it = confirmed(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "ფოტო ისევ აკლია", manager_required=False)
    db.commit()
    rid = C.pending(db, it.id).id
    c = login(people["qcm"], D.QC_MANAGER)
    r = post(c, f"/qc/decision-changes/{rid}/approve", comment="ვეთანხმები")
    assert "ok=" in r.headers["location"]
    db.expire_all()
    i = db.get(QcItem, it.id)
    assert (i.state, i.close_reason, i.return_count, i.false_fix_count, i.field_response) == \
        (D.AWAITING_FIELD, None, 1, 1, None)
    # 2026-11-20 (Codex NO-GO): მიზეზი შიდაა (QC მენეჯერისთვის) — ველს არ გადაეცემა; legacy — test_codex_p1_notes_returned
    assert i.returned_comment is None and not i.corrected_confirmed
    req = db.get(DecisionChangeRequest, rid)
    assert (req.status, req.decided_by_id, req.decision_comment) == ("approved", people["qcm"].id, "ვეთანხმები")
    ev, = events(db, it, "decision_changed")
    assert ev.data["from"] == "confirm" and ev.data["to"] == "return" and "requested_by_id" not in ev.data
    assert events(db, it, "qc_confirmed")                                     # ისტორია არ იშლება
    mail = db.scalars(select(EmailMessage).where(EmailMessage.item_id == it.id)).all()
    assert [m.kind for m in mail] == ["qc_returned"]
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "decision_change_applied")) is not None


def test_reject_keeps_decision_and_needs_reason(db, people):
    it = confirmed(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "მიზეზი")
    db.commit()
    rid, before = C.pending(db, it.id).id, snapshot(db, it)
    c = login(people["qcm"], D.QC_MANAGER)
    assert "err=" in post(c, f"/qc/decision-changes/{rid}/reject", comment="").headers["location"]
    assert "ok=" in post(c, f"/qc/decision-changes/{rid}/reject", comment="გადაწყვეტილება სწორია").headers["location"]
    assert snapshot(db, it) == before and db.get(DecisionChangeRequest, rid).status == "rejected"
    assert events(db, it, "decision_change_rejected")[0].comment == "გადაწყვეტილება სწორია"
    assert "err=" in post(c, f"/qc/decision-changes/{rid}/approve").headers["location"]   # განხილულია


def test_approve_return_to_confirm_restores_counters_and_notifies(db, people):
    it = returned(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "შეცდომით დავაბრუნე")
    db.commit()
    rid = C.pending(db, it.id).id
    r = post(login(people["admin"], D.ADMIN), f"/qc/decision-changes/{rid}/approve")      # ადმინი — უფლებამოსილი
    assert "ok=" in r.headers["location"]
    db.expire_all()
    i = db.get(QcItem, it.id)
    assert (i.state, i.close_reason, i.return_count, i.false_fix_count, i.field_response) == \
        (D.CLOSED, D.CR_CORRECTED, 0, 0, D.R_CORRECTED)
    assert i.corrected_confirmed and i.returned_comment is None
    ev, = events(db, it, "decision_changed")
    assert ev.comment == C.CANCELLED_TEXT and "შეცდომით" not in (ev.comment or "")     # ველს — ნეიტრალური ტექსტი
    assert [m.kind for m in db.scalars(select(EmailMessage).where(EmailMessage.item_id == it.id))][-1] == "return_cancelled"


def test_field_reply_voids_open_request_and_is_not_blocked(db, people):
    it = returned(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "გაუქმება")
    db.commit()
    rid = C.pending(db, it.id).id
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)          # ველი არ იბლოკება
    assert it.state == D.AWAITING_QC
    req = db.get(DecisionChangeRequest, rid)
    db.refresh(req)
    assert req.status == "void" and "ახალი პასუხი" in req.decision_comment
    assert events(db, it, "decision_change_void")
    c = login(people["qcm"], D.QC_MANAGER)
    assert "err=" in post(c, f"/qc/decision-changes/{rid}/approve").headers["location"]


def test_stale_at_approval_becomes_void(db, people):
    it = returned(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "გაუქმება")
    db.commit()
    rid = C.pending(db, it.id).id
    db.execute(QcItem.__table__.update().where(QcItem.id == it.id).values(field_response=D.R_CORRECTED))
    db.commit()                                            # ველის პასუხი მოვლენის გარეშე (ძველი მონაცემი)
    r = post(login(people["qcm"], D.QC_MANAGER), f"/qc/decision-changes/{rid}/approve")
    assert "err=" in r.headers["location"] and db.get(DecisionChangeRequest, rid).status == "void"
    assert snapshot(db, it)[0] == D.AWAITING_FIELD


def test_old_return_without_prev_uses_history_or_blocks(db, people):
    it = returned(db, people)
    ev, = events(db, it, "qc_returned")
    ev.data = {"manager_required": False}                     # ძველი მოვლენა (prev არ ინახებოდა)
    db.commit()
    C.request(db, it, people["op"], D.QC_OPERATOR, "ისტორიით")
    db.commit()
    req, ch = C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    assert ch is not None and snapshot(db, it)[:5] == (D.CLOSED, D.CR_CORRECTED, 0, 0, D.R_CORRECTED)

    it2 = returned(db, people, "7900003")
    ev2, = events(db, it2, "qc_returned")
    ev2.data = {}
    for e in events(db, it2, "field_responded"):
        db.delete(e)                                          # ისტორია არასრულია — წინა პასუხი ვერ დგინდება
    db.commit()
    C.request(db, it2, people["op"], D.QC_OPERATOR, "არასრული")
    db.commit()
    with pytest.raises(C.DecisionChangeError, match="არასრულია"):
        C.approve(db, C.pending(db, it2.id).id, people["qcm"], D.QC_MANAGER)
    db.rollback()
    assert snapshot(db, it2)[:4] == (D.AWAITING_FIELD, None, 1, 1)     # არაფერი გამოგონილა


def test_qcm_direct_change_own_decision_only(db, people):
    own = confirmed(db, people, "7900010", by="qcm")
    other = confirmed(db, people, "7900011", by="op")
    c = login(people["qcm"], D.QC_MANAGER)
    assert "err=" in post(c, f"/items/{own.id}/decision-change/direct", reason="").headers["location"]
    r = post(c, f"/items/{own.id}/decision-change/direct", reason="ხარვეზი რჩება", manager_required="on")
    assert "ok=" in r.headers["location"]
    db.expire_all()
    assert db.get(QcItem, own.id).state == D.AWAITING_FIELD and db.get(QcItem, own.id).manager_required   # 2026-11-19
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == own.id))
    assert req.direct and req.status == "approved" and req.requested_by_id == req.decided_by_id == people["qcm"].id
    # 2026-11-18 (სალომე): ოპერატორის გადაწყვეტილებაც — პირდაპირ, მოთხოვნის გარეშე; მიზეზი სავალდებულოა
    assert "err=" in post(c, f"/items/{other.id}/decision-change/direct", reason="").headers["location"]
    assert snapshot(db, other)[0] == D.CLOSED
    assert "ok=" in post(c, f"/items/{other.id}/decision-change/direct", reason="x").headers["location"]
    db.expire_all()
    r2 = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == other.id))
    assert r2.direct and r2.reason == "x" and r2.decided_by_id == people["qcm"].id and r2.from_decision == C.CONFIRM
    assert any(e.actor_id == people["qcm"].id for e in events(db, other, "decision_changed"))


def test_only_last_decision_and_archived_blocked(db, people):
    it = confirmed(db, people)
    C.request(db, it, people["op"], D.QC_OPERATOR, "1")
    db.commit()
    C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)        # confirm → return
    db.commit()
    db.refresh(it)
    ev, dec = C.last_decision(db, it.id)
    assert ev.action == "decision_changed" and dec == "return"
    C.request(db, it, people["op"], D.QC_OPERATOR, "2 — უკან")                   # ბოლო გადაწყვეტილება — return
    db.commit()
    req, ch = C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    assert ch is not None and snapshot(db, it)[:4] == (D.CLOSED, D.CR_CORRECTED, 0, 0)
    db.execute(QcItem.__table__.update().where(QcItem.id == it.id).values(state=D.ARCHIVED))
    db.commit()
    db.expire_all()
    with pytest.raises(C.DecisionChangeError, match="არქივ"):
        C.request(db, db.get(QcItem, it.id), people["op"], D.QC_OPERATOR, "3")


def test_stats_current_outcome_no_double_count(db, people):
    a = confirmed(db, people, "7900020")
    b = returned(db, people, "7900021")
    base = S.rechecks_by_operator(db)[people["op"].id]
    assert (base["rechecked"], base["confirmed"], base["returned"]) == (2, 1, 1)
    for it in (a, b):
        C.request(db, it, people["op"], D.QC_OPERATOR, "შეცვლა")
        db.commit()
        C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
        db.commit()
    d = S.rechecks_by_operator(db)[people["op"].id]
    assert (d["rechecked"], d["confirmed"], d["returned"], d["changed"]) == (2, 1, 1, 2)   # a→return, b→confirm
    db.expire_all()
    a2 = db.get(QcItem, a.id)
    assert (a2.return_count, db.get(QcItem, b.id).return_count) == (1, 0)


def test_view_as_is_read_only(db, people):
    it = confirmed(db, people)
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR}, headers=SAME,
                  follow_redirects=False).status_code in (302, 303)
    r = post(a, f"/items/{it.id}/decision-change", reason="View As")
    assert r.status_code == 403 and db.scalar(select(DecisionChangeRequest.id)) is None


def test_detail_context_and_flag_off(db, people, monkeypatch):
    it = confirmed(db, people)
    with login(people["op"], D.QC_OPERATOR) as c:
        r = c.get(f"/items/{it.id}")
        dc = r.context["decision_change"]
        assert dc["decision"] == "confirm" and dc["target"] == "return" and dc["can_request"] and not dc["can_decide"]
    with login(people["sv"], D.SURVEYOR) as s:
        assert s.get(f"/items/{it.id}").context["decision_change"] is None
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", False)
    c = login(people["op"], D.QC_OPERATOR)
    assert post(c, f"/items/{it.id}/decision-change", reason="x").status_code == 404
    assert c.get(f"/items/{it.id}").context["decision_change"] is None
    assert login(people["qcm"], D.QC_MANAGER).get("/api/qc/decision-changes").status_code == 404


# ── HTML: მოთხოვნების გვერდი, მენიუს მრიცხველი, ოქმის გვერდის ფორმები (2026-11-17) ──
def test_requests_page_counter_and_item_forms(db, people):
    it = confirmed(db, people)
    op = login(people["op"], D.QC_OPERATOR)
    page = op.get(f"/items/{it.id}").text
    assert f'action="/items/{it.id}/decision-change"' in page                # ოპერატორის ფორმა
    assert op.get("/qc/decision-changes").status_code == 403                  # სია — მხოლოდ QC მენეჯერი / ადმინი
    post(op, f"/items/{it.id}/decision-change", reason="ფოტო ისევ აკლია — გამოგონილი")
    assert "dc-pending" in op.get(f"/items/{it.id}").text and 'action="/items/' + str(it.id) + '/decision-change"' \
        not in op.get(f"/items/{it.id}").text                                 # ღია მოთხოვნა — ფორმა აღარ ჩანს
    qcm = login(people["qcm"], D.QC_MANAGER)
    r = qcm.get("/qc/decision-changes")
    assert r.status_code == 200 and "ფოტო ისევ აკლია — გამოგონილი" in r.text and r.context["pending"] == 1
    assert 'href="/qc/decision-changes"' in r.text                             # განყოფილების ჩანართი („სტატუსის მოთხოვნები“)
    assert r.context["requests"][0]["protocol_number"] == it.protocol_number
    home = qcm.get("/").text                                                   # მენიუ — ერთი პუნქტი, ჯამური მრიცხველით
    assert 'href="/qc/requests"' in home and 'href="/qc/decision-changes"' not in home
    rid = r.context["requests"][0]["id"]
    assert f"/qc/decision-changes/{rid}/approve" in qcm.get(f"/items/{it.id}").text   # ოქმზეც — განხილვა
    rr = post(qcm, f"/qc/decision-changes/{rid}/reject", comment="სწორია", back="/qc/decision-changes")
    assert rr.headers["location"].startswith("/qc/decision-changes")
    assert qcm.get("/qc/decision-changes?status=rejected").context["requests"][0]["status"] == "rejected"
    assert qcm.get("/qc/decision-changes").context["pending"] == 0


def test_requests_page_off_without_flag(db, people, monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", False)
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert qcm.get("/qc/decision-changes").status_code == 404
    assert 'href="/qc/decision-changes"' not in qcm.get("/").text


def test_item_head_link_to_decision_card(db, people):
    it = confirmed(db, people)
    html = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}").text
    # 2026-11-19: ოპერატორის ბმული — ერთიან ბარათზე „გადაწყვეტილების შეცვლის მოთხოვნა“; გადაწყვეტილების ბარათი რჩება
    assert 'class="dc-jump" href="#change-request"' in html and 'id="decision-change"' in html
    assert 'class="dc-jump"' in login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text   # 2026-11-18: სხვისიც იცვლება
    assert "მოთხოვნა იქმნება ოქმის გვერდიდან" in login(people["qcm"], D.QC_MANAGER).get("/qc/decision-changes").text


def test_card_never_empty_legacy_and_others_decision(db, people):
    """ისტორიული ოქმი, გადაწყვეტილება პლატფორმაში (2026-11-18) — შეცვლა დაშვებულია; იმპორტირებული — არა, ახსნით."""
    it = confirmed(db, people)
    it.is_legacy = True
    db.commit()
    op = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}")
    assert op.context["decision_change"]["can_request"] is True and f'action="/items/{it.id}/decision-change"' in op.text
    ev, _ = C.last_decision(db, it.id)
    ev.approx = True                                          # იმპორტირებული (გამოყვანილი) გადაწყვეტილება
    db.commit()
    # 2026-12-14: იმპორტირებული „დადასტურება“ → მხოლოდ „დაბრუნება“ (tests/test_decision_change_imported.py)
    op = login(people["op"], D.QC_OPERATOR).get(f"/items/{it.id}")
    assert op.context["decision_change"]["can_request"] is True
    assert [t["key"] for t in op.context["decision_change"]["targets"] if t["ok"]] == [C.RETURN]
    ev, _ = C.last_decision(db, it.id)
    ev.approx = False
    db.commit()
    qcm = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}")
    assert qcm.context["decision_change"]["can_change"] is True          # 2026-11-18: პირდაპირ, ოპერატორისზეც


def test_legacy_item_full_flow_and_view_as(db, people, monkeypatch):
    """ისტორიულ ოქმზე: ოპერატორის მოთხოვნა → QC მენეჯერის დამტკიცება; არქივი — QC მენეჯერი / ადმინი პირდაპირ,
    ოპერატორი — მოთხოვნით; View As — ღილაკები დამალულია და POST 403."""
    it = confirmed(db, people)
    it.is_legacy = True
    db.commit()
    post(login(people["op"], D.QC_OPERATOR), f"/items/{it.id}/decision-change", reason="ისტორიულზე — გამოგონილი")
    rid = C.pending(db, it.id).id
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/qc/decision-changes/{rid}/approve").headers["location"]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_FIELD
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    p = make_item(db, people, protocol="7999001")
    p.is_legacy = True
    db.commit()
    assert 'arch-btn">წაშლა<' in login(people["op"], D.QC_OPERATOR).get(f"/items/{p.id}").text
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert 'arch-btn">წაშლა (არქივი)<' in login(people[who], role).get(f"/items/{p.id}").text, who
    a = login(people["admin"], D.ADMIN)
    a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=SAME,
           follow_redirects=False)
    assert "arch-btn" not in a.get(f"/items/{p.id}").text
    assert post(a, f"/items/{p.id}/archive", reason="View As").status_code == 403
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/items/{p.id}/archive", reason="ისტორიული — პირდაპირ")        .headers["location"]
    db.expire_all()
    assert db.get(QcItem, p.id).state == D.ARCHIVED
