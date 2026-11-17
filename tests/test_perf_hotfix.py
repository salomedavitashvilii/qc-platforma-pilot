# -*- coding: utf-8 -*-
"""⚡ წარმადობის hotfix (2026-11-17): გადაწერილი მოთხოვნები **იგივე შედეგს** იძლევა, რაც ძველი —
ხილვადობა (scope), ფილტრის სიები, გვერდებად დაყოფა, „შემდეგი ოქმი“; ახალი ინდექსები ახალ ბაზაზე იქმნება.
მხოლოდ გამოგონილი მონაცემით."""
import datetime as dt

from sqlalchemy import create_engine, exists, func, inspect, or_, select, true
from sqlalchemy.orm import aliased

from app import domain as D
from app import scope
from app.db import Base
from app.models import ItemPerson, QcEvent, QcItem, User
from app.routes.common import paginate, paginate_items
from app.routes.qc import next_pending
from app.services import listfilter as LF
from tests.conftest import ctx, make_item


def _old_person(kind, column, uid):
    ip = aliased(ItemPerson)
    return or_(column == uid, exists().where(ip.item_id == QcItem.id, ip.kind == kind,
                                             ip.user_id == uid).correlate(QcItem))


def _ids(db, cond):
    return set(db.scalars(select(QcItem.id).where(cond)))


def _world(db, people):
    a = make_item(db, people, "6100001", "c1", managers=("mgr",), surveyors=("sv", "sv2"))
    b = make_item(db, people, "6100002", "c2", managers=("mgr2", "mgr"), surveyors=("other", "sv"))   # sv — მეორე
    c = make_item(db, people, "6100003", "c3", managers=("mgr2",), surveyors=("other",))
    d = make_item(db, people, "6100004", "c4", managers=("mgr2",), surveyors=("other",))
    d.protocol_creator_id = people["sv2"].id                                                      # მხოლოდ შემდგენი
    for n, it in enumerate((a, b, c, d)):
        it.updated_at = dt.datetime(2026, 11, 1) + dt.timedelta(hours=n % 2)                      # თანაბარი დრო — რიგს id წყვეტს
    db.commit()
    return a, b, c, d


def test_scope_items_of_equals_old_or_exists(db, people):
    _world(db, people)
    for who in ("sv", "sv2", "other", "mgr", "op"):
        u = people[who]
        assert _ids(db, scope.item_filter(ctx(u, D.SURVEYOR))) == \
            _ids(db, _old_person(D.P_SURVEYOR, QcItem.protocol_creator_id, u.id))
        assert _ids(db, scope.item_filter(ctx(u, D.FIELD_MANAGER))) == \
            _ids(db, _old_person(D.P_MANAGER, QcItem.field_manager_id, u.id))
    assert len(_ids(db, scope.item_filter(ctx(people["sv2"], D.SURVEYOR)))) == 2          # თანაამზომველი + შემდგენი
    # გარე მოთხოვნაში ItemPerson-ის JOIN — ალიასი არ „შეიწოვება“ (by_manager-ის ფორმა)
    n = db.scalar(select(func.count()).select_from(QcItem).join(ItemPerson, ItemPerson.item_id == QcItem.id)
                  .where(scope.item_filter(ctx(people["mgr"], D.FIELD_MANAGER)), ItemPerson.kind == D.P_MANAGER))
    assert n == 3


def test_filter_lists_equal_old_join(db, people):
    _world(db, people)
    for where in (true(), select(QcItem).where(true()).whereclause, QcItem.protocol_number == "6100002",
                  scope.item_filter(ctx(people["sv"], D.SURVEYOR))):
        old_sv = set(db.scalars(select(User.id).where(User.id.in_(
            select(ItemPerson.user_id).join(QcItem, QcItem.id == ItemPerson.item_id)
            .where(where, ItemPerson.kind == D.P_SURVEYOR, ItemPerson.user_id.is_not(None))))))
        assert set(db.scalars(select(User.id).where(LF.person_users(D.P_SURVEYOR, where)))) == old_sv
        assert set(db.scalars(select(User.id).where(LF.item_users(QcItem.field_manager_id, where)))) == \
            set(db.scalars(select(User.id).where(User.id.in_(select(QcItem.field_manager_id).where(where)))))


def test_paginate_items_same_rows_order_total(db, people):
    _world(db, people)
    for order in ((QcItem.updated_at.desc(), QcItem.id.desc()), (QcItem.protocol_number,), (QcItem.id.desc(),)):
        stmt = select(QcItem).where(QcItem.state == D.PENDING).order_by(*order)
        for page in (1, 2, 3, 9):
            old = paginate(db, stmt, page, 3)
            new = paginate_items(db, stmt, page, 3)
            assert [r.id for r in new[0]] == [r.id for r in old[0]] and new[1:] == old[1:]


def test_next_pending_skips_saved(db, people):
    a, b, c, d = _world(db, people)
    op = ctx(people["op"], D.QC_OPERATOR)
    first = next_pending(db, op)
    db.add(QcEvent(item_id=first, action="review_saved", actor_id=people["op"].id, actor_role=D.QC_OPERATOR))
    db.commit()
    assert next_pending(db, op) not in (first, None)
    for it in (a, b, c, d):
        db.add(QcEvent(item_id=it.id, action="review_saved"))
    db.commit()
    assert next_pending(db, op) is None


def test_new_indexes_exist_on_a_fresh_database():
    fresh = create_engine("sqlite://")                               # ცალკე, ცარიელი — რას ქმნის create_all
    Base.metadata.create_all(fresh)
    names = {i["name"] for t in ("qc_items", "qc_events") for i in inspect(fresh).get_indexes(t)}
    assert {"ix_item_new_checked", "ix_item_state_updated", "ix_item_state_kind_draft", "ix_item_operator_sent",
            "ix_event_action_item"} <= names


def test_perf_script_ddl_matches_models_and_is_standalone():
    """scripts/perf_indexes.py — ტექსტი = მოდელის ინდექსები (PostgreSQL); app-ს არ აიმპორტებს; კავშირი — მხოლოდ კითხვით."""
    import importlib.util
    from pathlib import Path

    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex
    path = Path(__file__).resolve().parents[1] / "scripts" / "perf_indexes.py"
    src = path.read_text(encoding="utf-8")
    assert "from app" not in src and "import app" not in src
    assert "default_transaction_read_only=on" in src and "EXPLAIN ANALYZE" not in src.replace("**ANALYZE-ის", "")
    spec = importlib.util.spec_from_file_location("perf_indexes", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    model = {ix.name: str(CreateIndex(ix, if_not_exists=True).compile(dialect=postgresql.dialect()))
             .replace("CREATE INDEX IF NOT EXISTS", "CREATE INDEX CONCURRENTLY IF NOT EXISTS", 1)
             for t in Base.metadata.sorted_tables for ix in t.indexes if ix.name in m.INDEXES}
    assert model == m.INDEXES and set(m.PLANS) == set(m.INDEXES)


def test_server_timing_header_and_slow_log(db, caplog, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    with TestClient(main.app) as c:
        r = c.get("/login")
        assert r.headers["Server-Timing"].startswith("app;dur=")
        monkeypatch.setattr(main, "SLOW_MS", 0)
        with caplog.at_level("WARNING", logger="qcp.perf"):
            c.get("/login?next=/qc%3Fprotocol%3D6100001")
    assert any(m.startswith("slow request GET /login 200") and "6100001" not in m for m in caplog.messages)
