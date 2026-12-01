# -*- coding: utf-8 -*-
"""T-061: scripts/perf_indexes.py --sizes — READ-ONLY, მხოლოდ კატალოგი / pg_stats, მნიშვნელობა არასოდეს იბეჭდება."""
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db import engine
from tests.conftest import make_item

PATH = Path(__file__).resolve().parents[1] / "scripts" / "perf_indexes.py"
pg_only = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="pg_stats / catalog: PostgreSQL only")


def _module():
    spec = importlib.util.spec_from_file_location("perf_indexes_t061", PATH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_sizes_reads_only_catalog_and_stats():
    src = PATH.read_text(encoding="utf-8")
    body = src[src.index("def sizes():"):src.index("def apply(")]
    body = body[body.index('"""', body.index('"""') + 3) + 3:]                # code only, without the docstring
    assert "_connect()" in body and "read_only=False" not in body          # read-only session
    assert "pg_stats" in body and "most_common" not in body and "histogram" not in body
    assert "SELECT *" not in body and "FROM qc_items" not in body           # no table scan, no values
    assert "pgstattuple" not in body.replace("pgstattuple is not used", "")  # Codex: it would read table pages
    assert set(_module().SIZE_TABLES) >= {"qc_items", "qc_events", "item_people"}


@pg_only
def test_sizes_output_has_sizes_and_never_values(db, people, capsys, monkeypatch):
    secret = "T061-საიდუმლო-კომენტარი-ZZZ"
    for i in range(30):
        it = make_item(db, people, protocol=f"61{i:05d}", cad=f"202.61.12.40.{i:03d}.001")
        it.qc_comment = secret
    db.commit()
    with engine.connect() as c:
        c.execute(text("ANALYZE qc_items"))
        c.commit()
    monkeypatch.setenv("QCP_PERF_DB_URL", engine.url.render_as_string(hide_password=False))
    _module().sizes()
    out = capsys.readouterr().out
    assert "qc_items: rows≈" in out and "heap=" in out and "live≈" in out and "qc_comment" in out
    assert secret not in out and "6100001" not in out and "202.61." not in out
