# -*- coding: utf-8 -*-
"""სცენარი C და დადასტურებული ფსევდონიმი — მხოლოდ გამოგონილი მონაცემით."""
import hashlib
import io

import openpyxl
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import DefectCode, PersonAlias, QcItem, User
from app.services import legacy_people as LP
from app.services import legacy_review as LR
from app.services import legacy_write as W
from conftest import make_user
from test_legacy_review import HEAD, MGR, OP, SV, row

HIST_MGR = "ტესტის მენეჯერ"                                     # ისტორიული დაწერილობა (ბოლო „ი“-ს გარეშე)


def book():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = OP
    ws.append(HEAD)
    ws.append(row(1, manager=MGR))                                                     # სუფთა, დახურული
    ws.append(row(2, status="უარყოფითი", codes="GEO-01", manager=MGR))                  # სუფთა, აქტიური
    ws.append(row(3, surveyor="ყოფილი ამზომველი", manager=MGR))                         # დახურული, ყოფილი
    ws.append(row(4, status="უარყოფითი", codes="GEO-01", surveyor="ყოფილი ამზომველი", manager=MGR))  # აქტიური, უცნობი
    ws.append(row(5, status="", manager=MGR))                                           # უსტატუსო
    ws.append(row(6, status="უარყოფითი", codes="GEO-01", manager=HIST_MGR))             # სხვა დაწერილობა
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "admin": make_user(db, "ტესტის ადმინი", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.commit()
    return p


def snapshot_users(db):
    return {u.id: (u.full_name, u.name_key, u.email, u.active, tuple(sorted(u.role_set))) for u in db.scalars(select(User))}


def test_alias_is_additive_checked_and_idempotent(db, env):
    before = snapshot_users(db)
    with pytest.raises(LP.AliasError):
        LP.alias_plan(db, HIST_MGR, "არარსებული", D.FIELD_MANAGER)               # სამიზნე არ არის
    with pytest.raises(LP.AliasError):
        LP.alias_plan(db, HIST_MGR, MGR, D.SURVEYOR)                             # სამიზნეს ეს როლი არ აქვს
    with pytest.raises(LP.AliasError):
        LP.alias_plan(db, SV, MGR, D.FIELD_MANAGER)                              # დაწერილობა სხვისი სახელია
    p = LP.alias_plan(db, HIST_MGR, MGR, D.FIELD_MANAGER)
    assert p["action"] == "add" and p["user_id"] == env["mgr"].id
    assert LP.alias_apply(db, p) is True
    assert LP.alias_plan(db, HIST_MGR, MGR, D.FIELD_MANAGER)["action"] == "exists"
    assert db.scalar(select(func.count()).select_from(PersonAlias)) == 1
    assert snapshot_users(db) == before                                          # მომხმარებელი არ შეცვლილა
    other = make_user(db, "სხვა მენეჯერი", D.FIELD_MANAGER)
    db.commit()
    with pytest.raises(LP.AliasError):
        LP.alias_plan(db, HIST_MGR, other.full_name, D.FIELD_MANAGER)            # უკვე სხვაზეა მიბმული


def test_scenario_c_keeps_closed_history_and_defers_unclear_active(db, env):
    content = book()
    res = LR.analyze(db, content, [OP])
    pl = W.plan(res, W.scenario_c(res, LR.load_decisions(db)), defer_unresolved=True)
    created = {c["current"]["proto"] for c in pl["creates"]}
    deferred = {d["key"][0] for d in pl["deferred"]}
    assert created == {"7000001", "7000002", "7000003"}
    assert deferred == {"7000004", "7000005", "7000006"}                        # აქტიური უცნობით · უსტატუსო · სხვა დაწერილობა
    LP.alias_apply(db, LP.alias_plan(db, HIST_MGR, MGR, D.FIELD_MANAGER))
    res2 = LR.analyze(db, content, [OP])
    pl2 = W.plan(res2, W.scenario_c(res2, LR.load_decisions(db)), defer_unresolved=True)
    assert {c["current"]["proto"] for c in pl2["creates"]} == created | {"7000006"}   # ფსევდონიმით შევიდა
    assert LR.load_decisions(db) == {"decisions": {}, "rules": {}}                    # სცენარი ბაზაში არ ჩაიწერა
    run = W.run_import(db, content, [OP], env["admin"], expected_sha=hashlib.sha256(content).hexdigest(),
                       defer_unresolved=True, scenario="C")
    items = {i.protocol_number: i for i in db.scalars(select(QcItem))}
    assert run.item_count == 4 and run.source["scenario"] == "C"
    former = items["7000003"]
    assert former.state == D.CLOSED and [(p.user_id, p.name) for p in former.surveyors] == [(None, "ყოფილი ამზომველი")]
    assert items["7000006"].field_manager_id == env["mgr"].id and items["7000006"].state == D.AWAITING_FIELD
    assert "7000004" not in items and "7000005" not in items
