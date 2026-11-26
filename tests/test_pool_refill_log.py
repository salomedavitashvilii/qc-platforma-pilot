# -*- coding: utf-8 -*-
"""T-044 პილოტის მონიტორინგი: ყოველი refill (საკეტის ცდით) → ერთი ლოგის ხაზი trigger / duration_ms / lock_wait_ms /
open_count / assigned_count — PID-ისა და საკადასტრო კოდების გარეშე. მონაცემი — გამოგონილი."""
import logging
import re
import types

import pytest

from app import config
from app import domain as D
from app.services import pool as P
from test_distribution_api import perf, w  # noqa: F401  (fixture)
from test_pool import block, pw, upload  # noqa: F401  (fixture pw)
from test_workflow_2026_11 import ORIGIN, login

PID = "00000000066"
LINE = re.compile(r"^pool refill trigger=(page_open|first_send|poll|admin) duration_ms=\d+ lock_wait_ms=\d+ "
                  r"open_count=\d+ assigned_count=\d+ given=\d+ filling=(true|false)$")


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "qcp.pool" and r.getMessage().startswith("pool refill")]


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.WARNING, logger="qcp.pool")
    return caplog


def _no_leak(lines):
    text = "\n".join(lines)
    assert PID not in text and "202." not in text                                     # PID / საკადასტრო კოდი — არა


def test_page_open_and_poll_triggers(pw, db, logs, monkeypatch):
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    upload(pw, block(pw, "202.99.01.01.001", 4, performers=[perf("ამზომველი ა", PID)]))
    c = login(pw["op"], D.QC_OPERATOR)
    assert c.get("/qc").status_code == 200                                               # page_open
    ls = _lines(logs)
    assert len(ls) == 1 and LINE.match(ls[0]) and "trigger=page_open" in ls[0] and "given=4" in ls[0]
    assert "open_count=0 assigned_count=4" in ls[0]
    upload(pw, block(pw, "202.99.01.01.002", 2, proto0=9100000))
    db.query(P.DistOperatorState).delete()                                               # throttle-ის გარეშე
    db.query(P.QcItem).update({"first_sent_at": P.dt.datetime.now()})
    db.commit()
    assert c.post("/qc/pool/refill", headers=ORIGIN).status_code == 200                   # poll
    ls = _lines(logs)
    assert len(ls) == 2 and LINE.match(ls[1]) and "trigger=poll" in ls[1]
    _no_leak(ls)


def test_first_send_trigger(pw, db, logs):
    from app.routes.pool import after_send
    upload(pw, block(pw, "202.99.01.01.001", 2))
    after_send(db, types.SimpleNamespace(role=D.QC_OPERATOR, viewer=None, user=pw["op"]))
    ls = _lines(logs)
    assert len(ls) == 1 and LINE.match(ls[0]) and "trigger=first_send" in ls[0]
    _no_leak(ls)


def test_admin_and_busy_are_logged(pw, db, logs, monkeypatch):
    upload(pw, block(pw, "202.99.01.01.001", 3))
    r = login(pw["admin"], D.ADMIN).post("/distribution/pool/refill-all", headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303
    ls = _lines(logs)
    assert len(ls) == 1 and LINE.match(ls[0]) and "trigger=admin" in ls[0] and "filling=false" in ls[0]
    monkeypatch.setattr(P.G, "begin_locked", lambda *a, **k: False)                      # საკეტი დაკავებულია
    db.query(P.QcItem).update({"first_sent_at": P.dt.datetime.now()})
    db.commit()
    r = P.refill(db, pw["op"].id, wait_s=0, trigger="page_open")
    assert r["filling"] is True
    ls = _lines(logs)
    assert LINE.match(ls[-1]) and "trigger=page_open" in ls[-1] and "filling=true" in ls[-1]
    _no_leak(ls)


def test_no_line_without_refill(pw, db, logs):
    """საკმარისი რიგი (სწრაფი გზა, საკეტის გარეშე) — refill არ ხდება და ხაზი არ იწერება."""
    assert login(pw["op"], D.QC_OPERATOR).get("/qc").status_code == 200                 # აუზი ცარიელი, visible 0 < 3
    n = len(_lines(logs))
    s = db.get(P.Setting, P.SETTING_KEY)
    s.value = {**s.value, "min_visible": 0}
    db.commit()
    assert login(pw["op"], D.QC_OPERATOR).get("/qc").status_code == 200
    assert len(_lines(logs)) == n
