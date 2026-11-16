"""One-time user import from Excel: dry-run by default, roles by the confirmed rule, e-mail match like the Google
login, no change to existing users, idempotent, one transaction with rollback, masked output. Synthetic data only."""
import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app import config, domain as D
from app.models import AuditLog, EmailMessage, User, UserRole
from app.services import user_import as UI
from app.services.people import name_key
from conftest import make_user

MANAGER = "ტესტ მენეჯერი"


def xlsx(path, rows, header=("სახელი გვარი", "მეილი", "როლი")):
    wb = Workbook()
    ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    wb.save(path)
    return str(path)


@pytest.fixture
def files(tmp_path):
    """Two synthetic team files shaped like the real ones: file 1 with a titled role column ('-' for surveyors),
    file 2 with an untitled third column filled only on the manager row."""
    a = xlsx(tmp_path / f"{MANAGER}.xlsx",
             [("ამზომველი ერთი", "one@example.com", "-"), (MANAGER, "Manager.A@Example.com ", "მენეჯერი"),
              ("ამზომველი ორი", "two@example.com", "-")])
    b = xlsx(tmp_path / "მეორე მენეჯერი.xlsx",
             [("ამზომველი სამი", "three@example.com"), ("მეორე მენეჯერი", "manager.b@example.com", "მენეჯერი")],
             header=("სახელი გვარი", "მეილი"))
    return [a, b]


def users(db):
    db.expire_all()
    return db.scalar(select(func.count()).select_from(User))


# ── reading and roles ─────────────────────────────────────────────────────────
def test_roles_follow_the_confirmed_rule(db, files):
    rows, errors = UI.read_files(files)
    assert errors == []
    by_email = {r.email: r.role for r in rows}
    assert by_email == {"one@example.com": D.SURVEYOR, "manager.a@example.com": D.FIELD_MANAGER,
                        "two@example.com": D.SURVEYOR, "three@example.com": D.SURVEYOR,
                        "manager.b@example.com": D.FIELD_MANAGER}
    assert {r.file for r in rows} == {"#1", "#2"} and all("/" not in r.ref and "\\" not in r.ref for r in rows)


def test_email_normalisation_matches_the_google_login():
    assert UI.normalize_email("  Manager.A@Example.COM  ") == "manager.a@example.com"
    assert UI.normalize_email(None) == ""


@pytest.mark.parametrize("rows,message", [
    ([("ამზომველი", "not-an-email", "-"), (MANAGER, "m@example.com", "მენეჯერი")], "ელფოსტა არასწორია"),
    ([("", "x@example.com", "-"), (MANAGER, "m@example.com", "მენეჯერი")], "სახელი ცარიელია"),
    ([("ამზომველი", "x@example.com", "-")], "ზუსტად 1 საველე მენეჯერი, ნაპოვნია 0"),
    ([("სხვა ვინმე", "x@example.com", "მენეჯერი"), (MANAGER, "m@example.com", "მენეჯერი")], "ერთმანეთს არ ემთხვევა"),
    ([(MANAGER, "m@example.com", "-")], "ერთმანეთს არ ემთხვევა"),
    ([("ამზომველი", "x@example.com", "-"), ("ამზომველი", "y@example.com", "-"), (MANAGER, "m@example.com", "მენეჯერი")], "სახელი მეორდება"),
    ([("ა ბ", "x@example.com", "-"), ("გ დ", "X@example.com", "-"), (MANAGER, "m@example.com", "მენეჯერი")], "ელფოსტა მეორდება"),
])
def test_file_errors_block_the_import(tmp_path, rows, message):
    _, errors = UI.read_files([xlsx(tmp_path / f"{MANAGER}.xlsx", rows)])
    assert any(message in e for e in errors), errors


def test_missing_headers_are_an_error(tmp_path):
    _, errors = UI.read_files([xlsx(tmp_path / f"{MANAGER}.xlsx", [(MANAGER, "m@example.com")], header=("A", "B"))])
    assert errors and "სათაურში" in errors[0]


# ── plan against the database (read-only) ────────────────────────────────────
def test_plan_categories(db, files):
    same = make_user(db, "ამზომველი ერთი", D.SURVEYOR, email="ONE@example.com")            # e-mail match (case)
    nameonly = make_user(db, "ამზომველი ორი", D.SURVEYOR)                                  # same name, no e-mail
    other = make_user(db, "ამზომველი სამი", D.SURVEYOR, email="someone.else@example.com")  # same name, other e-mail
    db.commit()
    before = users(db)
    p = UI.plan(db, files)
    assert p.ok and users(db) == before                                                    # planning writes nothing
    assert {r.email for r in p.create} == {"manager.a@example.com", "manager.b@example.com"}
    assert [(r.email, uid) for r, uid, _ in p.existing] == [("one@example.com", same.id)]
    reasons = {r.email: why for r, why in p.conflicts}
    assert "ელფოსტის გარეშე" in reasons["two@example.com"] and "სხვა ელფოსტით" in reasons["three@example.com"]
    assert UI.plan(db, files, attach_email=True).attach == [(next(r for r in p.rows if r.email == "two@example.com"), nameonly.id)]
    assert other.email == "someone.else@example.com"


def test_existing_role_difference_is_reported_not_changed(db, files):
    u = make_user(db, MANAGER, D.SURVEYOR, email="manager.a@example.com")
    db.commit()
    p = UI.plan(db, files)
    note = next(n for r, uid, n in p.existing if uid == u.id)
    assert "სხვა როლი" in note
    UI.apply(db, p, expect_new=len(p.create))
    db.expire_all()
    assert db.get(User, u.id).role_set == {D.SURVEYOR}                                     # untouched


# ── apply: transaction, idempotency, no side effects ──────────────────────────
def test_apply_creates_users_once_and_is_idempotent(db, files):
    before = users(db)
    mails = db.scalar(select(func.count()).select_from(EmailMessage))
    p = UI.plan(db, files)
    assert UI.apply(db, p, expect_new=5) == {"created": 5, "attached": 0}
    assert users(db) == before + 5
    u = db.scalar(select(User).where(User.email == "manager.a@example.com"))
    assert (u.full_name, u.role_set, u.source, u.active, u.is_demo) == (MANAGER, {D.FIELD_MANAGER}, UI.SOURCE, True, False)
    assert u.name_key == name_key(MANAGER)
    logs = db.scalars(select(AuditLog).where(AuditLog.action == "user_imported")).all()
    assert len(logs) == 5 and all("@" not in str(a.detail) for a in logs)                 # no e-mail in the audit
    assert db.scalar(select(func.count()).select_from(EmailMessage)) == mails              # nobody notified
    again = UI.plan(db, files)
    assert again.create == [] and len(again.existing) == 5
    assert UI.apply(db, again, expect_new=0) == {"created": 0, "attached": 0} and users(db) == before + 5


def test_imported_user_is_found_by_the_google_login_rule(db, files):
    UI.apply(db, UI.plan(db, files), expect_new=5)
    claim = " Manager.B@EXAMPLE.com ".strip().lower()                                      # google_auth.py
    u = db.scalar(select(User).where(func.lower(User.email) == claim, User.active.is_(True)))
    assert u is not None and u.role_set == {D.FIELD_MANAGER}


def test_expect_new_must_match(db, files):
    before = users(db)
    with pytest.raises(UI.ImportAborted):
        UI.apply(db, UI.plan(db, files), expect_new=4)
    assert users(db) == before


def test_errors_abort_before_writing(db, tmp_path):
    p = UI.plan(db, [xlsx(tmp_path / f"{MANAGER}.xlsx", [("ამზომველი", "bad", "-"), (MANAGER, "m@example.com", "მენეჯერი")])])
    before = users(db)
    with pytest.raises(UI.ImportAborted):
        UI.apply(db, p, expect_new=len(p.create))
    assert users(db) == before


def test_failure_mid_import_rolls_everything_back(db, files, monkeypatch):
    before = users(db)
    p = UI.plan(db, files)
    calls = {"n": 0}
    real_flush = db.flush

    def flaky_flush(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated database failure")
        return real_flush(*a, **kw)
    monkeypatch.setattr(db, "flush", flaky_flush)
    with pytest.raises(RuntimeError):
        UI.apply(db, p, expect_new=5)
    monkeypatch.setattr(db, "flush", real_flush)
    assert users(db) == before
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "user_imported")) == 0


def test_attach_email_only_when_asked_and_only_email(db, files):
    u = make_user(db, "ამზომველი ორი", D.FIELD_MANAGER)
    db.commit()
    UI.apply(db, UI.plan(db, files), expect_new=4)                                        # without the flag
    db.expire_all()
    assert db.get(User, u.id).email is None
    p = UI.plan(db, files, attach_email=True)
    assert UI.apply(db, p, expect_new=0)["attached"] == 1
    db.expire_all()
    got = db.get(User, u.id)
    assert (got.email, got.role_set, got.full_name) == ("two@example.com", {D.FIELD_MANAGER}, "ამზომველი ორი")


def test_domain_restriction_is_warned(db, files, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_ALLOWED_DOMAIN", "napr.example.gov")
    assert any("Google-ით ვერ შევა" in w for w in UI.plan(db, files).warnings)


# ── output privacy and the CLI ────────────────────────────────────────────────
def test_report_shows_only_masked_names_and_emails(db, files):
    text = "\n".join(UI.summary_lines(UI.plan(db, files)))
    for full in ("one@example.com", "manager.a@example.com", MANAGER, "ამზომველი ერთი"):
        assert full not in text
    assert "o•••@example.com" in text and "ტ. მ." in text


def test_cli_dry_run_writes_nothing_and_apply_needs_the_number(db, files, capsys):
    from importlib import util
    from pathlib import Path
    spec = util.spec_from_file_location("import_users_xlsx", Path(__file__).parents[1] / "scripts/import_users_xlsx.py")
    cli = util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    before = users(db)
    assert cli.main(files) == 0 and users(db) == before
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "ახალი: 5" in out and "manager.a@example.com" not in out
    assert cli.main([*files, "--apply"]) == 2 and users(db) == before
    assert cli.main([*files, "--apply", "--expect-new", "5"]) == 0 and users(db) == before + 5
    assert cli.main([*files, "--apply", "--expect-new", "0"]) == 0 and users(db) == before + 5   # idempotent


def test_cli_never_creates_tables(db, files, monkeypatch):
    """A dry-run against Production must not write anything — not even missing tables (no create_all)."""
    from importlib import util
    from pathlib import Path
    from app.db import Base
    spec = util.spec_from_file_location("import_users_xlsx", Path(__file__).parents[1] / "scripts/import_users_xlsx.py")
    cli = util.module_from_spec(spec)
    spec.loader.exec_module(cli)

    def forbidden(*a, **kw):
        raise AssertionError("create_all must not run in the import tool")
    monkeypatch.setattr(Base.metadata, "create_all", forbidden)
    assert cli.main(files) == 0


# ── QA P2: a database error must not print personal data ─────────────────────
def _cli():
    from importlib import util
    from pathlib import Path
    spec = util.spec_from_file_location("import_users_xlsx", Path(__file__).parents[1] / "scripts/import_users_xlsx.py")
    cli = util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


@pytest.mark.parametrize("when", ["apply", "plan"])
def test_db_error_is_generic_with_rollback_and_nonzero_exit(db, files, monkeypatch, capsys, when):
    """QA repro: an IntegrityError during --apply printed a traceback with the INSERT parameters (name, e-mail)."""
    from sqlalchemy.exc import IntegrityError, OperationalError
    from sqlalchemy.orm import Session
    real_flush = Session.flush

    def failing_flush(self, *a, **kw):
        if when == "apply" and self.new:                                         # a real INSERT is about to run
            raise IntegrityError("INSERT INTO users (full_name, email) VALUES (?, ?)",
                                 (MANAGER, "manager.a@example.com"), Exception("UNIQUE constraint failed: users.email"))
        return real_flush(self, *a, **kw)
    monkeypatch.setattr(Session, "flush", failing_flush)
    if when == "plan":
        from app.services import user_import as svc
        monkeypatch.setattr(svc, "plan", lambda *a, **kw: (_ for _ in ()).throw(
            OperationalError("SELECT * FROM users WHERE email = ?", ("manager.a@example.com",), Exception("connection lost"))))
    before = users(db)
    code = _cli().main([*files, "--apply", "--expect-new", "5"])
    out, err = capsys.readouterr()
    assert code == 3
    assert users(db) == before                                                   # rolled back, nothing written
    for leak in (MANAGER, "manager.a@example.com", "INSERT INTO", "SELECT *", "Traceback", "UNIQUE constraint", "connection lost"):
        assert leak not in out and leak not in err, leak
    assert "ბაზის შეცდომა (" in out and ("IntegrityError" if when == "apply" else "OperationalError") in out
