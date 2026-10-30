"""Additional hardening regressions; existing a30b2ee tests stay unchanged."""
import io
import zipfile

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, QcItem, Setting
from distributor_fixtures import HEADER, excel_row, make_xlsx
from test_distributor_import import (confirm, counts, login, pilot, preview,
                                     snapshot, svc)


def test_expired_preview_cannot_confirm(svc, db, pilot, tmp_path, monkeypatch):
    pv = preview(svc, db, pilot, tmp_path)
    before = snapshot(db)
    future = svc.time.time() + 1801
    monkeypatch.setattr(svc.time, "time", lambda: future)
    assert svc.get_preview(pv["token"]) is None
    with pytest.raises(ValueError):
        confirm(svc, db, pilot, pv)
    assert snapshot(db) == before


def test_audit_failure_rolls_back_items_and_can_retry(svc, db, pilot, tmp_path, monkeypatch):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(1), excel_row(2)])
    before = snapshot(db)
    real_audit = svc.audit
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic audit write failure")
    monkeypatch.setattr(svc, "audit", fail)
    with pytest.raises(RuntimeError):
        confirm(svc, db, pilot, pv)
    db.rollback()
    assert snapshot(db) == before
    monkeypatch.setattr(svc, "audit", real_audit)
    assert confirm(svc, db, pilot, pv).item_count == 2


def test_role_removed_after_preview_is_reclassified(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    pilot["op0"].roles.clear()
    db.commit()
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and run.report["counts"]["out_of_pilot_operator"] == 1
    assert counts(db)["qc_items"] == 0


def test_confirm_false_after_success_still_denied(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    confirm(svc, db, pilot, pv)
    before = snapshot(db)
    with pytest.raises(ValueError):
        confirm(svc, db, pilot, pv, final_confirmed=False)
    assert snapshot(db) == before


@pytest.mark.parametrize("who", ["op0", "mgr0", "sv", "coord", "head"])
def test_service_rejects_unprivileged_confirm(svc, db, pilot, tmp_path, who):
    path = make_xlsx(tmp_path, [excel_row()])
    pv = svc.prepare(db, path, path.name, pilot[who])
    before = snapshot(db)
    with pytest.raises(ValueError):
        svc.confirm(db, pv["token"], pilot[who], next(iter(pilot[who].role_set)), final_confirmed=True)
    assert snapshot(db) == before


def test_extra_data_column_with_blank_header_rejected(svc, tmp_path):
    path = make_xlsx(tmp_path, [excel_row()+["unexpected ninth cell"]], header=HEADER)
    with pytest.raises(ValueError):
        svc.read_file(path)


def test_corrupt_worksheet_returns_readable_error_and_no_write(svc, db, pilot, tmp_path):
    path = make_xlsx(tmp_path, [excel_row()])
    with zipfile.ZipFile(path) as original:
        parts = {name: original.read(name) for name in original.namelist()}
    parts["xl/worksheets/sheet1.xml"] = b"<invalid worksheet"
    damaged = io.BytesIO()
    with zipfile.ZipFile(damaged, "w") as book:
        for name, content in parts.items():
            book.writestr(name, content)
    c = login(pilot["admin"])
    before = snapshot(db)
    r = c.post("/distribution/import/preview", files={"file": ("synthetic.xlsx", damaged.getvalue())},
               headers={"origin": "http://testserver"})
    assert r.status_code == 200 and 'role="alert"' in r.text
    assert snapshot(db) == before


def test_comma_protocol_not_silently_accepted(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(protocol="9000001,0")])
    assert pv["counts"]["invalid_protocol"] == 1


def test_race_report_matrix_matches_created(svc, db, pilot, tmp_path, monkeypatch):
    from test_distributor_import import participants, stored_item
    pv = preview(svc, db, pilot, tmp_path)
    stale = svc.classify(db, svc.read_file(tmp_path/"synthetic-distributor.xlsx"), participants(pilot))
    stored_item(db, pilot)
    monkeypatch.setattr(svc, "classify", lambda *a, **kw: stale)
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and run.report["race_skipped"] == 1
    assert sum(cell["new"] for cell in run.report["matrix"]) == 0
    assert len(run.report["samples"]["race_skipped"]) == 1


def test_participant_form_uses_documented_array_names(svc, db, pilot):
    c = login(pilot["admin"])
    response = c.post("/distribution/import/participants", data={
        "operators[]": [pilot["op1"].id], "managers[]": [pilot["mgr1"].id]},
        headers={"origin": "http://testserver"}, follow_redirects=False)
    assert response.status_code == 303
    db.expire_all()
    assert db.get(Setting, D.PILOT_IMPORT_SETTING).value == {
        "operators": [pilot["op1"].id], "managers": [pilot["mgr1"].id]}


def test_user_supplied_markup_escaped_in_preview(svc, db, pilot, tmp_path):
    path = make_xlsx(tmp_path, [excel_row(operator='<script>alert("synthetic")</script>')])
    c = login(pilot["admin"])
    response = c.post("/distribution/import/preview", files={"file": (path.name, path.read_bytes())},
                       headers={"origin": "http://testserver"})
    assert response.status_code == 200
    assert '<script>alert("synthetic")</script>' not in response.text
    assert "&lt;script&gt;" in response.text


def test_new_import_does_not_break_legacy_admin_or_home(svc, db, pilot, tmp_path):
    confirm(svc, db, pilot, preview(svc, db, pilot, tmp_path))
    c = login(pilot["admin"])
    for path in ("/", "/admin/import", "/distribution/import"):
        assert c.get(path).status_code == 200, path
