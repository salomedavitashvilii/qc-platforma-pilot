# -*- coding: utf-8 -*-
"""/api/stats → teams (2026-11-17): მენეჯერი → ამზომველი ოქმის მიხედვით; ორი მენეჯერის ამზომველი — ორივეს ქვეშ;
მენეჯერის ჯამი = managers-ის სტრიქონი (არა ამზომველების ჯამი); უფლებები — როგორც managers-ს. გამოგონილი მონაცემი."""
import datetime as dt

from app import domain as D
from app.models import ItemPerson, QcItem
from tests.test_workflow_2026_11 import login


def _item(db, people, proto, managers, surveyors, verdict):
    now = dt.datetime.now()
    it = QcItem(protocol_number=proto, cadcode=f"202.10.01.01.{proto[-3:]}.001", kind=D.SYSTEMATIC,
                operator_id=people["op"].id, field_manager_id=people[managers[0]].id, state=D.AWAITING_FIELD,
                verdict=verdict, checked_at=now, first_sent_at=now)
    it.people = [ItemPerson(kind=D.P_MANAGER, user_id=people[m].id, position=n, is_primary=n == 0)
                 for n, m in enumerate(managers)] + \
                [ItemPerson(kind=D.P_SURVEYOR, user_id=people[s].id, position=n, is_primary=n == 0)
                 for n, s in enumerate(surveyors)]
    db.add(it)
    return it


def test_teams_by_protocol(db, people):
    _item(db, people, "7900001", ["mgr"], ["sv"], D.NEGATIVE)
    _item(db, people, "7900002", ["mgr2"], ["sv", "sv2"], D.POSITIVE)
    _item(db, people, "7900003", ["mgr", "mgr2"], ["sv2"], D.RECOMMENDATION)       # ორი მენეჯერი
    _item(db, people, "7900004", ["mgr"], ["sv", "sv2"], D.POSITIVE)               # ერთ ოქმზე ორი ამზომველი
    db.commit()
    j = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all").json()
    teams = {t["id"]: t for t in j["teams"]}
    a, b = teams[people["mgr"].id], teams[people["mgr2"].id]
    sa = {s["id"]: s for s in a["surveyors"]}
    sb = {s["id"]: s for s in b["surveyors"]}
    assert (sa[people["sv"].id]["checked"], sa[people["sv"].id]["negative"]) == (2, 1)      # 7900001, 7900004
    assert (sa[people["sv2"].id]["checked"], sa[people["sv2"].id]["recommendation"]) == (2, 1)   # 7900003, 7900004
    assert sb[people["sv"].id]["checked"] == 1 and sb[people["sv2"].id]["checked"] == 2      # sv2 — ორივე მენეჯერთან
    assert a["totals"]["checked"] == 3 and sum(s["checked"] for s in a["surveyors"]) == 4  # ჯამი — ოქმებით, არა ჯამი
    mgr_rows = {m["id"]: m for m in j["managers"]}
    assert a["totals"] == mgr_rows[people["mgr"].id] and b["totals"] == mgr_rows[people["mgr2"].id]
    for who, role in (("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER)):
        assert "teams" not in login(people[who], role).get("/api/stats?source=all").json()   # უფლებები — უცვლელი


def test_teams_no_manager_group(db, people):
    _item(db, people, "7910001", ["mgr"], ["sv"], D.NEGATIVE)
    for n, (svs, v) in enumerate(((["sv"], D.NEGATIVE), (["sv", "sv2"], D.POSITIVE))):   # მენეჯერის გარეშე — 2 ოქმი
        now = dt.datetime.now()
        it = QcItem(protocol_number=f"791010{n}", cadcode=f"202.11.01.01.10{n}.001", kind=D.SYSTEMATIC,
                    operator_id=people["op"].id, state=D.AWAITING_FIELD, verdict=v, checked_at=now, first_sent_at=now)
        it.people = [ItemPerson(kind=D.P_SURVEYOR, user_id=people[s].id, position=k, is_primary=k == 0)
                     for k, s in enumerate(svs)]
        db.add(it)
    db.commit()
    j = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all").json()
    none = next(t for t in j["teams"] if t["id"] is None)
    assert none["name"] is None and none["totals"]["checked"] == 2 and none["totals"]["negative"] == 1
    sv = {s["id"]: s for s in none["surveyors"]}
    assert sv[people["sv"].id]["checked"] == 2 and sv[people["sv2"].id]["checked"] == 1
    a = next(t for t in j["teams"] if t["id"] == people["mgr"].id)
    assert a["totals"]["checked"] == 1                                           # მენეჯერთან — მხოლოდ მისი
    assert sum(t["totals"]["checked"] for t in j["teams"]) == j["kpi"]["checked"]   # ორმაგი დათვლა არ არის


def test_manager_row_without_user_counts_as_no_manager(db, people):
    """Codex QA P2: მენეჯერის item_people ჩანაწერი user_id=NULL-ით (მხოლოდ სახელი) — ოქმი „მენეჯერის გარეშე“ ჯგუფშია
    და გუნდების ჯამიდან არ იკარგება; ჩვეულებრივი მენეჯერის ოქმი — უცვლელად."""
    _item(db, people, "7920001", ["mgr"], ["sv"], D.POSITIVE)
    now = dt.datetime.now()
    it = QcItem(protocol_number="7920002", cadcode="202.12.01.01.001.001", kind=D.SYSTEMATIC,
                operator_id=people["op"].id, state=D.AWAITING_FIELD, verdict=D.NEGATIVE, checked_at=now, first_sent_at=now)
    it.people = [ItemPerson(kind=D.P_MANAGER, user_id=None, name="უცნობი მენეჯერი", position=0, is_primary=True),
                 ItemPerson(kind=D.P_SURVEYOR, user_id=people["sv2"].id, position=0, is_primary=True)]
    db.add(it)
    db.commit()
    j = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all").json()
    none = next(t for t in j["teams"] if t["id"] is None)
    assert none["totals"]["checked"] == 1 and none["totals"]["negative"] == 1
    assert [s["id"] for s in none["surveyors"]] == [people["sv2"].id]
    assert next(t for t in j["teams"] if t["id"] == people["mgr"].id)["totals"]["checked"] == 1   # უცვლელი
    assert sum(t["totals"]["checked"] for t in j["teams"]) == j["kpi"]["checked"] == 2
