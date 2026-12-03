"""Independent T-035 contract + Pilot critical regression; synthetic data only.

Run: QCP_AGENT=1 python -m pytest -q tests/test_distributor_import.py -rs
The service fixture skips each dependent case while Backend is absent.
Fixture/self-check and critical Pilot tests never depend on that fixture.
"""
import datetime as dt
import hashlib
import importlib
import json
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import domain as D
from app.db import Base, SessionLocal
from app.main import app
from app.models import (AuditLog, ImportRun, ItemPerson, PersonAlias, QcEvent,
                        QcItem, QcReview, Setting, User, UserRole)
from app.services.people import name_key
from app.workflow import ConflictError, apply
from distributor_fixtures import (HEADER, MANAGERS, OPERATORS, SHEET, SURVEYOR,
                                  case_rows, excel_row, make_case, make_xlsx,
                                  normalized_row)
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

ORIGIN = {"origin": "http://testserver"}
ROUTES = [("GET", "/distribution/import"),
          ("POST", "/distribution/import/preview"),
          ("POST", "/distribution/import/confirm"),
          ("GET", "/distribution/import/runs/999999")]


@pytest.fixture
def svc():
    # Missing service is pending; a broken present service is an ERROR, never skip.
    if importlib.util.find_spec("app.services.distributor_import") is None:
        return pytest.importorskip("app.services.distributor_import",
                                  reason="T-035 Backend not integrated; contract is unverified")
    return importlib.import_module("app.services.distributor_import")


def create_people(db):
    people = {}
    specs = [(f"op{n}", OPERATORS[n], D.QC_OPERATOR) for n in range(3)]
    specs += [(f"mgr{n}", MANAGERS[n], D.FIELD_MANAGER) for n in range(3)]
    specs += [("sv", SURVEYOR, D.SURVEYOR), ("admin", "ტესტის ადმინისტრატორი", D.ADMIN),
              ("qcm", "ტესტის QC მენეჯერი", D.QC_MANAGER),
              ("coord", "ტესტის კოორდინატორი", D.COORDINATOR),
              ("head", "ტესტის უფროსი", D.HEAD_OF_SERVICE)]
    for key, name, role in specs:
        user = User(full_name=name, name_key=name_key(name), email=key+"@example.com",
                    roles=[UserRole(role=role)])
        db.add(user)
        db.flush()
        people[key] = user
    db.add(Setting(key=D.PILOT_IMPORT_SETTING, value={
        "operators": [people["op0"].id, people["op1"].id],
        "managers": [people["mgr0"].id, people["mgr1"].id]}))
    db.commit()
    return people


@pytest.fixture
def pilot(db):
    return create_people(db)


def participants(p):
    return {"operators": [p["op0"].id, p["op1"].id],
            "managers": [p["mgr0"].id, p["mgr1"].id]}


def counts(db):
    return {table.name: db.scalar(select(func.count()).select_from(table))
            for table in Base.metadata.sorted_tables}


def snapshot(db, item_ids=None):
    """Canonical UTF-8 bytes for ALL columns, including JSON, dates, events, people."""
    result = {}
    for table in Base.metadata.sorted_tables:
        q = select(table)
        if item_ids is not None:
            if table.name == "qc_items":
                q = q.where(table.c.id.in_(item_ids))
            elif "item_id" in table.c:
                q = q.where(table.c.item_id.in_(item_ids))
            else:
                continue
        rows = [dict(row._mapping) for row in db.execute(q)]
        result[table.name] = sorted(rows, key=lambda row: json.dumps(row, default=str, sort_keys=True))
    return json.dumps(result, default=str, ensure_ascii=False, sort_keys=True).encode("utf-8")


def login(user, role=None):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": user.id, "role": role or next(iter(user.role_set))},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    return c


def preview(svc, db, pilot, tmp_path, rows=None):
    path = make_xlsx(tmp_path, rows if rows is not None else [excel_row()])
    return svc.prepare(db, path, path.name, pilot["admin"])


def confirm(svc, db, pilot, pv, **kw):
    return svc.confirm(db, pv["token"], pilot["admin"], D.ADMIN,
                       final_confirmed=kw.get("final_confirmed", True))


def classify(svc, db, pilot, tmp_path, case):
    return svc.classify(db, svc.read_file(make_case(tmp_path, case)), participants(pilot))


def stored_item(db, p, n=1, **changes):
    item = QcItem(protocol_number=str(9_000_000+n), cadcode=excel_row(n)[1],
                  operator_id=p["op0"].id, field_manager_id=p["mgr0"].id,
                  protocol_creator_id=p["sv"].id, kind=D.SYSTEMATIC, state=D.PENDING)
    for key, value in changes.items():
        setattr(item, key, value)
    item.people = [ItemPerson(kind=D.P_SURVEYOR, user_id=p["sv"].id, is_primary=True, position=0),
                   ItemPerson(kind=D.P_MANAGER, user_id=item.field_manager_id, is_primary=True, position=0)]
    db.add(item)
    db.commit()
    return item


def seed_f11(db, p):
    items = [stored_item(db, p, 1), stored_item(db, p, 2, operator_id=p["op1"].id),
             stored_item(db, p, 3, field_manager_id=p["mgr1"].id),
             stored_item(db, p, 4, state=D.CLOSED, verdict=D.POSITIVE,
                         qc_comment="Synthetic protected assessment", checked_at=dt.datetime(2026, 10, 29)),
             stored_item(db, p, 5, draft_saved_at=dt.datetime(2026, 10, 29), verdict=D.NEGATIVE)]
    for item in items:
        db.add(QcEvent(item_id=item.id, actor_id=p["op0"].id, actor_role=D.QC_OPERATOR,
                       action="assigned", to_state=item.state, data={"synthetic": True}))
    db.add(QcReview(item_id=items[3].id, reviewer_id=p["qcm"].id,
                    marks=[], comment="Synthetic immutable review"))
    db.commit()
    return [item.id for item in items]


@pytest.mark.parametrize("case", [f"F{i}" for i in range(1, 14)])
def test_synthetic_fixture_producers(tmp_path, case):
    """Runs even without Backend: validate that the future test inputs really exist."""
    path = make_case(tmp_path, case)
    assert path.exists()
    if case == "F13":
        assert path.read_bytes() == b"synthetic invalid workbook"
        return
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        assert book.sheetnames == ["Wrong sheet" if case == "F7" else SHEET]
        rows = list(book.active.iter_rows(values_only=True))
        # Data still has H: openpyxl pads the missing header cell with None.
        assert tuple(rows[0]) == (HEADER[:-1] + (None,) if case == "F8" else HEADER)
        assert len(rows)-1 == len(case_rows(case))
    finally:
        book.close()


def test_F1_twenty_new_four_matrix_cells(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path, case_rows("F1"))
    assert pv["counts"]["new"] == 20 and len(pv["matrix"]) == 4
    assert sum(cell["new"] for cell in pv["matrix"]) == 20
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 20 and counts(db)["qc_items"] == 20


def test_F2_protocol_normalization(svc, tmp_path):
    rows = svc.read_file(make_case(tmp_path, "F2"))
    assert [r["protocol"] for r in rows] == ["9000001", "9000002", "9000003", "9000004"]


@pytest.mark.parametrize("value,valid", [("1234", True), ("999999999", True),
    ("123", False), ("1000000000", False), ("ABC", False), ("nan", False),
    ("inf", False), ("²", False), ("-9000001", False), ("9000001.0", True)])
def test_protocol_limits_and_nonfinite(svc, db, pilot, tmp_path, value, valid):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(protocol=value)])
    assert pv["counts"]["new" if valid else "invalid_protocol"] == 1


@pytest.mark.parametrize("case,expected", [
    ("F3", {"empty_manager": 1, "empty_operator": 1}),
    ("F4", {"unknown_manager": 1, "unknown_operator": 1, "new": 1}),
    ("F5", {"out_of_pilot_manager": 1, "out_of_pilot_operator": 1}),
    ("F6", {"new": 1, "dup_in_file": 1, "dup_in_file_conflict": 2}),
    ("F9", {"new": 2, "blank": 2}),
    ("F10", {"invalid_protocol": 1, "invalid_cadcode": 1}),
])
def test_F3_F6_F9_F10_outcomes(svc, db, pilot, tmp_path, case, expected):
    result = classify(svc, db, pilot, tmp_path, case)
    assert set(result["counts"]) == set(D.IMPORT_OUTCOMES)
    for key, value in expected.items():
        assert result["counts"][key] == value, (case, key, result["counts"])


@pytest.mark.parametrize("kind", ["missing", "renamed", "reordered", "ninth", "wrong_sheet"])
def test_F7_F8_reject_entire_file(svc, tmp_path, kind):
    header = list(HEADER)
    if kind == "missing": header.pop()
    elif kind == "renamed": header[0] = "Wrong"
    elif kind == "reordered": header[0], header[1] = header[1], header[0]
    elif kind == "ninth": header.append("Unexpected")
    path = make_xlsx(tmp_path, [excel_row()], header=header,
                     sheet="Other" if kind == "wrong_sheet" else SHEET)
    with pytest.raises(ValueError, match="[ა-ჰ]"):
        svc.read_file(path)


def test_header_whitespace_normalization(svc, tmp_path):
    header = ["  " + h.replace(" ", "   ") + " " for h in HEADER]
    assert len(svc.read_file(make_xlsx(tmp_path, [excel_row()], header=header))) == 1


@pytest.mark.parametrize("value", [dt.datetime(2026, 10, 30, 10, 11, 12), "30.10.2026 10:11:12", "bad date"])
def test_excel_date_and_invalid_date_is_not_row_error(svc, db, pilot, tmp_path, value):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(drawing_at=value)])
    assert pv["counts"]["new"] == 1
    confirm(svc, db, pilot, pv)
    item = db.scalar(select(QcItem))
    assert item.drawing_date == (None if value == "bad date" else dt.datetime(2026, 10, 30, 10, 11, 12))


@pytest.mark.parametrize("value,valid", [("", False), ("x"*65, False), ("x"*64, True)])
def test_cadcode_limits(svc, db, pilot, tmp_path, value, valid):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(cadcode=value)])
    assert pv["counts"]["new" if valid else "invalid_cadcode"] == 1


@pytest.mark.parametrize("surveyor", ["", "უცნობი ამზომველი 99", SURVEYOR])
def test_unknown_or_empty_surveyor_never_creates_user(svc, db, pilot, tmp_path, surveyor):
    before = counts(db)["users"]
    pv = preview(svc, db, pilot, tmp_path, [excel_row(surveyor=surveyor)])
    assert pv["counts"]["new"] == 1
    confirm(svc, db, pilot, pv)
    assert counts(db)["users"] == before
    item = db.scalar(select(QcItem))
    if surveyor == SURVEYOR:
        assert item.protocol_creator_id == pilot["sv"].id
    else:
        assert item.protocol_creator_id is None
        if surveyor:
            assert item.protocol_creator_name == surveyor
            assert any(person.name == surveyor and person.user_id is None for person in item.people)


def test_person_alias_resolution_without_ensure(svc, db, pilot, tmp_path, monkeypatch):
    from app.services.seed import People
    def forbidden(*a, **kw):
        raise AssertionError("Importer must never call People.ensure")
    monkeypatch.setattr(People, "ensure", forbidden)
    alias = "საცდელი ფსევდონიმი"
    db.add(PersonAlias(alias_key=name_key(alias), user_id=pilot["op0"].id))
    db.commit()
    pv = preview(svc, db, pilot, tmp_path, [excel_row(operator=alias)])
    assert pv["counts"]["new"] == 1
    confirm(svc, db, pilot, pv)
    assert db.scalar(select(QcItem.operator_id)) == pilot["op0"].id


@pytest.mark.parametrize("different", ["operator", "manager"])
def test_duplicate_conflict_rejects_both(svc, db, pilot, tmp_path, different):
    changes = {different: OPERATORS[1] if different == "operator" else MANAGERS[1]}
    pv = preview(svc, db, pilot, tmp_path, [excel_row(), excel_row(**changes)])
    assert pv["counts"]["dup_in_file_conflict"] == 2 and pv["counts"]["new"] == 0
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and counts(db)["qc_items"] == 0


def test_F11_existing_fields_people_reviews_history_immutable(svc, db, pilot, tmp_path):
    ids = seed_f11(db, pilot)
    before = snapshot(db, ids)
    pv = preview(svc, db, pilot, tmp_path, case_rows("F11"))
    assert {k: pv["counts"][k] for k in ("same", "conflict_operator", "conflict_manager", "locked")} == {
        "same": 1, "conflict_operator": 1, "conflict_manager": 1, "locked": 2}
    confirm(svc, db, pilot, pv)
    assert snapshot(db, ids) == before


def test_preview_classify_are_select_only_all_tables(svc, db, pilot, tmp_path):
    from sqlalchemy import event
    statements = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lstrip().split(None, 1)[0].upper())
    before_counts, before = counts(db), snapshot(db)
    event.listen(db.get_bind(), "before_cursor_execute", capture)
    try:
        pv = preview(svc, db, pilot, tmp_path)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", capture)
    assert pv["counts"]["new"] == 1
    assert counts(db) == before_counts and snapshot(db) == before
    assert not set(statements) & {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP"}


def test_classify_accepts_normalized_records_without_excel(svc, db, pilot):
    before = snapshot(db)
    pv = svc.classify(db, [normalized_row()], participants(pilot))
    assert pv["counts"]["new"] == 1 and snapshot(db) == before


def test_F12_ten_thousand_preview_under_ten_seconds(svc, db, pilot, tmp_path):
    path = make_case(tmp_path, "F12")
    start = time.perf_counter()
    pv = svc.prepare(db, path, path.name, pilot["admin"])
    elapsed = time.perf_counter()-start
    assert pv["counts"]["new"] == 10_000
    assert elapsed < 10, f"10k preview took {elapsed:.3f}s"


def test_fifty_thousand_row_limit(svc, tmp_path):
    path = make_xlsx(tmp_path, (excel_row(n, cadcode=f"999.{n}") for n in range(1, D.IMPORT_MAX_ROWS+2)))
    with pytest.raises(ValueError, match="[ა-ჰ]"):
        svc.read_file(path)


@pytest.mark.parametrize("final", [False, None])
def test_no_confirmation_no_write(svc, db, pilot, tmp_path, final):
    pv = preview(svc, db, pilot, tmp_path)
    before = snapshot(db)
    with pytest.raises(ValueError):
        confirm(svc, db, pilot, pv, final_confirmed=final)
    assert snapshot(db) == before


def test_preview_owner_binding(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    before = snapshot(db)
    with pytest.raises(ValueError):
        svc.confirm(db, pv["token"], pilot["qcm"], D.QC_MANAGER, final_confirmed=True)
    assert snapshot(db) == before


def test_invalid_or_evicted_token_denied(svc, db, pilot):
    before = snapshot(db)
    with pytest.raises(ValueError):
        svc.confirm(db, "nonexistent-synthetic-token", pilot["admin"], D.ADMIN, final_confirmed=True)
    assert snapshot(db) == before


def test_second_file_same_hash_and_repeat_token(svc, db, pilot, tmp_path):
    first = preview(svc, db, pilot, tmp_path, case_rows("F1"))
    run = confirm(svc, db, pilot, first)
    original_id = run.id
    assert confirm(svc, db, pilot, first).id == original_id
    path = tmp_path / "synthetic-distributor.xlsx"  # Reuse identical bytes, not a regenerated ZIP.
    second = svc.prepare(db, path, path.name, pilot["admin"])
    assert second["duplicate_of_run"] == original_id
    assert second["counts"]["new"] == 0 and second["counts"]["same"] == 20
    assert confirm(svc, db, pilot, second).item_count == 0


def test_confirm_reclassifies_changed_item(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    item = stored_item(db, pilot, verdict=D.POSITIVE, state=D.CLOSED)
    before = snapshot(db, [item.id])
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and run.report["counts"]["locked"] == 1
    assert snapshot(db, [item.id]) == before


def test_validation_precedes_duplicate_and_database_lookup(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(), excel_row(operator="უცნობი ოპერატორი")])
    assert pv["counts"]["new"] == 1
    assert pv["counts"]["unknown_operator"] == 1
    assert pv["counts"]["dup_in_file_conflict"] == 0


def test_locked_precedes_existing_assignment_conflict(svc, db, pilot, tmp_path):
    item = stored_item(db, pilot, state=D.CLOSED, verdict=D.POSITIVE,
                       operator_id=pilot["op1"].id, field_manager_id=pilot["mgr1"].id)
    before = snapshot(db, [item.id])
    pv = preview(svc, db, pilot, tmp_path)
    assert pv["counts"]["locked"] == 1
    assert pv["counts"]["conflict_operator"] == pv["counts"]["conflict_manager"] == 0
    confirm(svc, db, pilot, pv)
    assert snapshot(db, [item.id]) == before


def test_confirmed_token_still_bound_to_owner(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    confirm(svc, db, pilot, pv)
    before = snapshot(db)
    with pytest.raises(ValueError):
        svc.confirm(db, pv["token"], pilot["qcm"], D.QC_MANAGER, final_confirmed=True)
    assert snapshot(db) == before


def test_unique_race_is_reported_without_overwriting_existing(svc, db, pilot, tmp_path, monkeypatch):
    pv = preview(svc, db, pilot, tmp_path)
    # Simulate an insert winning after the reclassification SELECT. Keep the real
    # database unique constraint/savepoint/insert path; only make that SELECT stale.
    stale = svc.classify(db, svc.read_file(tmp_path/"synthetic-distributor.xlsx"), participants(pilot))
    existing = stored_item(db, pilot)
    before = snapshot(db, [existing.id])
    monkeypatch.setattr(svc, "classify", lambda *a, **kw: stale)
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and run.report["race_skipped"] == 1
    assert snapshot(db, [existing.id]) == before


def test_samples_capped_and_blank_not_sampled(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path,
                 [excel_row(n, operator="უცნობი ოპერატორი") for n in range(1, 62)] + [[None]*8])
    assert pv["counts"]["unknown_operator"] == 61
    assert len(pv["samples"]["unknown_operator"]) == D.IMPORT_SAMPLE_LIMIT
    assert not pv["samples"].get("blank")


@pytest.mark.parametrize("same_token", [True, False])
def test_concurrent_confirm_unique_and_idempotent(svc, db, pilot, tmp_path, same_token):
    first = preview(svc, db, pilot, tmp_path)
    second = first if same_token else preview(svc, db, pilot, tmp_path)
    uid = pilot["admin"].id
    db.rollback()  # No main-thread read transaction held during worker commits.
    gate = Barrier(2)
    def work(token):
        with SessionLocal() as session:
            user = session.get(User, uid)
            gate.wait(timeout=10)
            return svc.confirm(session, token, user, D.ADMIN, final_confirmed=True).id
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(work, first["token"])
        b = pool.submit(work, second["token"])
        ids = [a.result(timeout=20), b.result(timeout=20)]
    db.expire_all()
    assert counts(db)["qc_items"] == 1
    assert counts(db)["import_runs"] == (1 if same_token else 2)
    if same_token:
        assert ids[0] == ids[1]


def test_run_event_audit_and_no_count_table_write(svc, db, pilot, tmp_path):
    from app.services.distribution import algo
    before_users = counts(db)["users"]
    pv = preview(svc, db, pilot, tmp_path)
    expected_hash = hashlib.sha256((tmp_path/"synthetic-distributor.xlsx").read_bytes()).hexdigest()
    run = confirm(svc, db, pilot, pv)
    source = run.source
    assert source["final_confirmed"] is True and source["sha256"] == expected_hash
    assert source["confirmed_text"] == D.IMPORT_FINAL_CONFIRM_TEXT
    assert source["filename"] and source["size"] > 0 and source["sheet"] == SHEET
    assert source["uploaded_by"] == pilot["admin"].id and source["confirmed_at"]
    item = db.scalar(select(QcItem))
    assert item.kind == D.SYSTEMATIC and item.state == D.PENDING and item.distribution_run_id is None
    assert item.block_key == algo.block_key(item.cadcode)
    assert item.zone == algo.zone_of(item.cadcode) and item.sector == algo.sector_of(item.cadcode)
    assert item.assigned_at is not None
    assert item.operator_id == pilot["op0"].id and item.field_manager_id == pilot["mgr0"].id
    assert len(item.people) == 2 and all(person.is_primary for person in item.people)
    event = db.scalar(select(QcEvent).where(QcEvent.item_id == item.id))
    assert event.action == "assigned" and event.actor_id == pilot["admin"].id
    assert event.data == {"source": D.IMPORT_SOURCE_DISTRIBUTOR, "import_run": run.id,
                          "row": 2, "protocol_count": 3}
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "distributor_import_confirmed"))
    assert audit.entity == "import_run" and audit.entity_id == run.id
    assert audit.detail["sha256"] == expected_hash and audit.detail["final_confirmed"] is True
    assert counts(db)["users"] == before_users and counts(db)["cad_protocol_counts"] == 0


@pytest.mark.parametrize("who", ["op0", "mgr0", "sv", "coord", "head"])
@pytest.mark.parametrize("method,url", ROUTES)
def test_import_http_forbidden_roles(svc, db, pilot, who, method, url):
    c = login(pilot[who])
    baseline = counts(db)  # Login legitimately creates a session; endpoint must not mutate data.
    r = c.request(method, url, data={"token": "none", "final_confirmed": "1"},
                  headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 403
    assert counts(db) == baseline


@pytest.mark.parametrize("who", ["op0", "mgr0", "sv", "coord", "head", "qcm"])
def test_participants_admin_only(svc, db, pilot, who):
    c = login(pilot[who])
    before = db.get(Setting, D.PILOT_IMPORT_SETTING).value.copy()
    r = c.post("/distribution/import/participants", data={"operators[]": [pilot["op2"].id]},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 403
    db.expire_all()
    assert db.get(Setting, D.PILOT_IMPORT_SETTING).value == before


def test_participants_reject_inactive_wrong_role(svc, db, pilot):
    pilot["op2"].active = False
    db.commit()
    c = login(pilot["admin"])
    r = c.post("/distribution/import/participants", headers=ORIGIN, follow_redirects=False,
               data={"operators[]": [pilot["op0"].id, pilot["op2"].id, pilot["mgr0"].id],
                     "managers[]": [pilot["mgr0"].id, pilot["sv"].id]})
    assert r.status_code < 500
    db.expire_all()
    stored = db.get(Setting, D.PILOT_IMPORT_SETTING).value
    assert pilot["op2"].id not in stored["operators"] and pilot["mgr0"].id not in stored["operators"]
    assert pilot["sv"].id not in stored["managers"]


@pytest.mark.parametrize("bad", ["xls", "csv", "damaged", "oversize", "header", "sheet"])
def test_F13_http_rejection_and_temp_cleanup(svc, db, pilot, tmp_path, bad):
    from app.config import DATA_DIR
    c = login(pilot["admin"])
    body = b"synthetic corrupt workbook"
    suffix = bad if bad in ("xls", "csv") else "xlsx"
    if bad == "oversize":
        body = b"x" * (D.IMPORT_MAX_MB*1024*1024+1)
    elif bad in ("header", "sheet"):
        body = make_case(tmp_path, "F8" if bad == "header" else "F7").read_bytes()
    tmp = DATA_DIR / "tmp"
    before_files = set(tmp.iterdir()) if tmp.exists() else set()
    before = snapshot(db)
    r = c.post("/distribution/import/preview", files={"file": ("synthetic."+suffix, body)}, headers=ORIGIN)
    assert r.status_code < 500
    assert re.search("[ა-ჰ]", r.text), "Upload error must have a Georgian explanation"
    assert snapshot(db) == before
    assert (set(tmp.iterdir()) if tmp.exists() else set()) == before_files


def test_http_valid_preview_no_write_temp_cleanup(svc, db, pilot, tmp_path):
    from app.config import DATA_DIR
    c = login(pilot["admin"])
    tmp = DATA_DIR / "tmp"
    before_files = set(tmp.iterdir()) if tmp.exists() else set()
    before_counts, before = counts(db), snapshot(db)
    path = make_case(tmp_path, "F1")
    r = c.post("/distribution/import/preview", files={"file": (path.name, path.read_bytes())}, headers=ORIGIN)
    assert r.status_code == 200 and "500" not in r.text[:3]
    assert counts(db) == before_counts and snapshot(db) == before
    assert (set(tmp.iterdir()) if tmp.exists() else set()) == before_files


@pytest.mark.parametrize("who", ["admin", "qcm"])
def test_http_confirm_requires_final_checkbox(svc, db, pilot, tmp_path, who):
    path = make_case(tmp_path, "F1")
    pv = svc.prepare(db, path, path.name, pilot[who])
    c = login(pilot[who])
    before = snapshot(db)
    r = c.post("/distribution/import/confirm", data={"token": pv["token"]}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    assert snapshot(db) == before


def test_imported_operator_isolation(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path, case_rows("F1"))
    confirm(svc, db, pilot, pv)
    foreign = db.scalar(select(QcItem).where(QcItem.operator_id == pilot["op1"].id))
    c = login(pilot["op0"])
    response = c.get("/api/items")
    assert response.status_code == 200 and len(response.json()["items"]) == 10
    own_protocols = {r["protocol"] for r in response.json()["items"]}
    assert foreign.protocol_number not in own_protocols
    html = c.get("/qc").text
    assert foreign.protocol_number not in html and not listed(html, foreign.protocol_number)
    assert c.get(f"/items/{foreign.id}").status_code == 404
    assert c.get(f"/api/items/{foreign.id}").status_code == 404


def test_qcm_can_preview_confirm_but_not_edit_participants(svc, db, pilot, tmp_path):
    c = login(pilot["qcm"])
    assert c.get("/distribution/import").status_code == 200
    path = make_case(tmp_path, "F1")
    pv = svc.prepare(db, path, path.name, pilot["qcm"])
    r = c.post("/distribution/import/confirm", data={"token": pv["token"], "final_confirmed": "1"},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "/distribution/import/runs/" in r.headers["location"]
    assert counts(db)["qc_items"] == 20


def test_http_same_token_concurrent_requests_one_run(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    c = login(pilot["admin"])
    cookie = dict(c.cookies)
    db.rollback()
    gate = Barrier(2)
    def request_confirm():
        with TestClient(app) as client:
            client.cookies.update(cookie)
            gate.wait(timeout=10)
            r = client.post("/distribution/import/confirm", data={"token": pv["token"], "final_confirmed": "1"},
                            headers=ORIGIN, follow_redirects=False)
            return r.status_code, r.headers.get("location", "")
    with ThreadPoolExecutor(max_workers=2) as executor:
        a, b = executor.submit(request_confirm), executor.submit(request_confirm)
        results = [a.result(timeout=20), b.result(timeout=20)]
    assert all(status == 303 and "/distribution/import/runs/" in url for status, url in results)
    assert results[0][1].split("?")[0] == results[1][1].split("?")[0]
    db.expire_all()
    assert counts(db)["import_runs"] == counts(db)["qc_items"] == 1


@pytest.mark.parametrize("route", ["/distribution/import/preview", "/distribution/import/confirm", "/distribution/import/participants"])
def test_import_cross_origin_write_denied(svc, db, pilot, route):
    c = login(pilot["admin"])
    before = snapshot(db)
    r = c.post(route, data={"token": "synthetic", "final_confirmed": "1"},
               headers={"origin": "https://untrusted.example.com"}, follow_redirects=False)
    assert r.status_code == 403 and snapshot(db) == before


@pytest.fixture
def pg_db(svc):
    raw = os.environ.get("QCP_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("PostgreSQL not checked: QCP_TEST_DATABASE_URL is not configured")
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or url.host not in ("localhost", "127.0.0.1", "::1") or not (url.database or "").startswith("qcp_test"):
        pytest.skip("PostgreSQL not checked: only an explicitly named local qcp_test database is allowed")
    # Isolated schema; never create/drop tables in public or a pre-existing schema.
    schema = "qa_t035_" + uuid.uuid4().hex
    engine = create_engine(raw)
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    binding = engine.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(binding)
        with Session(binding) as session:
            session.add(Setting(key="allowed_responses", value=D.DEFAULT_ALLOWED_RESPONSES))
            session.commit()
            yield session
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.mark.parametrize("case", ["F1", "F5", "F6", "F11"])
def test_postgresql_required_cases(svc, pg_db, tmp_path, case):
    p = create_people(pg_db)
    ids = seed_f11(pg_db, p) if case == "F11" else []
    before = snapshot(pg_db, ids) if ids else None
    pv = preview(svc, pg_db, p, tmp_path, case_rows(case))
    if case == "F1": assert pv["counts"]["new"] == 20
    elif case == "F5":
        assert pv["counts"]["out_of_pilot_operator"] == pv["counts"]["out_of_pilot_manager"] == 1
    elif case == "F6":
        assert pv["counts"]["new"] == 1 and pv["counts"]["dup_in_file_conflict"] == 2
    else: assert pv["counts"]["locked"] == 2
    confirm(svc, pg_db, p, pv)
    if ids: assert snapshot(pg_db, ids) == before


# Additional independent critical Pilot audit, runnable BEFORE Import Backend exists.
@pytest.mark.parametrize("path", ["/qc", "/admin", "/api/items", "/items/999999"])
def test_pilot_anonymous_cannot_access_protected(path):
    r = TestClient(app).get(path, follow_redirects=False)
    assert r.status_code in (303, 401, 403)


@pytest.mark.parametrize("who", ["op0", "mgr0", "sv", "coord", "head", "qcm"])
def test_pilot_nonadmin_cannot_open_admin(db, pilot, who):
    assert login(pilot[who]).get("/admin").status_code == 403


def test_pilot_login_cannot_grant_unowned_role(db, pilot):
    c = login(pilot["op0"], D.ADMIN)
    assert c.get("/admin").status_code == 403
    assert c.get("/api/me").json()["role"] == D.QC_OPERATOR


def test_pilot_disabled_user_cannot_login(db, pilot):
    pilot["op0"].active = False
    db.commit()
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": pilot["op0"].id}, headers=ORIGIN, follow_redirects=False)
    assert "err=" in r.headers["location"]
    assert c.get("/api/items", follow_redirects=False).status_code in (303, 401, 403)


def test_pilot_operator_isolation_html_api_write(db, pilot):
    own = stored_item(db, pilot, 1)
    foreign = stored_item(db, pilot, 2, operator_id=pilot["op1"].id)
    c = login(pilot["op0"])
    assert c.get(f"/items/{own.id}").status_code == 200
    before = snapshot(db, [foreign.id])
    assert c.get(f"/items/{foreign.id}").status_code == 404
    assert c.get(f"/api/items/{foreign.id}").status_code == 404
    r = c.post(f"/items/{foreign.id}/action", data={"action": "send", "version": foreign.version, "verdict": D.POSITIVE}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 404
    assert snapshot(db, [foreign.id]) == before
    assert {i["id"] for i in c.get("/api/items").json()["items"]} == {own.id}


def test_pilot_manager_scope_before_after_send(db, pilot):
    own = stored_item(db, pilot, 1)
    foreign = stored_item(db, pilot, 2, field_manager_id=pilot["mgr1"].id)
    c = login(pilot["mgr0"])
    assert c.get(f"/items/{own.id}").status_code == 404
    for item in (own, foreign):
        apply(db, item, pilot["op0"], D.QC_OPERATOR, "send", {
            "version": item.version, "verdict": D.NEGATIVE, "qc_comment": "Synthetic review"})
        db.commit()
    assert c.get(f"/items/{own.id}").status_code == 200
    assert c.get(f"/items/{foreign.id}").status_code == 404
    assert {i["id"] for i in c.get("/api/items").json()["items"]} == {own.id}


def test_pilot_review_history_append_only_and_stale_write_denied(db, pilot):
    item = stored_item(db, pilot)
    apply(db, item, pilot["op0"], D.QC_OPERATOR, "save_review", {
        "version": item.version, "verdict": D.NEGATIVE, "qc_comment": "Synthetic draft"})
    db.commit()
    prior = {e.id: json.dumps({c.name: getattr(e, c.name) for c in QcEvent.__table__.columns}, default=str, sort_keys=True)
             for e in db.scalars(select(QcEvent).where(QcEvent.item_id == item.id))}
    stale = item.version
    apply(db, item, pilot["op0"], D.QC_OPERATOR, "send", {
        "version": item.version, "verdict": D.NEGATIVE, "qc_comment": "Synthetic final"})
    db.commit()
    for e in db.scalars(select(QcEvent).where(QcEvent.id.in_(prior))):
        assert json.dumps({c.name: getattr(e, c.name) for c in QcEvent.__table__.columns}, default=str, sort_keys=True) == prior[e.id]
    protected = snapshot(db, [item.id])
    with pytest.raises(ConflictError):
        apply(db, item, pilot["op0"], D.QC_OPERATOR, "save_review", {
            "version": stale, "verdict": D.POSITIVE})
    db.rollback()
    assert snapshot(db, [item.id]) == protected


def test_pilot_cross_origin_write_denied(db, pilot):
    item = stored_item(db, pilot)
    c = login(pilot["op0"])
    before = snapshot(db, [item.id])
    r = c.post(f"/items/{item.id}/action", data={"action": "send", "version": item.version, "verdict": D.POSITIVE},
               headers={"origin": "https://untrusted.example.com"}, follow_redirects=False)
    assert r.status_code == 403 and snapshot(db, [item.id]) == before


def test_pilot_own_review_http_and_history(db, pilot):
    item = stored_item(db, pilot)
    c = login(pilot["op0"])
    r = c.post(f"/items/{item.id}/action", data={"action": "send", "version": item.version,
               "verdict": D.NEGATIVE, "qc_comment": "Synthetic HTTP assessment"},
               headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    db.expire_all()
    assert db.get(QcItem, item.id).state == D.AWAITING_FIELD
    history = c.get(f"/api/items/{item.id}").json()["history"]
    assert any(e["action"] == "sent" for e in history)


@pytest.mark.parametrize("change", ["disabled", "expired", "revoked"])
def test_pilot_session_invalidation(db, pilot, change):
    from app.models import Session as WebSession
    c = login(pilot["op0"])
    if change == "disabled":
        pilot["op0"].active = False
    else:
        session = db.scalar(select(WebSession).where(WebSession.user_id == pilot["op0"].id))
        if change == "expired": session.expires_at = dt.datetime(2000, 1, 1)
        else: session.revoked_at = dt.datetime.now()
    db.commit()
    assert c.get("/api/items", follow_redirects=False).status_code in (303, 401, 403)


def test_pilot_coordinator_read_only(db, pilot):
    item = stored_item(db, pilot, state=D.AWAITING_FIELD, verdict=D.NEGATIVE,
                       first_sent_at=dt.datetime(2026, 10, 30))
    c = login(pilot["coord"])
    assert c.get(f"/api/items/{item.id}").status_code == 200
    before = snapshot(db, [item.id])
    r = c.post(f"/items/{item.id}/action", data={"action": "send", "version": item.version,
               "verdict": D.POSITIVE}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code in (303, 403)
    assert snapshot(db, [item.id]) == before


def test_pilot_field_history_does_not_leak_qc_identity(db, pilot):
    item = stored_item(db, pilot)
    apply(db, item, pilot["op0"], D.QC_OPERATOR, "send", {
        "version": item.version, "verdict": D.NEGATIVE, "qc_comment": "Synthetic protected QC"})
    db.commit()
    qc = login(pilot["qcm"]).get(f"/api/items/{item.id}").json()
    assert qc.get("operator") == pilot["op0"].full_name
    for who in ("mgr0", "sv"):
        r = login(pilot[who]).get(f"/api/items/{item.id}")
        assert r.status_code == 200
        assert pilot["op0"].full_name not in r.text
        assert "operator" not in r.json()
        assert all("role" not in event for event in r.json()["history"])
