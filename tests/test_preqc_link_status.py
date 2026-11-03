"""Pre-QC (Admin, backend): read-time link reason, list mark, Tbilisi day filter, case-insensitive code search.
Template-independent (the UI renders `preqc_link`). Synthetic data only; reading pages writes nothing."""
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import ItemPerson, PreqcValidation, QcEvent, QcItem
from app.services.preqc_ingest import LINK_AMBIGUOUS, LINK_NONE, LINK_UNIQUE, link_status, link_statuses
from conftest import make_item
from test_preqc_access import login
from test_preqc_ui_marks import UNLINKED_MARK, payload, receive_all, validator_rows


def add_case(db, people, protocol, cad, count=None):
    item = make_item(db, people, protocol=protocol, cad=cad)
    if count is not None:
        db.add(QcEvent(item_id=item.id, actor_id=people["admin"].id, action="assigned", to_state=D.PENDING,
                       data={"source": D.IMPORT_SOURCE_DISTRIBUTOR, "protocol_count": count}))
        db.commit()
    return item


def admin_rows(people, query=""):
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc" + query).text
    body = html.split('<section id="validator-results"', 1)[1].split("</section>", 1)[0]
    if 'class="mono">' not in body:                                          # empty result
        return {}
    return validator_rows(html)[1]


def test_link_statuses_three_kinds(db, people):
    one = add_case(db, people, "7400001", "synthetic-a")
    add_case(db, people, "7400002", "synthetic-b")
    add_case(db, people, "7400002", "synthetic-c")                          # one number, two cadastral codes
    st = link_statuses(db, ["7400001", "7400002", "7400003"])
    assert st["7400001"] == {"kind": LINK_UNIQUE, "count": 1, "item_id": one.id}
    assert st["7400002"] == {"kind": LINK_AMBIGUOUS, "count": 2, "item_id": None}
    assert st["7400003"] == {"kind": LINK_NONE, "count": 0, "item_id": None}


def test_one_cadcode_with_several_protocols_links_each_number_separately(db, people):
    a = add_case(db, people, "7400101", "202.01.01.01.001.001")
    b = add_case(db, people, "7400102", "202.01.01.01.001.001")             # same cadastral code, next protocol
    st = link_statuses(db, ["7400101", "7400102"])
    assert (st["7400101"]["item_id"], st["7400102"]["item_id"]) == (a.id, b.id)


def test_range_hint_for_multi_protocol_excel_row(db, people):
    first = add_case(db, people, "7500010", "synthetic-range", count=3)       # covers 7500010..7500012
    assert link_status(db, "7500011") == {"kind": LINK_NONE, "count": 0, "item_id": None, "range_items": [first.id]}
    assert link_status(db, "7500012")["range_items"] == [first.id]
    assert link_status(db, "7500013")["range_items"] == []
    assert link_status(db, "7500010")["kind"] == LINK_UNIQUE


def test_admin_list_mark_follows_current_state_not_receipt_time(db, people):
    p = payload(1, "7600001", "fail", 100, True, (2, 2, 1))
    receive_all(db, p)
    assert UNLINKED_MARK in admin_rows(people)["7600001"]                    # not imported yet
    add_case(db, people, "7600001", "synthetic-late")
    assert UNLINKED_MARK not in admin_rows(people)["7600001"]                # imported later → matched
    add_case(db, people, "7600001", "synthetic-late-2")
    assert UNLINKED_MARK in admin_rows(people)["7600001"]                    # now ambiguous
    db.expire_all()
    assert db.get(PreqcValidation, p["validation_id"]).item_id is None       # never written


def test_detail_pages_and_list_write_nothing(db, people):
    item = add_case(db, people, "7900003", "synthetic-ro")
    p = payload(1, "7900003", "fail", 100, True, (1, 0, 0))
    receive_all(db, p)

    def counts():
        db.expire_all()
        return tuple(db.scalar(select(func.count()).select_from(m)) for m in (PreqcValidation, QcItem, ItemPerson))
    before = counts()
    with login(people["admin"], D.ADMIN) as c:
        assert c.get("/preqc").status_code == 200
        assert c.get("/preqc/received/" + p["validation_id"]).status_code == 200
        assert c.get(f"/preqc/validator/{item.id}").status_code == 200
    assert counts() == before and db.get(PreqcValidation, p["validation_id"]).payload == p


@pytest.mark.parametrize("checked_at,day,present", [
    ("2026-11-03T22:30:00Z", "2026-11-04", True),          # 02:30 in Tbilisi, next calendar day
    ("2026-11-03T22:30:00Z", "2026-11-03", False),
    ("2026-11-03T19:59:59Z", "2026-11-03", True),          # 23:59:59 in Tbilisi
    ("2026-11-04T01:00:00+04:00", "2026-11-04", True),      # 21:00 UTC the day before
])
def test_day_filter_uses_tbilisi_time(db, people, checked_at, day, present):
    add_case(db, people, "7910001", "synthetic-day")
    receive_all(db, payload(1, "7910001", "warn", 82, False, (0, 1, 0), checked_at))
    assert ("7910001" in admin_rows(people, "?v_day=" + day)) == present


@pytest.mark.parametrize("query,present", [
    ("doc-01", True), ("DOC-01", True), ("doc_001", True), (" gis_overlap ", True), ("geo-02", True),
    ("DOC", False), ("missing", False),
])
def test_code_search_is_case_insensitive_and_exact(db, people, query, present):
    add_case(db, people, "7920001", "synthetic-code")
    receive_all(db, payload(1, "7920001", "fail", 40, True, (1, 1, 1)))
    assert ("7920001" in admin_rows(people, "?v_code=" + query)) == present


# ── release fix: bounded range hint (performance) ─────────────────────────────
def test_range_hint_window_boundary(db, people):
    from app.services.preqc_ingest import RANGE_HINT_SPAN
    near = add_case(db, people, str(9100000 - (RANGE_HINT_SPAN - 1)), "synthetic-near", count=RANGE_HINT_SPAN)
    add_case(db, people, str(9100000 - RANGE_HINT_SPAN), "synthetic-far", count=RANGE_HINT_SPAN + 5)
    assert link_status(db, "9100000")["range_items"] == [near.id]        # a longer row outside the window: no hint


def test_range_hint_is_capped_and_sorted(db, people):
    from app.services.preqc_ingest import RANGE_HINT_LIMIT
    items = [add_case(db, people, str(9200000 - k), "synthetic-cap-%d" % k, count=50) for k in range(1, 26)]
    got = link_status(db, "9200000")["range_items"]
    assert got == sorted(i.id for i in items)[:RANGE_HINT_LIMIT]


def test_range_hint_query_cost_is_bounded(db, people):
    from sqlalchemy import event
    from app.db import engine
    for k in range(60):                                                   # unrelated assigned history
        add_case(db, people, str(9300000 + 5000 + k), "synthetic-unrelated-%d" % k, count=3)
    seen = []

    def grab(conn, cursor, statement, params, *_):
        seen.append(params)
    event.listen(engine, "before_cursor_execute", grab)
    try:
        assert link_status(db, "9300000")["range_items"] == []
    finally:
        event.remove(engine, "before_cursor_execute", grab)
    assert len(seen) <= 3                                                 # link + ≤ 2 bounded chunks


# ── release fix: advisory FAIL is never a Hard Gate reason ────────────────────
def test_advisory_fail_is_not_listed_as_blocking_rule(db, people):
    add_case(db, people, "9400001", "synthetic-adv")
    p = payload(1, "9400001", "fail", 100, True, (2, 0, 0))
    p["findings"] = [
        {"code": "DOC_001", "severity": "fail", "critical": True, "advisory": False,
         "official_code": "DOC-01", "official_title": "სინთეტიკური"},
        {"code": "SYN_ADVISORY", "severity": "fail", "critical": True, "advisory": True,
         "official_code": None, "official_title": None}]
    receive_all(db, p)
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc/received/" + p["validation_id"]).text
    rules = html.split("ბლოკირების წესები", 1)[1].split("</div>", 1)[0]
    assert "DOC-01" in rules and "SYN_ADVISORY" not in rules


def test_blocking_flag_without_qualifying_rule_is_stated_not_invented(db, people):
    add_case(db, people, "9400002", "synthetic-adv-only")
    p = payload(1, "9400002", "fail", 100, True, (1, 0, 0))
    p["findings"] = [{"code": "SYN_ADVISORY", "severity": "fail", "critical": True, "advisory": True,
                      "official_code": None, "official_title": None}]
    receive_all(db, p)
    with login(people["admin"], D.ADMIN) as c:
        html = c.get("/preqc/received/" + p["validation_id"]).text
    assert "მიზეზი აქ ვერ დგინდება" in html and "ბლოკირების წესები" not in html
