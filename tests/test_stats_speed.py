# -*- coding: utf-8 -*-
"""სტატისტიკის აჩქარება (2026-11-17): QC მენეჯერის გადაწყვეტილებები ერთ გამოთვლაში ერთხელ იკითხება; „კრიტიკული“
(EXISTS) = ძველი IN-ქვემოთხოვნის შედეგი, უარყოფილი კოდის გათვალისწინებით. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

from sqlalchemy import func, select

from app import domain as D
from app.models import DefectCode, QcEvent, QcItem, QcItemCode
from app.routes.stats import compute
from app.services import code_decisions as CD
from app.services import stats as S
from tests.conftest import ctx, make_item


def _data(db, people):
    db.add_all([DefectCode(code="GEO-01", name="g", group="g", severity="Critical"),
                DefectCode(code="DOC-01", name="d", group="g", severity="Major")])
    now = dt.datetime.now()
    items = []
    for n, codes in enumerate((["GEO-01"], ["DOC-01"], ["GEO-01", "DOC-01"], ["GEO-01"])):
        it = make_item(db, people, f"68100{n}", f"c{n}")
        it.state, it.verdict, it.checked_at, it.first_sent_at, it.is_legacy = D.CLOSED, D.NEGATIVE, now, now, n == 3
        db.add_all([QcItemCode(item_id=it.id, code=c) for c in codes])
        items.append(it)
    db.add(QcEvent(item_id=items[2].id, action="qcm_field_right", data={"code_decisions": {"GEO-01": "field_right"}}))
    db.commit()
    return items


def test_critical_exists_equals_old_in_subquery(db, people):
    items = _data(db, people)
    for source in ("new", "all", "legacy"):
        cond = S.conditions(ctx(people["qcm"], D.QC_MANAGER), {"source": source}, db=db)
        old = set(db.scalars(select(QcItem.id).where(cond, QcItem.id.in_(S._crit_item_ids(db)))))
        new = set(db.scalars(select(QcItem.id).where(cond, S._crit_exists(db))))
        assert old == new, source
    assert set(db.scalars(select(QcItem.id).where(S._crit_exists(db)))) == {items[0].id, items[3].id}  # #2 — უარყოფილი


def test_code_decisions_read_once_per_stats_request(db, people, monkeypatch):
    _data(db, people)
    calls = {"n": 0}
    real = CD._latest

    def counted(d):
        calls["n"] += 1
        return real(d)
    monkeypatch.setattr(CD, "_latest", counted)
    out = compute(db, ctx(people["qcm"], D.QC_MANAGER), S.parse_filters({"source": "all"}))
    assert calls["n"] == 1 and out["kpi"]["critical"] == 2
    assert CD._CACHE not in db.info                                  # ქეში გამოთვლის შემდეგ ქრება
    calls["n"] = 0
    CD.latest(db), CD.latest(db)
    assert calls["n"] == 2                                           # ბლოკის გარეთ — ყოველთვის ახალი წაკითხვა
