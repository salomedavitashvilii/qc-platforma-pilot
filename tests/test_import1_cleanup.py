# -*- coding: utf-8 -*-
"""იმპორტ #1-ის გასუფთავება — სერვისი, ბრაუზერის ფორმა (ადმინი) და სკრიპტი: მხოლოდ არჩეული იმპორტი;
#2 ოქმები და მათი QC ჩანაწერები ხელუხლებელია; ოქმი, რომელზეც იმუშავეს, ნაგულისხმევად რჩება. სინთეტიკური მონაცემი."""
import datetime as dt
import importlib.util
import io
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import domain as D
from app.main import app
from app.models import FeedbackNote, ImportRun, ItemPerson, QcEvent, QcItem
from app.services import distributor_import as S
from app.services import import_rollback as R
from distributor_fixtures import excel_row
from test_distributor_import import confirm, participants, pilot, preview, svc  # noqa: F401 — fixtures

SAME = {"origin": "http://testserver"}
spec = importlib.util.spec_from_file_location("ir", Path(__file__).resolve().parents[1] / "scripts" / "import_rollback.py")
IR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(IR)


def setup(svc, db, pilot, tmp_path):
    S.save_participants(db, *participants(pilot).values())
    db.commit()
    r1 = confirm(svc, db, pilot, preview(svc, db, pilot, tmp_path / "a", [excel_row(i) for i in (1, 2, 3)]))
    r2 = confirm(svc, db, pilot, preview(svc, db, pilot, tmp_path / "b", [excel_row(i) for i in (4, 5)]))
    run1, run2 = r1.id, r2.id
    ids1, ids2 = R.run_item_ids(db, run1), R.run_item_ids(db, run2)
    worked_id, noted_id = ids1[0], ids1[1]
    db.add(QcEvent(item_id=worked_id, action="sent", actor_id=pilot["op0"].id, actor_role=D.QC_OPERATOR))
    db.add(FeedbackNote(author_id=pilot["sv"].id, author_role=D.SURVEYOR, section="qc", kind="idea", text="x",
                        item_id=noted_id, status="new"))
    for iid in ids2:                                                    # #2-ზე — QC ოპერატორის ჩანაწერები
        db.add(QcEvent(item_id=iid, action="sent", actor_id=pilot["op1"].id, actor_role=D.QC_OPERATOR))
    db.commit()
    return run1, run2, ids1, ids2, worked_id, noted_id


def snapshot2(db, ids2):
    db.expire_all()
    return (sorted(db.scalars(select(QcItem.id).where(QcItem.id.in_(ids2)))),
            db.scalar(select(func.count()).select_from(QcEvent).where(QcEvent.item_id.in_(ids2))),
            db.scalar(select(func.count()).select_from(ItemPerson).where(ItemPerson.item_id.in_(ids2))))


def login(user, role):
    c = TestClient(app)
    c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    return c


def test_plan_and_guards_change_nothing(svc, db, pilot, tmp_path):
    run1, run2, ids1, ids2, *_ = setup(svc, db, pilot, tmp_path)
    before = snapshot2(db, ids2), db.scalar(select(func.count()).select_from(QcItem))
    pl = R.plan(db, run1)
    assert (len(pl["items"]), len(pl["delete_ids"]), len(pl["keep"])) == (3, 1, 2)
    assert pl["others"] == {str(run2): 2} and not pl["shared"]
    for kw in ({"expected_hash": "x", "expected_count": 1}, {"expected_hash": pl["hash"], "expected_count": 2}):
        try:
            R.execute(db, run1, pilot["admin"], include_touched=False, **kw)
            raise AssertionError("must refuse")
        except R.RollbackError:
            pass
    assert (snapshot2(db, ids2), db.scalar(select(func.count()).select_from(QcItem))) == before


def test_browser_flow_admin_only_and_run2_untouched(svc, db, pilot, tmp_path):
    run1, run2, ids1, ids2, worked_id, noted_id = setup(svc, db, pilot, tmp_path)
    before2 = snapshot2(db, ids2)
    assert login(pilot["qcm"], D.QC_MANAGER).post(f"/distribution/import/runs/{run1}/rollback", headers=SAME,
                                                  data={"confirm": f"წაშლა #{run1}"}).status_code == 403
    a = login(pilot["admin"], D.ADMIN)
    page = a.get(f"/distribution/import/runs/{run1}?touched=1").text
    assert "იმპორტის გაუქმება" in page and "წაშლა #" in page
    pl = R.plan(db, run1, include_touched=True)
    bad = a.post(f"/distribution/import/runs/{run1}/rollback", headers=SAME, follow_redirects=False,
                 data={"confirm": "წაშლა", "plan": pl["hash"], "expected": "3", "touched": "1"})
    assert "err=" in bad.headers["location"]                                        # აკრეფილი დასტური არასწორია
    ok = a.post(f"/distribution/import/runs/{run1}/rollback", headers=SAME, follow_redirects=False,
                data={"confirm": f"წაშლა #{run1}", "plan": pl["hash"], "expected": "3", "touched": "1"})
    assert "ok=" in ok.headers["location"]
    db.expire_all()
    assert db.get(ImportRun, run1) is None and db.get(ImportRun, run2) is not None
    assert db.scalars(select(QcItem).where(QcItem.id.in_(ids1))).all() == []
    assert snapshot2(db, ids2) == before2                                           # #2 — ზუსტად იგივე
    assert db.scalar(select(FeedbackNote)).item_id is None


def test_script_default_keeps_worked(svc, db, pilot, tmp_path):
    run1, run2, ids1, ids2, worked_id, noted_id = setup(svc, db, pilot, tmp_path)
    IR.DATABASE_URL = db.get_bind().url.render_as_string(hide_password=False)
    pl = R.plan(db, run1)
    assert IR.main(["--run", str(run1)]) == 0
    assert IR.main(["--run", str(run1), "--apply", "--expect", "1", "--plan", pl["hash"]]) == 0
    db.expire_all()
    assert set(db.scalars(select(QcItem.id).where(QcItem.id.in_(ids1)))) == {worked_id, noted_id}
    assert db.get(ImportRun, run1).report["rolled_back_partial"]["deleted"] == 1


def test_qc_export_today_within_access(db, people):
    from conftest import make_item
    mine = make_item(db, people, protocol="6400001", cad="202.51.12.40.004.001")
    other = make_item(db, people, protocol="6400002", cad="202.51.12.40.004.002")
    other.operator_id = people["op2"].id
    old = make_item(db, people, protocol="6400003", cad="202.51.12.40.004.003")
    now = dt.datetime.now()
    mine.first_sent_at = other.first_sent_at = now
    old.first_sent_at = now - dt.timedelta(days=3)
    db.commit()
    def rows(c, q=""):
        r = c.get("/qc/export.xlsx" + q)
        assert r.status_code == 200
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        return {row[0] for row in ws.iter_rows(min_row=2, values_only=True)}
    # 9d0874c: თარიღის გარეშე — სრული შესაბამისი არჩევანი (არა მხოლოდ დღეს); წვდომა უცვლელია (op2-ის ოქმი არ ჩანს)
    assert rows(login(people["op"], D.QC_OPERATOR)) == {"6400001", "6400003"}     # მხოლოდ საკუთარი
    today = now.date().isoformat()
    assert rows(login(people["op"], D.QC_OPERATOR), f"?date_from={today}&date_to={today}") == {"6400001"}   # საკუთარი, დღეს
    assert rows(login(people["admin"], D.ADMIN)) == {"6400001", "6400002", "6400003"}
    assert rows(login(people["admin"], D.ADMIN), f"?date_from={today}") == {"6400001", "6400002"}
    d = (now - dt.timedelta(days=3)).date().isoformat()
    assert rows(login(people["op"], D.QC_OPERATOR), f"?date_from={d}&date_to={now.date().isoformat()}") == {"6400001", "6400003"}
    assert rows(login(people["op"], D.QC_OPERATOR), f"?date_from={d}") == {"6400003"}         # მხოლოდ ის დღე
    assert login(people["sv"], D.SURVEYOR).get("/qc/export.xlsx").status_code == 403
