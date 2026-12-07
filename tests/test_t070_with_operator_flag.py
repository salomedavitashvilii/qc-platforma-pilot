# -*- coding: utf-8 -*-
"""T-070 #A1 (სალომეს ვიზუალური შემოწმება, 2026-12-04): სიის სტრიქონის ნიშანი row.with_operator — ოქმი ოპერატორის
მხარესაა (პირველი ეტაპი ან QC მენეჯრის დაბრუნება), რომ UI-მ წარწერა „არ დათანხმებული — ოპერატორთან“ აჩვენოს და არა
„QC მენეჯერთან“. /qc, /qc/disagreements და /checked. მხოლოდ გამოგონილი მონაცემი."""
from app import domain as D
from tests.test_preqc_access import login
from tests.test_t069_operator_disputed_tab import three


def flags(c, url):
    r = c.get(url)
    assert r.status_code == 200, url
    return {x.id: (x.with_operator, x.at_operator) for x in r.context["rows"]}


def test_with_operator_covers_first_stage_and_qcm_return(db, people):
    at_op, ret, stood = three(db, people)
    want = {at_op.id: True, ret.id: True, stood.id: False}

    op = login(people["op"], D.QC_OPERATOR)
    got = flags(op, "/qc?tab=disputed&kind=all")
    assert {i: w for i, (w, _) in got.items()} == {at_op.id: True, ret.id: True}
    assert got[ret.id][1] is False                    # ძველი at_operator დაბრუნებას არ ფარავდა — ამიტომ ახალი ნიშანი

    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        for url in ("/qc?tab=disputed&kind=all", "/qc/disagreements?sub=all&kind=all", "/checked"):
            got = flags(c, url)
            assert {i: got[i][0] for i in want if i in got} == {i: w for i, w in want.items() if i in got}, (who, url)
            assert set(want) <= set(got), (who, url)


def test_non_dispute_rows_are_not_with_operator(db, people):
    at_op, _ret, _stood = three(db, people)
    c = login(people["qcm"], D.QC_MANAGER)
    r = c.get("/qc?tab=all&kind=all")
    assert r.status_code == 200
    for x in r.context["rows"]:
        assert x.with_operator == (x.id in {at_op.id, _ret.id}), x.id
