# -*- coding: utf-8 -*-
"""QC Excel ექსპორტი (2026-11-17): kind=systematic|sporadic|all; თარიღის გარეშე — სრული შესაბამისი არჩევანი;
ნაგულისხმევად — მხოლოდ პლატფორმის ახალი ოქმები (source=new|legacy|all); თარიღიანი ბმული — როგორც ადრე."""
import datetime as dt
import io

import openpyxl

from app import domain as D
from tests.conftest import make_item
from tests.test_workflow_2026_11 import login


def _protos(c, q=""):
    r = c.get("/qc/export.xlsx" + (f"?{q}" if q else ""))
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    return {ws.cell(i, 1).value for i in range(2, ws.max_row + 1)}, r.headers["content-disposition"]


def test_export_kind_source_and_full_selection(db, people):
    now, old = dt.datetime.now(), dt.datetime(2026, 3, 2, 10)
    spec = [("7800001", D.SYSTEMATIC, False, now), ("7800002", D.SPORADIC, False, now),
            ("7800003", D.SYSTEMATIC, False, old), ("7800004", D.SYSTEMATIC, True, old),   # ისტორიული
            ("7800005", D.SPORADIC, False, None)]                                          # გასავლელი
    for n, (p, kind, legacy, sent) in enumerate(spec):
        it = make_item(db, people, p, f"c{n}")
        it.kind, it.is_legacy, it.assigned_at = kind, legacy, now
        if sent:
            it.state, it.verdict, it.first_sent_at = D.AWAITING_FIELD, D.NEGATIVE, sent
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    got, cd = _protos(c)                                            # თარიღის გარეშე — ყველა გავლილი, მხოლოდ ახალი
    assert got == {"7800001", "7800002", "7800003"} and "sruli" in cd
    assert _protos(c, "kind=sporadic")[0] == {"7800002"}
    assert _protos(c, "kind=systematic")[0] == {"7800001", "7800003"}
    assert _protos(c, "kind=all&source=all")[0] == {"7800001", "7800002", "7800003", "7800004"}
    assert _protos(c, "source=legacy")[0] == {"7800004"}
    today = dt.date.today().isoformat()
    assert _protos(c, f"date_from={today}")[0] == {"7800001", "7800002"}           # ძველი თარიღიანი ბმული
    assert _protos(c, "date_from=2026-03-01&date_to=2026-03-05")[0] == {"7800003"}
    assert _protos(c, "date_from=2026-03-01&date_to=2026-03-05&source=all")[0] == {"7800003", "7800004"}
    assert _protos(c, "state=pending")[0] == {"7800005"}                          # სტატუსი, თარიღის გარეშე
    assert "7800002" not in _protos(login(people["op2"], D.QC_OPERATOR))[0]        # როლის წვდომა — უცვლელი
