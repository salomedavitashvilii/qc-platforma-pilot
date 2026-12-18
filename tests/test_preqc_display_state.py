"""One displayed Pre-QC status (= Pre-QC Desktop `store.presentation_state`) on the detail page, list, filter, counters and
statistics. The stored status, score and blocking stay as received. Synthetic data only."""
import copy
import re

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import PreqcValidation
from app.services import preqc_stats
from app.services.preqc_present import STATE_LABELS, display_state
from test_preqc_access import login
from test_preqc_ui_marks import payload, receive_all, validator_rows


def found(severity, advisory=False, code="GIS_GAP"):
    return {"code": code, "severity": severity, "critical": False, "advisory": advisory,
            "official_code": None, "official_title": None}


def unknown(advisory):
    return found("unknown", advisory, "GIS_FOUND")


WARN, FAIL = found("warn"), found("fail", code="GIS_OVERLAP")

# (protocol, stored status, score, counts, findings) → displayed state. The first case is the reported one: PASS/100 with one WARN.
CASES = [
    ("9100001", "pass", 100, (0, 1, 0), [WARN], "warn"),
    ("9100002", "pass", 100, (1, 0, 0), [FAIL], "fail"),
    ("9100003", "warn", 80, (1, 1, 0), [WARN, FAIL], "fail"),
    ("9100004", "review", 95, (0, 1, 1), [unknown(False), WARN], "warn"),
    ("9100005", "review", 95, (0, 0, 1), [unknown(False)], "review"),
    ("9100006", "pass", 100, (0, 0, 1), [unknown(False)], "review"),
    ("9100007", "pass", 100, (0, 0, 1), [unknown(True)], "pass"),
    ("9100008", "pass", 100, (0, 0, 1), [unknown(None)], "pass"),
    ("9100009", "pass", 95, (0, 0, 0), [], "pass"),
    ("9100010", "fail", 60, (0, 0, 0), [], "fail"),
    ("9100011", "warn", 80, (0, 0, 0), [], "warn"),
    # QA PR #61: the stored counters disagree with the findings → the findings decide, as on Desktop
    ("9100012", "pass", 100, (0, 0, 0), [unknown(False)], "review"),                      # P2-01
    ("9100013", "pass", 100, (0, 0, 0), [WARN], "warn"),                                  # P2-02
    ("9100014", "pass", 100, (0, 0, 0), [WARN, FAIL], "fail"),                            # P2-02
    ("9100015", "pass", 100, (0, 0, 0), [unknown(True)], "pass"),
    ("9100016", "pass", 100, (1, 1, 0), [], "pass"),
]


def build(n, case):
    number, status, score, counts, findings, _ = case
    p = payload(n, number, status, score, False, counts)
    p["findings"] = copy.deepcopy(findings)
    return p


def test_labels_are_the_desktop_ones():
    assert STATE_LABELS == {"fail": "გასასწორებელი", "warn": "შენიშვნა", "review": "ხელით შესამოწმებელი", "pass": "მზადაა"}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_rule_and_payload_is_not_changed(case):
    p = build(1, case)
    before = copy.deepcopy(p)
    assert display_state(p) == case[-1] and p == before


@pytest.mark.parametrize("findings", [[], [WARN], [FAIL], [unknown(False)]])
def test_field_pending_status_stays_pending(findings):
    assert display_state({"result": {"status": None, "counts": {"fail": 0, "warn": 2, "unknown": 0}}, "findings": findings}) is None


def test_counters_are_used_only_without_a_findings_list():
    assert display_state({"result": {"status": "pass", "counts": {"fail": 0, "warn": 1, "unknown": 0}}}) == "warn"


def test_detail_list_filter_counters_and_statistics_agree(db, people):
    sent = [build(n, c) for n, c in enumerate(CASES, 1)]
    receive_all(db, *sent)
    want = {s: sum(c[-1] == s for c in CASES) for s in STATE_LABELS}
    with login(people["admin"], D.ADMIN) as c:
        section, rows = validator_rows(c.get("/preqc").text)
        for p, case in zip(sent, CASES):
            mark = f'<span class="tag pq-status pq-{case[-1]}">{STATE_LABELS[case[-1]]}</span>'
            assert mark in rows[case[0]], case
            page = c.get(f"/preqc/received/{p['validation_id']}").text
            assert mark in page.split('class="pq-verdict"', 1)[1].split("</div>", 1)[0], case
            stored = page.split("Validator-ის შიდა სტატუსი</dt>", 1)[1].split("</dd>", 1)[0]
            assert f"· {case[1].upper()}<" in stored and f"{case[2]}/100" in page       # technical values stay as received
        for state, label in STATE_LABELS.items():
            assert f'aria-label="{label}: {want[state]}.' in section
            _, found = validator_rows(c.get(f"/preqc?v_status={state}").text)
            assert set(found) == {x[0] for x in CASES if x[-1] == state}
        stats = c.get("/preqc/stats").text
        for state, label in STATE_LABELS.items():
            assert re.search(rf'<div class="k">{label}</div><div class="v">{want[state]}</div>', stats)

    class Ctx:
        user, role = people["admin"], D.ADMIN
    st = preqc_stats.compute(db, Ctx, {})
    assert st["by_status"] == want
    assert (st["unknown_checks"], st["unknown_items"]) == (5, 5)                          # the UNKNOWN metric keeps its meaning
    db.expire_all()
    kept = {v.validation_id: v.payload["result"] for v in db.scalars(select(PreqcValidation))}
    assert all(kept[p["validation_id"]] == p["result"] for p in sent)


@pytest.mark.usefixtures("preqc_kept_history")
def test_history_uses_the_same_status(db, people):
    old = build(1, CASES[0])
    new = build(2, (CASES[0][0], "pass", 100, (0, 0, 0), [], "pass"))
    new["checked_at"] = "2026-11-04T10:15:00+04:00"
    receive_all(db, old, new)
    with login(people["admin"], D.ADMIN) as c:
        page = c.get(f"/preqc/received/{new['validation_id']}").text
    assert STATE_LABELS["pass"] in page.split('class="pq-verdict"', 1)[1].split("</div>", 1)[0]
    row = re.search(r'<li class="pq-history-row">.*?</li>', page, re.S).group(0)
    assert f'pq-warn">{STATE_LABELS["warn"]}</span>' in row and "100/100" in row
