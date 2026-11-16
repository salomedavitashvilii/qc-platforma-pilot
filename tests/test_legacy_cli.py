# -*- coding: utf-8 -*-
"""ისტორიული იმპორტის CLI: read-only Dry Run, ბლოკირებული ჩაწერა, ზუსტი რიცხვი — მხოლოდ გამოგონილი მონაცემით."""
import importlib.util
from pathlib import Path

from sqlalchemy import func, select

from app import domain as D
from app.models import DefectCode, QcItem
from app.services import legacy_review as LR
from conftest import make_user
from test_legacy_review import MGR, OP, SV
from test_legacy_write import book

spec = importlib.util.spec_from_file_location("cli", Path(__file__).resolve().parents[1] / "scripts" / "legacy_import_xlsx.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def setup(db, tmp_path):
    for n, r in ((MGR, D.FIELD_MANAGER), (SV, D.SURVEYOR), (OP, D.QC_OPERATOR)):
        make_user(db, n, r)
    admin = make_user(db, "ტესტის ადმინი", D.ADMIN)
    db.add(DefectCode(code="GEO-01", name="ტესტი", group="ტესტი", severity="Major"))
    db.commit()
    f = tmp_path / "book.xlsx"
    f.write_bytes(book())
    return f, admin


def n_items(db):
    return db.scalar(select(func.count()).select_from(QcItem))


def test_cli_dry_run_is_read_only_and_apply_is_gated(db, tmp_path, monkeypatch, capsys):
    f, admin = setup(db, tmp_path)
    assert cli.main([str(f)]) == 1                                          # გადასაწყვეტია → არა მზად
    assert "pending:" in capsys.readouterr().out and n_items(db) == 0
    res = LR.analyze(db, f.read_bytes(), [MGR])
    for cat in {i["cat"] for i in res["issues"]} - LR.MANUAL_ONLY:
        LR.set_rule(db, admin, cat, next(o for o in LR.CATS[cat][1] if not LR.OPT[o][1]))
    from app.services import legacy_book as LB
    review = tmp_path / "review.xlsx"
    review.write_bytes(LB.build(res, LR.load_decisions(db)))
    assert cli.main([str(f), "--review", str(review)]) == 0
    out = capsys.readouterr().out
    created = int(next(line for line in out.splitlines() if "created:" in line).split(":")[1])
    assert n_items(db) == 0                                                 # Dry Run — არაფერი ჩაიწერა
    # IMPORT_ENABLED=False → ჩაწერა შეუძლებელია, რიცხვიც რომ ემთხვეოდეს
    assert cli.main([str(f), "--review", str(review), "--apply", "--expect-created", str(created)]) == 1
    assert n_items(db) == 0
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    assert cli.main([str(f), "--review", str(review), "--apply", "--expect-created", str(created + 1)]) == 1
    assert n_items(db) == 0                                                 # რიცხვი არ ემთხვევა
    assert cli.main([str(f), "--review", str(review), "--apply", "--expect-created", str(created)]) == 0
    assert n_items(db) == created
    assert cli.main([str(f), "--review", str(review)]) == 1                 # ხელახლა: ყველა უკვე არსებობს → გადასაწყვეტი
    assert n_items(db) == created                                           # დუბლიკატი არ შეიქმნა


def test_phase1_imports_unambiguous_and_defers_the_rest(db, tmp_path, monkeypatch, capsys):
    f, admin = setup(db, tmp_path)
    monkeypatch.setattr(LR, "IMPORT_ENABLED", True)
    res = LR.analyze(db, f.read_bytes(), [MGR])
    unclear = {i["proto"] for i in res["issues"]}                           # წესი არცერთზე — ყველა პრობლემური გადაიდება
    assert cli.main([str(f), "--phase1", "--report", str(tmp_path / "r.xlsx")]) == 0
    out = capsys.readouterr().out
    num = lambda k: int(next(line for line in out.splitlines() if line.strip().startswith(k + ":")).split(":")[1])
    created, deferred = num("created"), num("deferred")
    assert created + deferred == len(res["groups"]) and deferred >= 1 and n_items(db) == 0
    import openpyxl
    wb = openpyxl.load_workbook(tmp_path / "r.xlsx")
    assert {"აქტიური სამუშაო — შედის", "გადადებული — review"} <= set(wb.sheetnames)
    assert cli.main([str(f), "--phase1", "--apply", "--expect-created", str(created)]) == 0
    got = {i.protocol_number for i in db.scalars(select(QcItem))}
    assert len(got) == created and not got & unclear                         # გაურკვეველი არ შევიდა
    capsys.readouterr()
    assert cli.main([str(f), "--phase1"]) == 0                               # განმეორება: უკვე შესული → არსებული
    again = capsys.readouterr().out
    assert int(next(line for line in again.splitlines() if line.strip().startswith("created:")).split(":")[1]) == 0
    assert n_items(db) == created                                            # დუბლიკატი არა
