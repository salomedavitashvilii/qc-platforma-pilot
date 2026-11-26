# -*- coding: utf-8 -*-
"""T-042 QA P1-01 — Desktop run-ის გაუქმება და QC ჩაწერა ერთდროულად (დამოუკიდებელი DB სესიები, ნაკადები).

🔐 პროცესის Lock (`S._lock`) აქ **გამორთულია** — მოწმდება მხოლოდ ბაზის დაცვა (SQLite: BEGIN IMMEDIATE;
PostgreSQL: advisory lock + SELECT … FOR UPDATE + FK-ის KEY SHARE). დეტერმინისტული თანმიმდევრობა — Event-ებით:
- „QC პირველი“: QC ტრანზაქცია ჩაწერილია, მაგრამ commit არ არის → გაუქმება ელოდება → commit → გაუქმება უარს ამბობს,
  QC სამუშაო რჩება;
- „გაუქმება პირველი“: გაუქმებას საკეტი აქვს (შემოწმების წინ ჩერდება) → QC ჩაწერა ელოდება → გაუქმება სრულდება →
  QC ჩაწერა უარყოფილია, ობოლი ჩანაწერი არ რჩება.
იგივე ფაილი PostgreSQL-ზე: QCP_TEST_FULL_PG=1 (docs/api/distribution-v1-tests.md). მხოლოდ გამოგონილი მონაცემი."""
import secrets
import threading
import time

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.db import SessionLocal
from app.models import DistApiRun, ItemPerson, QcEvent, QcItem, User
from app.services import distribution_api as S
from app.workflow import apply
from test_distribution_api import RK, body, item, put, w  # noqa: F401  (fixture w)

WAIT = 0.6                      # ამ ხნის შემდეგ ნაკადი ისევ უნდა ელოდებოდეს (საკეტზე)
DONE = 20


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def nolock(monkeypatch):
    monkeypatch.setattr(S, "_lock", _NoLock())


def _run(w, n=2):
    r = put(w, body(w, [item(w, f"202.97.01.01.001.{i:03d}", str(9700000 + i)) for i in range(1, n + 1)]))
    assert r.status_code == 201, r.text
    return r.json()["run_id"], [x["item_id"] for x in r.json()["items"]]


def _form(kind, s, it, w):
    if kind == "draft":
        return w["op"], D.QC_OPERATOR, "save_review", {"version": it.version, "verdict": D.NEGATIVE,
                                                        "qc_comment": "შუალედური"}
    if kind == "verdict":
        return w["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "ხარვეზი"}
    if kind == "comment":
        return w["op"], D.QC_OPERATOR, "comment", {"comment": "კომენტარი", "once": secrets.token_urlsafe(24)}
    if kind == "reassign":
        op2 = s.scalar(select(User).where(User.full_name == "ოპერატორი გარეშე"))
        return w["qcm"], D.QC_MANAGER, "reassign", {"version": it.version, "operator_id": str(op2.id)}
    raise AssertionError(kind)


def _qc_write(kind, iid, w, commit=True, ready=None, go=None):
    """დამოუკიდებელი სესია. → (session, exception|None). commit=False → ჩაწერილია, ტრანზაქცია ღიაა."""
    s = SessionLocal()
    it = s.get(QcItem, iid)
    user, role, action, form = _form(kind, s, it, w)
    try:
        apply(s, it, s.get(User, user.id), role, action, form)
        if commit:
            s.commit()
        return s, None
    except Exception as e:  # noqa: BLE001 — ტესტი შედეგს ამოწმებს
        s.rollback()
        return s, e


def _rollback_thread(run_id, w, out, ready=None, go=None, monkeypatch=None):
    def target():
        s = SessionLocal()
        try:
            out["res"] = S.rollback(s, run_id, s.get(User, w["admin"].id))
        except Exception as e:  # noqa: BLE001
            out["err"] = e
        finally:
            s.close()
    return threading.Thread(target=target)


def _alive_after(t, sec=WAIT):
    t.join(sec)
    return t.is_alive()


def _count(model, col, ids):
    s = SessionLocal()
    try:
        return s.scalar(select(func.count()).select_from(model).where(col.in_(ids)))
    finally:
        s.close()


# ── QC პირველი: გაუქმება ელოდება და უარს ამბობს; QC სამუშაო რჩება ─────────
@pytest.mark.parametrize("kind", ["draft", "comment", "verdict", "reassign"])
def test_qc_write_in_progress_blocks_rollback_and_is_kept(w, db, nolock, kind):
    run_id, ids = _run(w)
    sW, err = _qc_write(kind, ids[1], w, commit=False)          # ჩაწერილია, commit — ჯერ არა
    assert err is None, err
    out = {}
    t = _rollback_thread(run_id, w, out)
    t.start()
    assert _alive_after(t), "rollback must wait for the open QC transaction"
    sW.commit()
    sW.close()
    t.join(DONE)
    assert not t.is_alive()
    assert isinstance(out.get("err"), ValueError) and "შეხებულია" in str(out["err"])
    assert _count(QcItem, QcItem.id, ids) == 2                    # არაფერი წაშლილა
    s = SessionLocal()
    it = s.get(QcItem, ids[1])
    if kind == "draft":
        assert it.draft_saved_at is not None and it.qc_comment == "შუალედური"
    elif kind == "verdict":
        assert it.verdict == D.NEGATIVE
    elif kind == "reassign":
        assert it.operator_id != w["op"].id
    actions = [e.action for e in s.scalars(select(QcEvent).where(QcEvent.item_id == ids[1]))]
    assert len(actions) == 2 and actions[0] == "assigned"           # QC-ს მოვლენა შენახულია
    assert s.get(DistApiRun, RK).rolled_back_at is None
    s.close()


# ── გაუქმება პირველი: QC ჩაწერა ელოდება, შემდეგ უარყოფილია; ობოლი ჩანაწერი არა ───
@pytest.mark.parametrize("kind", ["draft", "comment", "verdict", "reassign"])
def test_rollback_holding_lock_rejects_later_qc_write(w, db, nolock, monkeypatch, kind):
    run_id, ids = _run(w)
    locked, go = threading.Event(), threading.Event()
    real = S.rollback_plan

    def paused(db_, rid):                                         # საკეტი უკვე აღებულია — შემოწმების წინ პაუზა
        locked.set()
        assert go.wait(DONE)
        return real(db_, rid)
    monkeypatch.setattr(S, "rollback_plan", paused)
    out = {}
    t = _rollback_thread(run_id, w, out)
    t.start()
    assert locked.wait(DONE)
    qc = {}
    tw = threading.Thread(target=lambda: qc.update(r=_qc_write(kind, ids[1], w)))
    tw.start()
    assert _alive_after(tw), "QC write must wait for the rollback lock"
    go.set()
    t.join(DONE)
    tw.join(DONE)
    assert not t.is_alive() and not tw.is_alive()
    assert out.get("res") == {"deleted": 2}, out
    s_w, err = qc["r"]
    s_w.close()
    assert err is not None                                          # QC ჩაწერა უარყოფილია
    assert _count(QcItem, QcItem.id, ids) == 0
    assert _count(QcEvent, QcEvent.item_id, ids) == 0               # ობოლი მოვლენა / კომენტარი არა
    assert _count(ItemPerson, ItemPerson.item_id, ids) == 0


# ── პარალელური გაუქმება: ზუსტად ერთი სრულდება ───────────────────────────
def test_parallel_rollbacks_exactly_one(w, db, nolock, monkeypatch):
    run_id, ids = _run(w)
    locked, go = threading.Event(), threading.Event()
    real = S.rollback_plan
    first = {"n": 0}

    def paused(db_, rid):
        first["n"] += 1
        if first["n"] == 1:
            locked.set()
            assert go.wait(DONE)
        return real(db_, rid)
    monkeypatch.setattr(S, "rollback_plan", paused)
    o1, o2 = {}, {}
    t1 = _rollback_thread(run_id, w, o1)
    t1.start()
    assert locked.wait(DONE)
    t2 = _rollback_thread(run_id, w, o2)
    t2.start()
    assert _alive_after(t2), "second rollback must wait"
    go.set()
    t1.join(DONE)
    t2.join(DONE)
    results = [o for o in (o1, o2) if "res" in o]
    errors = [o["err"] for o in (o1, o2) if "err" in o]
    assert len(results) == 1 and results[0]["res"] == {"deleted": 2}
    assert len(errors) == 1 and isinstance(errors[0], ValueError) and "უკვე გაუქმებულია" in str(errors[0])
    s = SessionLocal()
    from app.models import AuditLog
    assert s.scalar(select(func.count()).select_from(AuditLog)
                    .where(AuditLog.action == "desktop_distribution_rolled_back")) == 1
    s.close()


# ── ორი გადამფარავი run — ზუსტად ერთი (პროცესის Lock-ის გარეშე) ─────────────
def test_overlapping_runs_db_lock_only(w, db, nolock):
    from app.models import DistApiToken
    b1 = body(w, [item(w, "202.97.02.01.001.001", "9710001"), item(w, "202.97.02.01.001.002", "9710002")])
    b2 = body(w, [item(w, "202.97.02.01.001.002", "9710003"), item(w, "202.97.02.01.001.003", "9710004")],
              rk="6f1c2b9e-0d4a-4c3b-9a51-7e2f00000003")
    out, start = [], threading.Barrier(2)

    def go(b):
        s = SessionLocal()
        try:
            start.wait()
            tok, user = s.get(DistApiToken, w["token_id"]), s.get(User, w["admin"].id)
            out.append(S.put_run(s, tok, user, b["run_key"], b, S.canonical_key(b))[0])
        except S.ApiError as e:
            out.append(e.status)
        finally:
            s.close()
    th = [threading.Thread(target=go, args=(b,)) for b in (b1, b2)]
    [t.start() for t in th]
    [t.join(DONE) for t in th]
    assert sorted(out) == [201, 409]                               # ერთი და იგივე კოდი სხვა ოქმით — 409, არა დუბლიკატი
    s = SessionLocal()
    assert s.scalar(select(func.count()).select_from(QcItem)
                    .where(QcItem.cadcode == "202.97.02.01.001.002")) == 1
    s.close()


# ── 5000 ოქმი (PostgreSQL / ლოკალური გაზომვა; ნაგულისხმევად გამოტოვებულია) ───────
@pytest.mark.skipif("os.environ.get('QCP_TEST_PERF') != '1' and os.environ.get('QCP_TEST_FULL_PG') != '1'",
                    reason="5000-ოქმიანი გაზომვა: QCP_TEST_PERF=1 ან PostgreSQL CI (QCP_TEST_FULL_PG=1)")
def test_run_5000_items_within_30s(w, db):
    from test_distribution_api import perf
    from conftest import make_user
    svs = [make_user(db, f"ამზომველი P{i}", D.SURVEYOR) for i in range(300)]
    db.commit()
    items = [item(w, f"202.96.{i // 1000:02d}.{(i // 100) % 10:02d}.{i % 100:03d}.001", str(9600000 + i),
                  author=svs[i % 300].full_name,
                  performers=[perf(svs[i % 300].full_name, f"{i % 300:011d}"), perf(svs[(i + 1) % 300].full_name),
                              perf(svs[(i + 2) % 300].full_name), perf(svs[(i + 3) % 300].full_name)])
             for i in range(5000)]
    b = body(w, items)
    import json
    raw = json.dumps(b, ensure_ascii=False).encode("utf-8")
    if len(raw) > S.RUN_BODY:                    # P1-02: ლიმიტი ჯერ შეთანხმებული არ არის — სერვისი პირდაპირ
        tok, user = db.get(__import__("app.models", fromlist=["DistApiToken"]).DistApiToken, w["token_id"]), \
            db.get(User, w["admin"].id)
        t0 = time.perf_counter()
        key = S.validate_run(db, b["run_key"], b, S.canonical_key(b), user)
        status, res = S.put_run(db, tok, user, b["run_key"], b, key)
    else:
        t0 = time.perf_counter()
        r = put(w, b)
        status, res = r.status_code, r.json()
    took = time.perf_counter() - t0
    msg = f"T-042 perf: 5000 items {took:.2f}s, body {len(raw)} bytes, dialect {db.get_bind().dialect.name}"
    print("\n" + msg)
    import warnings
    warnings.warn(msg)                                   # CI-ის ლოგში (warnings summary) ჩანს -s-ის გარეშეც
    assert status == 201 and res["created"] == 5000
    assert took <= 30


# ── HTTP: გაუქმების შემდეგ QC ჩაწერა — კონტროლირებადი უარი (არა 500) ───────────
@pytest.mark.parametrize("kind", ["comment", "draft", "verdict"])
def test_http_qc_write_racing_rollback_is_controlled(w, db, nolock, monkeypatch, kind):
    from test_distribution_api import _login
    run_id, ids = _run(w)
    c = _login(w["op"], D.QC_OPERATOR)                               # შესვლა — საკეტამდე
    v = db.get(QcItem, ids[1]).version
    data = {"comment": {"action": "comment", "comment": "კომენტარი", "once": secrets.token_urlsafe(24)},
            "draft": {"action": "save_review", "version": v, "verdict": D.NEGATIVE, "qc_comment": "შუალედური"},
            "verdict": {"action": "send", "version": v, "verdict": D.NEGATIVE, "qc_comment": "ხარვეზი"}}[kind]
    data["back"] = "/qc?tab=all"
    locked, go = threading.Event(), threading.Event()
    real = S.rollback_plan

    def paused(db_, rid):
        locked.set()
        assert go.wait(DONE)
        return real(db_, rid)
    monkeypatch.setattr(S, "rollback_plan", paused)
    out, res = {}, {}
    t = _rollback_thread(run_id, w, out)
    t.start()
    assert locked.wait(DONE)

    def post():
        try:
            res["r"] = c.post(f"/items/{ids[1]}/action", data=data, headers={"origin": "http://testserver"},
                              follow_redirects=False)
        except Exception as e:  # noqa: BLE001 — 500 → TestClient-ი აქ აგდებს
            res["e"] = e
    tw = threading.Thread(target=post)
    tw.start()
    assert _alive_after(tw), "QC request must wait for the rollback lock"
    go.set()
    t.join(DONE)
    tw.join(DONE)
    assert out.get("res") == {"deleted": 2}
    assert "e" not in res, repr(res.get("e"))
    r = res["r"]
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("/qc?tab=all") and "err=" in loc and f"/items/{ids[1]}" not in loc
    assert _count(QcItem, QcItem.id, ids) == 0 and _count(QcEvent, QcEvent.item_id, ids) == 0


def test_http_real_integrity_error_is_not_hidden(w, db, monkeypatch):
    """ოქმი არსებობს → IntegrityError არ ინიღბება (იგივე შეცდომა ზემოთ მიდის)."""
    from sqlalchemy.exc import IntegrityError
    from test_distribution_api import _login
    import app.routes.items as R
    run_id, ids = _run(w)

    def boom(*a, **k):
        raise IntegrityError("INSERT …", {}, Exception("synthetic"))
    monkeypatch.setattr(R, "apply", boom)
    c = _login(w["op"], D.QC_OPERATOR)
    with pytest.raises(IntegrityError):
        c.post(f"/items/{ids[1]}/action", data={"action": "comment", "comment": "x", "once": "t" * 20},
               headers={"origin": "http://testserver"})
