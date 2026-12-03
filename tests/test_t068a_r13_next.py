# -*- coding: utf-8 -*-
"""T-068a R13 (ლუკა, 2026-12-03): „არ დათანხმებული“ ოქმის გვერდზე „შემდეგი ოქმი“ — next_url / back_url context,
სიის რიგით (ქვე-ჩანართი, ფილტრები, გვერდი), გადაწყვეტილების შემდეგაც; სხვისი ოქმი არ ჩნდება. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

from app import domain as D
from app.models import QcItem
from app.services import dispute_operator as DO
from tests.test_preqc_access import login
from tests.test_t063_disputes_operator import STAND_NOTE, disagree, post

T0 = dt.datetime(2026, 11, 1, 9, 0)


def mk(db, people, n, op="op"):
    """n ცალი „არ დათანხმებული“ (ოპერატორთან), ცნობილი რიგით (field_responded_at ↑)."""
    out = []
    for k in range(n):
        it = disagree(db, people, proto=f"76{9000 + len(out) + 100 * (op == 'op2'):05d}"[-7:])
        it.field_responded_at = T0 + dt.timedelta(minutes=k)
        it.operator_id = people[op].id
        out.append(it)
    db.commit()
    return out


def page(c, url):
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r


def detail(c, it, back):
    return page(c, f"/items/{it.id}?back={quote(back, safe='')}").context


def nxt(ctx):
    u = ctx["next_url"]
    if u is None:
        return None, None
    m = re.match(r"/items/(\d+)\?back=(.+)$", u)
    assert m, u
    return int(m.group(1)), unquote(m.group(2))


def test_list_back_and_next_follow_list_order(db, people):
    items = mk(db, people, 3)
    c = login(people["op"], D.QC_OPERATOR)
    r = page(c, "/qc/disagreements?sub=todo")
    ids = [x.id for x in r.context["rows"]]
    assert ids == [i.id for i in items]
    back = r.context["list_back"]
    assert urlsplit(back).path == "/qc/disagreements" and parse_qs(urlsplit(back).query)["sub"] == ["todo"]
    seen = [ids[0]]
    cur = items[0]
    while True:
        ctx = detail(c, cur, back)
        assert ctx["back_url"] == back
        nid, nback = nxt(ctx)
        if nid is None:
            break
        seen.append(nid)
        cur, back = db.get(QcItem, nid), nback
    assert seen == ids                                   # რიგი = სია; ბოლო → None


def test_page_boundary_moves_to_next_page(db, people):
    items = mk(db, people, 7)
    c = login(people["op"], D.QC_OPERATOR)
    back = "/qc/disagreements?sub=all&per=5"
    nid, nback = nxt(detail(c, items[4], back))          # 1-ლი გვერდის ბოლო → მე-2-ის პირველი
    assert nid == items[5].id
    q = parse_qs(urlsplit(nback).query)
    assert q["page"] == ["2"] and q["per"] == ["5"] and q["sub"] == ["all"]
    r = page(c, nback)
    assert r.context["rows"][0].id == items[5].id
    assert nxt(detail(c, items[6], nback)) == (None, None)


def test_filter_and_sub_are_kept(db, people):
    items = mk(db, people, 4)
    c = login(people["qcm"], D.QC_MANAGER)
    proto = items[2].protocol_number
    back = f"/qc/disagreements?sub=operator&protocol={proto}"
    assert nxt(detail(c, items[2], back)) == (None, None)            # ფილტრით სიაში მარტოა
    back = "/qc/disagreements?sub=operator&kind=all"
    nid, nback = nxt(detail(c, items[0], back))
    assert nid == items[1].id
    q = parse_qs(urlsplit(nback).query)
    assert q["sub"] == ["operator"] and q["kind"] == ["all"]
    r = page(c, "/qc/disagreements?sub=operator&protocol=" + proto)
    assert parse_qs(urlsplit(r.context["list_back"]).query)["protocol"] == [proto]


def test_next_works_after_operator_decision(db, people):
    items = mk(db, people, 3)
    c = login(people["op"], D.QC_OPERATOR)
    back = "/qc/disagreements?sub=todo"
    r = post(c, db, items[0], action=DO.STAND_ACT, comment=STAND_NOTE, back=back)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith(f"/items/{items[0].id}?back=") and "sub%3Dtodo" in loc   # სიის მდგომარეობა არ იკარგება
    page_ = page(c, loc)
    assert items[0].id not in [x.id for x in page(c, back).context["rows"]]     # todo-დან გავიდა
    nid, _ = nxt(page_.context)
    assert nid == items[1].id                                                    # „შემდეგი“ მაინც მუშაობს
    # შუა ოქმი გადაწყდა, ბოლოდან წინა — სწორი შემდეგი
    post(c, db, items[1], action=DO.FIELD_RIGHT_ACT, back=back)
    nid, _ = nxt(detail(c, items[1], back))
    assert nid == items[2].id
    assert nxt(detail(c, items[2], back)) == (None, None)


def test_no_foreign_items_in_next(db, people):
    mine = mk(db, people, 2)
    foreign = mk(db, people, 2, op="op2")
    for k, it in enumerate(foreign):                    # სხვისი — რიგში ჩემებს შორის
        it.field_responded_at = T0 + dt.timedelta(seconds=30 + k)
    db.commit()
    c = login(people["op"], D.QC_OPERATOR)
    for back in ("/qc/disagreements?sub=todo", "/qc/disagreements?sub=all"):
        nid, _ = nxt(detail(c, mine[0], back))
        assert nid == mine[1].id
        assert nxt(detail(c, mine[1], back)) == (None, None)
    # სხვა სიიდან მოსულს „შემდეგი“ არ აქვს; სხვისი ოქმი — როგორც ადრე, წვდომის გარეშე
    assert page(c, f"/items/{mine[0].id}?back=%2Fqc%3Ftab%3Dsent").context["next_url"] is None
    assert c.get(f"/items/{foreign[0].id}?back=%2Fqc%2Fdisagreements").status_code in (403, 404)


def test_qcm_submit_goes_to_next_in_list_order(db, people):
    items = mk(db, people, 3)
    for it in items:                                   # ოპერატორმა „ხარვეზი რჩება“ → QC მენეჯერის „გადასამოწმებელი“
        post(login(people["op"], D.QC_OPERATOR), db, it, action=DO.STAND_ACT, comment=STAND_NOTE)
    q = login(people["qcm"], D.QC_MANAGER)
    back = "/qc/disagreements?sub=review&kind=all"
    nid, nback = nxt(detail(q, items[0], back))
    assert nid == items[1].id and "sub=review" in nback
