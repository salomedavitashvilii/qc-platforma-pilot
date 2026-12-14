# -*- coding: utf-8 -*-
"""იმპორტირებული (ძველი ცხრილიდან) გადაწყვეტილების შეცვლა (2026-12-14, სალომე): მხოლოდ „დადასტურება → დაბრუნება“;
QC მენეჯერი / ადმინი — პირდაპირ, ოქმის QC ოპერატორი — მოთხოვნით (მხოლოდ საკუთარ ოქმზე); დანარჩენი შემოწმებები
უცვლელია (დახურული, „გასწორდა“ / „გათვალისწინებულია“, მერე მდგომარეობა არ შეცვლილა). მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import DecisionChangeRequest, QcEvent, QcItem
from app.services import decision_change as C
from tests.test_decision_change import SAME, confirmed, events, on, post, returned, snapshot  # noqa: F401
from tests.test_preqc_access import login


def _import(db, it, how="approx"):
    """ბოლო გადაწყვეტილება → „იმპორტირებული“: დრო გამოყვანილია (approx) ან ავტორი უცნობია (actor_id NULL)."""
    ev, _ = C.last_decision(db, it.id)
    if how == "approx":
        ev.approx = True
    else:
        ev.actor_id, ev.actor_role = None, None
    db.commit()
    return ev


@pytest.mark.parametrize("how", ["approx", "no_actor"])
def test_manager_returns_imported_confirm_directly(db, people, how):
    it = confirmed(db, people)
    ev = _import(db, it, how)
    dc = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").context["decision_change"]
    assert dc["can_change"] is True and dc["blocked"] is None
    assert [t["key"] for t in dc["targets"] if t["ok"]] == [C.RETURN]
    r = post(login(people["qcm"], D.QC_MANAGER), f"/items/{it.id}/decision-change/direct",
             reason="შესწორება არ არის — გამოგონილი", to="return", surveyor_note="ფოტო ისევ აკლია — გამოგონილი")
    assert "ok=" in r.headers["location"], r.headers["location"]
    st, cr, rc, ff, resp, cc = snapshot(db, it)
    assert (st, cr, resp, cc) == (D.AWAITING_FIELD, None, None, False)
    assert (rc, ff) == (1, 1)                       # ჩვეულებრივი დაბრუნების წესით (იყო 0 / 0)
    ch, = events(db, it, "decision_changed")
    assert ch.data["decision_event_id"] == ev.id and ch.data["from"] == "confirm" and ch.data["to"] == "return"
    assert ch.data["prev"]["field_response"] == D.R_CORRECTED
    assert ch.comment == "ფოტო ისევ აკლია — გამოგონილი"            # ველს — მხოლოდ ამზომველის განმარტება
    with login(people["sv"], D.SURVEYOR) as s:                 # შიდა მიზეზი ველს არ უჩანს
        assert "შესწორება არ არის — გამოგონილი" not in s.get(f"/items/{it.id}").text


def test_admin_returns_imported_confirm_directly(db, people):
    it = confirmed(db, people)
    _import(db, it)
    req, ch = C.change_directly(db, db.get(QcItem, it.id), people["admin"], D.ADMIN, "გამოგონილი მიზეზი", to="return")
    db.commit()
    assert ch is not None and snapshot(db, it)[0] == D.AWAITING_FIELD


def test_operator_requests_on_own_imported_item(db, people):
    it = confirmed(db, people)
    _import(db, it)
    before = snapshot(db, it)
    c = login(people["op"], D.QC_OPERATOR)
    assert c.get(f"/items/{it.id}").context["decision_change"]["can_request"] is True
    r = post(c, f"/items/{it.id}/decision-change", reason="არ შესწორებულა — გამოგონილი", to="return")
    assert "ok=" in r.headers["location"]
    assert snapshot(db, it) == before                          # განხილვამდე არაფერი იცვლება
    rid = C.pending(db, it.id).id
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/qc/decision-changes/{rid}/approve").headers["location"]
    assert snapshot(db, it)[0] == D.AWAITING_FIELD


def test_operator_cannot_request_on_others_imported_item(db, people):
    it = confirmed(db, people)
    _import(db, it)
    c = login(people["op2"], D.QC_OPERATOR)
    assert C.can_request(db, db.get(QcItem, it.id), people["op2"], D.QC_OPERATOR) is False
    r = post(c, f"/items/{it.id}/decision-change", reason="x", to="return")
    assert "ok=" not in r.headers.get("location", "")
    assert db.scalar(select(DecisionChangeRequest.id)) is None
    it.operator_id = None                                      # ოპერატორი მიწერილი არ არის → არავის მოთხოვნა
    db.commit()
    item = db.get(QcItem, it.id)
    assert C.can_request(db, item, people["op"], D.QC_OPERATOR) is False
    with pytest.raises(C.DecisionChangeError, match="მხოლოდ ოქმის QC ოპერატორს"):
        C.request(db, item, people["op"], D.QC_OPERATOR, "x", to="return")
    db.rollback()


def test_imported_confirm_other_targets_refused(db, people):
    it = confirmed(db, people)
    _import(db, it)
    for to in ("close_no_fix",):
        with pytest.raises(C.DecisionChangeError, match="მხოლოდ დაბრუნება"):
            C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "x", to=to)
        db.rollback()
    assert snapshot(db, it)[0] == D.CLOSED


def test_imported_return_stays_locked(db, people):
    it = returned(db, people)
    _import(db, it)
    dc = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").context["decision_change"]
    assert dc["can_change"] is False and "იმპორტირებულია" in dc["blocked"]
    with pytest.raises(C.DecisionChangeError, match="იმპორტირებულია"):
        C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "x", to="confirm")
    db.rollback()


def test_imported_confirm_other_checks_still_apply(db, people):
    """იმპორტის შემდეგ შეცვლილი მდგომარეობა / არასწორი დახურვის მიზეზი / არქივი → დაბლოკილია."""
    it = confirmed(db, people)
    _import(db, it)
    it.close_reason = None                                     # დახურვის მიზეზი უცნობია
    db.commit()
    assert C.blocked_reason(db, it, *C.last_decision(db, it.id)) == "დადასტურების შემდეგ ოქმის მდგომარეობა შეიცვალა."
    it.close_reason = D.CR_CORRECTED
    db.add(QcEvent(item_id=it.id, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER, action="state_fixed",
                   from_state=D.CLOSED, to_state=D.AWAITING_QC))
    db.commit()
    assert C.blocked_reason(db, it, *C.last_decision(db, it.id)) is not None
    it2 = confirmed(db, people, proto="7900009")
    _import(db, it2)
    it2.state = D.ARCHIVED
    db.commit()
    assert C.blocked_reason(db, it2, *C.last_decision(db, it2.id)) == "ოქმი არქივირებულია."


def test_imported_without_author_adds_no_operator_stats_row(db, people):
    """ავტორი უცნობია (actor_id NULL, როლი QC ოპერატორი) → სტატისტიკაში „უპატრონო“ (None) სტრიქონი არ ჩნდება."""
    it = confirmed(db, people)
    ev, _ = C.last_decision(db, it.id)
    ev.actor_id = None
    db.commit()
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "x", to="return")
    db.commit()
    assert None not in C.changed_by_operator(db)


def test_return_of_imported_can_be_undone(db, people):
    """შეცდომით დაბრუნება → უკან „დადასტურება“ (ახალი, პლატფორმის გადაწყვეტილება — ისტორიით)."""
    it = confirmed(db, people)
    _import(db, it)
    before = snapshot(db, it)
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "x", to="return")
    db.commit()
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "შეცდომით", to="confirm")
    db.commit()
    st, cr, rc, ff, resp, cc = snapshot(db, it)
    assert (st, cr, rc, ff, resp, cc) == before


# --- ძველი ცხრილიდან გადმოტანილი ოქმი: გადაწყვეტილების მოვლენა საერთოდ არ აქვს, მხოლოდ legacy_import ---

def legacy_closed(db, people, proto="7900101", reason=D.CR_CORRECTED):
    """გამოგონილი ისტორიული ოქმი: დახურული, ველის პასუხი „შესწორდა“, ისტორიაში მხოლოდ legacy_import (+ legacy_history)."""
    from tests.conftest import make_item
    it = make_item(db, people, protocol=proto)
    it.is_legacy, it.verdict, it.field_response = True, D.NEGATIVE, D.R_CORRECTED
    it.state, it.close_reason, it.corrected_confirmed = D.CLOSED, reason, reason == D.CR_CORRECTED
    db.add(QcEvent(item_id=it.id, approx=True, action="legacy_import", to_state=D.CLOSED,
                   comment="ძველი ცხრილი — გამოგონილი, მწკრივი 1"))
    db.add(QcEvent(item_id=it.id, approx=True, action="legacy_history", comment="გამოგონილი ისტორია"))
    db.commit()
    return it


def test_legacy_import_only_item_manager_returns(db, people):
    it = legacy_closed(db, people)
    ev, dec = C.last_decision(db, it.id)
    assert ev.action == "legacy_import" and dec == C.CONFIRM
    dc = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").context["decision_change"]
    assert dc["can_change"] is True and dc["blocked"] is None
    assert [t["key"] for t in dc["targets"] if t["ok"]] == [C.RETURN]
    r = post(login(people["qcm"], D.QC_MANAGER), f"/items/{it.id}/decision-change/direct",
             reason="არ შესწორებულა — გამოგონილი", to="return", surveyor_note="გთხოვთ გაასწოროთ — გამოგონილი")
    assert "ok=" in r.headers["location"], r.headers["location"]
    st, cr, rc, ff, resp, cc = snapshot(db, it)
    assert (st, cr, rc, ff, resp, cc) == (D.AWAITING_FIELD, None, 1, 1, None, False)
    ch, = events(db, it, "decision_changed")
    assert ch.data["decision_event_id"] == ev.id and ch.data["prev"]["field_response"] == D.R_CORRECTED
    assert db.get(QcItem, it.id).first_sent_at is not None          # უთარიღო ძველი ოქმი — ველს ახლა უჩანს
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):  # Codex P1: 404 არა — ბარათი და API
        with login(people[who], role) as s:
            page = s.get(f"/items/{it.id}")
            assert page.status_code == 200, who
            assert "გთხოვთ გაასწოროთ — გამოგონილი" in page.text and "არ შესწორებულა — გამოგონილი" not in page.text
            api = s.get(f"/api/items/{it.id}")
            assert api.status_code == 200, who
            assert "არ შესწორებულა — გამოგონილი" not in api.text
    assert None not in C.changed_by_operator(db)


@pytest.mark.parametrize("verdict,resp,reason,cc", [
    (D.NEGATIVE, None, D.CR_CORRECTED, True),                  # Codex P2: ველის პასუხი ძველ ცხრილში არ იყო
    (D.NEGATIVE, D.R_ACKNOWLEDGE, D.CR_CORRECTED, True),       # Codex P2: მიზეზი corrected რჩება (acknowledged არა)
    (D.NEGATIVE, D.R_ACKNOWLEDGE, D.CR_ACKNOWLEDGED, False),
])
def test_legacy_return_undo_restores_exact_state(db, people, verdict, resp, reason, cc):
    it = legacy_closed(db, people, reason=reason)
    it.verdict, it.field_response, it.corrected_confirmed = verdict, resp, cc
    db.commit()
    before = snapshot(db, it)
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "x", to="return")
    db.commit()
    assert snapshot(db, it)[0] == D.AWAITING_FIELD
    dc = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").context["decision_change"]
    assert dc["can_change"] is True and C.CONFIRM in [t["key"] for t in dc["targets"] if t["ok"]]
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "შეცდომით", to="confirm")
    db.commit()
    assert snapshot(db, it) == before


def test_legacy_without_field_people_cannot_be_returned(db, people):
    it = legacy_closed(db, people)
    it.people, it.protocol_creator_id, it.field_manager_id = [], None, None
    db.commit()
    it = db.get(QcItem, it.id)
    assert "დასაბრუნებელი არავინაა" in C.blocked_reason(db, it, *C.last_decision(db, it.id))
    assert C.can_change_directly(db, it, people["qcm"], D.QC_MANAGER) is False


def test_legacy_import_only_item_operator_request_and_undo(db, people):
    it = legacy_closed(db, people)
    before = snapshot(db, it)
    c = login(people["op"], D.QC_OPERATOR)
    assert c.get(f"/items/{it.id}").context["decision_change"]["can_request"] is True
    assert C.can_request(db, db.get(QcItem, it.id), people["op2"], D.QC_OPERATOR) is False
    assert "ok=" in post(c, f"/items/{it.id}/decision-change", reason="გამოგონილი", to="return").headers["location"]
    rid = C.pending(db, it.id).id
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/qc/decision-changes/{rid}/approve").headers["location"]
    assert snapshot(db, it)[0] == D.AWAITING_FIELD
    C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, "შეცდომით", to="confirm")
    db.commit()
    assert snapshot(db, it) == before


@pytest.mark.parametrize("state,reason", [(D.CLOSED, None), (D.CLOSED, D.CR_CLOSED_NO_FIX), (D.ARCHIVED, D.CR_CORRECTED)])
def test_legacy_import_only_other_items_unchanged(db, people, state, reason):
    """დახურვის მიზეზი უცნობია / „გამოსწორების გარეშე“ / არქივი → როგორც ადრე: გადაწყვეტილება არ არის, ღილაკი არა."""
    it = legacy_closed(db, people)
    it.state, it.close_reason = state, reason
    db.commit()
    assert C.last_decision(db, it.id) == (None, None)
    assert C.can_change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER) is False


def test_legacy_name_only_people_cannot_be_returned(db, people):
    """Codex P1 (6151507): ამზომველი / მენეჯერი მხოლოდ სახელით (user_id NULL) → ველზე ვერავინ ნახავს → დაბლოკილია."""
    from app.models import ItemPerson
    it = legacy_closed(db, people)
    it.protocol_creator_id, it.field_manager_id = None, None
    it.people = [ItemPerson(kind=D.P_SURVEYOR, name="გამოგონილი ამზომველი", position=0, is_primary=True),
                 ItemPerson(kind=D.P_MANAGER, name="გამოგონილი მენეჯერი", position=0, is_primary=True)]
    db.commit()
    it = db.get(QcItem, it.id)
    assert "დასაბრუნებელი არავინაა" in C.blocked_reason(db, it, *C.last_decision(db, it.id))
    with pytest.raises(C.DecisionChangeError, match="დასაბრუნებელი არავინაა"):
        C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "x", to="return")
    db.rollback()
    assert snapshot(db, it)[0] == D.CLOSED


@pytest.mark.parametrize("resp,reason,cc", [(None, D.CR_CORRECTED, True), (D.R_ACKNOWLEDGE, D.CR_CORRECTED, True)])
def test_legacy_two_return_undo_cycles_restore_exact_state(db, people, resp, reason, cc):
    """Codex P2 (6151507): მეორე დაბრუნება → გაუქმება — ისევ ზუსტად ისტორიული საწყისი."""
    it = legacy_closed(db, people, reason=reason)
    it.field_response, it.corrected_confirmed = resp, cc
    db.commit()
    before = snapshot(db, it)
    for n in range(2):
        C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, f"x{n}", to="return")
        db.commit()
        assert snapshot(db, it)[0] == D.AWAITING_FIELD
        C.change_directly(db, db.get(QcItem, it.id), people["qcm"], D.QC_MANAGER, f"y{n}", to="confirm")
        db.commit()
        assert snapshot(db, it) == before, n


@pytest.mark.parametrize("days_since_import", [0, 40])
def test_legacy_return_does_not_change_operator_send_counts(db, people, days_since_import):
    import datetime as dt

    from app.services import stats as S

    it = legacy_closed(db, people)
    it.legacy_extra = {"existing_metadata": True}
    ev, _ = C.last_decision(db, it.id)
    now = dt.datetime.now()
    ev.at = now - dt.timedelta(days=days_since_import)
    db.commit()
    operator_id = people["op"].id
    today, import_day = now.date(), ev.at.date()
    before = {day: S.operator_daily(db, operator_id, today=day) for day in (today, import_day)}

    C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "x", to=C.RETURN)
    db.commit()
    db.refresh(it)
    assert it.first_sent_at == ev.at
    assert it.legacy_extra == {"existing_metadata": True, "first_sent_at_from_legacy_return": True}
    with login(people["sv"], D.SURVEYOR) as client:
        assert client.get(f"/items/{it.id}").status_code == 200

    for phase in ("return", "undo"):
        if phase == "undo":
            C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "y", to=C.CONFIRM)
            db.commit()
        assert {day: S.operator_daily(db, operator_id, today=day) for day in before} == before
        assert db.scalar(select(QcItem.id).where(QcItem.id == it.id, S.passed_condition())) is None
        assert it.first_sent_at == ev.at


@pytest.mark.parametrize("old_import_placeholder", [False, True])
def test_legacy_return_preserves_existing_send_timestamp(db, people, old_import_placeholder):
    import datetime as dt

    from app.services import stats as S

    it = legacy_closed(db, people)
    stamp = dt.datetime.now()
    it.first_sent_at = stamp
    it.legacy_extra = {"sent_at_import_time": old_import_placeholder}
    db.commit()
    operator_id = people["op"].id
    before = S.operator_daily(db, operator_id, today=stamp.date())
    assert before["today"] == 1

    C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "x", to=C.RETURN)
    db.commit()
    db.refresh(it)
    assert it.first_sent_at == stamp
    assert it.legacy_extra == {"sent_at_import_time": old_import_placeholder}
    assert S.operator_daily(db, operator_id, today=stamp.date()) == before
    counted = db.scalar(select(QcItem.id).where(QcItem.id == it.id, S.passed_condition()))
    assert counted == (None if old_import_placeholder else it.id)


def test_legacy_undo_keeps_other_targets_blocked_and_voids_stale_request(db, people):
    it = legacy_closed(db, people)
    it.field_response = D.R_ACKNOWLEDGE
    db.commit()
    qcm, operator = people["qcm"], people["op"]

    C.change_directly(db, it, qcm, D.QC_MANAGER, "x", to=C.RETURN)
    db.commit()
    C.change_directly(db, it, qcm, D.QC_MANAGER, "y", to=C.CONFIRM)
    db.commit()
    ev, decision = C.last_decision(db, it.id)
    assert ev.data["imported_origin"] is True
    assert [target["key"] for target in C.targets(db, it, ev, decision) if target["ok"]] == [C.RETURN]
    with pytest.raises(C.DecisionChangeError, match="მხოლოდ დაბრუნება"):
        C.change_directly(db, it, qcm, D.QC_MANAGER, "z", to=C.NOFIX)
    with pytest.raises(C.DecisionChangeError, match="მხოლოდ დაბრუნება"):
        C.request(db, it, operator, D.QC_OPERATOR, "z", to=C.NOFIX)

    pending = DecisionChangeRequest(
        item_id=it.id, decision_event_id=ev.id, from_decision=C.CONFIRM, to_decision=C.NOFIX,
        requested_by_id=operator.id, requested_by_role=D.QC_OPERATOR, reason="z", status="pending",
    )
    db.add(pending)
    db.commit()
    before = snapshot(db, it)
    resolved, event = C.approve(db, pending.id, qcm, D.QC_MANAGER)
    assert resolved.status == "void" and event is None
    assert resolved.decision_comment == C.IMPORTED_RETURN_ONLY
    db.commit()
    assert snapshot(db, it) == before
