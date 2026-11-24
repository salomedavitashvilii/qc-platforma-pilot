"""Synthetic-only benchmark guards and aggregate reporting; no performance thresholds."""
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine

from scripts import build_demo_db as demo
from scripts import smoke_perf as perf


def test_non_temporary_target_rejected_before_marker_read(tmp_path, monkeypatch):
    monkeypatch.setattr(perf.tempfile, "gettempdir", lambda: str(tmp_path / "allowed"))
    reads = []
    monkeypatch.setattr(demo, "read_marker", lambda p: reads.append(p))
    with pytest.raises(ValueError, match="temporary"):
        perf.checked_demo(tmp_path / "outside")
    assert reads == []


def test_marker_and_45000_count_required(tmp_path, monkeypatch):
    monkeypatch.setattr(perf.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(demo, "read_marker", lambda p: None)
    with pytest.raises(ValueError, match="45000"):
        perf.checked_demo(tmp_path / "empty")
    monkeypatch.setattr(demo, "read_marker", lambda p: {"items": 400})
    with pytest.raises(ValueError, match="45000"):
        perf.checked_demo(tmp_path / "small")


def test_meter_observes_both_engines():
    meter = perf.SqlMeter()
    engines = [create_engine("sqlite://"), create_engine("sqlite://")]
    event.listen(Engine, "before_cursor_execute", meter.statement)
    try:
        for engine in engines:
            with engine.connect() as connection:
                connection.execute(text("select 1"))
        assert meter.count == 2
    finally:
        event.remove(Engine, "before_cursor_execute", meter.statement)
        for engine in engines:
            engine.dispose()


def test_report_preserves_all_five_samples_and_medians():
    samples = [{"ms": t, "sql": n} for t, n in zip([100, 2, 4, 3, 1], [9, 5, 7, 6, 8])]
    info = {"sha": "synthetic", "dirty": False, "system": "test", "versions": "test",
            "fixture": {"items": 45000, "sha256": "synthetic", "marker": {"seed": 1}}}
    row = {"scenario": "search", "role": "admin", "path": "/qc?protocol=9500000",
           "htmx": True, "samples": samples}
    report = perf.render_report(info, [row])
    assert "| 3.000 | 7 | 100, 2, 4, 3, 1 | 9, 5, 7, 6, 8 |" in report
    assert "(HTMX)" in report and "fresh-process" in report
