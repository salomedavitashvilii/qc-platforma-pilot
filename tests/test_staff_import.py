# -*- coding: utf-8 -*-
"""თანამშრომლების მასობრივი რეგისტრაცია (ერთი Excel, ბევრი ფურცელი) — მხოლოდ გამოგონილი მონაცემით."""
import io

import openpyxl
import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import User
from app.services import staff_import as S
from conftest import make_user

MGR = "ტესტის მენეჯერი"
HEAD = ["სახელი/გვარი", "პირადი #", "პოზიცია", "GMAIL"]
FAKE_PID = "01234567890"                                       # გამოგონილი — არსად არ უნდა გამოჩნდეს


def workbook(extra=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    ws.append([MGR, FAKE_PID, "მენეჯერი", "mgr@example.com"])
    ws.append(["ახალი ამზომველი", FAKE_PID, "ამგეგმავი", "new.sv@example.com"])
    ws.append(["არსებული ამზომველი", FAKE_PID, "ამგეგმავი", "Old.SV@example.com "])
    ws.append(["როლის გარეშე", FAKE_PID, "ამგეგმავი", "norole@example.com"])
    ws.append(["ცუდი ელფოსტა", FAKE_PID, "ამგეგმავი", "not-an-email"])
    ws.append(["მძღოლი მენეჯერი", FAKE_PID, "ამგეგმავი", "driver@example.com"])
    ws.append(["სხვა მენეჯერი", FAKE_PID, "მენეჯერი", "other@example.com"])          # მენეჯერი, მაგრამ არა ფურცლისა
    qc = wb.create_sheet("QC ოპერატორები")
    qc.append(HEAD)
    qc.append(["ტესტის ოპერატორი", None, "QC ოპერატორი", "op@example.com"])
    ro = wb.create_sheet("მონაცემები გასათვალისწინებელი")
    ro.append(["სახელი/გვარი", "პირადი #", "პოზიცია", "მენეჯერი"])
    for n, pos in ((MGR, "მენეჯერი"), ("ახალი ამზომველი", "ამგეგმავი"), ("არსებული ამზომველი", "ამგეგმავი"),
                   ("როლის გარეშე", "ამგეგმავი"), ("ცუდი ელფოსტა", "ამგეგმავი"),
                   ("მძღოლი მენეჯერი", "მენეჯერ/მძღოლი"), ("მხოლოდ როსტერში", "ამგეგმავი")):
        ro.append([n, FAKE_PID, pos, MGR])
    ro.sheet_state = "hidden"
    for row in extra or ():
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def base(db):
    make_user(db, "არსებული ამზომველი", D.SURVEYOR, email="old.sv@example.com")
    make_user(db, "როლის გარეშე", D.QC_OPERATOR, email="norole@example.com")
    db.commit()


def by_name(sp):
    return {p.name: p for p in sp.people}


def test_dry_run_classifies_and_never_reads_personal_ids(db, base):
    before = db.scalar(select(func.count()).select_from(User))
    sp = S.plan(db, workbook())
    assert db.scalar(select(func.count()).select_from(User)) == before
    p = by_name(sp)
    assert (p[MGR].role, p[MGR].action) == (D.FIELD_MANAGER, "create")
    assert (p["ახალი ამზომველი"].role, p["ახალი ამზომველი"].action) == (D.SURVEYOR, "create")
    assert p["არსებული ამზომველი"].action == "exists" and p["არსებული ამზომველი"].user_id
    assert p["როლის გარეშე"].action == "manual"                                         # --add-roles-ის გარეშე
    assert p["ცუდი ელფოსტა"].action == "manual" and "ელფოსტა არასწორია" in p["ცუდი ელფოსტა"].issues
    assert p["მძღოლი მენეჯერი"].action == "manual"                                       # როსტერში სხვა პოზიცია
    assert p["სხვა მენეჯერი"].role is None and p["სხვა მენეჯერი"].action == "manual"     # როლი არ გამოიცნობა
    assert (p["ტესტის ოპერატორი"].role, p["ტესტის ოპერატორი"].action) == (D.QC_OPERATOR, "create")
    assert len(sp.roster_only) == 1 and not sp.ready
    dump = repr(sp) + S.book(sp).hex()
    assert FAKE_PID not in repr(sp) and FAKE_PID.encode().hex() not in dump
    wb = openpyxl.load_workbook(io.BytesIO(S.book(sp)))
    assert wb.sheetnames[:2] == ["გეგმა", "გასარკვევი"] and wb["გასარკვევი"].max_row == 1 + len(sp.by("manual"))
    assert all(FAKE_PID not in str(c.value) for ws in wb.worksheets for r in ws.iter_rows() for c in r)


def test_add_roles_and_duplicate_rows(db, base):
    dup = [["ახალი ამზომველი", FAKE_PID, "ამგეგმავი", "new.sv@example.com"],            # იგივე ადამიანი ორჯერ
           ["ორი ელფოსტა", FAKE_PID, "ამგეგმავი", "a@example.com"], ["ორი ელფოსტა", FAKE_PID, "ამგეგმავი", "b@example.com"],
           ["სხვა სახელი", FAKE_PID, "ამგეგმავი", "op@example.com"]]                    # სხვისი ელფოსტა
    sp = S.plan(db, workbook(dup), add_roles=True)
    p = [x for x in sp.people if x.name == "ახალი ამზომველი"]
    assert [x.action for x in p] == ["create", "exists"]
    assert {x.action for x in sp.people if x.name == "ორი ელფოსტა"} == {"manual"}
    assert {x.action for x in sp.people if x.email == "op@example.com"} == {"manual"}
    assert by_name(sp)["როლის გარეშე"].action == "add_role"


def test_apply_only_when_clean_and_counts_match(db, base):
    clean = S.plan(db, workbook(), add_roles=True)
    with pytest.raises(S.StaffImportAborted):                                            # ხელით გადასაწყვეტი რჩება
        S.apply(db, clean, expect_new=3, expect_roles=1)
    wb = openpyxl.load_workbook(io.BytesIO(workbook()))
    ws = wb[MGR]
    for r in range(ws.max_row, 1, -1):
        if ws.cell(row=r, column=1).value in ("ცუდი ელფოსტა", "მძღოლი მენეჯერი", "სხვა მენეჯერი"):
            ws.delete_rows(r)
    buf = io.BytesIO()
    wb.save(buf)
    sp = S.plan(db, buf.getvalue(), add_roles=True)
    assert sp.ready and len(sp.by("create")) == 3 and S.counts(sp)["roles_added"] == 1
    with pytest.raises(S.StaffImportAborted):
        S.apply(db, sp, expect_new=2, expect_roles=1)                                    # რიცხვი არ ემთხვევა
    r = S.apply(db, sp, expect_new=3, expect_roles=1)
    assert r == {"created": 3, "roles_added": 1, "attached": 0}
    u = db.scalar(select(User).where(User.email == "norole@example.com"))
    assert u.role_set == {D.QC_OPERATOR, D.SURVEYOR} and u.personal_id is None
    assert all(x.personal_id is None for x in db.scalars(select(User)))
    again = S.plan(db, buf.getvalue(), add_roles=True)                                    # განმეორება — ახალი აღარ
    assert not again.by("create") and not again.by("add_role") and again.ready
