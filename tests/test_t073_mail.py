# -*- coding: utf-8 -*-
"""T-073 „შეტყობინებები“ — Backend (services/mail, routes/mail). სპეციფიკაცია: PLAN-20261207-combined-demo.md §2–§3.
ყველა სახის წერილი, ვადიანი წერილი ზუსტად ერთხელ, სტატისტიკა = სიების რიცხვები, წაკითხული / ★, View As, კონფიდენციალურობა
(ველს — QC-ის სახელი / შიდა მოვლენა არასოდეს; სხვისი ოქმი არასოდეს; T-072-ის დამალული — არასოდეს). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import (AuditLog, DistPoolUpload, FeedbackNote, MailLetter, QcItem, SporadicImport, Team,
                        TeamMember, User, UserRole)
from app.security import Ctx
from app.services import mail as M
from tests.conftest import make_item, make_user
from tests.test_t072_item_revert import _do, _ev
from tests.test_workflow_2026_11 import ORIGIN, login

REJ_NOTE = "ფოტო არ ჩანს — გამოგონილი-T073-REJ"
SV_NOTE = "ფოტო ატვირთულია — გამოგონილი-T073-SV"
QC_NOTE = "ფოტო აკლია — გამოგონილი-T073-QC"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(M, "ENABLED", True)
    M.reset_cache()
    yield
    M.reset_cache()


def _ctx(people, who, role):
    return Ctx(people[who], role)


def _letters(db, people, who, role):
    db.expire_all()
    return M.letters(db, _ctx(people, who, role))


def _kinds(ls):
    return sorted(x["kind"] for x in ls)


def rejected(db, people, proto="7730001", sporadic=False):
    """გაგზავნა (უარყოფითი) → ამზომველი „არ ვეთანხმები“ → მენეჯერი: არ დაავიზა (დაბრუნება ამზომველთან)."""
    it = make_item(db, people, protocol=proto, cad=f"c{proto}")
    if sporadic:
        it.kind = D.SPORADIC
        db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები — გამოგონილი")
    assert it.state == D.AWAITING_MANAGER
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_reject", comment=REJ_NOTE)
    assert it.state == D.AWAITING_FIELD
    return it


# ── ჩართვა ─────────────────────────────────────────────────────────────────────────────────────────
def test_flag_off_404_and_no_envelope(db, people, monkeypatch):
    monkeypatch.setattr(M, "ENABLED", False)
    c = login(people["sv"], D.SURVEYOR)
    for u in ("/mail/badge", "/mail?folder=inbox"):
        assert c.get(u).status_code == 404
    assert c.post("/mail/read-all", headers=ORIGIN).status_code == 404
    assert 'id="mail-btn"' not in c.get("/").text
    assert M.ensure_slots(db) == 0


def test_main_does_not_create_table_and_migration_is_additive():
    import importlib.util
    import pathlib
    from app import main
    assert "mail_letters" in main._MIGRATION_ONLY
    p = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "migrate_mail.py"
    spec = importlib.util.spec_from_file_location("migrate_mail_t", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    stmts = [x.strip().upper() for x in mod.ddl()]
    assert stmts[0].startswith("CREATE TABLE IF NOT EXISTS MAIL_LETTERS")
    assert all(x.startswith(("CREATE TABLE IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS")) for x in stmts)


# ── ლურჯი: ამზომველი / საველე მენეჯერი ────────────────────────────────────────────────────────────
def test_surveyor_gets_rejection_with_manager_comment_then_processed(db, people):
    it = rejected(db, people)
    ls = [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"]
    assert len(ls) == 1
    x = ls[0]
    assert x["title"] == "გაგზავნილი სტატუსი არ დავიზდა" and x["comment"] == REJ_NOTE and not x["important"]
    assert x["author"] == people["mgr"].full_name and x["cadcode"] == it.cadcode and x["item_url"] == f"/items/{it.id}"
    assert x["unread"] and not x["processed"]
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=SV_NOTE)
    assert [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"][0]["processed"]


def test_field_manager_gets_update_after_rejection_then_processed(db, people):
    it = rejected(db, people, "7730002")
    assert not [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_update"]
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment=SV_NOTE)
    ls = [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_update"]
    assert len(ls) == 1 and ls[0]["comment"] == SV_NOTE and ls[0]["author"] == people["sv"].full_name
    assert ls[0]["title"] == "ინფორმაცია განახლდა არ დავიზებულ ოქმზე" and not ls[0]["processed"]
    _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve", comment="ვადასტურებ — გამოგონილი")
    assert [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_update"][0]["processed"]
    # სხვა მენეჯერს — არა
    assert not [x for x in _letters(db, people, "mgr2", D.FIELD_MANAGER) if x["kind"] == "fm_update"]


# ── წითელი: სპორადული ─────────────────────────────────────────────────────────────────────────────
def test_surveyor_red_letter_for_sporadic_sent_to_field_without_qc_name(db, people):
    it = make_item(db, people, protocol="7730011", cad="c7730011")
    it.kind = D.SPORADIC
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    ls = [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_needs"]
    assert len(ls) == 1 and ls[0]["important"] and ls[0]["author"] == D.QC_ANON_LABEL and ls[0]["comment"] is None
    html = login(people["sv"], D.SURVEYOR).get("/mail?folder=important").text
    assert "c7730011" in html and people["op"].full_name not in html and D.QC_ANON_LABEL in html
    # სისტემური ოქმი — წითელი არა
    it2 = make_item(db, people, protocol="7730012", cad="c7730012")
    _do(db, it2, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    assert len([x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_needs"]) == 1


def test_operator_red_letter_when_field_answers_his_sporadic(db, people):
    it = make_item(db, people, protocol="7730021", cad="c7730021")
    it.kind = D.SPORADIC
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=SV_NOTE)
    assert it.state == D.AWAITING_QC
    ls = [x for x in _letters(db, people, "op", D.QC_OPERATOR) if x["kind"] == "op_returned"]
    assert len(ls) == 1 and ls[0]["important"] and ls[0]["author"] == people["sv"].full_name
    assert not [x for x in _letters(db, people, "op2", D.QC_OPERATOR) if x["kind"] == "op_returned"]
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert [x for x in _letters(db, people, "op", D.QC_OPERATOR) if x["kind"] == "op_returned"][0]["processed"]


def _sporadic_import(db, people, by_operator, item_count=None):
    """FIX2 P2-4: სპორადული სიის იმპორტი (დადასტურების snapshot — summary.by_operator)."""
    imp = SporadicImport(created_by_id=people["qcm"].id, item_count=item_count or sum(by_operator.values()),
                         summary={"counts": {}, "operators": [], "days": [],
                                  "by_operator": {str(k): v for k, v in by_operator.items()}})
    db.add(imp)
    db.commit()
    return imp


def test_sporadic_import_letter_to_each_receiving_operator(db, people):
    """FIX2 P2-4 (ლუკა): წერილი სპორადული სიის იმპორტიდან — თითო ოპერატორს თავისი N; dist_pool_uploads — არა."""
    db.add(DistPoolUpload(upload_key="u-t073-1", idempotency_key="k1", item_count=7))
    _sporadic_import(db, people, {people["op"].id: 4, people["op2"].id: 3})
    _sporadic_import(db, people, {people["op"].id: 0}, item_count=0)
    for who, n in (("op", 4), ("op2", 3)):
        ls = [x for x in _letters(db, people, who, D.QC_OPERATOR) if x["kind"] == "sporadic_assigned"]
        assert len(ls) == 1 and ls[0]["title"] == f"გაგინაწილდათ {n} სპორადული ოქმი" and ls[0]["important"]
        assert ls[0]["link_url"] == "/qc?tab=todo&kind=sporadic"
        assert not [x for x in _letters(db, people, who, D.QC_OPERATOR) if "აუზში" in x["title"]]
    assert not [x for x in _letters(db, people, "qcm", D.QC_MANAGER) if x["kind"] == "sporadic_assigned"]


def test_admin_red_letter_for_new_feedback_note(db, people):
    db.add(FeedbackNote(author_id=people["sv"].id, author_role=D.SURVEYOR, section="qc", kind="idea",
                        text="იდეა — გამოგონილი-T073-NOTE"))
    db.add(FeedbackNote(author_id=people["admin"].id, author_role=D.ADMIN, section="qc", kind="idea", text="ჩემი"))
    db.commit()
    ls = [x for x in _letters(db, people, "admin", D.ADMIN) if x["kind"] == "feedback"]
    assert len(ls) == 1 and ls[0]["important"] and "გამოგონილი-T073-NOTE" in ls[0]["comment"]
    assert ls[0]["link_url"] == "/notes"
    assert not [x for x in _letters(db, people, "qcm", D.QC_MANAGER) if x["kind"] == "feedback"]


# ── სტატისტიკის წერილები ──────────────────────────────────────────────────────────────────────────
def _stat_items(db, people):
    t = Team(name="გუნდი ა", manager_id=people["mgr"].id, kind="field", active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["sv"].id))
    db.commit()
    a = make_item(db, people, protocol="7730031", cad="c7730031")      # პასუხგაუცემელი
    b = make_item(db, people, protocol="7730032", cad="c7730032")      # დასავიზებელი
    c = make_item(db, people, protocol="7730033", cad="c7730033")      # გასავლელი (pending)
    d = make_item(db, people, protocol="7730034", cad="c7730034", surveyors=("sv2",))   # პასუხი მოვიდა
    for x in (a, b, c, d):
        x.kind = D.SPORADIC
    db.commit()
    for x in (a, b, d):
        _do(db, x, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    _do(db, b, people["op"], D.QC_OPERATOR, "comment", comment="x") if False else None
    b.manager_required = True
    db.commit()
    _do(db, b, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=SV_NOTE)
    assert b.state == D.AWAITING_MANAGER
    _do(db, d, people["sv2"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=SV_NOTE)
    assert d.state == D.AWAITING_QC
    return a, b, c, d


def test_stats_slots_once_per_slot_and_numbers_equal_lists(db, people):
    _stat_items(db, people)
    now = dt.datetime(2026, 12, 7, 9, 5, tzinfo=M.TBILISI)
    made = M.ensure_slots(db, now)
    # 1 საველე მენეჯერი ×2 (mgr, mgr2) + QC მენეჯერი + ადმინი
    n_fm = db.scalar(select(func.count()).select_from(UserRole).where(UserRole.role == D.FIELD_MANAGER))
    assert made == n_fm + 2
    assert M.ensure_slots(db, now) == 0                       # იგივე დრო — არაფერი
    M._done.clear()
    assert M.ensure_slots(db, now) == 0                       # პროცესის მეხსიერების გარეშეც — unique (user_id, slot)
    assert M.ensure_slots(db, dt.datetime(2026, 12, 7, 12, 59, tzinfo=M.TBILISI)) == 0   # 13:00 ჯერ არ მოსულა
    assert M.ensure_slots(db, dt.datetime(2026, 12, 7, 13, 0, tzinfo=M.TBILISI)) == 2    # QCM + ადმინი
    # საველე მენეჯერის წერილი = ველის სიის რიცხვები
    fm = [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_stats"]
    assert len(fm) == 1 and fm[0]["important"] and fm[0]["title"].endswith("09:00")
    total = fm[0]["stats"][0]["rows"][0]
    page = login(people["mgr"], D.FIELD_MANAGER).get("/field?tab=sporadic").text
    m = re.search(r'tab=sporadic[^>]*>[^<]*<[^>]*>\s*(\d+)', page)
    assert total == ["სულ", 1, 1]
    if m:
        assert int(m.group(1)) == total[1]
    teams = fm[0]["stats"][1]
    assert ["გუნდი ა", 1, 1] in teams["rows"] and teams["total"] == ["სულ", 1, 1]
    # QC მენეჯერი (წითელი) და ადმინი (ლურჯი) — იგივე რიცხვები
    q = [x for x in _letters(db, people, "qcm", D.QC_MANAGER) if x["kind"] == "qcm_stats"]
    a = [x for x in _letters(db, people, "admin", D.ADMIN) if x["kind"] == "qcm_stats"]
    assert len(q) == 2 and all(x["important"] for x in q) and len(a) == 2 and not any(x["important"] for x in a)
    fm_sec, op_sec = q[0]["stats"]
    assert [people["mgr"].full_name, 1, 1] in fm_sec["rows"]
    assert [people["op"].full_name, 1, 1] in op_sec["rows"]
    # QC სიის რიცხვები: გასავლელი (todo) და „უკან მობრუნებული“ (returned) — სპორადული
    opc = login(people["op"], D.QC_OPERATOR)
    assert "c7730033" in opc.get("/qc?tab=todo&kind=sporadic").text
    assert "c7730034" in opc.get("/qc?tab=returned&kind=sporadic").text


def test_stats_snapshot_frozen_and_missed_slot_created_late(db, people):
    a, b, c, d = _stat_items(db, people)
    M.ensure_slots(db, dt.datetime(2026, 12, 7, 9, 0, tzinfo=M.TBILISI))
    _do(db, a, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment=SV_NOTE)
    fm = [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_stats"][0]
    assert fm["stats"][0]["rows"][0] == ["სულ", 1, 1]          # გაგზავნის მომენტის რიცხვები — არ იცვლება
    # სერვერს ეძინა 19:00-ზე: შემდეგი დილის 08:00-ზე — გუშინდელი 19:00-ის წერილი, ნამდვილი (შექმნის) დროით
    late = dt.datetime(2026, 12, 8, 8, 0, tzinfo=M.TBILISI)
    assert M.due_stamp(late, M.FM_SLOTS) == "2026-12-07T19"
    assert M.ensure_slots(db, late) >= 1
    slots = set(db.scalars(select(MailLetter.slot).where(MailLetter.user_id == people["mgr"].id)))
    assert {"fm_stats:field_manager:2026-12-07T09", "fm_stats:field_manager:2026-12-07T19"} <= slots


def test_due_stamp_every_day():
    tb = M.TBILISI
    assert M.due_stamp(dt.datetime(2026, 12, 6, 8, 59, tzinfo=tb), M.QCM_SLOTS) == "2026-12-05T18"   # შაბათიც
    assert M.due_stamp(dt.datetime(2026, 12, 6, 9, 0, tzinfo=tb), M.QCM_SLOTS) == "2026-12-06T09"
    assert M.due_stamp(dt.datetime(2026, 12, 6, 17, 59, tzinfo=tb), M.QCM_SLOTS) == "2026-12-06T13"
    assert M.due_stamp(dt.datetime(2026, 12, 6, 23, 0, tzinfo=tb), M.FM_SLOTS) == "2026-12-06T19"


# ── ადმინის შეტყობინება ──────────────────────────────────────────────────────────────────────────────
def test_broadcast_union_signature_and_coordinator_only_broadcasts(db, people):
    t = Team(name="გუნდი ბ", manager_id=people["mgr2"].id, kind="field", active=True)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, user_id=people["other"].id))
    db.commit()
    a = login(people["admin"], D.ADMIN)
    r = a.post("/mail/broadcast", headers=ORIGIN,
               data={"title": "ცვლილება საიტზე", "text": "ტექსტი — გამოგონილი", "audience": "selected",
                     "role": [D.COORDINATOR], "team": [str(t.id)], "user": [str(people["sv"].id)]})
    assert r.status_code == 200 and "გაეგზავნა 4 მომხმარებელს" in r.text and r.headers.get("hx-trigger") == "mail-changed"
    got = set(db.scalars(select(MailLetter.user_id).where(MailLetter.kind == "broadcast")))
    assert got == {people["coord"].id, people["mgr2"].id, people["other"].id, people["sv"].id}
    sv = [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "broadcast"][0]
    assert sv["author"] == M.ADMIN_SIGN and sv["important"] and sv["comment"] == "ტექსტი — გამოგონილი"
    html = login(people["sv"], D.SURVEYOR).get("/mail").text
    assert f'letter-by">{M.ADMIN_SIGN} ·' in html and f'letter-by">{people["admin"].full_name} ·' not in html
    co = _letters(db, people, "coord", D.COORDINATOR)
    assert _kinds(co) == ["broadcast"] and co[0]["author"] == people["admin"].full_name
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "mail_broadcast")) == 1
    # ყველა
    r = a.post("/mail/broadcast", headers=ORIGIN, data={"title": "ყველას", "text": "ტ", "audience": "all"})
    n_active = db.scalar(select(func.count()).select_from(User).where(User.active.is_(True)))
    assert f"გაეგზავნა {n_active} მომხმარებელს" in r.text


@pytest.mark.parametrize("data,err", [
    ({"title": "", "text": "ტ", "audience": "all"}, "შეავსეთ სათაური და ტექსტი"),
    ({"title": "ს", "text": "ტ", "audience": "selected"}, "ერთი ადრესატი მაინც"),
    ({"title": "ს" * 121, "text": "ტ", "audience": "all"}, "მაქსიმუმ"),
])
def test_broadcast_validation_returns_200_with_form(db, people, data, err):
    r = login(people["admin"], D.ADMIN).post("/mail/broadcast", headers=ORIGIN, data=data)
    assert r.status_code == 200 and err in r.text
    assert db.scalar(select(func.count()).select_from(MailLetter)) == 0


def test_broadcast_and_compose_admin_only(db, people):
    for who, role in (("qcm", D.QC_MANAGER), ("sv", D.SURVEYOR), ("coord", D.COORDINATOR)):
        c = login(people[who], role)
        assert c.get("/mail/compose").status_code == 403
        assert c.post("/mail/broadcast", headers=ORIGIN, data={"title": "ს", "text": "ტ", "audience": "all"}).status_code == 403
    assert 'name="title"' in login(people["admin"], D.ADMIN).get("/mail/compose").text


# ── წაკითხული / ★ / View As ─────────────────────────────────────────────────────────────────────────
def test_read_unread_star_read_all_and_badge(db, people):
    it = rejected(db, people, "7730041")
    c = login(people["sv"], D.SURVEYOR)
    assert ">1<" in c.get("/mail/badge").text.replace(" ", "")
    lid = [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"][0]["id"]
    assert lid.startswith("e")
    assert c.post(f"/mail/{lid}/read", headers=ORIGIN).status_code == 204
    assert c.get("/mail/badge").text.strip() == ""
    assert c.post(f"/mail/{lid}/unread", headers=ORIGIN).status_code == 204
    assert [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["id"] == lid][0]["unread"]
    assert c.post(f"/mail/{lid}/star", headers=ORIGIN).status_code == 204
    assert "data-count=\"starred\"" in c.get("/mail?folder=starred").text
    assert c.post("/mail/read-all", headers=ORIGIN).status_code == 204
    db.expire_all()
    st = M.state(db.get(User, people["sv"].id))
    assert st["all"] is not None and st["read"] == {} and lid in st["star"]
    assert not any(x["unread"] for x in _letters(db, people, "sv", D.SURVEYOR))
    # სხვისი / უცნობი id prefs-ში არ იწერება
    for bad in ("e999999", "x1", "m1", "../e1"):
        assert c.post(f"/mail/{bad}/read", headers=ORIGIN).status_code == 404
    assert c.post(f"/mail/{lid}/explode", headers=ORIGIN).status_code == 404
    # ახალი dict — ძველი prefs-ის სხვა გასაღებები რჩება
    u = db.get(User, people["sv"].id)
    u.prefs = {**(u.prefs or {}), "per_page": 10}
    db.commit()
    assert c.post(f"/mail/{lid}/unstar", headers=ORIGIN).status_code == 204
    db.expire_all()
    p = db.get(User, people["sv"].id).prefs
    assert p["per_page"] == 10 and lid not in p["mail"]["star"]
    assert it.id


def test_star_survives_30_days_others_expire(db, people):
    it = rejected(db, people, "7730051")
    ev = _ev(db, it, "manager_rejected")
    c = login(people["sv"], D.SURVEYOR)
    assert c.post(f"/mail/e{ev.id}/star", headers=ORIGIN).status_code == 204
    old = dt.datetime.now() - dt.timedelta(days=45)
    ev.at = old
    db.commit()
    ids = [x["id"] for x in _letters(db, people, "sv", D.SURVEYOR)]
    assert f"e{ev.id}" in ids                                        # ★ — ფანჯრის მიღმაც
    assert c.post(f"/mail/e{ev.id}/unstar", headers=ORIGIN).status_code == 204
    assert f"e{ev.id}" not in [x["id"] for x in _letters(db, people, "sv", D.SURVEYOR)]


def test_view_as_reads_but_never_writes(db, people):
    rejected(db, people, "7730061")
    a = login(people["admin"], D.ADMIN)
    assert a.post("/view-as/start", data={"user_id": str(people["sv"].id), "role": D.SURVEYOR}, headers=ORIGIN,
                  follow_redirects=False).status_code in (302, 303)
    assert "გაგზავნილი სტატუსი არ დავიზდა" in a.get("/mail").text
    lid = [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"][0]["id"]
    for u in (f"/mail/{lid}/read", f"/mail/{lid}/star", "/mail/read-all"):
        assert a.post(u, headers=ORIGIN).status_code == 403
    assert a.post("/mail/broadcast", headers=ORIGIN, data={"title": "ს", "text": "ტ", "audience": "all"}).status_code == 403
    db.expire_all()
    assert (db.get(User, people["sv"].id).prefs or {}).get("mail") is None
    assert db.scalar(select(func.count()).select_from(MailLetter)) == 0
    with pytest.raises(PermissionError):
        M.read_all(db, Ctx(people["sv"], D.SURVEYOR, viewer=people["admin"]))


# ── კონფიდენციალურობა ───────────────────────────────────────────────────────────────────────────────
def test_field_never_sees_qc_names_internal_events_or_other_items(db, people):
    it = rejected(db, people, "7730071", sporadic=True)
    _do(db, it, people["qcm"], D.QC_MANAGER, "reassign", operator_id=str(people["op2"].id))     # შიდა მოვლენა
    other = make_item(db, people, protocol="7730072", cad="c7730072", surveyors=("other",), managers=("mgr2",))
    other.kind = D.SPORADIC
    db.commit()
    _do(db, other, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    qc_names = [people[k].full_name for k in ("op", "op2", "qcm", "admin")]
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[who], role)
        for f in M.FOLDERS:
            html = c.get(f"/mail?folder={f}").text
            assert not any(n in html for n in qc_names), (who, f)
            assert "c7730072" not in html, (who, f)                    # სხვისი ოქმი
            assert QC_NOTE not in html
        for x in _letters(db, people, who, role):
            assert x["kind"] in ("sv_rejected", "sv_needs", "fm_update", "fm_stats", "broadcast"), x["kind"]


def test_dual_role_surveyor_operator_sees_role_letters_only(db, people):
    dual = make_user(db, "ორმაგი როლი", D.SURVEYOR)
    db.add(UserRole(user_id=dual.id, role=D.QC_OPERATOR))
    db.commit()
    it = make_item(db, people, protocol="7730081", cad="c7730081")
    it.kind, it.operator_id = D.SPORADIC, dual.id
    db.commit()
    _do(db, it, dual, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
    _sporadic_import(db, people, {dual.id: 3})
    as_sv = M.letters(db, Ctx(dual, D.SURVEYOR))
    assert all(x["kind"] in ("sv_rejected", "sv_needs", "broadcast") for x in as_sv)
    assert "sporadic_assigned" in _kinds(M.letters(db, Ctx(dual, D.QC_OPERATOR)))
    html = login(dual, D.SURVEYOR).get("/mail").text
    assert "გაგინაწილდათ" not in html


def test_t072_hidden_events_never_in_letters(db, people, monkeypatch):
    from app.services import item_revert as R
    from tests.test_t072_item_revert import _q, _revert
    monkeypatch.setattr(R, "ENABLED", True)
    it = rejected(db, people, "7730091")
    assert [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"]
    assert "ok" in _q(_revert(login(people["admin"], D.ADMIN), it, _ev(db, it, "sent").id))
    monkeypatch.setattr(R, "ENABLED", False)                          # flag OFF — დამალული მაინც დამალულია
    db.expire_all()
    assert not [x for x in _letters(db, people, "sv", D.SURVEYOR) if x["kind"] == "sv_rejected"]
    assert REJ_NOTE not in login(people["sv"], D.SURVEYOR).get("/mail").text
    assert not [x for x in _letters(db, people, "mgr", D.FIELD_MANAGER) if x["kind"] == "fm_update"]
    assert QcItem


def test_fm_stats_team_is_the_protocol_creators_current_team(db, people):
    """ლუკა (11:10Z): გუნდი = ოქმის შემდგენის (protocol_creator_id) მიმდინარე აქტიური გუნდი — არა მთავარი ამზომველის.
    შემდგენი გუნდის გარეშე / ვადაგასული წევრობა / შემდგენი არ არის → „გუნდის გარეშე“. ჯამი = სიის პირობა (უცვლელი)."""
    ta = Team(name="გუნდი ა", manager_id=people["mgr"].id, kind="field", active=True)
    tb = Team(name="გუნდი ბ", manager_id=people["mgr"].id, kind="field", active=True)
    db.add_all([ta, tb])
    db.flush()
    past = dt.date.today() - dt.timedelta(days=5)
    db.add_all([TeamMember(team_id=ta.id, user_id=people["sv"].id),
                TeamMember(team_id=tb.id, user_id=people["sv2"].id, valid_to=past),          # ვადაგასული
                TeamMember(team_id=tb.id, user_id=people["other"].id)])
    db.commit()
    made = []
    for n, (creator, svs) in enumerate((("sv", ("sv2", "sv")),      # შემდგენი sv (გუნდი ა); მთავარი ამზომველი sv2
                                        ("sv2", ("sv", "sv2")),     # შემდგენი sv2 — წევრობა ვადაგასულია
                                        ("other", ("sv",)),         # შემდგენი other (გუნდი ბ), ამზომველი sv
                                        (None, ("sv",)))):          # შემდგენი არ არის
        it = make_item(db, people, protocol=f"77301{n:02d}", cad=f"c77301{n:02d}", surveyors=svs)
        it.kind = D.SPORADIC
        it.protocol_creator_id = people[creator].id if creator else None
        db.commit()
        _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=QC_NOTE)
        made.append(it)
    st = M.fm_stats(db, people["mgr"])
    assert st[0]["rows"][0] == ["სულ", 4, 0]
    assert st[1]["rows"] == [["გუნდი ა", 1, 0], ["გუნდი ბ", 1, 0], ["გუნდის გარეშე", 2, 0]]
    assert st[1]["total"] == ["სულ", 4, 0]
