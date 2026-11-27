# -*- coding: utf-8 -*-
"""მთავარი გვერდი (2026-11-27): „ყურადღება“-ს სათაური და „ბოლო მოქმედებები“ მოხსნილია ყველა როლზე; საველე მენეჯერს —
ამზომველების სტატისტიკა (სისტემური / სპორადული): „პასუხის მოლოდინში“ და „ცრუ შესწორდა“ (services/home_field).
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest
from sqlalchemy import event

from app import config
from app import domain as D
from app.db import engine
from app.security import Ctx
from app.services import decision_change as C
from app.services import home_field as H
from app.workflow import apply
from tests.conftest import make_item
from tests.test_preqc_access import login

TITLE = "ჩემი ამზომველები"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _do(db, it, user, role, action, **form):
    db.refresh(it)
    apply(db, it, user, role, action, {"version": it.version, **form})
    db.commit()
    db.refresh(it)


def sent(db, people, proto, verdict=D.NEGATIVE, kind=D.SYSTEMATIC, state=D.AWAITING_FIELD, **kw):
    """ველზე გაგზავნილი ოქმი პირდაპირ მდგომარეობით (დათვლის წესის შესამოწმებლად)."""
    it = make_item(db, people, protocol=proto, cad=f"202.51.12.40.001.{proto[-3:]}", **kw)
    it.kind, it.verdict, it.state = kind, verdict, state
    it.first_sent_at = it.checked_at = dt.datetime.now()
    db.commit()
    return it


def responded(db, people, proto, response):
    """რეალური ნაკადი: უარყოფითი → ველი პასუხობს → QC-ის გადამოწმება."""
    it = make_item(db, people, protocol=proto, cad=f"202.51.12.40.002.{proto[-3:]}")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=response)
    assert it.state == D.AWAITING_QC
    return it


def stats(db, people, who="mgr"):
    return H.surveyor_stats(db, Ctx(people[who], D.FIELD_MANAGER))


def row(t, people, who):
    return next((r for r in t["rows"] if r["user_id"] == people[who].id), None)


def test_awaiting_counts_only_negative_or_recommendation_on_the_surveyor(db, people):
    sent(db, people, "8100001", D.NEGATIVE)
    sent(db, people, "8100002", D.RECOMMENDATION)
    sent(db, people, "8100003", D.CLARIFICATION)                                  # კითხვა — არა
    sent(db, people, "8100004", D.NEGATIVE, state=D.AWAITING_MANAGER)              # უკვე უპასუხა — არა
    sent(db, people, "8100005", D.NEGATIVE, state=D.RETURNED_TO_MANAGER)           # მენეჯერთან — არა
    sent(db, people, "8100006", D.NEGATIVE, kind=D.SPORADIC)                      # სპორადული — ცალკე
    sent(db, people, "8100007", D.NEGATIVE, managers=("mgr2",))                   # სხვა მენეჯრის — არა
    a = sent(db, people, "8100008", D.NEGATIVE)
    a.state = D.ARCHIVED                                                          # არქივი — არა
    unsent = sent(db, people, "8100009", D.NEGATIVE)
    unsent.first_sent_at = None                                                   # ველზე არ გაგზავნილა — არა
    db.commit()
    s = stats(db, people)
    sys_, spo = s[D.SYSTEMATIC], s[D.SPORADIC]
    # ორი ამზომველი (sv, sv2) — ოქმი თითოეულთან; „სულ“ — უნიკალური
    assert row(sys_, people, "sv")["awaiting"] == 2 and row(sys_, people, "sv2")["awaiting"] == 2
    assert sys_["total"] == {"awaiting": 2, "false_fix": 0}
    assert spo["total"] == {"awaiting": 1, "false_fix": 0} and row(spo, people, "sv")["awaiting"] == 1
    other = stats(db, people, "mgr2")[D.SYSTEMATIC]
    assert other["total"]["awaiting"] == 1                                       # mgr2 — მხოლოდ საკუთარი


def test_false_fix_corrected_counts_the_protocol_once(db, people):
    it = responded(db, people, "8200001", D.R_CORRECTED)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="არ გასწორდა — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="ისევ — გამოგონილი")
    assert it.false_fix_count == 2 and it.state == D.AWAITING_FIELD
    t = stats(db, people)[D.SYSTEMATIC]
    assert row(t, people, "sv") == {"user_id": people["sv"].id, "name": people["sv"].full_name,
                                    "awaiting": 1, "false_fix": 1}
    assert t["total"] == {"awaiting": 1, "false_fix": 1}


def test_false_fix_after_acknowledge_from_history_and_undo(db, people):
    it = responded(db, people, "8300001", D.R_ACKNOWLEDGE)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="გასასწორებელია — გამოგონილი")
    assert it.false_fix_count == 0                                                # არსებული მთვლელი „გავითვალისწინებთ“-ს არ ითვლის
    assert H.acknowledged_returns(db, Ctx(people["mgr"], D.FIELD_MANAGER)) == {it.id}
    assert stats(db, people)[D.SYSTEMATIC]["total"]["false_fix"] == 1
    # დაბრუნება გაუქმდა (QC მენეჯერი → დადასტურება) — აღარ ითვლება
    C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "შეცდომით დაბრუნდა — გამოგონილი", to="confirm")
    db.commit()
    db.refresh(it)
    assert it.state == D.CLOSED
    assert stats(db, people)[D.SYSTEMATIC]["total"]["false_fix"] == 0
    # ისევ დაბრუნება (decision_changed → return, prev = „გავითვალისწინებთ“) — ისევ ითვლება
    C.change_directly(db, it, people["qcm"], D.QC_MANAGER, "მაინც არ გასწორდა — გამოგონილი", to="return")
    db.commit()
    db.refresh(it)
    assert it.state == D.AWAITING_FIELD
    t = stats(db, people)[D.SYSTEMATIC]
    assert t["total"] == {"awaiting": 1, "false_fix": 1}


def test_confirmed_acknowledge_is_not_false(db, people):
    it = responded(db, people, "8400001", D.R_ACKNOWLEDGE)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert stats(db, people)[D.SYSTEMATIC]["total"] == {"awaiting": 0, "false_fix": 0}


def test_protocol_creator_fallback_and_deputy_scope(db, people):
    it = sent(db, people, "8500001", D.NEGATIVE, surveyors=("other",))
    it.people = [p for p in it.people if p.kind != D.P_SURVEYOR]                  # ამზომველი არ აქვს → შემდგენი
    db.commit()
    t = stats(db, people)[D.SYSTEMATIC]
    assert [r["user_id"] for r in t["rows"]] == [people["other"].id]
    deputy = people["mgr2"]
    deputy.acting_for_id = people["mgr"].id                                       # მონაცვლე → ჩანაცვლებულის scope
    t2 = H.surveyor_stats(db, Ctx(deputy, D.FIELD_MANAGER))[D.SYSTEMATIC]
    assert t2["total"]["awaiting"] == 1


def _queries(db, people):
    count = []
    listener = lambda *a: count.append(1)                                        # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        stats(db, people)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(count)


def test_query_count_is_constant_no_n_plus_one(db, people):
    for n in range(6):
        sent(db, people, f"86000{n:02d}", D.NEGATIVE)
    assert _queries(db, people) == 2                                              # დაბრუნების ისტორია არ არის
    for n in range(3):
        it = responded(db, people, f"86100{n:02d}", D.R_ACKNOWLEDGE)
        _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="გასასწორებელია — გამოგონილი")
    assert _queries(db, people) == 3                                              # + ერთი ისტორიის მოთხოვნა, ოქმზე არა
    assert stats(db, people)[D.SYSTEMATIC]["total"]["false_fix"] == 3


ALL = [("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN), ("mgr", D.FIELD_MANAGER),
       ("sv", D.SURVEYOR), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)]


@pytest.mark.parametrize("who,role", ALL)
def test_home_no_attention_title_no_recent_and_stats_only_for_field_manager(db, people, who, role):
    it = responded(db, people, "8700001", D.R_CORRECTED)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="არ გასწორდა — გამოგონილი")
    r = login(people[who], role).get("/")
    assert r.status_code == 200
    html = r.text
    assert "panel-title" not in html and ">ყურადღება<" not in html
    assert "ბოლო მოქმედებები" not in html and 'class="feed"' not in html and "recent" not in r.context
    assert html.count('class="bento"') == 1 and 'class="bento-side"' in html and 'class="attention"' in html
    if role == D.FIELD_MANAGER:
        assert f"{TITLE} — სისტემური" in html and f"{TITLE} — სპორადული" in html
        assert "პასუხის მოლოდინში" in html and "ცრუ შესწორდა" in html
        assert people["sv"].full_name in html
        assert people["op"].full_name not in html and people["qcm"].full_name not in html   # QC ანონიმურია
    else:
        assert TITLE not in html and "surveyors" not in r.context["data"]
