# -*- coding: utf-8 -*-
"""ისტორიული Excel-ის ჩაწერა და გაუქმება — მხოლოდ სინთეტიკური მონაცემით."""
import hashlib
import io

import openpyxl
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import DefectCode, ImportRun, Presence, QcEvent, QcItem, User
from app.services import legacy_import as L
from app.services import legacy_review as LR
from app.services import legacy_write as W
from conftest import make_user
from test_legacy_review import HEAD, MGR, OP, SV, row

EXISTING = "7000007"


def book():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    ws.append(row(1))                                                     # დასრულებული
    ws.append(row(2, status="უარყოფითი"))                                 # დაუსრულებელი — ველზე
    ws.append(row(3, status="რეკომენდაცია", j="გავითვალისწინებთ"))         # თანმიმდევრული: პასუხი →
    ws.append(row(3, status="რეკომენდაცია", j="გავითვალისწინებთ", fixed=True))   # → დადასტურდა
    ws.append(row(5))
    ws.append(row(5))                                                     # სრულიად იდენტური
    ws.append(row(7))                                                     # პლატფორმაში უკვე არის
    ws.append(row(8, status="უარყოფითი", added=None))                     # დაუსრულებელი, თარიღის გარეშე
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def env(db):
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "admin": make_user(db, "ტესტის ადმინი", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.add(QcItem(protocol_number=EXISTING, cadcode="999.01.01.01.001.007", kind=D.SYSTEMATIC, state=D.PENDING))
    db.commit()
    return p


def decide_all(db, admin, content):
    res = LR.analyze(db, content, [MGR])
    for cat in {i["cat"] for i in res["issues"]}:
        opt = next(o for o in LR.CATS[cat][1] if not LR.OPT[o][1])
        LR.set_rule(db, admin, cat, "add_history_note" if cat.startswith("exists_") else opt)
    return res


def n_items(db):
    return db.scalar(select(func.count()).select_from(QcItem))


def test_disabled_even_when_everything_decided(db, env):
    content = book()
    decide_all(db, env["admin"], content)
    before = n_items(db)
    with pytest.raises(PermissionError):
        W.run_import(db, content, [MGR], env["admin"], expected_sha=hashlib.sha256(content).hexdigest())
    assert n_items(db) == before


def test_pending_problem_blocks(db, env, monkeypatch):
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    content, before = book(), n_items(db)
    with pytest.raises(W.PlanError):
        W.run_import(db, content, [MGR], env["admin"], expected_sha=hashlib.sha256(content).hexdigest())
    assert n_items(db) == before and db.scalar(select(func.count()).select_from(ImportRun)) == 0


def test_import_isolated_rerun_safe_and_rollback(db, env, monkeypatch):
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    content = book()
    sha = hashlib.sha256(content).hexdigest()
    decide_all(db, env["admin"], content)
    users_before = db.scalar(select(func.count()).select_from(User))
    run = W.run_import(db, content, [MGR], env["admin"], expected_sha=sha)
    assert run.kind == "legacy_xlsx" and run.item_count == 5           # 1, 2, 3 (გაერთიანდა), 5 (იდენტური), 8
    assert db.scalar(select(func.count()).select_from(User)) == users_before
    items = {i.protocol_number: i for i in db.scalars(select(QcItem).where(QcItem.legacy_source.like("xlsx:%")))}
    assert set(items) == {"7000001", "7000002", "7000003", "7000005", "7000008"}
    for it in items.values():
        assert it.is_legacy and it.legacy_extra["import_run"] == run.id and it.legacy_extra["snapshot"]
        assert all((e.data or {}).get("import_run") == run.id for e in it.events)
    merged = items["7000003"]
    assert merged.state == D.CLOSED and [e.action for e in merged.events].count("legacy_history") == 1
    assert len(items["7000005"].legacy_extra["rows"]) == 2
    nodate = items["7000008"]
    assert nodate.checked_at is None and nodate.first_sent_at is not None and nodate.legacy_extra["sent_at_import_time"]
    assert items["7000002"].operator_id == env["op"].id
    existing = db.scalar(select(QcItem).where(QcItem.protocol_number == EXISTING))
    assert not existing.is_legacy and existing.state == D.PENDING and existing.version == 1
    assert [e.action for e in existing.events] == ["legacy_note"]

    with pytest.raises(W.PlanError):                                  # ხელახლა — ყველა უკვე არსებობს → გადასაწყვეტია
        W.run_import(db, content, [MGR], env["admin"], expected_sha=sha)
    assert n_items(db) == 6

    # პლატფორმაში შესრულებული სამუშაო ბლოკავს; ნახვა — არა
    db.add(QcEvent(item_id=items["7000002"].id, actor_id=env["sv"].id, actor_role=D.SURVEYOR, action="comment",
                   comment="ახალი სამუშაო"))
    db.add(Presence(item_id=items["7000001"].id, user_id=env["sv"].id, role=D.SURVEYOR))
    db.commit()
    pl = W.rollback_plan(db, run.id)
    assert {b["protocol"] for b in pl["blocked"]} == {"7000002"} and len(pl["delete"]) == 4 and len(pl["notes"]) == 1
    with pytest.raises(W.PlanError):
        W.rollback(db, run.id, env["admin"], expected_hash="stale")
    blocked_id = items["7000002"].id
    W.rollback(db, run.id, env["admin"], expected_hash=pl["hash"])
    db.expire_all()
    assert {i.protocol_number for i in db.scalars(select(QcItem))} == {EXISTING, "7000002"}
    assert db.scalar(select(QcItem).where(QcItem.protocol_number == EXISTING)).events == []
    assert db.get(ImportRun, run.id).report["rolled_back"]["blocked"] == [blocked_id]
    with pytest.raises(W.PlanError):
        W.rollback_plan(db, run.id)


def test_old_importer_deletes_only_its_own_records(db, env):
    db.add(QcItem(protocol_number="8000001", cadcode="999.02.01.01.001.001", is_legacy=True, legacy_source=MGR))
    db.add(QcItem(protocol_number="8000002", cadcode="999.02.01.01.001.002", is_legacy=True,
                  legacy_source="xlsx:" + MGR, legacy_extra={"import_run": 1}))
    db.add(QcItem(protocol_number="8000003", cadcode="999.02.01.01.001.003", is_legacy=True,
                  legacy_source=MGR, legacy_extra={"import_run": 2}))
    db.commit()
    assert [db.get(QcItem, i).protocol_number for i in L.own_legacy_ids(db)] == ["8000001"]
