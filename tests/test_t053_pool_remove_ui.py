# -*- coding: utf-8 -*-
"""T-053 P2 — ადმინის „ბლოკების ამოღება“: სია, გადახედვა, მიზეზი + სავალდებულო განმარტება, დადასტურება, დაცვა,
შეტყობინებები, ისტორია, უფლებები და View As. მხოლოდ გამოგონილი მონაცემი."""
import re
from urllib.parse import unquote

from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, DistPoolItem, QcItem
from app.services import pool as P
from test_pool import block, give_block, pool_rows, pw, upload, w  # noqa: F401  (fixtures)
from test_workflow_2026_11 import ORIGIN, login

URL = "/distribution/pool/remove"


def _setup(pw, db):
    upload(pw, block(pw, "202.99.01.01.001", 3) + block(pw, "202.99.01.01.002", 2, proto0=9100000)
           + block(pw, "202.99.01.01.003", 2, proto0=9200000))
    part = pool_rows(db, block_key="202.99.01.01.002")
    P.G.begin_locked(db, "test")
    P.give(db, [part[0].id], pw["op"].id)                                                   # 002 — ნაწილობრივ
    db.commit()


def _msg(r):
    return unquote(r.headers["location"])


def test_page_lists_full_and_protected(pw, db):
    _setup(pw, db)
    h = login(pw["admin"], D.ADMIN).get(URL).text
    full = h[h.index('id="r-full"'):h.index('id="r-partial"')]
    assert 'value="202.99.01.01.001"' in full and 'value="202.99.01.01.003"' in full
    assert "202.99.01.01.002" not in full                                                   # ნაწილობრივი — არ ინიშნება
    assert "202.99.01.01.002" in h[h.index('id="r-partial"'):]
    assert "ბლოკების ამოღება" in login(pw["admin"], D.ADMIN).get("/distribution/pool").text  # ბმული აუზიდან


def test_preview_then_apply_with_reason_and_comment(pw, db):
    _setup(pw, db)
    a = login(pw["admin"], D.ADMIN)
    r = a.post(URL + "/preview", data={"block": ["202.99.01.01.001", "202.99.01.01.002"]}, headers=ORIGIN)
    assert r.status_code == 200
    assert "ამოიღება: <b>1</b> ბლოკი · <b>3</b> ოქმი" in r.text and "დაცულია — ნაწილობრივ მიცემული" in r.text
    assert "data-confirm=" in r.text and 'name="comment" required' in r.text
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}      # გადახედვა არაფერს ცვლის
    h = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', r.text).group(1)
    form = {"block": ["202.99.01.01.001", "202.99.01.01.002"], "plan_hash": h, "reason": "manual"}
    miss = a.post(URL + "/apply", data=form, headers=ORIGIN, follow_redirects=False)       # განმარტების გარეშე
    assert miss.status_code == 303 and "განმარტება" in _msg(miss)
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}
    ok = a.post(URL + "/apply", data={**form, "comment": "ტესტის მიზეზი"}, headers=ORIGIN, follow_redirects=False)
    assert ok.status_code == 303 and "ამოღებულია 1 ბლოკი, 3 ოქმი" in _msg(ok) and "დაცულია" in _msg(ok)
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"removed"}
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.002")} == {"open", "assigned"}
    hist = a.get(URL).text
    assert "ტესტის მიზეზი" in hist and "ადმინისტრატორის გადაწყვეტილება" in hist


def test_stale_preview_rejected_nothing_changes(pw, db):
    _setup(pw, db)
    a = login(pw["admin"], D.ADMIN)
    r = a.post(URL + "/preview", data={"block": ["202.99.01.01.003"]}, headers=ORIGIN)
    h = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', r.text).group(1)
    give_block(db, "202.99.01.01.003", pw["op"].id)                                         # გადახედვის შემდეგ — მიცემა
    res = a.post(URL + "/apply", data={"block": ["202.99.01.01.003"], "plan_hash": h, "reason": "manual",
                                       "comment": "x"}, headers=ORIGIN, follow_redirects=False)
    assert "აუზი შეიცვალა" in _msg(res)
    assert not pool_rows(db, status="removed")
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_blocks_removed")) == 0


def test_removal_never_touches_assigned_items_or_qc_history(pw, db):
    _setup(pw, db)
    qc_before = db.scalar(select(func.count()).select_from(QcItem))
    plan = P.removal_plan(db, ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.003"])
    P.remove_blocks(db, pw["admin"], ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.003"], plan["plan_hash"],
                    comment="x")
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(QcItem)) == qc_before
    assert pool_rows(db, status="assigned") and all(x.block_key == "202.99.01.01.002"
                                                    for x in pool_rows(db, status="assigned"))


def test_rights_non_admin_and_view_as(pw, db):
    _setup(pw, db)
    assert login(pw["qcm"], D.QC_MANAGER).get(URL, follow_redirects=False).status_code in (303, 403)
    assert login(pw["op"], D.QC_OPERATOR).post(URL + "/preview", data={"block": ["202.99.01.01.001"]},
                                               headers=ORIGIN, follow_redirects=False).status_code in (303, 403)
    a = login(pw["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(pw["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert a.post(URL + "/apply", data={"block": ["202.99.01.01.001"], "plan_hash": "0" * 64, "reason": "manual",
                                        "comment": "x"}, headers=ORIGIN, follow_redirects=False).status_code == 403
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}
    assert a.post(URL + "/apply", data={}, follow_redirects=False).status_code in (400, 403)  # origin-ის გარეშე
