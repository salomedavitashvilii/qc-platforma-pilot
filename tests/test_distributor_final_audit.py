"""Fresh adversarial checks of immutable product HEAD e42c58b; synthetic only."""
from pathlib import Path

import pytest
from sqlalchemy import select

from app import domain as D
from app.config import DATA_DIR
from app.models import ImportRun, QcEvent, QcItem, Setting, UserRole
from distributor_fixtures import excel_row, make_xlsx
from test_distributor_import import ORIGIN, confirm, login, pilot, preview, snapshot, svc


def test_other_qcm_cannot_confirm_by_spoofing_owner_fields(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    c = login(pilot["qcm"])
    before = snapshot(db)
    r = c.post("/distribution/import/confirm", data={"token": pv["token"], "final_confirmed": "1",
        "user_id": pilot["admin"].id, "uploaded_by": pilot["admin"].id, "role": D.ADMIN},
        headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    assert snapshot(db) == before


def test_confirm_ignores_assignment_mass_assignment(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    c = login(pilot["admin"])
    r = c.post("/distribution/import/confirm", data={"token": pv["token"], "final_confirmed": "1",
        "operator_id": pilot["op1"].id, "manager_id": pilot["mgr1"].id, "state": D.CLOSED,
        "verdict": D.POSITIVE}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "/runs/" in r.headers["location"]
    item = db.scalar(select(QcItem))
    assert item.operator_id == pilot["op0"].id and item.field_manager_id == pilot["mgr0"].id
    assert item.state == D.PENDING and item.verdict is None


@pytest.mark.parametrize("endpoint", ["", "/preview", "/confirm", "/participants"])
def test_admin_membership_does_not_override_active_operator_role(svc, db, pilot, endpoint):
    pilot["admin"].roles.append(UserRole(role=D.QC_OPERATOR))
    db.commit()
    c = login(pilot["admin"], D.QC_OPERATOR)
    before = snapshot(db)
    r = c.request("GET" if not endpoint else "POST", "/distribution/import"+endpoint,
        data={"role": D.ADMIN, "final_confirmed": "1"}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 403 and snapshot(db) == before


def test_pilot_selection_revoked_after_preview_is_rechecked(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    db.get(Setting, D.PILOT_IMPORT_SETTING).value = {
        "operators": [pilot["op1"].id], "managers": [pilot["mgr0"].id]}
    db.commit()
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 0 and run.report["counts"]["out_of_pilot_operator"] == 1
    assert db.scalar(select(QcItem)) is None


def test_original_upload_deleted_before_confirm_no_copy_needed(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path)
    (tmp_path/"synthetic-distributor.xlsx").unlink()
    run = confirm(svc, db, pilot, pv)
    assert run.item_count == 1


def test_upload_filename_cannot_choose_server_path(svc, db, pilot, tmp_path):
    sentinel = tmp_path/"sentinel.xlsx"
    sentinel.write_bytes(b"synthetic sentinel must stay unchanged")
    body = make_xlsx(tmp_path, [excel_row()]).read_bytes()
    c = login(pilot["admin"])
    before = snapshot(db)
    r = c.post("/distribution/import/preview", files={"file": ("../sentinel.xlsx", body)}, headers=ORIGIN)
    assert r.status_code == 200 and snapshot(db) == before
    assert sentinel.read_bytes() == b"synthetic sentinel must stay unchanged"
    assert not list((DATA_DIR/"tmp").iterdir())


def test_same_protocol_different_cadcodes_are_distinct_keys(svc, db, pilot, tmp_path):
    pv = preview(svc, db, pilot, tmp_path, [excel_row(1), excel_row(2, protocol=9000001)])
    assert pv["counts"]["new"] == 2 and pv["counts"]["dup_in_file"] == 0
    assert confirm(svc, db, pilot, pv).item_count == 2


def test_confirm_cannot_rewrite_existing_review_via_extra_form_fields(svc, db, pilot, tmp_path):
    from test_distributor_import import stored_item
    item = stored_item(db, pilot, state=D.CLOSED, verdict=D.POSITIVE,
                       qc_comment="Synthetic protected historical review")
    db.add(QcEvent(item_id=item.id, actor_id=pilot["op0"].id, actor_role=D.QC_OPERATOR,
                   action="sent", to_state=D.CLOSED, data={"protected": [1, 2]}))
    db.commit()
    pv = preview(svc, db, pilot, tmp_path)
    c = login(pilot["admin"])
    before = snapshot(db, [item.id])
    r = c.post("/distribution/import/confirm", data={"token": pv["token"], "final_confirmed": "1",
        "overwrite": "1", "force": "1", "verdict": D.NEGATIVE, "qc_comment": "tampered"},
        headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "/runs/" in r.headers["location"]
    assert snapshot(db, [item.id]) == before
    assert db.scalar(select(ImportRun)).item_count == 0
