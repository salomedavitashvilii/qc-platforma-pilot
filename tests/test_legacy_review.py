# -*- coding: utf-8 -*-
"""ისტორიული ხარვეზების Dry Run — მხოლოდ გამოგონილი მონაცემით. ჩაწერა (ოქმები/მომხმარებლები) აკრძალულია."""
import datetime as dt
import io
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl.styles import PatternFill
from sqlalchemy import func, select

from app import domain as D
from app.main import app
from app.models import DefectCode, QcItem, Setting, User
from app.services import legacy_review as LR
from conftest import make_user

SAME = {"origin": "http://testserver"}
MGR, SV, OP = "ტესტის მენეჯერი", "ტესტის ამზომველი", "ტესტის ოპერატორი"
HEAD = ["ოქმის N", "CADCODE", "QC სპეციალისტი", "დამატების თარიღი", "შემოწმების სტატუსი", "ამგეგმავი",
        "ამგეგმავი (2)", "", "QC კომენტარი", "საველე მენეჯერის სტატუსი", "საველე ჯგუფის კომენტარი",
        "უკუკავშირის თარიღი", "გასწორდა", "ხარვეზია", "უკან დაბრუნებული ხარვეზის კომენტარი", "კონტროლი sync",
        "სინქრონის დრო", "საველე sync", "სინქრონის დრო", "მენეჯერი"]
WHEN = dt.datetime(2026, 6, 3, 20, 34, 5, 123000)        # მიკროწამებით — ძველი წამკითხველი ვერ კითხულობდა


def row(n, status="დადებითი", surveyor=SV, op=OP, codes="", j="", fixed=False, added=WHEN, ldate="", manager=""):
    return [str(7_000_000 + n), f"999.01.01.01.001.{n:03d}", op, added, status, surveyor, "", codes, "კომენტარი",
            j, "", ldate, fixed, False, "", "", None, "", None, manager]


def workbook(extra_sheet=True):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    ws.append(row(1))                                               # სუფთა, დასრულებული (დადებითი)
    ws.append(row(2, status="უარყოფითი", codes="GEO-01"))           # დაუსრულებელი — ველზე
    ws.append(row(3, status=""))                                    # სტატუსი ცარიელი
    ws.append(row(4, status="რეკომენდაცია", fixed=True))
    ws.append(row(4, status="რეკომენდაცია", fixed=True))            # ფაილში ორჯერ
    ws.append(row(5, surveyor="უცნობი პირი"))                       # ამზომველი ვერ მოიძებნა
    ws.append(row(6, status="უარყოფითი", codes="ZZZ-99", fixed=True))  # უცნობი კოდი
    ws.append(row(7))                                               # პლატფორმაში უკვე არის
    ws.append(row(8, ldate="წაიშალა"))
    ws.cell(row=10, column=11).fill = PatternFill("solid", fgColor="FFF4CCCC")   # შეფერილი უჯრა (row 8)
    other = wb.create_sheet("სხვა მენეჯერი")
    other.append(HEAD)
    other.append(row(50))
    sp = wb.create_sheet(LR.SPORADIC_TAB)
    sp.append(HEAD[:7] + ["ხარვეზის ტიპი"] + HEAD[8:])
    sp.append(row(9, manager=MGR))                                  # ჩვენი მენეჯერის სპორადული
    sp.append(row(60, manager="სხვა მენეჯერი"))                     # სხვისი — არ შედის
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def setup(db):
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "admin": make_user(db, "ტესტის ადმინი", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.add(QcItem(protocol_number="7000007", cadcode="999.01.01.01.001.007", kind=D.SYSTEMATIC, state=D.PENDING))
    db.commit()
    return p


def counts(db):
    return db.scalar(select(func.count()).select_from(QcItem)), db.scalar(select(func.count()).select_from(User))


def test_dry_run_finds_every_problem_and_writes_nothing(db, setup):
    before = counts(db)
    res = LR.analyze(db, workbook(), [MGR])
    assert counts(db) == before
    assert res["records"] == 10                                     # 9 ხაზი + 1 სპორადული (სხვისი არა)
    assert res["teams"] == {MGR: 10}
    cats = {i["cat"] for i in res["issues"]}
    assert {"status_unknown", "dup_identical", "surveyor_unmatched", "codes_unknown", "exists_differs",
            "comment_deleted", "mark_other"} <= cats
    assert "open_operator_active" not in cats and "open_needs_operator" not in cats    # აქტიური — თავის ოპერატორთან
    assert not [i for i in res["issues"] if i["cat"] == "date_missing"]       # მიკროწამები წაიკითხა
    clean = [r for r in res["rows"] if not r["issues"]]
    assert {r["proto"] for r in clean} >= {"7000001"}
    assert res["existing"] == 1
    rv = LR.review(res, LR.load_decisions(db))
    assert not rv["ready"] and rv["pending"] == len(res["issues"])


def test_decisions_rules_blocking_and_revalidation(db, setup):
    res = LR.analyze(db, workbook(), [MGR])
    by_key = {i["key"]: i for i in res["issues"]}
    dup = [i["key"] for i in res["issues"] if i["cat"] == "dup_identical"]
    assert LR.decide(db, setup["admin"], dup, "merge_identical", by_key) == 2
    assert LR.decide(db, setup["admin"], dup, "keep_sporadic", by_key) == 0        # სხვა კატეგორიის ვარიანტი
    for c in {i["cat"] for i in res["issues"]} - LR.MANUAL_ONLY:          # უსტატუსო — მხოლოდ ჩანაწერზე
        LR.set_rule(db, setup["admin"], c, LR.CATS[c][1][0])
    for i in res["issues"]:
        if i["cat"] in LR.MANUAL_ONLY:
            LR.decide(db, setup["admin"], [i["key"]], "fix_in_excel" if i["cat"] == "status_unknown" else "exclude", by_key)
    rv = LR.review(res, LR.load_decisions(db))
    assert rv["pending"] == 0 and rv["blocking"] > 0 and not rv["ready"]           # fix_in_excel / register… ბლოკავს
    stored = json.dumps(db.get(Setting, LR.SETTING_KEY).value, ensure_ascii=False)
    assert SV not in stored and "უცნობი პირი" not in stored and "კომენტარი" not in stored
    # ხაზის შინაარსი შეიცვალა → ძველი ინდივიდუალური გადაწყვეტილება აღარ ერგება („გადასაწყვეტია“)
    for c in list(LR.load_decisions(db)["rules"]):
        LR.clear(db, cat=c)
    unk = [i["key"] for i in res["issues"] if i["cat"] == "surveyor_unmatched"]
    LR.decide(db, setup["admin"], unk, "keep_name_only", by_key)
    again = LR.review(LR.analyze(db, workbook(), [MGR]), LR.load_decisions(db))
    assert again["cats"]["surveyor_unmatched"]["pending"] == 0
    wb = openpyxl.load_workbook(io.BytesIO(workbook()))
    wb[MGR].cell(row=7, column=6).value = "სხვა უცნობი"
    buf = io.BytesIO()
    wb.save(buf)
    changed = LR.review(LR.analyze(db, buf.getvalue(), [MGR]), LR.load_decisions(db))
    assert changed["cats"]["surveyor_unmatched"]["pending"] == 1


def operator_workbook():
    """ფურცელი = QC ოპერატორი (რეალური ცხრილის ფორმა): მენეჯერი — „მენეჯერი“ სვეტში, სპორადული — ოპერატორით."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = OP
    ws.append(HEAD)
    ws.append(row(1, manager=MGR))
    ws.append(row(2, status="უარყოფითი", codes="GEO-01", manager=MGR))
    other = wb.create_sheet("სხვა ოპერატორი")
    other.append(HEAD)
    other.append(row(50, op="სხვა ოპერატორი", manager=MGR))
    sp = wb.create_sheet(LR.SPORADIC_TAB)
    sp.append(HEAD[:7] + ["ხარვეზის ტიპი"] + HEAD[8:])
    sp.append(row(9, manager=MGR))                                  # ჩვენი ოპერატორის სპორადული
    sp.append(row(60, op="სხვა ოპერატორი", manager=MGR))            # სხვა ოპერატორის — არ შედის
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_operator_sheets_take_the_team_from_the_manager_column(db, setup):
    content = operator_workbook()
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    assert LR.sheet_layout(wb[OP]) == "operator"
    assert LR.sheet_layout(openpyxl.load_workbook(io.BytesIO(workbook()), read_only=True)[MGR]) == "manager"
    before = counts(db)
    res = LR.analyze(db, content, [OP])
    assert counts(db) == before
    assert res["records"] == 3 and res["teams"] == {MGR: 3}                    # 2 ხაზი + 1 სპორადული
    assert {r["proto"] for r in res["rows"]} == {"7000001", "7000002", "7000009"}
    assert not [i for i in res["issues"] if i["cat"] in ("manager_unmatched", "hist_operator_unmatched")]


def test_import_is_technically_blocked(db, setup):
    assert LR.IMPORT_ENABLED is False
    with pytest.raises(PermissionError):
        LR.run_import(db, workbook(), [MGR], setup["admin"], expected_sha="x")


def login(user, role):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return c


def test_browser_flow_admin_only(db, setup):
    before = counts(db)
    assert login(setup["op"], D.QC_OPERATOR).get("/admin/legacy-import").status_code == 403
    c = login(setup["admin"], D.ADMIN)
    r = c.post("/admin/legacy-import/upload", headers=SAME, follow_redirects=False,
               files={"file": ("legacy.xlsx", workbook(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 303
    token = r.headers["location"].split("t=")[1].split("&")[0]
    page = c.get(f"/admin/legacy-import?t={token}")
    assert MGR in page.text and "სხვა მენეჯერი" in page.text
    r = c.post("/admin/legacy-import/teams", data={"t": token, "team": MGR}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    page = c.get(f"/admin/legacy-import?t={token}&cat=dup_identical")
    assert page.status_code == 200 and "სრულიად იდენტურია" in page.text and "გადასაწყვეტია" in page.text
    r = c.post("/admin/legacy-import/decide", headers=SAME, follow_redirects=False,
               data={"t": token, "action": "rule", "rule_cat": "dup_identical", "rule_opt": "merge_identical"})
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    r = c.post("/admin/legacy-import/decide", headers=SAME, follow_redirects=False,
               data={"t": token, "action": "decide_filtered", "cat": "surveyor_unmatched", "q": "უცნობი",
                     "opt": "keep_name_only"})
    assert "ok=" in r.headers["location"]
    rv = LR.review(LR.analyze(db, workbook(), [MGR]), LR.load_decisions(db))
    assert rv["cats"]["surveyor_unmatched"]["pending"] == 0
    x = c.get(f"/admin/legacy-import/export.xlsx?t={token}")
    assert x.status_code == 200 and openpyxl.load_workbook(io.BytesIO(x.content)).active.max_row > 1
    for path in ("review-book.xlsx", "people.xlsx"):                     # გადასამოწმებელი წიგნი, ადამიანები
        x = c.get(f"/admin/legacy-import/{path}?t={token}")
        assert x.status_code == 200 and len(openpyxl.load_workbook(io.BytesIO(x.content)).sheetnames) >= 2
    assert login(setup["op"], D.QC_OPERATOR).get(f"/admin/legacy-import/people.xlsx?t={token}").status_code == 403
    assert c.post("/admin/legacy-import/import", headers=SAME).status_code == 403
    assert counts(db) == before
