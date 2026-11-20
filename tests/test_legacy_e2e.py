# -*- coding: utf-8 -*-
"""ისტორიული Excel → პლატფორმა: იმპორტის შემდეგ თითოეული როლი ხედავს თავის სამუშაოს და აგრძელებს (2026-11-16).
მხოლოდ გამოგონილი მონაცემი. ოპერატორის ფურცელი (რეალური ცხრილის ფორმა)."""
import hashlib
import io

import openpyxl
import pytest
from sqlalchemy import select

from app import domain as D
from app import scope, workflow
from app.models import DefectCode, QcItem
from app.services import legacy_people as LP
from app.services import legacy_review as LR
from app.services import legacy_write as W
from conftest import ctx as make_ctx
from conftest import make_user
from test_legacy_review import HEAD, MGR, OP, SV, row

QCM = "ტესტის QC მენეჯერი"


def book():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = OP
    ws.append(HEAD)
    ws.append(row(1, status="უარყოფითი", codes="GEO-01", manager=MGR))                    # ველზე → ამზომველი
    ws.append(row(2, status="უარყოფითი", codes="GEO-01", j="შესწორდა", manager=MGR))      # QC-ის გადამოწმება
    ws.append(row(3, status="უარყოფითი", codes="GEO-01", j="არ ვეთანხმები", manager=MGR))  # QC მენეჯერი
    r4 = row(4, status="რეკომენდაცია", manager=MGR)
    r4[14] = "ისევ არ გასწორდა"                                                            # O — დაბრუნების კომენტარი
    ws.append(r4)                                                                          # → საველე მენეჯერი
    ws.append(row(5, manager=MGR))                                                         # დადებითი — დასრულდა
    ws.append(row(6, status="უარყოფითი", codes="GEO-01", j="შესწორდა", fixed=True, manager=MGR))  # გასწორდა — დასრულდა
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "qcm": make_user(db, QCM, D.QC_MANAGER),
         "admin": make_user(db, "ტესტის ადმინი", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.commit()
    content = book()
    res = LR.analyze(db, content, [OP])
    assert not [i for i in res["issues"] if i["cat"] not in ("mark_other",)], {i["cat"] for i in res["issues"]}
    W.run_import(db, content, [OP], p["admin"], expected_sha=hashlib.sha256(content).hexdigest())
    p["items"] = {i.protocol_number[-1]: i for i in db.scalars(select(QcItem))}
    return p


def visible(db, user, role):
    return {i.protocol_number[-1] for i in db.scalars(scope.items_query(make_ctx(user, role)))}


def acts(db, item, user, role):
    return set(workflow.available_actions(db, item, user, role))


def test_each_role_sees_its_queue_and_can_continue(db, env):
    it, sv, op, mgr, qcm = env["items"], env["sv"], env["op"], env["mgr"], env["qcm"]
    assert {k: v.state for k, v in it.items()} == {
        "1": D.AWAITING_FIELD, "2": D.AWAITING_QC, "3": D.AWAITING_QCM, "4": D.AWAITING_FIELD,   # 4 — 2026-11-19
        "5": D.CLOSED, "6": D.CLOSED}
    assert all(v.operator_id == op.id for v in it.values())                     # ფურცლის ოპერატორთან დარჩა
    # ხედვა: ველი — გაგზავნილი, დადებითის გარდა; ოპერატორი — თავისი ყველა; QC მენეჯერი — ყველა
    assert visible(db, sv, D.SURVEYOR) == visible(db, mgr, D.FIELD_MANAGER) == {"1", "2", "3", "4", "6"}
    assert visible(db, op, D.QC_OPERATOR) == visible(db, qcm, D.QC_MANAGER) == {"1", "2", "3", "4", "5", "6"}
    # მოქმედებები — მხოლოდ იქ, სადაც Excel-ში შეჩერდა; შესრულებული თავიდან არ მოითხოვება
    assert "field_respond" in acts(db, it["1"], sv, D.SURVEYOR)
    assert {"qc_confirm", "qc_return"} <= acts(db, it["2"], op, D.QC_OPERATOR)
    assert "field_respond" not in acts(db, it["2"], sv, D.SURVEYOR)
    assert {"qcm_stand", "qcm_field_right", "qcm_both_right"} <= acts(db, it["3"], qcm, D.QC_MANAGER)
    # Manager Review Workflow (2026-11-19): ძველი „მენეჯერთან დაბრუნებული“ → ველზე, მენეჯრის დადასტურებით
    assert it["4"].manager_required and it["4"].field_response is None
    assert "field_respond" in acts(db, it["4"], sv, D.SURVEYOR) and "field_respond" not in acts(db, it["4"], mgr, D.FIELD_MANAGER)   # 2026-11-20: მენეჯერი ადასტურებს, არ პასუხობს
    for k in ("5", "6"):
        a = acts(db, it[k], op, D.QC_OPERATOR) | acts(db, it[k], sv, D.SURVEYOR) | acts(db, it[k], mgr, D.FIELD_MANAGER)
        assert not a & {"send", "qc_confirm", "qc_return", "field_respond", "manager_respond", "qcm_stand"}
    # არსებული კომენტარი / პასუხი / კოდი ადგილზეა
    assert it["2"].field_response == D.R_CORRECTED and it["1"].qc_comment == "კომენტარი"
    assert [c.code for c in it["1"].codes] == ["GEO-01"] and it["4"].returned_comment == "ისევ არ გასწორდა"
    # მუშაობა გრძელდება ჩვეულებრივ: ამზომველი პასუხობს → QC-ის გადასამოწმებელი
    workflow.apply(db, it["1"], sv, D.SURVEYOR, "field_respond",
                   {"response": D.R_CORRECTED, "comment": "გასწორდა", "version": str(it["1"].version)})
    db.commit()
    assert it["1"].state == D.AWAITING_QC and {"qc_confirm", "qc_return"} <= acts(db, it["1"], op, D.QC_OPERATOR)
    assert it["1"].qc_comment == "კომენტარი" and it["1"].legacy_extra["raw"]                 # ძველი არ დაიკარგა


def test_people_plan_compares_without_creating(db, env):
    from app.models import User
    before = db.scalar(select(__import__("sqlalchemy").func.count()).select_from(User))
    content = book()
    rows = LP.plan(db, LR.analyze(db, content, [OP]))
    assert {(r["role"], r["status"]) for r in rows} == {(D.SURVEYOR, "ok"), (D.QC_OPERATOR, "ok"),
                                                         (D.FIELD_MANAGER, "ok")}
    env["sv"].roles.clear()
    db.commit()
    make_user(db, "ტესტის ამზომველი", D.SURVEYOR)                               # იგივე სახელი — ორი მომხმარებელი
    make_user(db, "ტესტის ოპერატორი1", D.ADMIN)
    rows = {(r["role"]): r for r in LP.plan(db, LR.analyze(db, content, [OP]))}
    assert rows[D.SURVEYOR]["status"] == "ambiguous" and len(rows[D.SURVEYOR]["candidates"]) == 2
    wb = openpyxl.load_workbook(io.BytesIO(LP.book(list(rows.values()))))
    assert wb["ადამიანები"].max_row == 4 and wb["სიები"].sheet_state == "hidden"
    assert db.scalar(select(__import__("sqlalchemy").func.count()).select_from(User)) == before + 2   # მხოლოდ ტესტის
