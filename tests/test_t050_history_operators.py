# -*- coding: utf-8 -*-
"""T-050 — განაწილების ისტორიის „ოპერატორი“: აუზის / Desktop-ის run-ზე ფაქტობრივი რაოდენობა
(განსხვავებული qc_items.operator_id), კლასიკური run — კვოტების რაოდენობა, უცვლელი. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

from app import domain as D
from app.models import DistributionRun, QcItem
from conftest import make_user
from test_distribution_api import _login


def _row(html, run_id):
    m = re.search(rf'<tr><td>{run_id}</td>(.*?)</tr>', html, re.S)
    assert m, run_id
    return re.findall(r'<td class="num">([^<]*)</td>', m.group(1))      # [ოქმი, ნაშთი, ოპერატორი]


def test_pool_run_counts_distinct_operators_classic_unchanged(db):
    qcm = make_user(db, "QC მენეჯერი T050", D.QC_MANAGER)
    op1 = make_user(db, "ოპერატორი T050-ა", D.QC_OPERATOR)
    op2 = make_user(db, "ოპერატორი T050-ბ", D.QC_OPERATOR)
    now = dt.datetime(2026, 11, 20, 9, 0)
    pool = DistributionRun(created_at=now, params={"ranges": [{"from": "2026-11-01", "to": "2026-11-02"}]},
                           seed=0, item_count=3, source_info={"source": "pool"})
    classic = DistributionRun(created_at=now, params={"date_from": "2026-11-01", "date_to": "2026-11-02",
                                                      "operators": {str(op1.id): 5, str(op2.id): 5, "999": 5}},
                              seed=1, item_count=1)
    empty = DistributionRun(created_at=now, params={"ranges": []}, seed=0, item_count=0)
    db.add_all([pool, classic, empty])
    db.flush()
    for n, op in enumerate((op1, op1, op2)):
        db.add(QcItem(protocol_number=f"T050-{n}", cadcode=f"00.00.00.050.{n:03d}", operator_id=op.id,
                      distribution_run_id=pool.id))
    db.add(QcItem(protocol_number="T050-C", cadcode="00.00.00.050.100", operator_id=op1.id,
                  distribution_run_id=classic.id))
    db.commit()

    html = _login(qcm, D.QC_MANAGER).get("/distribution").text
    assert _row(html, pool.id)[2] == "2"          # აუზი: 2 განსხვავებული ოპერატორი (3 ოქმი)
    assert _row(html, classic.id)[2] == "3"       # კლასიკური: კვოტების რაოდენობა, როგორც ადრე
    assert _row(html, empty.id)[2] == "0"
