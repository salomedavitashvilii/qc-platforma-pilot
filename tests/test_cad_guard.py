# -*- coding: utf-8 -*-
"""T-043 — ერთი საკადასტრო კოდი მხოლოდ ერთხელ ნაწილდება: Desktop API, Hosted `/distribution`, T-035 Excel, სპორადული.

ნებისმიერი არსებული ჩანაწერი (ნებისმიერი kind / state, ისტორიულიც; სპორადული ↔ სისტემური) ბლოკავს **ახალ** ჩანაწერს;
სხვა ოქმის ნომერი საფუძველი არ არის. ერთდროულობის ტესტებში პროცესის ყველა Lock გათიშულია — იცავს მხოლოდ ბაზის საერთო
საკეტი (SQLite: BEGIN IMMEDIATE; PostgreSQL: pg_advisory_xact_lock 420042). მხოლოდ გამოგონილი მონაცემი.
PostgreSQL-ზე: QCP_TEST_FULL_PG=1 (docs/api/distribution-v1-tests.md)."""
import datetime as dt
import threading
import time
import uuid

import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.db import SessionLocal
from app.models import DistributionBacklog, DistributionRun, QcItem, SporadicImport, User
from app.services import cad_guard as G
from app.services import distribution_api as S
from app.services import distributor_import as T35
from app.services import sporadic as SP
from app.services.distribution import service as HS
from conftest import make_user
from distributor_fixtures import MANAGERS, OPERATORS, SURVEYOR, excel_row, make_xlsx

DONE = 30
PATHS = ("desktop", "hosted", "t035", "sporadic")


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def g(db, monkeypatch):
    monkeypatch.setattr(config, "DIST_API", True)
    monkeypatch.setattr(S, "_present", False)
    for mod, name in ((S, "_lock"), (HS, "_LOCK"), (T35, "_LOCK"), (SP, "_LOCK")):
        monkeypatch.setattr(mod, name, _NoLock())             # 🔐 მხოლოდ ბაზის საკეტი
    w = {"admin": make_user(db, "ადმინი T043", D.ADMIN, email="admin43@example.com"),
         "qcm": make_user(db, "QC მენეჯერი T043", D.QC_MANAGER),
         "op": make_user(db, OPERATORS[0], D.QC_OPERATOR),
         "mgr": make_user(db, MANAGERS[0], D.FIELD_MANAGER),
         "sv": make_user(db, SURVEYOR, D.SURVEYOR)}
    T35.save_participants(db, [w["op"].id], [w["mgr"].id])
    db.commit()
    w["token_id"], _ = S.issue_token(db, "t043", w["admin"])
    return w


def _items(code):
    s = SessionLocal()
    try:
        nc = G.norm_code(code)
        return [i for i in s.scalars(select(QcItem)) if G.norm_code(i.cadcode) == nc]
    finally:
        s.close()


# ── ოთხი გზის „preview“ და „confirm“ — დამოუკიდებელი სესიებით ──────────────────────────
def _desktop_body(g, code, proto, rk=None):
    it = {"cadcode": code, "protocol_number": proto, "block_key": None,
          "drawing_created_at": "2026-11-24T10:00:00+04:00", "protocol_created_at": "2026-11-24T09:00:00+04:00",
          "field_status": None, "protocol_count": 1, "drawing_author": SURVEYOR, "protocol_author": SURVEYOR,
          "operator_id": g["op"].id, "manager_id": g["mgr"].id, "performers": []}
    return {"schema": "qc.distribution.run.v1", "run_key": rk or str(uuid.uuid4()), "decided_by": "admin43@example.com",
            "decided_at": "2026-11-25T12:00:00+04:00",
            "source": {"system": "REGFIELDALL", "snapshot": "t.gdb", "snapshot_at": "2026-11-25T01:00:00+04:00",
                       "rule": "first_protocol.v2"},
            "params": {"ranges": [["2026-11-24", "2026-11-24"]], "principle": "quota", "seed": 1,
                       "operators": {str(g["op"].id): 1}}, "items": [it]}


def _hosted_row(g, code, proto):
    return {"protocol": proto, "cadcode": code, "block": code.rsplit(".", 1)[0], "zone": "99", "disp_dt": None,
            "first_status": None, "creator": None, "creator_id": None, "operator_id": g["op"].id,
            "operator": OPERATORS[0], "manager_id": g["mgr"].id, "manager_ids": [g["mgr"].id], "surveyors": [],
            "pct": 70, "backlog": False}


def hosted_preview(g, rows, overflow=()):
    pv = {"token": uuid.uuid4().hex, "seed": 1, "params": {}, "rules": {}, "source": {}, "counts": {},
          "operators": [], "zones": [], "managers": [], "rows": list(rows), "overflow_rows": list(overflow)}
    HS._PREVIEWS[pv["token"]] = (time.time(), pv)
    return pv["token"]


def prepare(path, g, code, proto, tmp_path=None):
    """→ მოწყობილი „confirm“ (callable(session) → შედეგი). preview — ახლა, ბაზის მიმდინარე მდგომარეობით."""
    if path == "desktop":
        b = _desktop_body(g, code, proto)

        def go(s):
            tok, u = s.get(__import__("app.models", fromlist=["x"]).DistApiToken, g["token_id"]), s.get(User, g["admin"].id)
            try:
                key = S.validate_run(s, b["run_key"], b, S.canonical_key(b), u)
                return S.put_run(s, tok, u, b["run_key"], b, key)[0]
            except S.ApiError as e:
                return e.status
        return go
    if path == "hosted":
        token = hosted_preview(g, [_hosted_row(g, code, proto)])
        return lambda s: HS.confirm(s, token, s.get(User, g["qcm"].id), D.QC_MANAGER).summary
    if path == "t035":
        s0 = SessionLocal()
        try:
            xl = make_xlsx(tmp_path / uuid.uuid4().hex, [excel_row(1, cadcode=code, protocol=int(proto))])
            pv = T35.prepare(s0, xl, xl.name, s0.get(User, g["admin"].id))
        finally:
            s0.close()
        return lambda s: T35.confirm(s, pv["token"], s.get(User, g["admin"].id), D.ADMIN, final_confirmed=True).report
    if path == "sporadic":
        s0 = SessionLocal()
        try:
            pv = SP.prepare_list(s0, [srec(2, proto, code)],
                                 {"operators": {str(g["op"].id): 0}, "seed": 1})
        finally:
            s0.close()
        if not pv["rows"]:
            return lambda s: {"preview_problems": [p["reason"] for p in pv["problems"]]}
        return lambda s: SP.confirm(s, pv["token"], s.get(User, g["qcm"].id), D.QC_MANAGER).summary
    raise AssertionError(path)


def srec(row, proto, code):
    """სპორადულის სიის ჩანაწერი — ზუსტად `sporadic._read_list`-ის ფორმატით."""
    return {"mode": "list", "row": row, "protocol": proto, "cadcode": code, "surveyor": "", "survey_day": None,
            "survey_time": "", "call_status": "", "st_name": "", "tr_name": "", "scheduler": "", "regnumber": ""}


def run(fn):
    s = SessionLocal()
    try:
        return fn(s)
    finally:
        s.close()


# ── 1. არსებული კოდი ბლოკავს ოთხივე გზას — ყველა kind / state; whitespace / NBSP / ტაბი ─────────
EXISTING = [  # (kind, state, is_legacy, შენახული კოდის ვარიანტი)
    (D.SYSTEMATIC, D.PENDING, False, "202.98.01.01.001.001"),
    (D.SYSTEMATIC, D.CLOSED, False, "202.98.01.01 .001.001"),
    (D.SYSTEMATIC, D.ARCHIVED, False, "202.98.01.01.001 .001"),
    (D.SYSTEMATIC, D.CLOSED, True, "202.98.01.01.\t001.001"),
    (D.SPORADIC, D.PENDING, False, " 202.98.01.01.001.001"),
    (D.SPORADIC, D.CLOSED, False, "202.98.01.01.001.001\r\n"),
]


def _seed_existing(db, g, kind, state, legacy, code, proto="5800001"):
    it = QcItem(protocol_number=proto, cadcode=code, kind=kind, state=state, is_legacy=legacy,
                operator_id=g["op"].id, field_manager_id=g["mgr"].id)
    db.add(it)
    db.commit()
    return it.id


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("kind,state,legacy,stored", EXISTING)
def test_existing_code_blocks_every_path(g, db, tmp_path, path, kind, state, legacy, stored):
    _seed_existing(db, g, kind, state, legacy, stored)
    res = run(prepare(path, g, "202.98.01.01.001.001", "5800009", tmp_path))
    items = _items("202.98.01.01.001.001")
    assert len(items) == 1 and items[0].protocol_number == "5800001"            # ახალი არ შეიქმნა, ძველი უცვლელია
    if path == "desktop":
        assert res == 409
    elif path == "hosted":
        assert res["skipped_cadcode"] == 1
    elif path == "t035":
        assert res["counts"]["exists_other_protocol"] == 1 and res["created"] == 0
        assert D.IMPORT_OUTCOMES["exists_other_protocol"] == "უკვე არსებობს სხვა ოქმით"
    else:
        assert res == {"preview_problems": [SP.P_EXISTS_OTHER]}


# ── 2. stale preview → სხვა გზა წერს → confirm (ხელახალი შემოწმება) ──────────────────────────
@pytest.mark.parametrize("first,second", [(a, b) for a in PATHS for b in PATHS if a != b])
def test_stale_preview_then_other_path_writes(g, db, tmp_path, first, second):
    code = "202.97.03.01.001.001"
    late = prepare(first, g, code, "5700001", tmp_path)                      # preview: კოდი ჯერ არ არის
    run(prepare(second, g, code, "5700002", tmp_path))                        # სხვა გზამ ჩაწერა
    run(late)                                                                 # confirm — ხელახლა მოწმდება
    assert len(_items(code)) == 1


# ── 3. batch-ის შიდა დუბლიკატები (ნორმალიზებული კოდი) ─────────────────────────────────────
def test_batch_internal_duplicates(g, db, tmp_path):
    # Hosted: ერთი კოდი ორჯერ (სხვა ოქმით / ჰარით) → ერთი; overflow იგივე კოდით → backlog-ში არა
    token = hosted_preview(g, [_hosted_row(g, "202.96.01.01.001.001", "5600001"),
                               _hosted_row(g, "202.96.01.01.001 .001", "5600002")],
                           overflow=[{**_hosted_row(g, "202.96.01.01.001.001", "5600003"), "first_paper_id": "5600003",
                                      "first_oqmi": None, "first_moxaz": None, "protocol_count": 1}])
    sm = run(lambda s: HS.confirm(s, token, s.get(User, g["qcm"].id)).summary)
    assert len(_items("202.96.01.01.001.001")) == 1 and sm["skipped_cadcode"] == 2 and sm["carried_over"] == 0
    # T-035: ერთი კოდი ფაილში ორი ოქმით → ორივე dup_in_file_conflict, არცერთი
    xl = make_xlsx(tmp_path, [excel_row(1, cadcode="202.96.02.01.001.001", protocol=5600011),
                              excel_row(2, cadcode="202.96.02.01.001 .001", protocol=5600012)])
    pv = run(lambda s: T35.prepare(s, xl, xl.name, s.get(User, g["admin"].id)))
    assert pv["counts"]["dup_in_file_conflict"] == 2 and pv["counts"]["new"] == 0
    # სპორადული (სია): იგივე → ორივე პრობლემა, არცერთი
    pv = run(lambda s: SP.prepare_list(s, [
        srec(2, "5600021", "202.96.03.01.001.001"), srec(3, "5600022", "202.96.03.01.001.\t001")],
        {"operators": {str(g["op"].id): 0}, "seed": 1}))
    assert [p["reason"] for p in pv["problems"]] == [SP.P_DUP_CODE, SP.P_DUP_CODE] and not pv["rows"]
    # Desktop: იგივე run-ში → 422 duplicate (T-042, უცვლელი)
    b = _desktop_body(g, "202.96.04.01.001.001", "5600031")
    b["items"].append({**b["items"][0], "protocol_number": "5600032", "cadcode": "202.96.04.01.001 .001"})
    with pytest.raises(S.ApiError) as e:
        run(lambda s: S.validate_run(s, b["run_key"], b, S.canonical_key(b), s.get(User, g["admin"].id)))
    assert e.value.status == 422 and e.value.body["errors"][0]["reason"] == "duplicate"


# ── 4. Hosted backlog: უკვე განაწილებული / უკვე ღია backlog-ის კოდი ───────────────────────────
def test_hosted_backlog_guard(g, db):
    _seed_existing(db, g, D.SPORADIC, D.CLOSED, False, "202.95.01.01.001.001")
    db.add(DistributionBacklog(protocol_number="5500002", cadcode="202.95.01.01.001.002", block_key="202.95.01.01.001",
                               record={}, status="open"))
    db.commit()
    over = [{**_hosted_row(g, c, p), "first_paper_id": p, "first_oqmi": None, "first_moxaz": None, "protocol_count": 1}
            for c, p in (("202.95.01.01.001.001", "5500011"), ("202.95.01.01 .001.002", "5500012"),
                         ("202.95.01.01.001.003", "5500013"))]
    token = hosted_preview(g, [], overflow=over)
    sm = run(lambda s: HS.confirm(s, token, s.get(User, g["qcm"].id)).summary)
    s = SessionLocal()
    got = sorted(b.cadcode for b in s.scalars(select(DistributionBacklog)))
    s.close()
    assert got == ["202.95.01.01.001.002", "202.95.01.01.001.003"]           # მხოლოდ ახალი კოდი დაემატა
    assert sm["carried_over"] == 1 and sm["skipped_cadcode"] == 1


# ── 5. ერთდროულობა: ოთხივე გზის ყველა წყვილი, ახალ კოდზე → ზუსტად ერთი ჩანაწერი ─────────────────
@pytest.mark.parametrize("a,b", [(x, y) for i, x in enumerate(PATHS) for y in PATHS[i + 1:]])
def test_concurrent_pairs_exactly_one(g, db, tmp_path, a, b):
    code = f"202.94.{PATHS.index(a)}{PATHS.index(b)}.01.001.001"
    fa, fb = prepare(a, g, code, "5400001", tmp_path), prepare(b, g, code, "5400002", tmp_path)
    G.STATS.clear()
    gate, out = threading.Barrier(2), {}

    def worker(name, fn):
        gate.wait(DONE)
        try:
            out[name] = run(fn)
        except Exception as e:  # noqa: BLE001
            out[name] = e
    th = [threading.Thread(target=worker, args=(n, f)) for n, f in ((a, fa), (b, fb))]
    [t.start() for t in th]
    [t.join(DONE) for t in th]
    assert not any(t.is_alive() for t in th), "deadlock / hang"
    assert not [v for v in out.values() if isinstance(v, Exception)], out
    assert len(_items(code)) == 1
    assert sorted(x["path"] for x in G.STATS) == sorted((a, b))               # ორივემ აიღო საერთო საკეტი
    assert {x["outcome"] for x in G.STATS} <= {"commit", "rollback"}         # Desktop-ის 409 — rollback
    waits = sorted(x["wait_ms"] for x in G.STATS)
    print(f"\nT-043 lock {a}+{b}: wait_ms={waits} hold_ms={sorted(x['hold_ms'] for x in G.STATS)}")


# ── 6. სპორადული ↔ სისტემური ორივე მიმართულებით; convert — ლეგიტიმური, უცვლელი ─────────────────
def test_sporadic_systematic_both_directions_and_convert_kept(g, db, tmp_path):
    run(prepare("sporadic", g, "202.93.01.01.001.001", "5300001", tmp_path))
    run(prepare("hosted", g, "202.93.01.01.001.001", "5300002", tmp_path))
    assert [i.kind for i in _items("202.93.01.01.001.001")] == [D.SPORADIC]
    run(prepare("t035", g, "202.93.01.01.001.002", "5300003", tmp_path))
    assert run(prepare("sporadic", g, "202.93.01.01.001.002", "5300004", tmp_path)) == \
        {"preview_problems": [SP.P_EXISTS_OTHER]}
    assert [i.kind for i in _items("202.93.01.01.001.002")] == [D.SYSTEMATIC]
    # იგივე წყვილი, გაუვლელი სისტემური → სპორადულში გადაყვანა (არსებული ჩანაწერი, ახალი არა) — მუშაობს
    sm = run(prepare("sporadic", g, "202.93.01.01.001.002", "5300003", tmp_path))
    it = _items("202.93.01.01.001.002")
    assert len(it) == 1 and it[0].kind == D.SPORADIC and sm["skipped_cadcode"] == 0


# ── 7. საკეტი: rollback ათავისუფლებს; SAVEPOINT საკეტის შიგნით; ჩაუწერელი ცვლილება; მეტრიკა ─────────
def test_lock_released_on_rollback_and_measured(g, db):
    G.STATS.clear()
    a = SessionLocal()
    G.begin_locked(a, "test-a")
    got = {}

    def other():
        s = SessionLocal()
        try:
            t0 = time.perf_counter()
            G.begin_locked(s, "test-b")
            got["wait"] = time.perf_counter() - t0
            s.rollback()
        finally:
            s.close()
    t = threading.Thread(target=other)
    t.start()
    t.join(0.6)
    assert t.is_alive(), "second locker must wait"
    a.rollback()                                                             # შეცდომა / rollback → თავისუფლდება
    a.close()
    t.join(DONE)
    assert not t.is_alive() and got["wait"] >= 0.5
    rec = {x["path"]: x for x in G.STATS}
    assert rec["test-a"]["outcome"] == "rollback" and rec["test-a"]["hold_ms"] >= 500
    assert rec["test-b"]["wait_ms"] >= 500


def test_begin_locked_refuses_pending_changes(g, db):
    s = SessionLocal()
    s.add(QcItem(protocol_number="5200001", cadcode="202.92.01.01.001.001", kind=D.SYSTEMATIC, state=D.PENDING))
    with pytest.raises(RuntimeError):
        G.begin_locked(s, "x")
    s.rollback()
    s.close()


def test_t035_savepoint_race_inside_lock(g, db, tmp_path, monkeypatch):
    """SQLite: SAVEPOINT (begin_nested) BEGIN IMMEDIATE-ის შიგნით — race_skipped უცვლელად მუშაობს."""
    code = "202.91.01.01.001.001"
    xl = make_xlsx(tmp_path, [excel_row(1, cadcode=code, protocol=5100001), excel_row(2, protocol=5100002)])
    pv = run(lambda s: T35.prepare(s, xl, xl.name, s.get(User, g["admin"].id)))
    real = T35.classify
    _seed_existing(db, g, D.SYSTEMATIC, D.PENDING, False, code, proto="5100001")    # იგივე წყვილი ბაზაში

    def stale(db_, rows, parts=None):                                         # კლასიფიკაცია „ვერ ხედავს“ (race)
        res = real(db_, rows, parts)
        return {**res, "new_rows": pv_new}                                    # ორივე ხაზი „ახალია“ → პირველი race
    pv_new = [dict(r, operator_id=g["op"].id, manager_id=g["mgr"].id, creator_id=None) for r in pv["_rows"]]
    monkeypatch.setattr(T35, "classify", stale)
    rep = run(lambda s: T35.confirm(s, pv["token"], s.get(User, g["admin"].id), D.ADMIN, final_confirmed=True).report)
    assert rep["race_skipped"] >= 1 and len(_items(code)) == 1


def test_t035_existing_outcomes_unchanged(g, db, tmp_path):
    """same / locked / conflict — უცვლელი; კოდი ჰარით, იგივე ოქმით = იგივე ჩანაწერი (same), არა ახალი."""
    _seed_existing(db, g, D.SYSTEMATIC, D.PENDING, False, "202.90.01.01 .001.001", proto="5000001")
    locked = _seed_existing(db, g, D.SYSTEMATIC, D.CLOSED, False, "202.90.01.01.001.002", proto="5000002")
    xl = make_xlsx(tmp_path, [excel_row(1, cadcode="202.90.01.01.001.001", protocol=5000001),
                              excel_row(2, cadcode="202.90.01.01.001.002", protocol=5000002),
                              excel_row(3, cadcode="202.90.01.01.001.003", protocol=5000003)])
    pv = run(lambda s: T35.prepare(s, xl, xl.name, s.get(User, g["admin"].id)))
    c = pv["counts"]
    assert (c["same"], c["locked"], c["new"], c["exists_other_protocol"]) == (1, 1, 1, 0)
    assert locked


def test_lock_metric_closes_only_with_outer_transaction(g, db):
    """QA P2: SAVEPOINT-ის commit / rollback მეტრიკას არ ხურავს — მხოლოდ გარე ტრანზაქცია (საკეტის რეალური დაკავება)."""
    from sqlalchemy import text as sqltext
    from sqlalchemy.exc import IntegrityError
    G.STATS.clear()
    s = SessionLocal()
    G.begin_locked(s, "outer")
    with s.begin_nested():
        s.add(QcItem(protocol_number="4900001", cadcode="202.89.01.01.001.001", kind=D.SYSTEMATIC, state=D.PENDING))
    try:
        with s.begin_nested():
            s.add(QcItem(protocol_number="4900001", cadcode="202.89.01.01.001.001", kind=D.SYSTEMATIC,
                         state=D.PENDING))
    except IntegrityError:
        pass
    assert [x for x in G.STATS if x["path"] == "outer"] == []            # SAVEPOINT-ების შემდეგ — ჯერ არა
    time.sleep(0.3)
    s.execute(sqltext("SELECT 1"))
    s.commit()
    s.close()
    rec = [x for x in G.STATS if x["path"] == "outer"]
    assert len(rec) == 1 and rec[0]["outcome"] == "commit" and rec[0]["hold_ms"] >= 300
    s = SessionLocal()
    G.begin_locked(s, "outer-rb")
    with s.begin_nested():
        pass
    s.rollback()
    s.close()
    rec = [x for x in G.STATS if x["path"] == "outer-rb"]
    assert len(rec) == 1 and rec[0]["outcome"] == "rollback"


def test_t035_confirm_metric_single_record(g, db, tmp_path):
    """T-035 confirm (SAVEPOINT თითო ოქმზე) → საკეტის ერთი ჩანაწერი, commit-ით, სრული დაკავების დროით."""
    xl = make_xlsx(tmp_path, [excel_row(1, cadcode="202.88.01.01.001.001", protocol=4800001),
                              excel_row(2, cadcode="202.88.01.01.001.002", protocol=4800002)])
    pv = run(lambda s: T35.prepare(s, xl, xl.name, s.get(User, g["admin"].id)))
    G.STATS.clear()
    run(lambda s: T35.confirm(s, pv["token"], s.get(User, g["admin"].id), D.ADMIN, final_confirmed=True))
    rec = [x for x in G.STATS if x["path"] == "t035"]
    assert len(rec) == 1 and rec[0]["outcome"] == "commit"


# ══ T-043 საბოლოო შესწორებები (2026-11-25): legacy_write, build_db.py, stale backlog, §13 ══════════════════
def _legacy_env(db):
    from app.models import DefectCode
    from test_legacy_review import MGR, OP, SV
    p = {"mgr": make_user(db, MGR, D.FIELD_MANAGER), "sv": make_user(db, SV, D.SURVEYOR),
         "op": make_user(db, OP, D.QC_OPERATOR), "admin": make_user(db, "ტესტის ადმინი L", D.ADMIN)}
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.commit()
    return p


def _legacy_book(rows):
    import io

    import openpyxl
    from test_legacy_review import HEAD, MGR
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _legacy_import(s, admin_id, content):
    import hashlib

    from app.services import legacy_write as W
    from test_legacy_review import MGR
    return W.run_import(s, content, [MGR], s.get(User, admin_id), expected_sha=hashlib.sha256(content).hexdigest())


def test_legacy_write_skips_existing_code_and_reports(db, monkeypatch):
    from app.services import legacy_review as LR
    from test_legacy_review import row
    from test_legacy_write import decide_all
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    p = _legacy_env(db)
    # 1: იგივე კოდი სხვა ოქმით; 2: იგივე ოქმი, კოდი ჰარით (სპორადული, დასრულებული); 3: ახალი კოდი
    db.add(QcItem(protocol_number="6999991", cadcode="999.01.01.01.001.001", kind=D.SYSTEMATIC, state=D.PENDING))
    db.add(QcItem(protocol_number="7000002", cadcode="999.01.01.01 .001.002", kind=D.SPORADIC, state=D.CLOSED))
    db.commit()
    before = {i.id: (i.protocol_number, i.cadcode, i.state, i.kind) for i in db.scalars(select(QcItem))}
    content = _legacy_book([row(1), row(2), row(3)])
    decide_all(db, p["admin"], content)
    rep = _legacy_import(db, p["admin"].id, content).report
    assert rep["created"] == 1 and rep["skipped_cadcode"] == 2
    got = {(x["cadcode"], x["protocol"]): x["reason"] for x in rep["skipped_cadcode_rows"]}
    assert got[("999.01.01.01.001.001", "7000001")] == "საკადასტრო კოდი პლატფორმაში უკვე არსებობს სხვა ოქმით"
    assert got[("999.01.01.01.001.002", "7000002")].startswith("საკადასტრო კოდი პლატფორმაში უკვე არსებობს")
    assert all(x["rows"] for x in rep["skipped_cadcode_rows"])
    db.expire_all()
    assert [len(_items(f"999.01.01.01.001.00{n}")) for n in (1, 2, 3)] == [1, 1, 1]
    after = {i.id: (i.protocol_number, i.cadcode, i.state, i.kind) for i in db.scalars(select(QcItem)) if i.id in before}
    assert after == before                                                    # არსებული მონაცემი — უცვლელი


def test_legacy_write_waits_for_shared_lock_then_skips(db, monkeypatch):
    """legacy_write საერთო საკეტს იღებს: სხვა გზას საკეტი აქვს → ელოდება; ის კოდს წერს → legacy გამოტოვებს."""
    from app.services import legacy_review as LR
    from test_legacy_review import row
    from test_legacy_write import decide_all
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    p = _legacy_env(db)
    content = _legacy_book([row(4)])
    decide_all(db, p["admin"], content)
    db.commit()
    holder = SessionLocal()
    G.begin_locked(holder, "other-path")
    out = {}

    def legacy():
        s = SessionLocal()
        try:
            out["r"] = _legacy_import(s, p["admin"].id, content).report
        except Exception as e:  # noqa: BLE001
            out["r"] = e
        finally:
            s.close()
    t = threading.Thread(target=legacy)
    t.start()
    t.join(0.8)
    assert t.is_alive(), "legacy_write must wait for the shared lock"
    holder.add(QcItem(protocol_number="6999994", cadcode="999.01.01.01.001.004", kind=D.SYSTEMATIC, state=D.PENDING))
    holder.commit()
    holder.close()
    t.join(DONE)
    assert not t.is_alive() and not isinstance(out["r"], Exception), out
    assert out["r"]["created"] == 0 and out["r"]["skipped_cadcode"] == 1
    assert [i.protocol_number for i in _items("999.01.01.01.001.004")] == ["6999994"]


def _script_module(name, file):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[1] / "scripts" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_build_db_refuses_before_any_destructive_step(tmp_path, monkeypatch):
    import sqlite3
    B = _script_module("build_db_t043", "build_db.py")
    f = tmp_path / "platform.db"
    url = "sqlite:///" + f.as_posix()
    assert B.refuse_reason(url, "", tmp_path) is None                         # ცარიელი ადგილი — დასაშვებია
    assert "SQLite" in B.refuse_reason("postgresql+psycopg://u@localhost/qcp_test", "", tmp_path)
    assert "RENDER" in B.refuse_reason(url, "true", tmp_path)
    other = tmp_path / "x"
    other.mkdir()
    assert "DATA_DIR" in B.refuse_reason(url, "", other)
    con = sqlite3.connect(f)
    con.execute("CREATE TABLE qc_items (id INTEGER PRIMARY KEY)")
    con.commit()
    assert B.refuse_reason(url, "", tmp_path) is None                         # ცხრილი ცარიელია
    con.execute("INSERT INTO qc_items VALUES (1)")
    con.commit()
    con.close()
    assert "already contains 1 items" in B.refuse_reason(url, "", tmp_path)
    bad = tmp_path / "b"
    bad.mkdir()
    (bad / "platform.db").write_bytes(b"not a sqlite database at all" * 10)
    assert "cannot be read" in B.refuse_reason("sqlite:///" + (bad / "platform.db").as_posix(), "", bad)
    # main(): უარი — წაშლა / შექმნა არ იწყება
    monkeypatch.setattr(B, "refuse_reason", lambda *a, **k: "refused: synthetic")
    touched = []
    monkeypatch.setattr(B.Path, "unlink", lambda self, *a, **k: touched.append(self))
    monkeypatch.setattr(B.Base.metadata, "create_all", lambda *a, **k: touched.append("create_all"))
    with pytest.raises(SystemExit) as e:
        B.main()
    assert "refused" in str(e.value) and touched == []
    assert "--force" not in open(B.__file__, encoding="utf-8").read()


def test_stale_backlog_hidden_from_list_and_counter(g, db, monkeypatch):
    """თვითკმარი: განაწილების გარე წყარო (distributor.sqlite) არ იკითხება — სინთეტიკური source_info."""
    import app.routes.distribution as RD
    monkeypatch.setattr(RD.source, "source_info", lambda *a, **k: {
        "ok": True, "gdb_name": "SYNTHETIC_TEST.gdb", "imported_at": "2026-11-25T01:00:00", "rows": 0,
        "max_date": "2026-11-24", "path": "synthetic"})
    _seed_existing(db, g, D.SYSTEMATIC, D.CLOSED, False, "202.87.01.01 .001.001")      # სხვა გზით განაწილდა
    db.add(DistributionBacklog(protocol_number="4700001", cadcode="202.87.01.01.001.001", block_key="202.87.01.01.001",
                               record={"cadcode": "202.87.01.01.001.001"}, status="open"))
    db.add(DistributionBacklog(protocol_number="4700002", cadcode="202.87.01.01.001.002", block_key="202.87.01.01.001",
                               record={"cadcode": "202.87.01.01.001.002"}, status="open"))
    db.commit()
    assert [b.protocol_number for b in HS.open_backlog(db)] == ["4700002"]
    assert [r["backlog_id"] for r in HS._backlog_records(db)] == [HS.open_backlog(db)[0].id]
    assert {b.protocol_number: b.status for b in db.scalars(select(DistributionBacklog))} == \
        {"4700001": "open", "4700002": "open"}                                # status — უცვლელი (T-033)
    from test_distribution_api import _login
    page = _login(g["qcm"], D.QC_MANAGER).get("/distribution").text
    assert "წინა განაწილების ნაშთი" in page and "<b>1</b> ოქმი" in page


def test_build_demo_db_default_follows_qcp_data_dir(monkeypatch, tmp_path):
    m = _script_module("bdd_t043", "build_demo_db.py")
    monkeypatch.setenv("QCP_DATA_DIR", str(tmp_path / "demo-x"))
    assert m.default_out() == tmp_path / "demo-x"
    monkeypatch.delenv("QCP_DATA_DIR")
    assert m.default_out().name == "qc-demo-data"
    f = tmp_path / "demo-y"
    f.mkdir()
    (f / m.DB_NAME).write_bytes(b"x")
    with pytest.raises(m.Refused):                                            # არსებული ბაზა — --force-ის გარეშე არა
        m.prepare_target(f, force=False)


# ── QA P2 (მეორე): საკეტის მეტრიკის შედეგი — მხოლოდ გარე ტრანზაქციის მიხედვით ──────────────────────
def _outcome_case(case):
    """→ საკეტის მეტრიკის ჩანაწერები ამ სცენარისთვის (path = case)."""
    from sqlalchemy import text as sqltext
    s = SessionLocal()
    G.begin_locked(s, case)
    if case.startswith("sp_commit"):
        with s.begin_nested():
            s.execute(sqltext("SELECT 1"))
    elif case.startswith("sp_rollback"):
        try:
            with s.begin_nested():
                s.execute(sqltext("SELECT 1"))
                raise ValueError("synthetic")
        except ValueError:
            pass
    if case.endswith("outer_commit"):
        s.commit()
    elif case.endswith("outer_rollback"):
        s.rollback()
    s.close()                                                                 # close() ყოველ სცენარში — ბოლოს
    return [x for x in G.STATS if x["path"] == case]


@pytest.mark.parametrize("case,expected", [
    ("sp_commit_outer_commit", "commit"),
    ("sp_commit_outer_rollback", "rollback"),
    ("sp_commit_close", "rollback"),                                          # Session.close() commit-ის გარეშე
    ("sp_rollback_outer_commit", "commit"),
    ("plain_outer_commit", "commit"),
    ("plain_outer_rollback", "rollback"),
    ("plain_close", "rollback"),
])
def test_lock_metric_outcome_follows_outer_transaction(g, db, case, expected):
    G.STATS.clear()
    rec = _outcome_case(case)
    assert len(rec) == 1, rec                                                 # ერთი ჩანაწერი — გარე ტრანზაქციაზე
    assert rec[0]["outcome"] == expected
    other = SessionLocal()                                                    # საკეტი მართლა გათავისუფლდა
    G.begin_locked(other, "after-" + case)
    other.rollback()
    other.close()
