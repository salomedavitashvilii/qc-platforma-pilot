# -*- coding: utf-8 -*-
"""T-036 — წარმადობა, ფაზა 1: HTMX-ის ზედმეტი SQL, ჩამოსაშლელების ქეში (იზოლაცია), Server-Timing, სტატიკის
Cache-Control, connection budget. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import logging
import re

import pytest
from sqlalchemy import event, select, text

from app import domain as D
from app import scope
from app.db import engine
from app.main import app
from app.models import ItemPerson, QcItem, Team, TeamMember, UserRole
from app.security import Ctx
from app.services import list_cache
from app.services.listfilter import ListFilter
from tests.conftest import make_item
from tests.test_preqc_access import login
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

HX = {"hx-request": "true"}
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _fresh_cache():
    list_cache.clear()
    yield
    list_cache.clear()


class Sql:
    """ძირითადი და დამხმარე engine-ის SQL ტექსტები (მხოლოდ ტესტში — აპლიკაცია SQL ტექსტს არ ინახავს)."""

    def __init__(self):
        self.stmts = []

    def __call__(self, conn, cursor, statement, *a):
        self.stmts.append(statement)


@pytest.fixture
def sql():
    from app.services import block_order
    s = Sql()
    engs = [engine, block_order._aux_engine(engine)]
    for e in engs:
        event.listen(e, "before_cursor_execute", s)
    yield s
    for e in engs:
        event.remove(e, "before_cursor_execute", s)


QC_ITEMS = re.compile(r"\b(FROM|JOIN)\s+qc_items\b", re.I)


def _field_item(db, people, protocol, managers=("mgr",), surveyors=("sv",)):
    it = make_item(db, people, protocol=protocol, cad=f"202.51.14.{protocol[-2:]}.001.001", managers=managers,
                   surveyors=surveyors)
    it.state, it.first_sent_at, it.sent_at = D.AWAITING_FIELD, dt.datetime.now(), dt.datetime.now()
    db.commit()
    return it


def _qc_reads(stmts):
    return [s for s in stmts if QC_ITEMS.search(s)]


# ── 1. DB budget: HTMX ძებნა ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("who,role,url", [
    ("admin", D.ADMIN, "/qc?tab=all&protocol=6911"),
    ("mgr", D.FIELD_MANAGER, "/field?tab=systematic&protocol=6911"),
])
def test_htmx_search_reads_only_filtered_qc_items(db, people, sql, who, role, url):
    for n in range(4):
        _field_item(db, people, f"69{11 if n < 2 else 22}{n:03d}")
    c = login(people[who], role)
    sql.stmts.clear()
    r = c.get(url, headers=HX)
    reads = _qc_reads(sql.stmts)                            # ჯერ გვერდის მოთხოვნები (listed() თავად კითხულობს ბაზას)
    assert r.status_code == 200 and listed(r.text, "6911000") and not listed(r.text, "6922002")
    unfiltered = [s for s in reads if "protocol_number LIKE" not in s]
    assert unfiltered == [], unfiltered                     # მრიცხველები / ჩამოსაშლელები — 0
    assert len(reads) == 3, reads                           # count, ids, rows (selectinload — სხვა ცხრილები)


@pytest.mark.parametrize("who,role,url", [
    ("admin", D.ADMIN, "/qc?tab=all&protocol=6911"),
    ("mgr", D.FIELD_MANAGER, "/field?tab=systematic&protocol=6911"),
])
def test_full_page_still_has_counts_and_filters(db, people, who, role, url):
    """HTMX-ის გარეშე (სრული გვერდი) — ჩანართები, მრიცხველები და ჩამოსაშლელები როგორც ადრე."""
    _field_item(db, people, "6911001")
    r = login(people[who], role).get(url)
    assert r.status_code == 200
    assert 'id="results"' in r.text and "ამზომველი F" in r.text


def test_htmx_table_identical_rows(db, people):
    """HTMX ცხრილი = სრული გვერდის #results (იგივე ოქმები, იგივე რიგი)."""
    for n in range(3):
        _field_item(db, people, f"6911{n:03d}")
    c = login(people["admin"], D.ADMIN)
    full = c.get("/qc?tab=all").text
    part = c.get("/qc?tab=all", headers=HX).text
    ids = lambda h: re.findall(r'data-id="(\d+)"', h)
    assert ids(part) and ids(part) == ids(full)


# ── 2. ქეშის იზოლაცია ────────────────────────────────────────────────────────────────────────────────────────

def _field_flt(db, ctx_, params=None):
    own = scope.item_filter(ctx_) & scope.field_visible() & (QcItem.state != D.ARCHIVED)
    return ListFilter(ctx_, params or {}).context(db, select(QcItem).where(own))


def _names(rows):
    return {n for _, n in rows}


def test_two_field_managers_see_only_own_people(db, people):
    _field_item(db, people, "6930001", managers=("mgr",), surveyors=("sv",))
    _field_item(db, people, "6930002", managers=("mgr2",), surveyors=("other",))
    for _ in range(2):                                      # მეორე წრე — ქეშიდან
        a = _field_flt(db, Ctx(people["mgr"], D.FIELD_MANAGER))
        b = _field_flt(db, Ctx(people["mgr2"], D.FIELD_MANAGER))
        assert _names(a["surveyors"]) == {"ამზომველი F"} and _names(b["surveyors"]) == {"სხვა ამზომველი"}
        assert _names(a["managers"]) == {"საველე მენეჯერი"} and _names(b["managers"]) == {"სხვა მენეჯერი"}
    assert list_cache.stats["hit"] == 0 and not list_cache._data          # Codex Q3: საველე როლი — ქეშის გარეშე


def test_qc_names_never_reach_field_roles(db, people):
    _field_item(db, people, "6930003")
    adm = ListFilter(Ctx(people["admin"], D.ADMIN), {}).context(db, select(QcItem))
    assert "ოპერატორი ერთი" in _names(adm["operators"])     # ქეში „გათბა“ ოპერატორის სახელით
    for who, role in (("mgr", D.FIELD_MANAGER), ("sv", D.SURVEYOR)):
        f = _field_flt(db, Ctx(people[who], role))
        assert f["operators"] == [] and not f["show_operator"]
        assert "ოპერატორი ერთი" not in _names(f["managers"]) | _names(f["surveyors"])
    html = login(people["mgr"], D.FIELD_MANAGER).get("/field").text
    assert "ოპერატორი ერთი" not in html and "ოპერატორი ორი" not in html


def test_admin_qcm_and_view_as_do_not_share_entries(db, people):
    _field_item(db, people, "6930004")
    base = select(QcItem)
    ListFilter(Ctx(people["admin"], D.ADMIN), {}).context(db, base)
    miss = list_cache.stats["miss"]
    ListFilter(Ctx(people["qcm"], D.QC_MANAGER), {}).context(db, base)          # იგივე SQL, სხვა მნახველი
    assert list_cache.stats["miss"] == miss + 3
    own = scope.item_filter(Ctx(people["op"], D.QC_OPERATOR))
    ListFilter(Ctx(people["op"], D.QC_OPERATOR), {}).context(db, select(QcItem).where(own))
    miss = list_cache.stats["miss"]
    va = Ctx(people["op"], D.QC_OPERATOR, viewer=people["qcm"])                  # View As: იგივე სამიზნე, სხვა მნახველი
    ListFilter(va, {}).context(db, select(QcItem).where(scope.item_filter(va)))
    assert list_cache.stats["miss"] == miss                                     # Codex Q3: ოპერატორი / View As მასზე — ქეშის გარეშე
    keys = list(list_cache._data)
    assert len({k[2] for k in keys}) == 2                                       # ადმინი და QCM — ცალ-ცალკე; ოპერატორი არა
    # HTTP: QC მენეჯერი → View As ოპერატორი — ოპერატორის სია (ოპერატორის ჩამოსაშლელი — მხოლოდ საკუთარი)
    q = login(people["qcm"], D.QC_MANAGER)
    assert q.post("/view-as/start", data={"user_id": str(people["op"].id), "role": D.QC_OPERATOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert q.get("/qc?tab=all").status_code == 200


def test_reassignment_invalidates_immediately(db, people):
    """ოქმი მენეჯერს გადაეცა სხვას → ძველ მენეჯერს მისი ამზომველი აღარ უჩანს (TTL-ის მოლოდინის გარეშე)."""
    it = _field_item(db, people, "6930005", managers=("mgr",), surveyors=("sv",))
    _field_item(db, people, "6930006", managers=("mgr",), surveyors=("sv2",))
    assert _names(_field_flt(db, Ctx(people["mgr"], D.FIELD_MANAGER))["surveyors"]) == {"ამზომველი F", "ამზომველი G"}
    gen = list_cache.generation()
    it.field_manager_id = people["mgr2"].id
    for p in it.people:
        if p.kind == D.P_MANAGER:
            p.user_id = people["mgr2"].id
    db.commit()
    assert list_cache.generation() > gen
    assert _names(_field_flt(db, Ctx(people["mgr"], D.FIELD_MANAGER))["surveyors"]) == {"ამზომველი G"}


def test_team_and_role_changes_invalidate(db, people):
    _field_item(db, people, "6930007", managers=("mgr",), surveyors=("sv",))
    _field_item(db, people, "6930008", managers=("mgr",), surveyors=("sv2",))
    t = Team(name="გუნდი T", kind="field", manager_id=people["mgr"].id, active=True)
    db.add(t)
    db.flush()
    db.add_all([TeamMember(team_id=t.id, user_id=people["sv"].id), TeamMember(team_id=t.id, user_id=people["sv2"].id)])
    db.commit()
    adm = Ctx(people["admin"], D.ADMIN)
    params = {"manager": str(people["mgr"].id)}
    assert _names(ListFilter(adm, params).context(db, select(QcItem))["surveyors"]) == {"ამზომველი F", "ამზომველი G"}
    m = db.scalars(select(TeamMember).where(TeamMember.user_id == people["sv2"].id)).one()
    m.valid_to = dt.date.today()                                                  # გუნდიდან გავიდა
    db.commit()
    assert _names(ListFilter(adm, params).context(db, select(QcItem))["surveyors"]) == {"ამზომველი F"}
    gen = list_cache.generation()
    db.delete(db.scalars(select(UserRole).where(UserRole.user_id == people["mgr"].id)).first())   # როლი მოეხსნა
    db.commit()
    assert list_cache.generation() > gen


def test_ttl_60s_shows_new_name(db, people, monkeypatch):
    """ცვლილება, რომელსაც აპლიკაცია ვერ ხედავს (სხვა პროცესი / raw SQL) — ≤ 60 წმ-ში ჩანს."""
    clock = [1000.0]
    monkeypatch.setattr(list_cache, "_now", lambda: clock[0])
    _field_item(db, people, "6930009", managers=("mgr",), surveyors=("sv",))
    adm = Ctx(people["admin"], D.ADMIN)                                          # ქეში — მხოლოდ „ყველა ოქმის“ როლებზე
    assert _names(ListFilter(adm, {}).context(db, select(QcItem))["surveyors"]) == {"ამზომველი F"}
    db.execute(text("UPDATE users SET full_name = 'ამზომველი F2' WHERE id = :i"), {"i": people["sv"].id})
    db.commit()
    clock[0] += 59
    assert _names(ListFilter(adm, {}).context(db, select(QcItem))["surveyors"]) == {"ამზომველი F"}           # ჯერ ქეშიდან
    clock[0] += 2
    assert _names(ListFilter(adm, {}).context(db, select(QcItem))["surveyors"]) == {"ამზომველი F2"}


def test_cache_bounded_lru_and_copies(monkeypatch):
    monkeypatch.setattr(list_cache, "MAX_ENTRIES", 3)
    for n in range(5):
        list_cache.get_or_compute(("k", n), lambda n=n: [(n, f"x{n}")])
    assert len(list_cache._data) == 3 and ("k", 0) not in list_cache._data
    v = list_cache.get_or_compute(("k", 4), lambda: [(0, "არა")])
    v.append((9, "y"))
    assert list_cache.get_or_compute(("k", 4), lambda: []) == [(4, "x4")]
    for _, gen, val in list_cache._data.values():
        assert all(type(r) is tuple and all(isinstance(x, (int, str)) for x in r) for r in val)


def test_change_during_compute_is_not_stored():
    def compute():
        list_cache.invalidate()                                     # სხვა ნაკადმა წვდომა შეცვალა გამოთვლისას
        return [(1, "ძველი")]
    assert list_cache.get_or_compute(("race",), compute) == [(1, "ძველი")]
    assert ("race",) not in list_cache._data


def test_cache_thread_safe():
    import threading
    calls, out = [], []

    def worker(n):
        for k in range(200):
            out.append(list_cache.get_or_compute(("t", k % 7), lambda k=k: calls.append(1) or [(k % 7, "n")]))
            if k % 50 == 0:
                list_cache.invalidate()
    th = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in th]
    [t.join(20) for t in th]
    assert len(out) == 1600 and all(v == [(v[0][0], "n")] for v in out)
    assert len(list_cache._data) <= list_cache.MAX_ENTRIES


# ── 3. Server-Timing და ნელი მოთხოვნის ლოგი ─────────────────────────────────────────────────────────────────

ST = re.compile(r'^app;dur=\d+, db;dur=\d+, sql;desc="(\d+)"$')


def test_server_timing_has_db_and_sql(db, people):
    _field_item(db, people, "6940001")
    c = login(people["admin"], D.ADMIN)
    r = c.get("/qc?tab=all&protocol=69400", headers=HX)
    st = r.headers["server-timing"]
    m = ST.match(st)
    assert m and int(m.group(1)) >= 3, st
    for bad in ("SELECT", "qc_items", "69400", "protocol", "ადმინი", "@"):
        assert bad not in st
    s = c.get("/static/css/app.css").headers["server-timing"]
    assert ST.match(s) and ST.match(s).group(1) == "0"                         # სტატიკა — SQL-ის გარეშე


def test_slow_log_has_db_and_no_secrets(db, people, monkeypatch, caplog):
    import app.main as M
    monkeypatch.setattr(M, "SLOW_MS", 0)
    _field_item(db, people, "6940002")
    c = login(people["admin"], D.ADMIN)
    with caplog.at_level(logging.WARNING, logger="qcp.perf"):
        c.get("/qc?tab=all&protocol=6940002&cad=SECRET-Q", headers=HX)
    lines = [r.getMessage() for r in caplog.records if r.name == "qcp.perf"]
    line = next(x for x in lines if " /qc " in x)
    assert re.search(r"db=\d+ ms sql=\d+$", line), line
    for bad in ("SECRET-Q", "6940002", "SELECT", "qc_items", "?"):
        assert bad not in line


def test_metrics_isolated_between_parallel_requests(db, people, monkeypatch):
    """პარალელური მოთხოვნები — თითო საკუთარი მრიცხველით; შეცდომის შემდეგ context ცარიელია."""
    import threading
    from app.services import count_cache as CC
    from app.services import request_metrics as RM
    monkeypatch.setattr(CC, "TTL", 0.0)          # T-061: დათვლების ქეში SQL-ის რაოდენობას მეორე მოთხოვნიდან ამცირებს
    _field_item(db, people, "6940003")
    a, b = login(people["admin"], D.ADMIN), login(people["mgr"], D.FIELD_MANAGER)
    res = {}

    def go(name, fn):
        res[name] = [ST.match(fn().headers["server-timing"]).group(1) for _ in range(5)]
    th = [threading.Thread(target=go, args=("static", lambda: a.get("/static/css/app.css"))),
          threading.Thread(target=go, args=("qc", lambda: a.get("/qc?tab=all", headers=HX))),
          threading.Thread(target=go, args=("field", lambda: b.get("/field", headers=HX)))]
    [t.start() for t in th]
    [t.join(30) for t in th]
    assert set(res["static"]) == {"0"}
    assert len(set(res["qc"])) == 1 and len(set(res["field"])) == 1         # სტაბილური — სხვისი SQL არ ერევა
    assert RM.current() is None
    assert a.get("/items/999999").status_code == 404 and RM.current() is None


# ── 4. სტატიკის Cache-Control ────────────────────────────────────────────────────────────────────────────────

def test_static_cache_control(db, people):
    from app.templating import env
    from fastapi.testclient import TestClient
    v = env.globals["ASSET_V"]
    c = TestClient(app)
    imm = "public, max-age=31536000, immutable"
    assert c.get(f"/static/css/app.css?v={v}").headers["cache-control"] == imm
    assert c.get(f"/static/js/app.js?v={v}").headers["cache-control"] == imm
    assert c.get(f"/static/vendor/htmx.min.js?v={v}").headers["cache-control"] == imm
    # ძველი / უცხო ვერსია, ვერსიის გარეშე (მათ შორის vendor, CSS-ის @import, ფონტები) — როგორც ადრე
    assert c.get("/static/css/app.css?v=0.0.old").headers["cache-control"] == "no-cache"
    assert c.get("/static/css/app.css").headers["cache-control"] == "no-cache"
    assert c.get("/static/vendor/htmx.min.js").headers["cache-control"] == "no-cache"
    assert c.get("/static/vendor/fonts/noto-sans-georgian/fonts.css").headers["cache-control"] == "no-cache"
    assert c.get(f"/static/nope.js?v={v}").status_code == 404
    assert c.get(f"/static/nope.js?v={v}").headers["cache-control"] == "no-cache"
    # ავტორიზებული / API — უცვლელი
    adm = login(people["admin"], D.ADMIN)
    it = _field_item(db, people, "6950001")
    assert adm.get(f"/items/{it.id}").headers["cache-control"] == "no-store"
    assert adm.get("/api/items").headers["cache-control"] == "no-store"
    assert "cache-control" not in adm.get("/qc").headers
    assert "cache-control" not in c.get("/login").headers
    # გვერდი იმავე ვერსიას მიუთითებს, რასაც სერვერი immutable-ად აღიარებს
    page = adm.get("/qc").text
    assert f"/static/css/app.css?v={v}" in page and f"/static/js/app.js?v={v}" in page


def test_asset_version_changes_with_any_static_file(tmp_path, monkeypatch):
    """ASSET_V = ვერსია + ყველაზე ახალი სტატიკური ფაილის mtime: ნებისმიერი CSS / JS-ის ცვლილება → ახალი ?v=."""
    import os
    from app import templating as T
    (tmp_path / "static" / "js").mkdir(parents=True)
    f = tmp_path / "static" / "js" / "a.js"
    f.write_text("1")
    os.utime(f, (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr(T, "APP_DIR", tmp_path)
    v1 = T._asset_version()
    f.write_text("2")
    os.utime(f, (1_700_000_100, 1_700_000_100))
    assert T._asset_version() != v1


# ── 5. connection budget ─────────────────────────────────────────────────────────────────────────────────────

def test_connection_budget_unchanged():
    from app import db as DBM
    from app.services import block_order
    if DBM._is_sqlite:
        assert "pool_size" not in DBM._engine_args
    else:
        assert DBM._engine_args["pool_size"] == 3 and DBM._engine_args["max_overflow"] == 2
    import os
    assert os.environ.get("QCP_DB_POOL_SIZE", "3") == "3" and os.environ.get("QCP_DB_MAX_OVERFLOW", "2") == "2"
    aux = block_order._aux_engine(engine)
    if not DBM._is_sqlite:
        assert aux.pool.size() == 1 and aux.pool._max_overflow == 0
    assert set(block_order._AUX) and len(block_order._AUX) == 1


# ── 6. Codex Q3 P1: ცვლილება ORM-ის გვერდის ავლით (სხვა პროცესი / პირდაპირ DB) ─────────────────────────────────

def _raw(sql, **kw):
    with engine.begin() as conn:                         # Connection + text(): Session-ის event-ები არ ეშვება
        conn.execute(text(sql), kw)


def test_external_reassignment_field_dropdown_never_stale(db, people):
    it = _field_item(db, people, "6960001", managers=("mgr",), surveyors=("sv",))
    _field_item(db, people, "6960002", managers=("mgr",), surveyors=("sv2",))
    c = login(people["mgr"], D.FIELD_MANAGER)
    assert "ამზომველი F" in c.get("/field").text
    gen = list_cache.generation()
    _raw("UPDATE qc_items SET field_manager_id = :m WHERE id = :i", m=people["mgr2"].id, i=it.id)
    _raw("UPDATE item_people SET user_id = :m WHERE item_id = :i AND kind = :k", m=people["mgr2"].id, i=it.id,
         k=D.P_MANAGER)
    assert list_cache.generation() == gen                                   # აპლიკაციამ ვერ „დაინახა“
    html = c.get("/field").text
    sel = re.findall(r'<select\b[^>]*name="surveyor"[^>]*>.*?</select>', html, re.S)
    assert sel and not any("ამზომველი F" in s for s in sel) and "ამზომველი G" in sel[0]
    for who, role in (("sv", D.SURVEYOR), ("op", D.QC_OPERATOR), ("mgr", D.FIELD_MANAGER)):
        assert not list_cache.cacheable(Ctx(people[who], role))
    assert not list_cache.cacheable(Ctx(people["mgr"], D.FIELD_MANAGER, viewer=people["admin"]))   # View As
    for who, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)):
        assert list_cache.cacheable(Ctx(people[who], role))


def test_external_role_revoke_global_role(db, people):
    _field_item(db, people, "6960003")
    c = login(people["qcm"], D.QC_MANAGER)
    assert c.get("/qc?tab=all").status_code == 200 and list_cache._data            # ქეში „გათბა“
    _raw("DELETE FROM user_roles WHERE user_id = :u", u=people["qcm"].id)
    r = c.get("/qc?tab=all", follow_redirects=False)
    assert r.status_code != 200 and "ოპერატორი ერთი" not in r.text                  # როლი — ბაზიდან, ყოველ მოთხოვნაზე


def test_perf_indexes_never_prints_sql_text(monkeypatch, capsys):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import perf_indexes as P
    secret = "SYNTHETIC_SECRET_T036_q3"
    seen = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return self

        def rollback(self):
            pass

    def rows(cur, q, args=None):
        seen.append(q)
        if "FROM pg_stat_statements" in q:                  # „ბაზა“: კომენტარში საიდუმლოიანი SELECT და utility
            return [(111, "SELECT", 3, 12, 36, 9), (222, f"/* {secret} */ ALTER", 1, 1, 1, 0)]
        if "pg_extension" in q:
            return [[1]]
        if "version()" in q or "pg_size_pretty(pg_database_size" in q:
            return [["synthetic"]]
        if "pg_statio_user_tables" in q:
            return [[99.0]]
        if q.startswith("SHOW"):
            return [["x"]]
        if "pg_stat_user_tables" in q or "pg_stat_user_indexes" in q or "GROUP BY 1" in q:
            return []
        return [[0]]
    monkeypatch.setattr(P, "_connect", lambda **k: Conn())
    monkeypatch.setattr(P, "_rows", rows)
    monkeypatch.setattr(P, "_plan", lambda cur, sql: [])
    P.diag()
    out = capsys.readouterr().out
    assert secret not in out and "queryid=111 SELECT" in out and "queryid=222 OTHER" in out
    q = next(x for x in seen if "FROM pg_stat_statements" in x)
    assert "left(" not in q and "regexp_replace(query" not in q              # ტექსტი საერთოდ არ იკითხება
