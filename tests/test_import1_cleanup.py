# -*- coding: utf-8 -*-
"""იმპორტ #1-ის გასუფთავება (scripts/import_rollback.py): მხოლოდ არჩეული იმპორტი, სხვა იმპორტი ხელუხლებელია;
ოქმი, რომელზეც იმუშავეს, ნაგულისხმევად რჩება; შენიშვნა რჩება ბმულის გარეშე. მხოლოდ სინთეტიკური მონაცემი."""
import importlib.util
from pathlib import Path

from sqlalchemy import func, select

from app import domain as D
from app.models import FeedbackNote, ImportRun, ItemPerson, QcEvent, QcItem
from app.services import distributor_import as S
from distributor_fixtures import excel_row
from test_distributor_import import confirm, participants, pilot, preview, svc  # noqa: F401 — fixtures

spec = importlib.util.spec_from_file_location("ir", Path(__file__).resolve().parents[1] / "scripts" / "import_rollback.py")
IR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(IR)


def setup(svc, db, pilot, tmp_path):
    S.save_participants(db, *participants(pilot).values())
    db.commit()
    r1 = confirm(svc, db, pilot, preview(svc, db, pilot, tmp_path / "a", [excel_row(i) for i in (1, 2, 3)]))
    r2 = confirm(svc, db, pilot, preview(svc, db, pilot, tmp_path / "b", [excel_row(i) for i in (4, 5)]))
    ids1 = IR.run_item_ids(db, r1.id)
    worked_id, noted_id = ids1[0], ids1[1]
    db.add(QcEvent(item_id=worked_id, action="sent", actor_id=pilot["op0"].id, actor_role=D.QC_OPERATOR))
    db.add(FeedbackNote(author_id=pilot["sv"].id, author_role=D.SURVEYOR, section="qc", kind="idea", text="x",
                        item_id=noted_id, status="new"))
    db.commit()
    IR.DATABASE_URL = db.get_bind().url.render_as_string(hide_password=False)
    return r1, r2, ids1, worked_id, noted_id


def n(db, model):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model))


def test_dry_run_and_expect_guard_change_nothing(svc, db, pilot, tmp_path):
    r1, r2, ids1, *_ = setup(svc, db, pilot, tmp_path)
    before = (n(db, QcItem), n(db, QcEvent), n(db, ImportRun))
    assert IR.main(["--run", str(r1.id)]) == 0
    assert IR.main(["--run", str(r1.id), "--apply", "--expect", "99"]) == 3
    assert (n(db, QcItem), n(db, QcEvent), n(db, ImportRun)) == before


def test_default_keeps_worked_items_and_other_import(svc, db, pilot, tmp_path):
    r1, r2, ids1, worked_id, noted_id = setup(svc, db, pilot, tmp_path)
    ids2 = IR.run_item_ids(db, r2.id)
    assert IR.main(["--run", str(r1.id), "--apply", "--expect", "1"]) == 0     # 3-დან: 1 მუშაობა, 1 შენიშვნა
    db.expire_all()
    left = {i.id for i in db.scalars(select(QcItem))}
    assert left == {worked_id, noted_id, *ids2}
    run = db.get(ImportRun, r1.id)
    assert run is not None and run.report["rolled_back_partial"]["deleted"] == 1
    assert db.get(ImportRun, r2.id) is not None


def test_include_touched_wipes_run1_only_and_keeps_note(svc, db, pilot, tmp_path):
    r1, r2, ids1, worked_id, noted_id = setup(svc, db, pilot, tmp_path)
    run1, run2 = r1.id, r2.id
    ids2 = IR.run_item_ids(db, run2)
    assert IR.main(["--run", str(run1), "--include-touched", "--apply", "--expect", "3"]) == 0
    db.expire_all()
    assert {i.id for i in db.scalars(select(QcItem))} == set(ids2)
    assert db.get(ImportRun, run1) is None and db.get(ImportRun, run2) is not None
    assert db.scalars(select(QcEvent).where(QcEvent.item_id.in_(ids1))).all() == []
    assert db.scalars(select(ItemPerson).where(ItemPerson.item_id.in_(ids1))).all() == []
    note = db.scalar(select(FeedbackNote))
    assert note is not None and note.item_id is None                              # შენიშვნა რჩება, ბმული — არა
    assert len(db.scalars(select(ItemPerson).where(ItemPerson.item_id.in_(ids2))).all()) > 0
