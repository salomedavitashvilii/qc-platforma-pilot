# -*- coding: utf-8 -*-
"""გადასამოწმებელი წიგნი, ხელით გადაწყვეტა, სრული ორიგინალის შენახვა და სტატისტიკის წყარო — მხოლოდ გამოგონილი მონაცემით."""
import hashlib
import io

import openpyxl
import pytest
from sqlalchemy import select

from app import domain as D
from app.models import DefectCode, QcItem
from app.services import legacy_book as LB
from app.services import legacy_review as LR
from app.services import legacy_write as W
from app.services import stats as S
from conftest import ctx as make_ctx
from conftest import make_user
from test_legacy_review import HEAD, MGR, OP, SV, row


def source():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    ws.append(row(1))                                                     # 2 — სუფთა
    ws.append(row(3, status=""))                                          # 3 — უსტატუსო
    ws.append(row(10, status="უარყოფითი", codes="GEO-01"))                # 4 — დუბლიკატი (I)
    ws.append(row(2))                                                     # 5
    ws.append(row(10, status="დადებითი"))                                 # 6 — დუბლიკატი (II), არამეზობელი
    ws.cell(row=3, column=17).value = "2026-06-03 10:00:00"               # Q — კონტროლის სინქრონი
    ws.cell(row=3, column=19).value = "2026-06-04 10:00:00"               # S — ველის სინქრონი (იგივე სათაური)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def env(db):
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "admin": make_user(db, "ტესტის ადმინი", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.commit()
    return p


def fill(book: bytes, answers: dict) -> bytes:
    """answers: {(ფურცელი, Row Number): {სვეტი: მნიშვნელობა}} — ადამიანის შევსების იმიტაცია."""
    wb = openpyxl.load_workbook(io.BytesIO(book))
    for name in (LB.S_STATUS, LB.S_DUP, LB.S_OTHER):
        ws = wb[name]
        head = [c.value for c in ws[1]]
        for r in range(2, ws.max_row + 1):
            got = answers.get((name, ws.cell(row=r, column=head.index("Row Number") + 1).value), {})
            for col, v in got.items():
                ws.cell(row=r, column=head.index(col) + 1).value = v
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_book_keeps_original_rows_and_manual_only_categories(db, env):
    res = LR.analyze(db, source(), [MGR])
    cats = {i["cat"] for i in res["issues"]}
    assert {"status_unknown", "dup_in_file"} <= cats
    for cat in LR.MANUAL_ONLY:                                             # საერთო წესით — არა
        with pytest.raises(ValueError):
            LR.set_rule(db, env["admin"], cat, LR.CATS[cat][1][0])
    wb = openpyxl.load_workbook(io.BytesIO(LB.build(res, LR.load_decisions(db))))
    assert wb[LB.S_LISTS].sheet_state == "hidden"
    st = wb[LB.S_STATUS]
    head = [c.value for c in st[1]]
    assert head[:4] == LB.ID_COLS and all(h in head for h in LB.MANUAL[LB.S_STATUS])
    assert st.max_row == 2 and st.cell(row=2, column=3).value == MGR and st.cell(row=2, column=4).value == 3
    assert st.cell(row=2, column=head.index("ოქმის N") + 1).value == "7000003"          # ორიგინალი სვეტი
    assert st.cell(row=2, column=head.index("QC კომენტარი") + 1).value == "კომენტარი"
    raw = next(r for r in res["recs"] if r["proto"] == "7000003")["_raw"]
    assert len({h for _c, h, _v in raw}) == len(raw)                       # ორი „სინქრონის დრო“ არ ერწყმის
    assert {"სინქრონის დრო", "სინქრონის დრო (2)"} <= set(head)
    assert st.data_validations.dataValidation                                         # სიიდან არჩევა
    dup = wb[LB.S_DUP]
    assert dup.max_row == 3 and {dup.cell(row=r, column=4).value for r in (2, 3)} == {4, 6}
    rv = LR.review(res, LR.load_decisions(db))
    assert not rv["ready"]


def test_answers_are_checked_against_the_workflow_stage(db, env):
    content = source()
    res = LR.analyze(db, content, [MGR])
    book = LB.build(res, LR.load_decisions(db))
    wrong = fill(book, {(LB.S_STATUS, 3): {"საბოლოო სტატუსი": "უარყოფითი", "პასუხისმგებელი როლი": "QC ოპერატორი"}})
    answers, errors = LB.read(wrong, res)
    assert not answers and len(errors) == 1 and "ამზომველი" in errors[0]       # უარყოფითი, პასუხის გარეშე → ველზე
    ok = fill(book, {(LB.S_STATUS, 3): {"საბოლოო სტატუსი": "უარყოფითი", "პასუხისმგებელი როლი": "ამზომველი",
                                        "საჭირო მოქმედება": "გასწორება", "განმარტება": "შემოწმდა ხელით"}})
    answers, errors = LB.read(ok, res)
    assert not errors and [a["o"] for a in answers.values()] == ["status_negative"]
    # წყაროს ხაზი შეიცვალა → ძველი პასუხი აღარ ერგება
    wb = openpyxl.load_workbook(io.BytesIO(content))
    wb[MGR].cell(row=3, column=9).value = "სხვა კომენტარი"
    buf = io.BytesIO()
    wb.save(buf)
    answers, errors = LB.read(ok, LR.analyze(db, buf.getvalue(), [MGR]))
    assert not answers and errors


def test_import_with_book_keeps_everything(db, env, monkeypatch):
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    content = source()
    res = LR.analyze(db, content, [MGR])
    for cat in {i["cat"] for i in res["issues"]} - LR.MANUAL_ONLY:
        LR.set_rule(db, env["admin"], cat, next(o for o in LR.CATS[cat][1] if not LR.OPT[o][1]))
    book = fill(LB.build(res, LR.load_decisions(db)), {
        (LB.S_STATUS, 3): {"საბოლოო სტატუსი": "უარყოფითი", "პასუხისმგებელი როლი": "ამზომველი", "განმარტება": "ხელით"},
        (LB.S_DUP, 4): {"ჩანაწერის როლი": "ისტორია"},
        (LB.S_DUP, 6): {"ჩანაწერის როლი": "მიმდინარე მდგომარეობა", "პასუხისმგებელი როლი": "არავინ — დასრულებულია"}})
    with pytest.raises(W.PlanError):                                       # წიგნის გარეშე — გადასაწყვეტია
        W.run_import(db, content, [MGR], env["admin"], expected_sha=hashlib.sha256(content).hexdigest())
    run = W.run_import(db, content, [MGR], env["admin"], expected_sha=hashlib.sha256(content).hexdigest(),
                       review_content=book, expected_review_sha=hashlib.sha256(book).hexdigest())
    items = {i.protocol_number: i for i in db.scalars(select(QcItem).where(QcItem.legacy_source.like("xlsx:%")))}
    assert set(items) == {"7000001", "7000002", "7000003", "7000010"} and run.item_count == 4
    nos = items["7000003"]
    assert nos.verdict == D.NEGATIVE and nos.state == D.AWAITING_FIELD
    assert nos.legacy_extra["status_set_by_review"] == "უარყოფითი" and nos.legacy_extra["review"][0]["note"] == "ხელით"
    assert any(h == "შემოწმების სტატუსი" for _c, h, _v in nos.legacy_extra["raw"]) is False        # ორიგინალი ცარიელი იყო
    dup = items["7000010"]
    assert dup.verdict == D.POSITIVE and dup.state == D.CLOSED
    hist = [e for e in dup.events if e.action == "legacy_history"]
    assert len(hist) == 1 and ["H", "", "GEO-01"] in hist[0].data["raw"]                           # ისტორია სრულად
    assert {"I", "QC კომენტარი", "კომენტარი"} <= set(sum((list(x) for x in hist[0].data["raw"]), []))


def test_stats_source_filter(db, env):
    db.add(QcItem(protocol_number="7100001", cadcode="999.03.01.01.001.001", kind=D.SYSTEMATIC, is_legacy=True,
                  checked_at=S.dt.datetime(2026, 6, 1, 12), verdict=D.POSITIVE, state=D.CLOSED))
    db.add(QcItem(protocol_number="7100002", cadcode="999.03.01.01.001.002", kind=D.SYSTEMATIC,
                  checked_at=S.dt.datetime(2026, 11, 1, 12), verdict=D.NEGATIVE, state=D.AWAITING_FIELD))
    db.commit()
    ctx = make_ctx(env["admin"], D.ADMIN)
    n = lambda src: S.kpi(db, ctx, S.parse_filters({"source": src}))["checked"]
    assert (n(""), n("new"), n("legacy"), n("all"), n("xyz")) == (1, 1, 1, 2, 1)       # ნაგულისხმევი — „ახალი“
