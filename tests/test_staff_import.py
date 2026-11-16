# -*- coding: utf-8 -*-
"""თანამშრომლების მასობრივი რეგისტრაცია — მხოლოდ დამატება. მხოლოდ გამოგონილი მონაცემით."""
import io

import openpyxl
import pytest
from sqlalchemy import func, select, text

from app import domain as D
from app.models import ItemPerson, QcItem, User, UserRole
from app.services import staff_import as S
from app.services import stats as ST
from conftest import ctx as make_ctx
from conftest import make_user
from app.models import Team, TeamMember

MGR = "ტესტის მენეჯერი"
HEAD = ["სახელი/გვარი", "პირადი #", "პოზიცია", "GMAIL"]
FAKE_PID = "01234567890"                                       # გამოგონილი — არსად არ უნდა გამოჩნდეს


def workbook(extra=None, roster_extra=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = MGR
    ws.append(HEAD)
    ws.append([MGR, FAKE_PID, "მენეჯერი", "mgr@example.com"])
    ws.append(["ახალი ამზომველი", FAKE_PID, "ამგეგმავი", "new.sv@example.com"])
    ws.append(["არსებული ამზომველი", FAKE_PID, "ამგეგმავი", "Old.SV@example.com "])
    ws.append(["უელფოსტო ამზომველი", FAKE_PID, "ამგეგმავი", None])
    ws.append(["ცუდი ელფოსტა", FAKE_PID, "ამგეგმავი", "not-an-email"])
    ws.append(["სხვა მენეჯერი", FAKE_PID, "მენეჯერი", "other@example.com"])          # მენეჯერი, მაგრამ არა ფურცლისა
    for row in extra or ():
        ws.append(row)
    qc = wb.create_sheet("QC ოპერატორები")
    qc.append(HEAD)
    qc.append(["ტესტის ოპერატორი", None, "QC ოპერატორი", "op@example.com"])
    ro = wb.create_sheet("მონაცემები გასათვალისწინებელი")
    ro.append(["სახელი/გვარი", "პირადი #", "პოზიცია", "მენეჯერი"])
    for n, pos in ((MGR, "მენეჯერ/მძღოლი"), ("ახალი ამზომველი", "ამგეგმავი"), ("არსებული ამზომველი", "ამგეგმავი"),
                   ("უელფოსტო ამზომველი", "ამგეგმავი"), ("ცუდი ელფოსტა", "ამგეგმავი"),
                   ("როსტერის ამზომველი", "ამგეგმავი"), ("როსტერის მენეჯერი", "მენეჯერ/მძღოლი")) + tuple(roster_extra):
        ro.append([n, FAKE_PID, pos, MGR])
    ro.sheet_state = "hidden"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def base(db):
    p = {"old": make_user(db, "არსებული ამზომველი", D.SURVEYOR, email="old.sv@example.com"),
         "untouched": make_user(db, "ფაილში არ მყოფი", D.FIELD_MANAGER, D.SURVEYOR, email="keep@example.com"),
         "admin": make_user(db, "ტესტის ადმინი", D.ADMIN, email="admin@example.com")}
    p["untouched"].active = False
    db.commit()
    return p


def tc(sp):
    c = S.team_counts(sp)
    return {"expect_teams": c["create"], "expect_members": c["add"]}


def by_name(sp):
    return {p.name: p for p in sp.people}


def snapshot(db):
    return S._snapshot(db)


def test_dry_run_categories_driver_is_manager_no_email_kept(db, base):
    before = snapshot(db)
    sp = S.plan(db, workbook())
    assert snapshot(db) == before
    p = by_name(sp)
    assert (p[MGR].role, p[MGR].action) == (D.FIELD_MANAGER, "create")                  # „მენეჯერ/მძღოლი“ = მენეჯერი
    assert p["ახალი ამზომველი"].action == "create"
    assert p["არსებული ამზომველი"].action == "exists" and p["არსებული ამზომველი"].user_id == base["old"].id
    assert p["უელფოსტო ამზომველი"].action == "create_no_email"
    # მხოლოდ როსტერში (ფურცელზე ელფოსტით არ არის) და ბაზაში არ არის → ახალი არ იქმნება, ხელით (სალომე, 2026-11-16)
    assert (p["როსტერის ამზომველი"].action, p["როსტერის ამზომველი"].from_roster) == ("review", True)
    assert (p["როსტერის მენეჯერი"].role, p["როსტერის მენეჯერი"].action) == (D.FIELD_MANAGER, "review")
    assert p["ცუდი ელფოსტა"].action == "review" and p["სხვა მენეჯერი"].action == "review"
    assert (p["ტესტის ოპერატორი"].role, p["ტესტის ოპერატორი"].action) == (D.QC_OPERATOR, "create")
    wb = openpyxl.load_workbook(io.BytesIO(S.book(sp)))
    assert wb.sheetnames == ["დაემატება", "ელფოსტის გარეშე", "უკვე არსებობს", "ორაზროვანი", "განსახილველი", "ყველა", "გუნდები"]
    assert all(FAKE_PID not in str(c.value) for ws in wb.worksheets for r in ws.iter_rows() for c in r)
    assert FAKE_PID not in repr(sp)


def test_probable_duplicates_go_to_manual(db, base):
    make_user(db, "იგივე სახელი", D.SURVEYOR, email="first@example.com")
    make_user(db, "მენეჯერი როლით", D.FIELD_MANAGER)
    make_user(db, "მსგავსი სახელიი", D.SURVEYOR)
    db.commit()
    sp = S.plan(db, workbook([["იგივე სახელი", FAKE_PID, "ამგეგმავი", "second@example.com"],
                              ["მენეჯერი როლით", FAKE_PID, "ამგეგმავი", "m@example.com"],
                              ["მსგავსი სახელი", FAKE_PID, "ამგეგმავი", "s@example.com"],
                              ["ახალი ამზომველი", FAKE_PID, "ამგეგმავი", "new.sv@example.com"]]))   # ორჯერ
    p = by_name(sp)
    assert p["იგივე სახელი"].action == "ambiguous"                     # იგივე სახელი, სხვა ელფოსტა
    assert p["მენეჯერი როლით"].action == "ambiguous"                   # სხვა როლი — როლი არ ემატება
    assert p["მსგავსი სახელი"].action == "ambiguous"                   # მსგავსი სახელი
    assert [x.action for x in sp.people if x.name == "ახალი ამზომველი"] == ["create", "exists"]


def _clean(db):
    sp = S.plan(db, workbook())
    return sp, len(sp.by("create")), len(sp.by("create_no_email"))


def test_apply_inserts_only_and_repeat_creates_nothing(db, base):
    before = snapshot(db)
    sp, n, m = _clean(db)
    with pytest.raises(S.StaffImportAborted):                               # გაურკვეველი დარჩა
        S.apply(db, sp, n, m)
    with pytest.raises(S.StaffImportAborted):                               # რიცხვი არ ემთხვევა
        S.apply(db, sp, n + 1, m, leave_unresolved=True, **tc(sp))
    assert snapshot(db) == before
    r = S.apply(db, sp, n, m, leave_unresolved=True, **tc(sp))
    assert r["created"] == n and r["created_no_email"] == m and r["left_unresolved"] == 4    # + როსტერის ორი
    after = snapshot(db)
    assert all(after[i] == v for i, v in before.items())                    # არსებული — ბაიტ-ბაიტ უცვლელი
    assert after[base["untouched"].id][2] is False                           # არააქტიური დარჩა არააქტიური
    assert all(u.personal_id is None for u in db.scalars(select(User)))
    total = db.scalar(select(func.count()).select_from(User))
    again = S.plan(db, workbook())
    assert not again.by("create") and not again.by("create_no_email")
    S.apply(db, again, 0, 0, leave_unresolved=True, **tc(again))
    assert db.scalar(select(func.count()).select_from(User)) == total        # დუბლიკატი არ შეიქმნა


def test_guard_blocks_update_and_delete(db, base):
    sp, n, m = _clean(db)
    orig = S._snapshot
    calls = {"n": 0}

    def sneaky(d):                                                           # ჩაწერისას „შემთხვევითი“ UPDATE
        calls["n"] += 1
        if calls["n"] == 2:
            d.execute(text("UPDATE users SET active = 0 WHERE id = :i"), {"i": base["old"].id})
        return orig(d)
    S._snapshot = sneaky
    try:
        with pytest.raises(S.StaffImportAborted):
            S.apply(db, sp, n, m, leave_unresolved=True, **tc(sp))
    finally:
        S._snapshot = orig
    db.expire_all()
    assert db.get(User, base["old"].id).active is True
    assert db.scalar(select(func.count()).select_from(User).where(User.source == S.SOURCE)) == 0


def test_no_email_user_cannot_log_in_but_counts_and_keeps_history(db, base):
    sp, n, m = _clean(db)
    S.apply(db, sp, n, m, leave_unresolved=True, **tc(sp))
    u = db.scalar(select(User).where(User.name_key == S.name_key("უელფოსტო ამზომველი")))
    assert u.email is None and u.role_set == {D.SURVEYOR}
    # Google-ის შესვლის ზუსტად იგივე ძებნა (routes/google_auth.py) — ცარიელი ელფოსტა ვერავის პოულობს
    for email in ("", "none", "null"):
        assert db.scalar(select(User).where(func.lower(User.email) == email, User.active.is_(True))) is None
    item = QcItem(protocol_number="7300001", cadcode="999.04.01.01.001.001", kind=D.SYSTEMATIC, verdict=D.NEGATIVE,
                  state=D.CLOSED, checked_at=ST.dt.datetime(2026, 11, 2, 12))
    item.people = [ItemPerson(kind=D.P_SURVEYOR, user_id=u.id, position=0, is_primary=True, source="legacy_xlsx")]
    db.add(item)
    db.commit()
    rows = {r["id"]: r for r in ST.by_surveyor(db, make_ctx(base["admin"], D.ADMIN), ST.parse_filters({}))}
    assert rows[u.id]["checked"] == 1 and rows[u.id]["negative"] == 1                 # სტატისტიკაში ჩანს
    # ელფოსტის მოგვიანებით დამატება (ადმინი, იგივე ჩანაწერი) → მეორე თანამშრომელი არ ჩნდება, ისტორია რჩება
    u.email = "later@example.com"
    db.commit()
    again = by_name(S.plan(db, workbook([["უელფოსტო ამზომველი", FAKE_PID, "ამგეგმავი", "later@example.com"]])))
    assert again["უელფოსტო ამზომველი"].action == "exists" and again["უელფოსტო ამზომველი"].user_id == u.id
    assert db.scalar(select(func.count()).select_from(User).where(User.name_key == u.name_key)) == 1
    assert [p.user_id for p in db.get(QcItem, item.id).people] == [u.id]


def test_dry_run_session_is_read_only_at_database_level(db, base):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("imp", Path(__file__).resolve().parents[1] / "scripts" / "import_staff_xlsx.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.read_only(db)
    S.plan(db, workbook())                                                  # კითხვა მუშაობს
    with pytest.raises(Exception):                                          # ჩაწერას ბაზა თავად უარყოფს
        db.execute(text("UPDATE users SET active = 0"))
    db.execute(text("PRAGMA query_only = OFF"))                          # same connection, before rollback
    db.rollback()


def test_managers_keep_their_role(db, base):
    sp, n, m = _clean(db)
    S.apply(db, sp, n, m, leave_unresolved=True, **tc(sp))
    mgr = db.scalar(select(User).where(User.email == "mgr@example.com"))
    assert mgr.role_set == {D.FIELD_MANAGER}                                         # ამზომველის როლი არ ემატება
    assert db.scalar(select(func.count()).select_from(UserRole).where(UserRole.user_id == mgr.id)) == 1


def test_roster_only_people_are_never_created(db, base):
    """Production-ზე უკვე რეგისტრირებული (მხოლოდ როსტერში) → exists; ვერ მოიძებნა → review. არასოდეს create*."""
    known = make_user(db, "როსტერის ამზომველი", D.SURVEYOR, email="already@example.com")
    db.commit()
    p = by_name(S.plan(db, workbook()))
    assert (p["როსტერის ამზომველი"].action, p["როსტერის ამზომველი"].user_id) == ("exists", known.id)
    assert p["როსტერის მენეჯერი"].action == "review"
    assert not [x for x in S.plan(db, workbook()).people if x.from_roster and x.action in S.NEW]


def test_confirmed_email_fix_applies_to_exactly_one_cell(db, base):
    fixed = by_name(S.plan(db, workbook(), email_fixes={"not-an-email": "bad.fixed@example.com"}))
    assert (fixed["ცუდი ელფოსტა"].email, fixed["ცუდი ელფოსტა"].action) == ("bad.fixed@example.com", "create")
    assert fixed["ახალი ამზომველი"].email == "new.sv@example.com"                     # others untouched
    none = S.plan(db, workbook(), email_fixes={"missing@x": "y@example.com"})        # no such cell → error, no write
    assert none.errors and by_name(none)["ცუდი ელფოსტა"].action == "review"
    bad = S.plan(db, workbook(), email_fixes={"not-an-email": "still-bad"})          # new must be valid
    assert bad.errors and by_name(bad)["ცუდი ელფოსტა"].email == "not-an-email"


# ── გუნდები: ფურცლის მფლობელი = მენეჯერი, ფურცლის ამზომველები = წევრები; მხოლოდ დამატება ──────────────────
def test_teams_new_manager_new_team_and_members(db, base):
    sp = S.plan(db, workbook())
    t, = sp.teams
    assert (t.action, t.manager.name) == ("create", MGR)
    assert {x.name for x in t.add} == {"ახალი ამზომველი", "არსებული ამზომველი", "უელფოსტო ამზომველი"}
    assert {x.name for x in t.unresolved} == {"ცუდი ელფოსტა"}                     # review → no link
    assert S.team_counts(sp)["create"] == 1 and S.team_counts(sp)["add"] == 3
    with pytest.raises(S.StaffImportAborted):                                      # team numbers must be given
        S.apply(db, sp, len(sp.by("create")), len(sp.by("create_no_email")), leave_unresolved=True)
    r = S.apply(db, sp, len(sp.by("create")), len(sp.by("create_no_email")), leave_unresolved=True, **tc(sp))
    assert (r["teams_created"], r["members_added"]) == (1, 3)
    team = db.scalar(select(Team).where(Team.name == MGR))
    assert team.kind == "field" and team.active and team.manager.full_name == MGR
    assert {m.user.full_name for m in team.members} == {"ახალი ამზომველი", "არსებული ამზომველი", "უელფოსტო ამზომველი"}
    again = S.plan(db, workbook())                                                 # repeat: nothing new
    assert again.teams[0].action == "exists" and not again.teams[0].add and len(again.teams[0].already) == 3
    S.apply(db, again, 0, 0, leave_unresolved=True, **tc(again))
    assert db.scalar(select(func.count()).select_from(Team)) == 1
    assert db.scalar(select(func.count()).select_from(TeamMember)) == 3


def test_existing_links_are_never_moved_or_changed(db, base):
    mgr = make_user(db, MGR, D.FIELD_MANAGER, email="mgr@example.com")
    other_mgr = make_user(db, "სხვა გუნდის მენეჯერი", D.FIELD_MANAGER)
    db.flush()
    own = Team(name="ძველი სახელი", kind="field", manager_id=mgr.id, active=True)
    foreign = Team(name="სხვა", kind="field", manager_id=other_mgr.id, active=True)
    db.add_all([own, foreign])
    db.flush()
    db.add(TeamMember(team_id=foreign.id, user_id=base["old"].id, valid_from=S.dt.date(2026, 1, 1), source="field_group"))
    db.commit()
    before = S._team_snapshot(db)
    sp = S.plan(db, workbook())
    t, = sp.teams
    assert (t.action, t.team_id) == ("exists", own.id)                            # existing team reused, not renamed
    assert [x.name for x in t.other] == ["არსებული ამზომველი"]                    # in another team → shown, not moved
    S.apply(db, sp, len(sp.by("create")), len(sp.by("create_no_email")), leave_unresolved=True, **tc(sp))
    after = S._team_snapshot(db)
    assert all(after[k] == v for k, v in before.items())                          # nothing existing changed
    assert db.scalar(select(func.count()).select_from(Team)) == 2                  # no duplicate team
    assert {m.user.full_name for m in db.get(Team, own.id).members} == {"ახალი ამზომველი", "უელფოსტო ამზომველი"}


def test_skipped_team_gets_nothing(db, base):
    sp = S.plan(db, workbook(), skip_teams=[MGR])
    assert [t.action for t in sp.teams] == ["skip"] and S.team_counts(sp)["add"] == 0
    S.apply(db, sp, len(sp.by("create")), len(sp.by("create_no_email")), leave_unresolved=True, **tc(sp))
    assert db.scalar(select(func.count()).select_from(Team)) == 0
