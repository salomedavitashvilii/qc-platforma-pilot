# -*- coding: utf-8 -*-
"""D-017 (ლუკა, 2026-12-07): QC Excel ექსპორტში სვეტი „შემოწმების თარიღი“ = QcItem.checked_at, „სტატუსის“ შემდეგ.
ადგილობრივი დრო, სიების ფორმატით (დდ.თთ.წწწწ სს:წწ); checked_at არ აქვს — ცარიელი. სხვა სვეტები — იგივე რიგით."""
import datetime as dt
import io

import openpyxl

from app import domain as D
from tests.conftest import make_item
from tests.test_workflow_2026_11 import login

HEADER = ["ოქმი", "საკადასტრო კოდი", "სახეობა", "ოპერატორი", "სტატუსი", "შემოწმების თარიღი", "ხარვეზის კოდები",
          "QC კომენტარი", "გაგზავნის დრო", "მდგომარეობა", "საველე მენეჯერი", "ამზომველი"]


def _sheet(c, q=""):
    r = c.get("/qc/export.xlsx" + (f"?{q}" if q else ""))
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    rows = [[cell.value for cell in row] for row in ws.iter_rows()]
    return rows[0], {row[0]: dict(zip(rows[0], row)) for row in rows[1:]}


def test_export_has_check_date_right_after_status(db, people):
    sent, checked = dt.datetime(2026, 12, 5, 16, 40), dt.datetime(2026, 12, 5, 14, 7)
    a = make_item(db, people, "7900001", "c1")
    a.state, a.verdict, a.first_sent_at, a.checked_at = D.AWAITING_FIELD, D.NEGATIVE, sent, checked
    b = make_item(db, people, "7900002", "c2")                           # სტატუსი მინიჭებულია, დრო უცნობია (ძველი)
    b.state, b.verdict, b.first_sent_at, b.checked_at = D.AWAITING_FIELD, D.POSITIVE, sent, None
    p = make_item(db, people, "7900003", "c3")                           # გასავლელი — სტატუსი ჯერ არ აქვს
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)

    head, rows = _sheet(c)
    assert head == HEADER
    assert head.index("შემოწმების თარიღი") == head.index("სტატუსი") + 1
    assert rows["7900001"]["შემოწმების თარიღი"] == "05.12.2026 14:07"
    assert rows["7900001"]["სტატუსი"] == D.VERDICT_LABELS[D.NEGATIVE]
    assert rows["7900001"]["გაგზავნის დრო"] == "05.12.2026 16:40"          # სხვა სვეტი უცვლელია
    assert rows["7900002"]["შემოწმების თარიღი"] in (None, "")
    assert rows["7900002"]["სტატუსი"] == D.VERDICT_LABELS[D.POSITIVE]

    head, rows = _sheet(c, "state=pending")                              # სტატუსის ფილტრი — იგივე სვეტები
    assert head == HEADER
    assert rows[p.protocol_number]["შემოწმების თარიღი"] in (None, "")
