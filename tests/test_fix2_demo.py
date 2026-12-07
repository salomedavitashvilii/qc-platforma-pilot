# -*- coding: utf-8 -*-
"""DEMO-20261207 FIX2 — Codex release NO-GO 24eb694 (06_QA/reports/DEMO-20261207-24eb694.md) + ლუკას გადაწყვეტილებები.
ყოველი ტესტი 24eb694-ზე ვარდება, შესწორების შემდეგ — გადის. 🔐 მხოლოდ გამოგონილი მონაცემი.

  P1-1 ეტაპი, სადაც ოქმი არქივში იყო — დაბრუნების სამიზნე არ არის (timeline — მიზეზით, POST — 409).
  P2-2 მოთხოვნის შემქმნელები საკეტს პირველად იღებენ (PG16: revert-ს უჭირავს საკეტი → ძველი მფლობელი / დამალული
       გადაწყვეტილება მოთხოვნას ვეღარ ქმნის).
  P2-3 გუნდის broadcast — მოქმედი წევრობა (valid_from / valid_to) და აქტიური გუნდი.
  P2-4 განაწილების წერილი — სპორადული სიის იმპორტიდან, თითო ოპერატორს თავისი N; Desktop-ის აუზი — წერილის გარეშე.
  P2-5 badge-ის ქეში დაბრუნების შემდეგ ძველ რიცხვს არ აბრუნებს (ორივე მიმართულებით).
  P2-6 flag ON, T-072-ის ცხრილების გარეშე — როგორც flag-ის გარეშე (გვერდი 200, დაბრუნება 404)."""
import datetime as dt
import threading
import time

import openpyxl
import pytest
from sqlalchemy import func, select

from app import config
from app import domain as D
from app.models import (DecisionChangeRequest, DistPoolUpload, ItemDeleteRequest, ItemRevert, QcEvent, QcItem,
                        SporadicImport, Team, TeamMember, User)
from app.security import Ctx
from app.services import item_revert as R
from app.services import mail as M
from tests.conftest import make_item, make_user
from tests.test_t072_item_revert import _do, _ev, _q, _revert, flow
from tests.test_workflow_2026_11 import ORIGIN, login


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(R, "ENABLED", True)
    monkeypatch.setattr(M, "ENABLED", True)
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    M.reset_cache()
    yield
    M.reset_cache()


def _pg():
    from app.db import engine
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL-only concurrency case (QCP_TEST_FULL_PG=1)")


# ── P1-1: არქივის ეტაპი — სამიზნე არ არის ───────────────────────────────────────────────────────────
def test_archived_stage_is_not_a_revert_target(db, people, on):
    """არქივი → აღდგენა → „არქივირებულ“ ეტაპზე დაბრუნება: წრე არ იჭერა (მიზეზით), POST — 409, ოქმი უცვლელი."""
    it = make_item(db, people, "7740011", "c7740011")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    qcm, admin = login(people["qcm"], D.QC_MANAGER), login(people["admin"], D.ADMIN)
    r = qcm.post(f"/items/{it.id}/archive", headers=ORIGIN, data={"reason": "ტესტის არქივი"}, follow_redirects=False)
    assert "ok" in _q(r)
    r = admin.post(f"/qc/archive/{it.id}/restore", headers=ORIGIN, data={"reason": "აღდგენა"}, follow_redirects=False)
    assert "ok" in _q(r)
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_FIELD
    arch = _ev(db, it, "archived")
    html = admin.get(f"/items/{it.id}").text
    assert f'name="event_id" value="{arch.id}"' not in html                  # წრე არ იჭერა
    assert "არქივში იყო" in html                                              # მიზეზი — წრის title
    v = db.get(QcItem, it.id).version
    r = _revert(admin, it, arch.id, version=str(v))
    assert r.status_code == 409 and "არქივში იყო" in r.text
    db.expire_all()
    cur = db.get(QcItem, it.id)
    assert cur.state == D.AWAITING_FIELD and cur.version == v
    assert db.scalar(select(func.count()).select_from(ItemRevert)) == 0
    assert "ok" in _q(_revert(admin, it, _ev(db, it, "sent").id))           # სხვა ეტაპი — ჩვეულებრივ


# ── P2-2: მოთხოვნის შემქმნელი — საკეტი პირველი (PG16) ─────────────────────────────────────────────
def _race(it_id, target_id, admin_id, request_fn):
    """revert-ს (s2) უჭირავს ოქმის საკეტი, commit-მდე; მოთხოვნა (s1, ცალკე ნაკადი) ელოდება; commit → შედეგი."""
    from sqlalchemy import text
    from app.db import SessionLocal
    s2 = SessionLocal()
    out = {}
    try:
        R.revert(s2, s2.get(QcItem, it_id), s2.get(User, admin_id), D.ADMIN, target_id)

        def worker():
            s1 = SessionLocal()
            try:
                s1.execute(text("SET LOCAL lock_timeout = '20s'"))
                out["req"] = request_fn(s1)
                s1.commit()
            except Exception as e:                     # noqa: BLE001 — შედეგი ტესტში მოწმდება
                out["err"] = e
                s1.rollback()
            finally:
                s1.close()
        t = threading.Thread(target=worker)
        t.start()
        time.sleep(1.0)
        out["waited"] = t.is_alive()                   # მოთხოვნა საკეტს ელოდება
        s2.commit()
        t.join(30)
    finally:
        s2.close()
    return out


def test_pg_archive_request_by_old_owner_after_revert_is_refused(db, people, on):
    from app.services import archive as A
    _pg()
    it = make_item(db, people, "7740021", "c7740021")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["qcm"], D.QC_MANAGER, "reassign", operator_id=str(people["op2"].id))
    assert it.operator_id == people["op2"].id
    out = _race(it.id, _ev(db, it, "sent").id, people["admin"].id,
                lambda s: A.request(s, s.get(QcItem, it.id), s.get(User, people["op2"].id), D.QC_OPERATOR, "ორმაგი"))
    assert out["waited"]
    assert isinstance(out.get("err"), A.ArchiveError), out          # op2 აღარ არის ოქმის ოპერატორი
    db.expire_all()
    assert db.get(QcItem, it.id).operator_id == people["op"].id
    assert db.scalar(select(func.count()).select_from(ItemDeleteRequest).where(ItemDeleteRequest.item_id == it.id)) == 0


def test_pg_decision_change_request_cannot_use_a_hidden_decision(db, people, on, monkeypatch):
    from app.services import decision_change as C
    _pg()
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)
    it = make_item(db, people, "7740031", "c7740031")
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია — გამოგონილი")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert it.state == D.CLOSED
    confirm = _ev(db, it, "qc_confirmed")
    out = _race(it.id, _ev(db, it, "field_responded").id, people["admin"].id,
                lambda s: C.request(s, s.get(QcItem, it.id), s.get(User, people["op"].id), D.QC_OPERATOR,
                                    "გამოგონილი მიზეზი"))
    assert out["waited"]
    assert isinstance(out.get("err"), C.DecisionChangeError), out    # ბოლო ხილული გადაწყვეტილება აღარ არის
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.AWAITING_QC
    assert db.scalar(select(func.count()).select_from(DecisionChangeRequest)
                     .where(DecisionChangeRequest.decision_event_id == confirm.id)) == 0


# ── P2-3: გუნდის ადრესატები — მოქმედი წევრობა, აქტიური გუნდი ──────────────────────────────────────────
def test_team_broadcast_uses_current_active_membership(db, people, on):
    today = dt.date.today()
    u = {k: make_user(db, f"გუნდის წევრი {k}", D.SURVEYOR) for k in ("future", "ended", "dated", "plain", "inactive")}
    boss_off = make_user(db, "არააქტიური გუნდის მენეჯერი", D.FIELD_MANAGER)
    t = Team(name="მოქმედი გუნდი", manager_id=people["mgr"].id, kind="field", active=True)
    t_off = Team(name="გაუქმებული გუნდი", manager_id=boss_off.id, kind="field", active=False)
    db.add_all([t, t_off])
    db.flush()
    db.add_all([TeamMember(team_id=t.id, user_id=u["future"].id, valid_from=today + dt.timedelta(days=3)),
                TeamMember(team_id=t.id, user_id=u["ended"].id, valid_to=today - dt.timedelta(days=1)),
                TeamMember(team_id=t.id, user_id=u["dated"].id, valid_from=today - dt.timedelta(days=9),
                           valid_to=today + dt.timedelta(days=9)),
                TeamMember(team_id=t.id, user_id=u["plain"].id),
                TeamMember(team_id=t_off.id, user_id=u["inactive"].id)])
    db.commit()
    got = set(M.recipients(db, "selected", teams=[str(t.id), str(t_off.id)]))
    assert got == {u["dated"].id, u["plain"].id, people["mgr"].id}
    n = M.broadcast(db, Ctx(people["admin"], D.ADMIN), "გუნდს", "გამოგონილი ტექსტი", "selected",
                    teams=[str(t.id), str(t_off.id)])
    db.commit()
    assert n == 3


# ── P2-4: სპორადული სიის იმპორტი → თითო ოპერატორს თავისი N; Desktop-ის აუზი — არა ─────────────────────
def _xlsx(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["FLD_PAPER_ID", "CADCODE", "SURVEY_DAY", "CALL_STATUS", "ST_NAME", "TR_NAME", "USER_REAL_NAME"])
    for r in rows:
        ws.append(r)
    wb.save(path)


def _sporadic_letters(db, user):
    db.expire_all()
    return [x for x in M.letters(db, Ctx(user, D.QC_OPERATOR)) if x["kind"] == "sporadic_assigned"]


def test_systematic_pool_upload_gives_no_letter(db, people, on):
    db.add(DistPoolUpload(upload_key="u-fix2-1", idempotency_key="k-fix2-1", item_count=9))
    db.commit()
    for who in ("op", "op2"):
        ls = M.letters(db, Ctx(people[who], D.QC_OPERATOR))
        assert not [x for x in ls if "აუზში" in x["title"] or "სპორადული" in x["title"]], ls


def test_sporadic_import_letter_per_operator_with_own_count(db, people, on, tmp_path, monkeypatch):
    from app.services import sporadic
    today, y = dt.date(2026, 10, 21), dt.datetime(2026, 10, 20)
    f = tmp_path / "s.xlsx"
    _xlsx(f, [[f"62{n:05d}", f"202.71.56.11.002.{n:03d}", y, sporadic.COMPLETED, "დასრულებულია საველე წარმოება",
               "ადგილზე დათვალიერება", "დამგეგმავი"] for n in range(1, 6)])
    monkeypatch.setattr(sporadic.source, "lookup_protocols", lambda ids: {
        f"62{n:05d}": [{"cadcode": f"202.71.56.11.002.{n:03d}", "oqmi": "სისტემური სერვისი", "moxaz": "ამზომველი F",
                        "status": "", "created": "2026-10-19"}] for n in range(1, 6)})
    pv = sporadic.prepare(db, sporadic.read_file(f),
                          {"operators": {str(people["op"].id): "", str(people["op2"].id): ""}}, today=today)
    imp = sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    assert imp.item_count == 5
    owned = dict(db.execute(select(QcItem.operator_id, func.count()).where(QcItem.kind == D.SPORADIC)
                            .group_by(QcItem.operator_id)).all())
    assert set(owned) == {people["op"].id, people["op2"].id}
    for who in ("op", "op2"):
        n = owned[people[who].id]
        ls = _sporadic_letters(db, people[who])
        assert len(ls) == 1, (who, ls)
        assert ls[0]["title"] == f"გაგინაწილდათ {n} სპორადული ოქმი" and ls[0]["important"] and ls[0]["unread"]
        assert ls[0]["link_url"] == "/qc?tab=todo&kind=sporadic"
    other = make_user(db, "სხვა ოპერატორი", D.QC_OPERATOR)
    assert _sporadic_letters(db, other) == []                                # ოქმი არ მიუღია — წერილი არა
    assert not [x for x in M.letters(db, Ctx(people["qcm"], D.QC_MANAGER)) if x["kind"] == "sporadic_assigned"]


def test_old_sporadic_import_without_snapshot_counts_its_events(db, people, on):
    op = people["op"]                                    # ძველი ფორმატი: მოვლენაში — სახელი, summary.operators — სახელი → id
    imp = SporadicImport(created_by_id=people["qcm"].id, at=dt.datetime.now() - dt.timedelta(days=1), item_count=2,
                         summary={"counts": {}, "days": [],
                                  "operators": [{"operator_id": op.id, "operator": op.full_name, "quota": 2}]})
    db.add(imp)
    db.flush()
    for n in range(2):
        it = make_item(db, people, f"77400{41 + n}", f"c77400{41 + n}")
        it.kind, it.operator_id = D.SPORADIC, people["op"].id
        db.add(QcEvent(item_id=it.id, at=imp.at, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER,
                       action="assigned", to_state=D.PENDING,
                       data={"sporadic_import": imp.id, "operator": op.full_name}))
    db.commit()
    ls = _sporadic_letters(db, people["op"])
    assert [x["title"] for x in ls] == ["გაგინაწილდათ 2 სპორადული ოქმი"]
    assert _sporadic_letters(db, people["op2"]) == []


# ── P2-5: badge — დაბრუნების შემდეგ ახალი რიცხვი ────────────────────────────────────────────────────
def test_warm_badge_follows_revert_and_unhide(db, people, on):
    from tests.test_t073_mail import rejected
    it = rejected(db, people, "7740051")
    sv = Ctx(people["sv"], D.SURVEYOR)
    db.expire_all()
    warm = M.badge(db, sv)
    assert warm["std_unread"] == 1                                           # sv_rejected (ლურჯი)
    assert M.badge(db, sv) == warm                                           # ქეშიდან
    admin = login(people["admin"], D.ADMIN)
    assert "ok" in _q(_revert(admin, it, _ev(db, it, "sent").id))           # manager_rejected იმალება
    db.expire_all()
    assert M.badge(db, sv)["std_unread"] == 0                                # დაუყოვნებლივ, TTL-ის მოლოდინის გარეშე
    assert "ok" in _q(_revert(admin, it, _ev(db, it, "manager_rejected").id))   # დამალული ეტაპი — უკან
    db.expire_all()
    assert M.badge(db, sv)["std_unread"] == 1


# ── P2-6: flag ON, ცხრილები არ არის — როგორც flag-ის გარეშე ────────────────────────────────────────
def test_flag_on_without_t072_tables_behaves_as_off(db, people, on):
    from app.db import engine
    from app.models import QcEventHidden, QcEventUndo
    from app.services import item_undo as U
    it = flow(db, people, "7740061")
    sent = _ev(db, it, "sent")
    db.close()
    tables = (QcEventHidden.__table__, ItemRevert.__table__, QcEventUndo.__table__)
    for t in tables:
        t.drop(engine)
    R.reset_cache()
    U.reset_cache()
    try:
        admin = login(people["admin"], D.ADMIN)
        r = admin.get(f"/items/{it.id}")
        assert r.status_code == 200
        assert f'action="/items/{it.id}/revert"' not in r.text
        r = _revert(admin, it, sent.id)
        assert r.status_code == 404
        assert db.get(QcItem, it.id).state == D.AWAITING_FIELD
    finally:
        db.close()
        for t in reversed(tables):
            t.create(engine)
        R.reset_cache()
        U.reset_cache()


def test_mail_fallback_without_mail_letters_table(db, people, on):
    """კონტრაქტის fallback (P2-6): QCP_MAIL=1, mail_letters არ არის — გამოთვლილი წერილები მუშაობს, შენახული / ვადიანი
    სტატისტიკა არა, შეტყობინება — შეცდომა ფორმაში; გვერდები — 200."""
    from app.db import engine
    from app.models import MailLetter
    db.add(SporadicImport(created_by_id=people["qcm"].id, item_count=2,
                          summary={"by_operator": {str(people["op"].id): 2}}))
    db.commit()
    db.close()
    MailLetter.__table__.drop(engine)
    M.reset_cache()
    try:
        assert [x["title"] for x in _sporadic_letters(db, people["op"])] == ["გაგინაწილდათ 2 სპორადული ოქმი"]
        assert M.ensure_slots(db) == 0
        with pytest.raises(M.MailError):
            M.broadcast(db, Ctx(people["admin"], D.ADMIN), "სათაური", "ტექსტი", "all")
        db.rollback()
        op = login(people["op"], D.QC_OPERATOR)
        assert op.get("/mail?folder=inbox").status_code == 200 and op.get("/mail/badge").status_code == 200
    finally:
        db.close()
        MailLetter.__table__.create(engine)
        M.reset_cache()
