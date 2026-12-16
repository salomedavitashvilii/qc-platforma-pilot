"""The three mask gaps found on 2026-12-16 and scripts/mask_f2_notes.py. Invented numbers only."""
import copy
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import config
from app.models import AuditLog, PreqcApiToken, PreqcF2Note, PreqcValidation
from app.services import preqc_f2 as F2
from app.services import preqc_text as T

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("mask_f2_notes", ROOT / "scripts/mask_f2_notes.py")
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)
PID, N = "00000000019", "\u00a0"


@pytest.mark.parametrize("raw, masked", [
    # 1. no-break / thin spaces
    (f"პ/ნ 000{N}0000{N}0027, ნახაზი", f"პ/ნ {T.PID_MASK}, ნახაზი"),
    (f"მესაკუთრე 000{N}000 000\u202f27", f"მესაკუთრე {T.PID_MASK}"),
    (f"ტელ 599{N}00{N}00{N}01", f"ტელ {T.PHONE_MASK}"),
    (f"დარეკეთ +995{N}599{N}000{N}001", f"დარეკეთ {T.PHONE_MASK}"),
    # 2. one number on two lines, after a personal label
    ("პ/ნ 000000\n00019, ნახაზი", f"პ/ნ {T.PID_MASK}, ნახაზი"),
    ("პირადი ნომერი: 000 000 \r\n 00019\nოქმი 9100001", f"პირადი ნომერი: {T.PID_MASK}\nოქმი 9100001"),
    ("საიდენტიფიკაციო ნომერი 000000\n00019", f"საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
    # QA PR #63: hyphenated at the end of the line
    ("პ/ნ 000000-\n00019, ნახაზი", f"პ/ნ {T.PID_MASK}, ნახაზი"),
    ("პირადი ნომერი 000000 - \r\n 00019", f"პირადი ნომერი {T.PID_MASK}"),
    ("პირადი ნომერი 000000\u00ad\n00019", f"პირადი ნომერი {T.PID_MASK}"),
    ("საიდენტიფიკაციო ნომერი 000000-\n00019", f"საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
    # 3. an identification label does not protect an 11-digit number
    (f"მოქალაქე, საიდენტიფიკაციო ნომერი {PID}", f"მოქალაქე, საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
    (f"პირადი საიდენტიფიკაციო ნომერი {PID}", f"პირადი საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
    (f"ს/კ {PID}", f"ს/კ {T.PID_MASK}"),
    (f"ს/კ {PID} 12 მაისი", f"ს/კ {T.PID_MASK} 12 მაისი"),
    ("საიდენტიფიკაციო ნომერი 000 000 000 19", f"საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
    (f"საქმე, საიდენტიფიკაციო ნომერი {PID}", f"საქმე, საიდენტიფიკაციო ნომერი {T.PID_MASK}"),
])
def test_gaps_are_masked_and_the_rest_stays(raw, masked):
    assert T.mask(raw) == masked and T.mask(masked) == masked


@pytest.mark.parametrize("kept", [
    "ს/კ 512345678", "საიდენტიფიკაციო კოდი: 505123456", f"ს/კ{N}512345678",
    "საიდენტიფიკაციო კოდი 505123456\n12 მაისი",                                   # 9 + 2 digits: a company code and a date
    # QA PR #63: the same on one line, with any spacing, and hyphenated
    "ს/კ 505123456 12 მაისი", "ს/კ 505 123 456 12 მაისი", f"ს/კ 205123456{N}12 მაისს", "საიდენტიფიკაციო კოდი: 205123456 12 მაისი",
    "ს/კ 505123456-12", "ს/კ 505 123 456\n12 მაისი", "ს/კ 505123456 -\n12 მაისი", "ს/კ 505123456 12\nმაისი",
    "ოქმი 9100001 -\n2026 წელი", "განცხადება 882512-\n34567", "9100001-\n2026",
    "განცხადების საიდენტიფიკაციო ნომერი 88251234567", "ოქმის ნომერი 51234567890", f"საქმე №{N}12345678901",
    "განცხადება 882512\n34567", "ოქმი 9100001\n2026 წელი", "პირადი საქმე 9100001\n2026 წელი",
    "9100001\n2026", "ფართობი 123456\n12345 კვ.მ",                               # two numbers without a personal label
    "ნაკვეთი 99.88.77.066.055\n99.88.77.066.056", f"99.88.77.066.055{N}99.88.77.066.055.01.002",
    "16.11.2026\n1234.56 მ²",
])
def test_work_identifiers_cadastral_codes_and_neighbouring_numbers_stay(kept):
    assert T.mask(kept) == kept


def test_a_phone_is_not_joined_with_the_next_line():
    assert T.mask("პირადი ტელ: 599000001\n12 მაისი") == f"პირადი ტელ: {T.PHONE_MASK}\n12 მაისი"


# ── scripts/mask_f2_notes.py ───────────────────────────────────────────────────────────────────────
NOTES = [f"მესაკუთრე პ/ნ {PID}, ნაკვეთი 99.88.77.066.055", f"ა\x00ბ \ud83d ტელ: 599000001, განცხადება 882000000001",
         "ს/კ 000000001, ოქმი №9100002", "შენიშვნა", "ფოსტა synthetic@example.com"]
SECRETS = (PID, "599000001", "synthetic@example.com", "მესაკუთრე")


def doc(vid, t):
    return {"schema_version": "preqc.pilot.f2.v1", "validation_id": vid, "state": "present", "text": t,
            "char_count": len(t), "text_sha256": F2.digest(t)}


def send(db, vid, t):
    return F2.receive(db, doc(vid, t), vid, vid, db.get(PreqcValidation, vid).token_id)


def add(db, n, t):
    vid = "pqv1-" + format(n, "040x")
    p = json.loads((ROOT / "tests/preqc-example.json").read_text(encoding="utf-8"))
    p["validation_id"], p["f2"]["present"] = vid, True
    tok = db.scalar(select(PreqcApiToken.id).where(PreqcApiToken.label == "synthetic-f2-mask"))
    db.add(PreqcValidation(validation_id=vid, token_id=tok, checked_at=dt.datetime(2026, 11, 5, n), payload=p,
                           payload_digest=format(n, "064x")))
    db.commit()
    send(db, vid, t)
    return vid


@pytest.fixture
def notes(db, monkeypatch):
    monkeypatch.setattr(config, "PREQC_F2_SINCE", dt.datetime(2026, 11, 1))
    db.add(PreqcApiToken(label="synthetic-f2-mask", digest="e" * 64))
    db.commit()
    return [add(db, n, t) for n, t in enumerate(NOTES, 1)]


def state(db):
    db.expire_all()
    return ({r.validation_id: (r.text_json, r.char_count, r.nul_count, r.surrogate_count, r.text_sha256)
             for r in db.scalars(select(PreqcF2Note))},
            {r.validation_id: (r.token_id, r.state, r.received_at) for r in db.scalars(select(PreqcF2Note))},
            {v.validation_id: (v.payload_digest, copy.deepcopy(v.payload), v.checked_at) for v in db.scalars(select(PreqcValidation))},
            len(db.scalars(select(AuditLog).where(AuditLog.action == S.ACTION)).all()))


def test_default_run_is_read_only_and_prints_no_text(db, notes, capsys):
    before = state(db)
    assert S.main([]) == 0
    out = capsys.readouterr().out
    assert "dry-run" in out and "notes with text: 5" in out and "to change: 3" in out and "human (11-digit number still open): 0" in out
    assert notes[0] in out and not any(s in out for s in SECRETS) and not any(v[4] in out for v in before[0].values())
    assert state(db) == before


def test_apply_masks_consistently_and_once(db, notes, capsys):
    before = state(db)
    assert S.main(["--apply", "--expect", "3", "--expect-left", "0"]) == 0
    after = state(db)
    assert after[1:3] == before[1:3] and after[3] == 1                                   # validations, state, received_at
    for vid, raw in zip(notes, NOTES):
        text_json, chars, nul, surrogates, sha = after[0][vid]
        text = json.loads(text_json)
        assert text == T.mask(raw) and (chars, sha) == (len(text), F2.digest(text))
        assert (nul, surrogates) == before[0][vid][2:4]
        assert send(db, vid, T.mask(raw)) is True                                         # = the Desktop's masked resend
    with pytest.raises(HTTPException) as e:
        send(db, notes[0], NOTES[0])
    assert e.value.status_code == 409                                                     # the raw note never comes back
    log = json.dumps(db.scalar(select(AuditLog.detail).where(AuditLog.action == S.ACTION)), ensure_ascii=False)
    assert not any(s in log + capsys.readouterr().out for s in SECRETS) and not any(v[4] in log for v in before[0].values())
    assert S.main(["--apply", "--expect", "0", "--expect-left", "0"]) == 0 and state(db) == after


@pytest.mark.parametrize("expect,left", [("2", "0"), ("4", "0"), ("3", "1")])
def test_a_different_count_writes_nothing(db, notes, expect, left):
    before = state(db)
    assert S.main(["--apply", "--expect", expect, "--expect-left", left]) == 2 and state(db) == before


def test_apply_needs_both_counts():
    for args in (["--apply"], ["--apply", "--expect", "3"]):
        with pytest.raises(SystemExit):
            S.main(args)


def test_an_unlabelled_broken_number_is_reported_not_guessed(db, notes, capsys):
    vid = add(db, 9, "მესაკუთრე 000000\n00019")
    before = state(db)
    assert S.main(["--apply", "--expect", "3", "--expect-left", "0"]) == 2 and state(db) == before
    assert S.main([]) == 0
    out = capsys.readouterr().out
    assert "still open): 1" in out and vid in out.split("still open)")[1]


def test_failure_rolls_everything_back(db, notes, monkeypatch, capsys):
    db.get(PreqcF2Note, notes[3]).char_count += 1                                         # a damaged row stops the run
    db.commit()
    before = state(db)
    assert S.main(["--apply", "--expect", "3", "--expect-left", "0"]) == 2 and state(db) == before
    db.get(PreqcF2Note, notes[3]).char_count -= 1
    db.commit()
    before, real, calls = state(db), S.plan, []

    def second_check_fails(d, lock=False):
        calls.append(1)
        p = real(d, lock)
        return p if len(calls) == 1 else {**p, "notes": -1}
    monkeypatch.setattr(S, "plan", second_check_fails)
    assert S.main(["--apply", "--expect", "3", "--expect-left", "0"]) == 2 and state(db) == before
    assert not any(s in capsys.readouterr().out for s in SECRETS)


def test_script_keeps_company_code_and_date_and_masks_a_hyphenated_number(db, notes, capsys):
    """QA PR #63, both cases through the script: the code with its date is neither changed nor reported."""
    company, broken = "ს/კ 505123456 12 მაისი, ს/კ 505 123 456 12 მაისი", "პ/ნ 000000-\n00019, ოქმი 9100001"
    a, b, c = add(db, 11, company), add(db, 12, broken), add(db, 13, "მესაკუთრე 000000-\n00019")
    before = state(db)
    assert S.main([]) == 0
    out = capsys.readouterr().out
    assert "to change: 4" in out and b in out.split("still open)")[0] and a not in out
    assert "still open): 1" in out and c in out.split("still open)")[1]                    # unlabelled: a human decides
    assert S.main(["--apply", "--expect", "4", "--expect-left", "1"]) == 0
    after = state(db)
    assert after[0][a] == before[0][a] and after[0][c] == before[0][c]
    assert json.loads(after[0][b][0]) == f"პ/ნ {T.PID_MASK}, ოქმი 9100001"
