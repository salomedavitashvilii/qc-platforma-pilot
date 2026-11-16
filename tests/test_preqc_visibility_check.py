# -*- coding: utf-8 -*-
"""Pre-QC ხილვადობის დიაგნოსტიკა (read-only) — სახელი დადასტურებულია, მაგრამ ამზომველი პილოტის გუნდში არ არის → 0;
დიაგნოსტიკა სწორედ ამ პირობას ასახელებს. მხოლოდ გამოგონილი მონაცემით."""
import importlib.util
from pathlib import Path

from sqlalchemy import func, select

from app import domain as D
from app.models import PreqcNameMapping, User
from conftest import make_user
from test_preqc_name_access import approve, named, payload, send  # noqa: F401 — fixture

spec = importlib.util.spec_from_file_location("diag", Path(__file__).resolve().parents[1] / "scripts" / "preqc_visibility_check.py")
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)


def test_outside_pilot_team_is_the_reported_blocker(db, named, capsys):
    p = named
    outsider = make_user(db, "გუნდის გარეშე ამზომველი", D.SURVEYOR)
    db.commit()
    p["outsider"] = outsider
    send(p, payload("7900001", names=[outsider.full_name]))
    send(p, payload("7900002", names=[p["sv"].full_name]))
    approve(p, "outsider")
    approve(p, "sv")
    users_before = db.scalar(select(func.count()).select_from(User))
    out = diag.run(db, outsider.id, D.SURVEYOR)
    assert out["approved_mappings_still_valid"] == 1 and out["validations_with_his_name"] == 1
    assert out["member_of_pilot_team_today"] is False and out["visible_validations_now"] == 0
    assert diag.main(["--user-id", str(outsider.id)]) == 0
    assert "პირველი დაბლოკილი პირობა: member_of_pilot_team_today" in capsys.readouterr().out
    ok = diag.run(db, p["sv"].id, D.SURVEYOR)                               # პილოტის გუნდში — ხედავს
    assert ok["member_of_pilot_team_today"] is True and ok["visible_validations_now"] == 1
    assert db.scalar(select(func.count()).select_from(User)) == users_before  # არაფერი ჩაწერილა
    assert db.scalar(select(func.count()).select_from(PreqcNameMapping)) == 2
