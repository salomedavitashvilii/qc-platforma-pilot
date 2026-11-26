# -*- coding: utf-8 -*-
"""T-054 — განაწილების გვერდების now()-naive დროები თბილისის დროით (`local_dt`), run-ის „ოპერატორები“ აუზის /
Desktop-ის run-ზე qc_items-დან; კლასიკური run უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

import pytest

from app import domain as D
from app import templating as T
from app.models import DistributionRun, ImportRun, QcItem, SporadicImport
from conftest import make_user
from test_distribution_api import _login

UTC = dt.timezone.utc
AT = dt.datetime(2026, 11, 26, 13, 16, 1)          # naive UTC (Render) → 17:16 თბილისით


@pytest.fixture
def server_utc(monkeypatch):
    monkeypatch.setattr(T, "LOCAL_TZ", UTC)


def _ops(html):
    body = html.split("<th>ოპერატორი</th>", 1)[1].split("</tbody>", 1)[0]
    return [(m[0], re.findall(r'<td class="num">([^<]*)</td>', m[1]))
            for m in re.findall(r"<tr><td>([^<]*)</td>(.*?)</tr>", body, re.S)]


def test_sporadic_and_import_pages_tbilisi(db, server_utc):
    qcm = make_user(db, "QC მენეჯერი T054", D.QC_MANAGER)
    db.add(SporadicImport(at=AT, filename="t054.xlsx", item_count=0, summary={}))
    run = ImportRun(at=AT, kind=D.IMPORT_KIND_DISTRIBUTOR, source={"filename": "t054.xlsx"}, report={}, item_count=0)
    db.add(run)
    db.commit()
    c = _login(qcm, D.QC_MANAGER)
    for url in ("/distribution/sporadic", "/distribution/import", f"/distribution/import/runs/{run.id}"):
        r = c.get(url)
        assert r.status_code == 200, url
        assert "26.11.2026 17:16" in r.text and "26.11.2026 13:16" not in r.text, url
    db.refresh(run)
    assert run.at == AT                                                     # ბაზაში — უცვლელი


def test_pool_run_operators_from_items_classic_unchanged(db):
    qcm = make_user(db, "QC მენეჯერი T054-ბ", D.QC_MANAGER)
    op1 = make_user(db, "ოპერატორი T054-ა", D.QC_OPERATOR)
    op2 = make_user(db, "ოპერატორი T054-ბ", D.QC_OPERATOR)
    pool = DistributionRun(created_at=AT, params={"ranges": []}, seed=0, item_count=3,
                           source_info={"source": "pool"})
    classic = DistributionRun(created_at=AT, params={"date_from": "2026-11-01", "date_to": "2026-11-02"},
                              seed=1, item_count=1,
                              summary={"operators": [{"operator_id": op2.id, "operator": "კლასიკური T054",
                                                      "quota": 5, "protocols": 1, "blocks": 1}]})
    db.add_all([pool, classic])
    db.flush()
    for n, (op, bk) in enumerate(((op1, "b1"), (op1, "b2"), (op2, "b3"))):
        db.add(QcItem(protocol_number=f"T054-{n}", cadcode=f"00.00.00.054.{n:03d}", operator_id=op.id,
                      block_key=bk, distribution_run_id=pool.id))
    db.add(QcItem(protocol_number="T054-C", cadcode="00.00.00.054.100", operator_id=op1.id,
                  distribution_run_id=classic.id))
    db.commit()
    c = _login(qcm, D.QC_MANAGER)
    assert _ops(c.get(f"/distribution/runs/{pool.id}").text) == [
        ("ოპერატორი T054-ა", ["—", "2", "2"]), ("ოპერატორი T054-ბ", ["—", "1", "1"])]
    assert _ops(c.get(f"/distribution/runs/{classic.id}").text) == [("კლასიკური T054", ["5", "1", "1"])]
