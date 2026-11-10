"""Accepted UNKNOWN presentation tally; synthetic findings, no source access."""
from copy import deepcopy

import pytest

from app.services.preqc_present import present


@pytest.mark.parametrize("critical", [True, False, None])
@pytest.mark.parametrize("advisory", [True, False, None])
@pytest.mark.parametrize("severity", ["fail", "warn", "unknown", "pass"])
def test_unknown_tally_preserves_status_and_snapshot(critical, advisory, severity):
    payload = {
        "result": {"status": "review", "blocking": True, "score": 100},
        "findings": [{"code": "GIS_GAP", "severity": severity,
                      "critical": critical, "advisory": advisory}],
    }
    before = deepcopy(payload)
    out = present("synthetic-validation", payload)
    assert out["counts"]["manual_blocking"] == int(
        severity == "unknown" and bool(critical) and not advisory)
    assert out["counts"]["blocking"] == int(
        severity == "fail" and bool(critical) and not advisory)
    assert out["items"][0]["severity"] == severity
    assert payload == before
