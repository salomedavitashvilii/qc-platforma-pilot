# -*- coding: utf-8 -*-
"""Manager Review Workflow (2026-11-19): manager_required → AWAITING_FIELD (ამზომველი პასუხობს) → AWAITING_MANAGER
(ნებისმიერი პასუხი) → დადასტურება („არ ვეთანხმები“ → AWAITING_QCM +1, სხვა → AWAITING_QC) / უარყოფა → AWAITING_FIELD;
მენეჯრის საკუთარი პასუხი — თვითდადასტურების გარეშე; manager_required-ის გარეშე — უცვლელი. ისტორიული RETURNED_TO_MANAGER-ის
data migration: dry-run / გამონაკლისები / apply (SHA) / idempotent / rollback. მხოლოდ გამოგონილი მონაცემი."""
import importlib
import json

import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.db import engine
from app.models import DecisionChangeRequest, ItemPerson, QcEvent, QcItem
from app.services import decision_change as C
from app.workflow import WorkflowError, available_actions
from tests.conftest import make_item
from tests.test_decision_change import _do, returned_item


def returned_mr(db, people, proto, response=D.R_CORRECTED):
    it = returned_item(db, people, proto)                                 # უარყოფითი → „შესწორდა“ → AWAITING_QC
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ — გამოგონილი", manager_required="on")
    return it


def test_return_with_manager_goes_to_field_then_manager_then_qc(db, people):
    it = returned_mr(db, people, "7990201")
    assert it.state == D.AWAITING_FIELD and it.manager_required
    assert "manager_approve" not in available_actions(db, it, people["mgr"], D.FIELD_MANAGER)   # პასუხამდე — არა
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_MANAGER                                  # „შესწორდა“-ც — მენეჯერთან
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QC and it.dispute_count == 0


def test_disagree_approved_goes_to_qcm_reject_back_to_field(db, people):
    it = returned_mr(db, people, "7990202")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment="გაასწორე")
    assert it.state == D.AWAITING_FIELD and it.field_response is None
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="მაინც")
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QCM and it.dispute_count == 1


def test_manager_cannot_answer_instead_of_surveyor(db, people):
    """2026-11-20: მენეჯერი ამზომველის ნაცვლად ვერ პასუხობს — პირდაპირი POST-ითაც (საკუთარ დადასტურებას ვერ გამოტოვებს)."""
    it = returned_mr(db, people, "7990203")
    v = it.version
    with pytest.raises(WorkflowError):
        _do(db, it, people["mgr"], D.FIELD_MANAGER, "field_respond", response=D.R_CORRECTED)
    db.rollback()
    db.refresh(it)
    assert it.state == D.AWAITING_FIELD and it.version == v and it.field_response is None
    assert not db.scalars(select(QcEvent).where(QcEvent.item_id == it.id,
                                                QcEvent.action == "manager_responded")).all()
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_MANAGER                                  # ჯერ მენეჯერთან
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment="ფოტო აკლია")
    assert it.state == D.AWAITING_FIELD and it.field_response is None      # უარი → ისევ ამზომველთან
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    assert it.state == D.AWAITING_QC and it.operator_id == people["op"].id   # იმავე QC ოპერატორთან


def test_without_manager_required_flow_unchanged(db, people):
    it = returned_item(db, people, "7990204")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ")
    assert it.state == D.AWAITING_FIELD and not it.manager_required
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_QC                                       # უცვლელი: პირდაპირ QC-ზე


# ── ისტორიული RETURNED_TO_MANAGER — data migration ──
@pytest.fixture
def mig(monkeypatch):
    monkeypatch.setenv("QCP_PERF_DB_URL", "sqlite:///" + engine.url.database)
    import scripts.migrate_returned_to_manager as M
    M = importlib.reload(M)
    return M


def old_returned(db, people, proto, **kw):
    it = returned_mr(db, people, proto)
    it.state = D.RETURNED_TO_MANAGER                                       # ძველი წესით შექმნილი
    db.add(QcEvent(item_id=it.id, actor_id=people["op"].id, actor_role=D.QC_OPERATOR, action="qc_returned",
                   from_state=D.AWAITING_QC, to_state=D.RETURNED_TO_MANAGER))
    for k, v in kw.items():
        setattr(it, k, v)
    db.commit()
    return it


def test_migration_dry_run_apply_idempotent_rollback(db, people, mig, capsys, monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)
    ok = old_returned(db, people, "7990301", manager_visa_comment="ძველი ვიზა — წინა ციკლი")
    leg = make_item(db, people, protocol="7990302")                       # ისტორიული, ძველი პასუხით, ისტორიის გარეშე
    leg.is_legacy, leg.state, leg.manager_required, leg.verdict = True, D.RETURNED_TO_MANAGER, True, D.NEGATIVE
    leg.field_response, leg.field_comment = D.R_DISAGREE, "ფურცლის კომენტარი"
    nomgr = old_returned(db, people, "7990303", field_manager_id=None)
    nosv = old_returned(db, people, "7990304", protocol_creator_id=None)
    for p in list(nosv.people):
        if p.kind == D.P_SURVEYOR:
            nosv.people.remove(p)
    mrf = old_returned(db, people, "7990305", manager_required=False)
    db.commit()
    mig.dry_run()
    out = capsys.readouterr().out
    assert "უსაფრთხო (გადავა): 2" in out and "გამონაკლისი (რჩება): 3" in out
    sha = out.split("SHA-256 (უსაფრთხო: id:version:updated_at): ")[1].split()[0]
    with pytest.raises(SystemExit):                                        # SHA არ ემთხვევა — STOP
        mig.apply(2, "0" * 64)
    db.expire_all()
    assert db.get(QcItem, ok.id).state == D.RETURNED_TO_MANAGER            # არაფერი შეცვლილა
    mig.apply(2, sha)
    tag = capsys.readouterr().out.split("TAG (rollback-ისთვის): ")[1].split()[0]
    db.expire_all()
    for x in (ok, leg):
        i = db.get(QcItem, x.id)
        assert i.state == D.AWAITING_FIELD and i.manager_required and i.field_response is None
        assert i.manager_visa_comment is None                              # ძველი ვიზა — მიმდინარე აღარ
    evo = db.scalars(select(QcEvent).where(QcEvent.item_id == ok.id, QcEvent.action == "state_migrated")).one()
    do = evo.data if isinstance(evo.data, dict) else json.loads(evo.data)
    assert do["prev"]["manager_visa_comment"] == "ძველი ვიზა — წინა ციკლი"       # ისტორიაში — სრულად
    lg = db.get(QcItem, leg.id)
    assert lg.field_comment == "ფურცლის კომენტარი"                          # კომენტარი — უცვლელი
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == leg.id, QcEvent.action == "state_migrated")).one()
    d = ev.data if isinstance(ev.data, dict) else json.loads(ev.data)
    assert d["prev"]["field_response"] == D.R_DISAGREE and d["prev"]["field_comment"] == "ფურცლის კომენტარი"
    for x in (nomgr, nosv, mrf):                                           # გამონაკლისები — ხელუხლებელი
        assert db.get(QcItem, x.id).state == D.RETURNED_TO_MANAGER
    # გადაწყვეტილების შეცვლა: QC-ის დაბრუნების გაუქმება მიგრირებულ ოქმზე — state_migrated არ ბლოკავს
    ev_d, dec = C.last_decision(db, ok.id)
    assert dec == C.RETURN and C.blocked_reason(db, db.get(QcItem, ok.id), ev_d, dec) is None
    mig.dry_run()                                                          # idempotent
    assert "უსაფრთხო (გადავა): 0" in capsys.readouterr().out
    mig.rollback(tag)
    db.expire_all()
    assert db.get(QcItem, ok.id).state == D.RETURNED_TO_MANAGER
    assert db.get(QcItem, leg.id).field_response == D.R_DISAGREE           # წინა მნიშვნელობა დაბრუნდა
    assert db.get(QcItem, ok.id).manager_visa_comment == "ძველი ვიზა — წინა ციკლი"



def test_label_and_old_visa_not_shown_as_current_in_new_cycle(db, people):
    assert D.STATE_LABELS[D.AWAITING_MANAGER] == "მენეჯერის დადასტურება"
    it = returned_mr(db, people, "7990206")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve", comment="ვადასტურებ — პირველი ციკლი")
    assert it.state == D.AWAITING_QC and it.manager_visa_comment == "ვადასტურებ — პირველი ციკლი"
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="მეორე ციკლი", manager_required="on")
    assert it.state == D.AWAITING_FIELD and it.manager_visa_comment is None          # ახალი ციკლი
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "manager_approved")).one()
    assert ev.comment == "ვადასტურებ — პირველი ციკლი"                              # ისტორია — უცვლელი


def test_old_rtm_item_keeps_old_flow_until_migration(db, people):
    """2026-11-20: ძველი RETURNED_TO_MANAGER (migration-მდე) — მენეჯერი პასუხობს ძველი წესით, არაფერი ზიანდება."""
    it = returned_item(db, people, "7990299")
    it.state, it.manager_required = D.RETURNED_TO_MANAGER, True
    db.commit()
    assert "manager_respond" in available_actions(db, it, people["mgr"], D.FIELD_MANAGER)
    assert "field_respond" not in available_actions(db, it, people["sv"], D.SURVEYOR)
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_respond", response=D.R_CORRECTED)
    assert it.state == D.AWAITING_QC and it.operator_id == people["op"].id
