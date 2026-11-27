# -*- coding: utf-8 -*-
"""T-053 P2 — ადმინის „ბლოკების ამოღება“: სია, გადახედვა, მიზეზი + სავალდებულო განმარტება, დადასტურება, დაცვა,
შეტყობინებები, ისტორია, უფლებები და View As. მხოლოდ გამოგონილი მონაცემი."""
import re
from urllib.parse import unquote

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import AuditLog, DistPoolItem, QcItem
from app.services import pool as P
from test_pool import block, give_block, pool_rows, pw, upload, w  # noqa: F401  (fixtures)
from test_workflow_2026_11 import ORIGIN, login

URL = "/distribution/pool/remove"


@pytest.fixture(autouse=True)
def remove_on(monkeypatch):
    monkeypatch.setenv("QCP_POOL_REMOVE", "1")


def test_remove_ui_off_by_default(pw, db, monkeypatch):
    monkeypatch.setenv("QCP_POOL_REMOVE", "0")
    a = login(pw["admin"], D.ADMIN)
    assert a.get(URL).status_code == 404
    assert a.post(URL + "/preview", data={"block": ["x"]}, headers=ORIGIN).status_code == 404
    assert "ბლოკების ამოღება" not in a.get("/distribution/pool").text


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
    assert "data-confirm=" in r.text and 'name="reason" required' in r.text and 'name="comment"' not in r.text
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}      # გადახედვა არაფერს ცვლის
    h = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', r.text).group(1)
    form = {"block": ["202.99.01.01.001", "202.99.01.01.002"], "plan_hash": h}
    miss = a.post(URL + "/apply", data={**form, "reason": "my own words"}, headers=ORIGIN, follow_redirects=False)
    assert miss.status_code == 303 and "მიზეზი" in _msg(miss)                               # მხოლოდ კოდი სიიდან
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}
    ok = a.post(URL + "/apply", data={**form, "reason": "out_of_scope"}, headers=ORIGIN, follow_redirects=False)
    assert ok.status_code == 303 and "ამოღებულია 1 ბლოკი, 3 ოქმი" in _msg(ok) and "დაცულია" in _msg(ok)
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"removed"}
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.002")} == {"open", "assigned"}
    hist = a.get(URL).text
    assert "QC შემოწმებას არ ექვემდებარება" in hist and 'id="r-removed"' in hist and "აკრძალულია · 3 კოდი" in hist


def test_stale_preview_rejected_nothing_changes(pw, db):
    _setup(pw, db)
    a = login(pw["admin"], D.ADMIN)
    r = a.post(URL + "/preview", data={"block": ["202.99.01.01.003"]}, headers=ORIGIN)
    h = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', r.text).group(1)
    give_block(db, "202.99.01.01.003", pw["op"].id)                                         # გადახედვის შემდეგ — მიცემა
    res = a.post(URL + "/apply", data={"block": ["202.99.01.01.003"], "plan_hash": h, "reason": "stale"}, headers=ORIGIN, follow_redirects=False)
    assert "აუზი შეიცვალა" in _msg(res)
    assert not pool_rows(db, status="removed")
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "pool_blocks_removed")) == 0


def test_removal_never_touches_assigned_items_or_qc_history(pw, db):
    _setup(pw, db)
    qc_before = db.scalar(select(func.count()).select_from(QcItem))
    plan = P.removal_plan(db, ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.003"])
    P.remove_blocks(db, pw["admin"], ["202.99.01.01.001", "202.99.01.01.002", "202.99.01.01.003"], plan["plan_hash"],
                    "stale")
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
    assert a.post(URL + "/apply", data={"block": ["202.99.01.01.001"], "plan_hash": "0" * 64, "reason": "stale"}, headers=ORIGIN, follow_redirects=False).status_code == 403
    assert {x.status for x in pool_rows(db, block_key="202.99.01.01.001")} == {"open"}
    assert a.post(URL + "/apply", data={}, follow_redirects=False).status_code in (400, 403)  # origin-ის გარეშე


def test_restore_ui_one_time_code_and_safe_logs(pw, db, caplog):
    _setup(pw, db)
    a = login(pw["admin"], D.ADMIN)
    r = a.post(URL + "/preview", data={"block": ["202.99.01.01.001"]}, headers=ORIGIN)
    h = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', r.text).group(1)
    caplog.set_level("WARNING")
    a.post(URL + "/apply", data={"block": ["202.99.01.01.001"], "plan_hash": h, "reason": "wrong_upload"}, headers=ORIGIN)
    rp = a.post(URL + "/restore/preview", data={"block": ["202.99.01.01.001"]}, headers=ORIGIN)
    assert rp.status_code == 200 and "აღდგება: <b>1</b> ბლოკი · <b>3</b> ოქმი" in rp.text and 'name="token_id"' in rp.text
    h2 = re.search(r'name="plan_hash" value="([0-9a-f]{64})"', rp.text).group(1)
    miss = a.post(URL + "/restore/apply", data={"block": ["202.99.01.01.001"], "plan_hash": h2}, headers=ORIGIN,
                  follow_redirects=False)
    assert miss.status_code == 303 and "Desktop" in _msg(miss)                              # გამგზავნის გარეშე — არა
    ok = a.post(URL + "/restore/apply", data={"block": ["202.99.01.01.001"], "plan_hash": h2,
                                              "token_id": str(pw["token_id"])}, headers=ORIGIN)
    assert ok.status_code == 200 and "აღდგენის კოდი გაიცა" in ok.text
    code = re.search(r'data-copy="([A-Za-z0-9_\-]{20,})"', ok.text).group(1)
    page = a.get(URL).text
    assert code not in page and "მოქმედი კოდი · 3" in page and "აღდგენის კოდი გაიცა" in page
    logs = " ".join(r.getMessage() for r in caplog.records)
    assert "pool blocks removed" in logs and "pool restore granted" in logs
    assert code not in logs and "00000000001" not in logs and "ამზომველი" not in logs and "202.99" not in logs
    g = re.search(r'/distribution/pool/remove/restore/(\d+)/revoke', page).group(1)
    rv = a.post(URL + f"/restore/{g}/revoke", headers=ORIGIN, follow_redirects=False)
    assert "გაუქმდა" in _msg(rv)


def test_removed_blocks_carry_full_protocol_lists(pw, db, monkeypatch):
    """T-053 P3: ამოღებული ბლოკის სრული ოქმების სია UI-სთვის — ტექსტი, წამყვანი ნულებით, ლიმიტის გარეშე, PID-ის გარეშე."""
    from app import config
    from test_distribution_api import perf
    from test_pool import it as pit, pbody, pput
    import uuid
    monkeypatch.setattr(config, "DIST_STORE_PID", True)
    items = [pit(pw, f"202.99.01.01.007.{i:03d}", f"00{9100000 + i}", performers=[perf("ამზომველი ა", "00000000001")])
             for i in range(1, 121)]                                                         # 120 ოქმი ერთ ბლოკში
    assert pput(pw, pbody(items, str(uuid.uuid4()))).status_code == 201
    upload(pw, block(pw, "202.99.01.01.008", 2, proto0=9200000))
    for keys in (["202.99.01.01.007"], ["202.99.01.01.008"]):
        plan = P.removal_plan(db, keys)
        P.remove_blocks(db, pw["admin"], keys, plan["plan_hash"], "wrong_upload")
    rem = {b["block_key"]: b for b in P.removal_candidates(db)["removed"]}
    b7 = rem["202.99.01.01.007"]
    assert b7["banned"] == 120 and len(b7["protocols"]) == 120                              # სრული, ხელოვნური ლიმიტის გარეშე
    assert b7["protocols"][0] == {"cadcode": "202.99.01.01.007.001", "protocol_number": "009100001"}
    assert all(set(p) == {"cadcode", "protocol_number"} for p in b7["protocols"])
    assert "00000000001" not in str(rem) and "ამზომველი" not in str(rem)                    # PID / სახელი არა
    assert [p["protocol_number"] for p in rem["202.99.01.01.008"]["protocols"]] == ["9200001", "9200002"]
    assert login(pw["admin"], D.ADMIN).get(URL).status_code == 200
    assert login(pw["qcm"], D.QC_MANAGER).get(URL, follow_redirects=False).status_code in (303, 403)
