# -*- coding: utf-8 -*-
"""DEMO-20261207 FIX3 — Codex release NO-GO 9d24a23 (06_QA/reports/DEMO-20261207-9d24a23.md), ორი P2.
ორივე ტესტი 9d24a23-ზე ვარდება, შესწორების შემდეგ — გადის. 🔐 მხოლოდ გამოგონილი მონაცემი.

  1. badge-ის ქეში ორი ერთდროული დაბრუნებისას (PG16): A იღებს revert-ის id-ს პირველი და commit-ს აკეთებს ბოლოს →
     A-ს commit-ის შემდეგ შემდეგი badge სწორია (თაობა settings-ში, დაბრუნების ტრანზაქციაში, მწკრივის საკეტით).
  2. ძველი სპორადული იმპორტი (summary.by_operator-ის გარეშე): მიმღები — მხოლოდ იმპორტის მომენტის მტკიცებულებით;
     A-მ მიიღო → B-ს გადაეცა → წერილი A-სთან რჩება (1), B-ს — არა; მიმღები ვერ დგინდება → ოქმი არ ითვლება."""
import datetime as dt
import threading
import time

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import QcEvent, QcItem, Setting, SporadicImport, User
from app.security import Ctx
from app.services import item_revert as R
from app.services import mail as M
from tests.conftest import make_item, make_user
from tests.test_t072_item_revert import _ev
from tests.test_t073_mail import rejected


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(R, "ENABLED", True)
    monkeypatch.setattr(M, "ENABLED", True)
    M.reset_cache()
    yield
    M.reset_cache()


# ── 1. badge — ერთდროული დაბრუნებები, commit-ის რიგი ≠ id-ის რიგი (PG16) ──────────────────────────────
def test_pg_badge_correct_after_out_of_order_revert_commits(db, people, on):
    from sqlalchemy import text
    from app.db import SessionLocal, engine
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL-only concurrency case (QCP_TEST_FULL_PG=1)")
    a = rejected(db, people, "7750011")
    b = rejected(db, people, "7750012")
    a_sent, b_sent = _ev(db, a, "sent").id, _ev(db, b, "sent").id
    sv_id, admin_id = people["sv"].id, people["admin"].id

    def badge():                                       # მკითხველი — ცალკე სესია (სხვა მოთხოვნა / worker-ის მსგავსად)
        s = SessionLocal()
        try:
            return M.badge(s, Ctx(s.get(User, sv_id), D.SURVEYOR))["std_unread"]
        finally:
            s.close()

    assert badge() == 2                                # warm: ორი ლურჯი sv_rejected
    sa = SessionLocal()
    out = {}
    try:
        R.revert(sa, sa.get(QcItem, a.id), sa.get(User, admin_id), D.ADMIN, a_sent)   # A: id პირველი, commit — ბოლოს

        def writer_b():
            sb = SessionLocal()
            try:
                sb.execute(text("SET LOCAL lock_timeout = '20s'"))
                R.revert(sb, sb.get(QcItem, b.id), sb.get(User, admin_id), D.ADMIN, b_sent)
                sb.commit()
                out["b"] = "ok"
            except Exception as e:                     # noqa: BLE001 — შედეგი ტესტში მოწმდება
                out["b"] = e
                sb.rollback()
            finally:
                sb.close()
        t = threading.Thread(target=writer_b)
        t.start()
        time.sleep(1.0)
        mid = badge()                                  # B (თუ მოასწრო) commit-ის შემდეგ, A-მდე — ქეში ივსება
        assert mid in (1, 2)
        sa.commit()                                    # A — ბოლოს
        t.join(30)
    finally:
        sa.close()
    assert out.get("b") == "ok", out
    assert badge() == 0                                # A-ს commit-ის შემდეგ — დაუყოვნებლივ სწორი
    db.expire_all()
    assert R.visibility_gen(db) >= 2


def test_visibility_gen_bumps_inside_the_revert_transaction(db, people, on):
    from tests.test_t072_item_revert import flow
    it = flow(db, people, "7750021")
    g0 = R.visibility_gen(db)
    R.revert(db, it, people["admin"], D.ADMIN, _ev(db, it, "sent").id)
    db.rollback()                                      # დაბრუნება არ შედგა → თაობაც არ შეცვლილა
    assert R.visibility_gen(db) == g0
    R.revert(db, db.get(QcItem, it.id), people["admin"], D.ADMIN, _ev(db, it, "sent").id)
    db.commit()
    assert R.visibility_gen(db) == g0 + 1
    assert db.get(Setting, R.GEN_KEY) is not None


# ── 2. ძველი იმპორტი — მიმღები იმპორტის მომენტისა, არა დღევანდელი ოპერატორი ─────────────────────────────
def _old_import(db, people, rows):
    """ძველი ფორმატი (FIX2-მდე): summary.operators (სახელი → id), by_operator არ არის; მოვლენაში — სახელი."""
    ops = [people["op"], people["op2"]]
    imp = SporadicImport(created_by_id=people["qcm"].id, at=dt.datetime.now() - dt.timedelta(days=2),
                         item_count=len(rows),
                         summary={"counts": {}, "days": [],
                                  "operators": [{"operator_id": o.id, "operator": o.full_name, "quota": 1} for o in ops]})
    db.add(imp)
    db.flush()
    items = []
    for n, (name, owner_now) in enumerate(rows):
        it = make_item(db, people, f"77500{31 + n}", f"c77500{31 + n}")
        it.kind, it.operator_id = D.SPORADIC, owner_now.id
        db.add(QcEvent(item_id=it.id, at=imp.at, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER,
                       action="assigned", to_state=D.PENDING, data={"sporadic_import": imp.id, "operator": name}))
        items.append(it)
    db.commit()
    return imp, items


def _titles(db, user):
    db.expire_all()
    return [x["title"] for x in M.letters(db, Ctx(user, D.QC_OPERATOR)) if x["kind"] == "sporadic_assigned"]


def test_old_import_letter_stays_with_the_import_time_operator(db, people, on):
    a, b = people["op"], people["op2"]
    _, (it,) = _old_import(db, people, [(a.full_name, a)])
    assert _titles(db, a) == ["გაგინაწილდათ 1 სპორადული ოქმი"]
    it.operator_id = b.id                              # გადანაწილება B-ზე
    db.commit()
    assert _titles(db, a) == ["გაგინაწილდათ 1 სპორადული ოქმი"]       # წერილი A-სთან რჩება
    assert _titles(db, b) == []                                        # B-მ ეს ოქმი იმპორტით არ მიიღო


def test_old_import_unknown_recipient_is_not_counted(db, people, on):
    a, b = people["op"], people["op2"]
    twin = make_user(db, a.full_name, D.QC_OPERATOR)                   # იგივე სახელი — სხვა ადამიანი
    imp, _ = _old_import(db, people, [(a.full_name, a), ("უცნობი ოპერატორი", b), (None, b)])
    imp.summary = {**imp.summary, "operators": imp.summary["operators"]
                   + [{"operator_id": twin.id, "operator": twin.full_name, "quota": 1}]}
    db.commit()
    assert _titles(db, a) == [] and _titles(db, twin) == []           # სახელი ორაზროვანია → არ ითვლება, N = 0 → წერილი არა
    assert _titles(db, b) == []                                        # დღევანდელი მფლობელი — არა
    imp.summary = {**imp.summary, "operators": imp.summary["operators"][:2]}
    db.commit()
    assert _titles(db, a) == ["გაგინაწილდათ 1 სპორადული ოქმი"]


def test_new_import_events_record_the_operator_id(db, people, on, tmp_path, monkeypatch):
    """ახალი იმპორტის მოვლენა მიმღების id-ს ინახავს (fallback-ს სახელი აღარ სჭირდება)."""
    from tests.test_fix2_demo import _xlsx
    from app.services import sporadic
    y = dt.datetime(2026, 10, 20)
    f = tmp_path / "s.xlsx"
    _xlsx(f, [["6300001", "202.71.56.11.003.001", y, sporadic.COMPLETED, "დასრულებულია საველე წარმოება",
               "ადგილზე დათვალიერება", "დამგეგმავი"]])
    monkeypatch.setattr(sporadic.source, "lookup_protocols", lambda ids: {"6300001": [{
        "cadcode": "202.71.56.11.003.001", "oqmi": "სისტემური სერვისი", "moxaz": "ამზომველი F", "status": "",
        "created": "2026-10-19"}]})
    pv = sporadic.prepare(db, sporadic.read_file(f), {"operators": {str(people["op"].id): ""}},
                          today=dt.date(2026, 10, 21))
    imp = sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    ev = db.scalar(select(QcEvent).where(QcEvent.action == "assigned").order_by(QcEvent.id.desc()))
    assert ev.data["sporadic_import"] == imp.id and ev.data["operator_id"] == people["op"].id
