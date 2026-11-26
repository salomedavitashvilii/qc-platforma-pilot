# -*- coding: utf-8 -*-
"""T-052 — აუზის / run-ის დროები თბილისის დროით (`local_dt`); ბაზაში დრო უცვლელია. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest

from app import domain as D
from app import templating as T
from app.models import DistributionRun
from conftest import make_user
from test_distribution_api import _login

UTC = dt.timezone.utc


@pytest.fixture
def server_utc(monkeypatch):
    monkeypatch.setattr(T, "LOCAL_TZ", UTC)            # Render: სერვერის ზონა UTC


def test_local_dt_utc_server(server_utc):
    assert T.local_dt(dt.datetime(2026, 11, 26, 13, 16, 1)) == "26.11.2026 17:16"          # naive UTC → +4
    assert T.local_dt(dt.datetime(2026, 11, 26, 21, 30)) == "27.11.2026 01:30"              # დღის გადასვლა
    assert T.local_dt(dt.datetime(2026, 11, 26, 13, 16, tzinfo=UTC)) == "26.11.2026 17:16"  # aware (მონიტორინგი)
    assert T.local_dt(None) == "" and T.local_dt(dt.date(2026, 11, 26)) == "26.11.2026"


def test_local_dt_tbilisi_server_no_double_shift(monkeypatch):
    monkeypatch.setattr(T, "LOCAL_TZ", T.TBILISI)       # ლოკალური Windows — თბილისი: გადაწევა არ ხდება
    assert T.local_dt(dt.datetime(2026, 11, 26, 17, 16)) == "26.11.2026 17:16"
    assert T.local_dt(dt.datetime(2026, 11, 26, 13, 16, tzinfo=UTC)) == "26.11.2026 17:16"


def test_run_page_shows_tbilisi_history_unchanged(db, server_utc):
    qcm = make_user(db, "QC მენეჯერი T052", D.QC_MANAGER)
    run = DistributionRun(created_at=dt.datetime(2026, 11, 26, 13, 16, 1), params={"ranges": []}, seed=0,
                          item_count=0, source_info={"source": "pool"})
    db.add(run)
    db.commit()
    c = _login(qcm, D.QC_MANAGER)
    assert "26.11.2026 17:16" in c.get(f"/distribution/runs/{run.id}").text
    db.refresh(run)
    assert run.created_at == dt.datetime(2026, 11, 26, 13, 16, 1)                          # ბაზაში — უცვლელი
    hist = c.get("/distribution").text                                                      # T-054: ისტორიაც `|local_dt`
    assert "26.11.2026 17:16" in hist and "26.11.2026 13:16" not in hist
