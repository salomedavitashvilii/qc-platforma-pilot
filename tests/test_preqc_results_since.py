"""QCP_PREQC_RESULTS_SINCE: results checked before that time are hidden from every Pre-QC view, never deleted or
changed. Unset → everything as before. Synthetic data only."""
import datetime as dt

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import AuditLog, PreqcF2Note, PreqcMap, PreqcValidation, Setting
from app.routes import preqc as preqc_routes
from app.services import preqc_stats
from app.services.preqc_ingest import in_period
from test_preqc_access import login
from test_preqc_ingest import sent_case
from test_preqc_review import SAME, approve, payload, receive
from test_preqc_ui_marks import validator_rows

pytestmark = pytest.mark.usefixtures("preqc_case_refs")

SINCE = "2026-11-10T00:00:00+04:00"
OLD_AT, NEW_AT = "2026-11-03T10:15:00+04:00", "2026-11-12T09:00:00+04:00"
OTHER = "9999991"                                             # an old-only protocol without a QC case
ROLES = [("admin", D.ADMIN), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)]


def start(monkeypatch, value=SINCE):
    monkeypatch.setattr(config, "PREQC_RESULTS_SINCE", config._utc_naive(value))


def stored(db):
    db.expire_all()
    return {v.validation_id: (v.checked_at, v.payload_digest, v.item_id) for v in db.scalars(select(PreqcValidation))}


@pytest.fixture
def old(db, people, item):
    sent_case(db, item)
    return receive(db, payload(item.protocol_number, 1, OLD_AT), payload(OTHER, 2, OLD_AT))


def shown(c, item, vid):
    """What one role can reach of one result: list, detail, history, statistics, note context."""
    stats = c.get("/preqc/stats").text
    return {"list": f"/preqc/received/{vid}" in c.get("/preqc").text or f"/preqc/validator/{item.id}" in c.get("/preqc").text,
            "detail": c.get(f"/preqc/received/{vid}").status_code, "case": c.get(f"/preqc/validator/{item.id}").status_code,
            "note": c.get(f"/notes/preqc/{vid}").status_code, "notes": vid in c.get("/notes/preqc").text, "stats": stats}


def test_unset_by_default():
    assert config.PREQC_RESULTS_SINCE is None and in_period(dt.datetime(1990, 1, 1))


@pytest.mark.parametrize("who,role", ROLES)
def test_old_results_are_hidden_and_come_back(db, people, item, old, monkeypatch, who, role):
    before = stored(db)
    with login(people[who], role) as c:
        plain = shown(c, item, old[0])
        assert plain["list"] and plain["notes"] and (plain["detail"], plain["case"], plain["note"]) == (200, 200, 200)
        start(monkeypatch)
        hidden = shown(c, item, old[0])
        assert not hidden["list"] and not hidden["notes"] and (hidden["detail"], hidden["case"], hidden["note"]) == (404, 404, 404)
        assert hidden["stats"] != plain["stats"]
        monkeypatch.setattr(config, "PREQC_RESULTS_SINCE", None)
        assert shown(c, item, old[0]) == plain                                            # reversible
    assert stored(db) == before and len(before) == 2                                      # nothing deleted or changed


def test_statistics_count_only_the_new_period(db, people, item, old, monkeypatch):
    class Ctx:
        user, role = people["admin"], D.ADMIN
    assert preqc_stats.compute(db, Ctx, {})["checks"] == 2
    start(monkeypatch)
    st = preqc_stats.compute(db, Ctx, {})
    assert (st["checks"], st["protocols"], st["unlinked_total"], st["names"]["validations"]) == (0, 0, 0, 0)
    receive(db, payload(item.protocol_number, 3, NEW_AT))
    for f in ({}, {"date_from": "2026-11-01"}):                                           # an earlier filter reveals nothing
        st = preqc_stats.compute(db, Ctx, f)
        assert (st["checks"], st["names"]["validations"]) == (1, 1)
    assert preqc_stats.compute(db, Ctx, {"date_from": "2026-11-20"})["names"]["validations"] == 0


@pytest.mark.parametrize("who,role", ROLES)
def test_new_check_of_an_old_protocol_is_shown_without_its_old_history(db, people, item, old, monkeypatch, who, role):
    start(monkeypatch)
    new, = receive(db, payload(item.protocol_number, 3, NEW_AT))
    late, = receive(db, payload(item.protocol_number, 4, "2026-11-04T10:00:00+04:00"))    # checked before, received after
    with login(people[who], role) as c:
        assert shown(c, item, new)["list"] and shown(c, item, new)["notes"]
        for path in (f"/preqc/validator/{item.id}", f"/preqc/received/{new}"):
            page = c.get(path)
            assert page.status_code == 200 and old[0] not in page.text and late not in page.text
        assert c.get(f"/preqc/received/{late}").status_code == 404
        if role == D.ADMIN:
            _, rows = validator_rows(c.get("/preqc").text)
            assert set(rows) == {item.protocol_number}


# The start is an instant: every offset is compared in UTC, the exact start itself is included.
@pytest.mark.parametrize("checked_at,visible", [
    ("2026-11-09T23:59:59+04:00", False), ("2026-11-10T00:00:00+04:00", True),
    ("2026-11-09T19:59:59Z", False), ("2026-11-09T20:00:00Z", True),
    ("2026-11-10T00:30:00+05:00", False), ("2026-11-09T22:00:00+02:00", True)])
def test_time_zones(db, people, item, monkeypatch, checked_at, visible):
    start(monkeypatch)
    vid, = receive(db, payload(OTHER, 1, checked_at))
    with login(people["admin"], D.ADMIN) as c:
        assert c.get(f"/preqc/received/{vid}").status_code == (200 if visible else 404)
        assert (OTHER in c.get("/preqc").text) is visible
    assert in_period(db.get(PreqcValidation, vid).checked_at) is visible


@pytest.mark.parametrize("value", ["", "2026-11-10", "2026-11-10T00:00:00", "soon"])
def test_unusable_value_filters_nothing(monkeypatch, value):
    start(monkeypatch, value)
    assert config.PREQC_RESULTS_SINCE is None


def test_suspicious_queue(db, people, item, old, monkeypatch):
    base = "/admin/preqc-suspicious"
    with login(people["admin"], D.ADMIN) as c:
        assert approve(c, old[0], 0, text="synthetic").status_code == 303
        assert OTHER in c.get(base).text and item.protocol_number in c.get(base + "?status=approved").text
        assert f'action="{base}/cutoff"' in c.get(base).text
        audits = db.scalar(select(func.count(AuditLog.id)))
        start(monkeypatch)
        for status in ("pending", "approved", "rejected", "archived"):
            page = c.get(f"{base}?status={status}").text
            assert OTHER not in page and item.protocol_number not in page and f'action="{base}/cutoff"' not in page
        assert approve(c, old[1], 0, text="synthetic").status_code == 404                 # a tab left open
        db.expire_all()
        assert db.scalar(select(func.count(AuditLog.id))) == audits and db.get(Setting, "preqc_review_cutoff") is None
        new, = receive(db, payload("9999992", 3, NEW_AT))
        assert "9999992" in c.get(base).text and approve(c, new, 0, text="synthetic").status_code == 303
        monkeypatch.setattr(config, "PREQC_RESULTS_SINCE", None)
        assert item.protocol_number in c.get(base + "?status=approved").text              # the decision was kept


def test_direct_map_and_f2_links(db, people, item, old, monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP", True)
    monkeypatch.setattr(config, "PREQC_F2", True)
    monkeypatch.setattr(preqc_routes.preqc_map, "read", lambda db, vid: {"links": []} if db.get(PreqcMap, vid) else None)
    token, now = db.get(PreqcValidation, old[0]).token_id, dt.datetime(2026, 11, 3)
    db.add(PreqcMap(validation_id=old[0], token_id=token, status="complete", received_at=now, feature_count=0, byte_size=2,
                    body={}, body_digest="0" * 64))
    db.add(PreqcF2Note(validation_id=old[0], token_id=token, state="present", text_json='"synthetic"', char_count=9,
                       nul_count=0, surrogate_count=0, received_at=now))
    db.commit()
    with login(people["admin"], D.ADMIN) as c:
        def codes():
            return (c.get(f"/preqc/received/{old[0]}/map.json").status_code,
                    c.post(f"/preqc/received/{old[0]}/f2", headers=SAME).status_code)
        assert codes() == (200, 200)
        start(monkeypatch)
        assert codes() == (404, 404)


def test_archive_form_from_an_open_tab_is_refused_while_hidden(db, people, item, old, monkeypatch):
    base = "/admin/preqc-suspicious"

    def writes():
        db.expire_all()
        return db.get(Setting, "preqc_review_cutoff"), db.scalar(select(func.count(AuditLog.id)))
    with login(people["admin"], D.ADMIN) as c:
        before, page = writes(), c.get(base).text
        assert before[0] is None and f'action="{base}/cutoff"' in page                    # the tab opened before the filter
        start(monkeypatch)
        r = c.post(base + "/cutoff", headers=SAME, follow_redirects=False)
        assert r.status_code == 303 and "err=" in r.headers["location"] and "ok=" not in r.headers["location"]
        assert writes() == before
        monkeypatch.setattr(config, "PREQC_RESULTS_SINCE", None)
        assert c.get(base).text == page                                                   # still pending, nothing archived
        assert c.post(base + "/cutoff", headers=SAME, follow_redirects=False).status_code == 303
        assert writes()[0] is not None                                                    # without the filter it works as before
