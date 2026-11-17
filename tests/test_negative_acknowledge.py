# -*- coding: utf-8 -*-
"""უარყოფით შენიშვნაზე „გავითვალისწინებთ“ (2026-11-17, სალომე): ამზომველი და პასუხისმგებელი საველე მენეჯერი;
„შესწორდა“ / „არ ვეთანხმები“ — უცვლელი; რეკომენდაციის იგივე დამუშავება (QC-ის დადასტურება → „გათვალისწინებულია“,
false-fix არა); ისტორია; QC ოპერატორთან ჩანს; admin/settings-ის კონფიგურაცია (ბაზაში) პატივდება — ძველი ჩანაწერი და
პარამეტრი თავისით არ იცვლება. მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import QcEvent, QcItem, Setting
from app.workflow import WorkflowError, apply
from tests.conftest import make_item
from tests.test_preqc_access import login


def act(db, it, user, role, action, **form):
    db.refresh(it)
    apply(db, it, user, role, action, {"version": it.version, **form})
    db.commit()
    db.refresh(it)


def negative(db, people, proto):
    it = make_item(db, people, protocol=proto)
    act(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    return it


def test_surveyor_and_manager_can_acknowledge_negative(db, people):
    a = negative(db, people, "7950001")
    act(db, a, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    b = negative(db, people, "7950002")
    act(db, b, people["mgr"], D.FIELD_MANAGER, "field_respond", response=D.R_ACKNOWLEDGE)
    for it in (a, b):
        assert it.state == D.AWAITING_QC and it.field_response == D.R_ACKNOWLEDGE
        ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "field_responded"))
        assert ev.data == {"response": D.R_ACKNOWLEDGE}                            # ისტორია
    with login(people["sv"], D.SURVEYOR) as c:                                     # ფორმაში — სამი არჩევანი
        page = c.get(f"/items/{negative(db, people, '7950003').id}")
        assert [r for r in page.context["responses"]] == [D.R_CORRECTED, D.R_ACKNOWLEDGE, D.R_DISAGREE]
    with login(people["op"], D.QC_OPERATOR) as c:                                  # QC ოპერატორთან ჩანს
        assert D.RESPONSE_LABELS[D.R_ACKNOWLEDGE] in c.get(f"/items/{a.id}").text


def test_qc_confirm_closes_as_acknowledged_and_corrected_unchanged(db, people):
    ack = negative(db, people, "7950011")
    act(db, ack, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    act(db, ack, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert ack.close_reason == D.CR_ACKNOWLEDGED and ack.state == D.CLOSED
    fix = negative(db, people, "7950012")
    act(db, fix, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    act(db, fix, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert fix.close_reason == D.CR_CORRECTED                                      # „შესწორდა“ — როგორც ადრე
    ret = negative(db, people, "7950013")
    act(db, ret, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    act(db, ret, people["op"], D.QC_OPERATOR, "qc_return", comment="მაინც გასასწორებელია")
    assert ret.return_count == 1 and ret.false_fix_count == 0                      # false-fix მხოლოდ „შესწორდა“-ზე


def test_disagree_unchanged(db, people):
    it = negative(db, people, "7950021")
    with pytest.raises(WorkflowError):
        act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE)   # კომენტარი სავალდებულოა
    act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="ფოტო არის")
    assert it.state == D.AWAITING_MANAGER


def test_stored_setting_is_respected_and_old_records_untouched(db, people):
    old = negative(db, people, "7950031")
    act(db, old, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    act(db, old, people["op"], D.QC_OPERATOR, "qc_confirm")
    row = db.get(Setting, "allowed_responses")
    row.value = {**row.value, D.NEGATIVE: [D.R_CORRECTED, D.R_DISAGREE]}          # ბაზის ძველი პარამეტრი
    db.commit()
    it = negative(db, people, "7950032")
    with pytest.raises(WorkflowError):
        act(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_ACKNOWLEDGE)
    db.expire_all()
    assert db.get(QcItem, old.id).close_reason == D.CR_CORRECTED
