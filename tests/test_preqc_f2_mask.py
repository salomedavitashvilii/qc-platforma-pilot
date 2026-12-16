"""The mask gaps found on 2026-12-16, scripts/mask_f2_notes.py and the Desktop → Hosted F2 resend. Invented numbers only."""
import copy
import datetime as dt
import hashlib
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


# QA PR #63: one number broken at any place. Labels × separators × positions 1 … 10
PERSON = ["პ/ნ", "პ.ნ.", "პირადი ნომერი", "პირადი ნომერი:", "პირადი №"]
IDENT = ["საიდენტიფიკაციო ნომერი", "საიდენტიფიკაციო ნომერი:", "საიდენტიფიკაციო №", "მოქალაქის საიდენტიფიკაციო ნომერი -"]
NEAR = {"space": " ", "nbsp": "\u00a0", "thin": "\u202f", "hyphen": "-", "nb-hyphen": "\u2011"}
WIDE = {"spaces": "   ", "tab": "\t", "spaced-hyphen": " - ", "en-dash": "\u2013", "spaced-dash": " \u2014 ", "soft-hyphen": "\u00ad",
        "line": "\n", "crlf": " \r\n  ", "hyphen-line": "-\n", "spaced-hyphen-line": " - \n ", "soft-hyphen-line": "\u00ad\n"}
NUMBERS = [PID, "23456789012", "51234567890"]                     # 0…, a company-like head, a phone-like head


@pytest.mark.parametrize("sep", [*NEAR.values(), *WIDE.values()], ids=[*NEAR, *WIDE])
@pytest.mark.parametrize("label", PERSON + IDENT)
def test_a_labelled_number_is_masked_wherever_it_is_broken(label, sep):
    for number in NUMBERS:
        for i in range(1, 11):
            raw = f"{label} {number[:i]}{sep}{number[i:]}, ოქმი 9100001"
            assert T.mask(raw) == f"{label} {T.PID_MASK}, ოქმი 9100001", (number, i)


@pytest.mark.parametrize("sep", NEAR.values(), ids=NEAR)
@pytest.mark.parametrize("label", ["მესაკუთრე", "ოქმი 9100001, მესაკუთრე", ""])
def test_an_unlabelled_number_on_one_line_is_masked_wherever_it_is_broken(label, sep):
    for number in NUMBERS:
        for i in range(1, 11):
            assert T.mask(f"{label} {number[:i]}{sep}{number[i:]}.") == f"{label} {T.PID_MASK}.", (number, i)


@pytest.mark.parametrize("sep", [*NEAR.values(), *WIDE.values()], ids=[*NEAR, *WIDE])
@pytest.mark.parametrize("label", ["ს/კ", "ს.კ.", "საიდენტიფიკაციო კოდი:"])
def test_after_a_company_label_only_a_possible_company_code_stays(label, sep):
    """9 + 2: a code that starts with 0 does not exist → a broken personal number. Every other break is masked anyway."""
    for i in range(1, 11):
        assert T.mask(f"{label} {PID[:i]}{sep}{PID[i:]}") == f"{label} {T.PID_MASK}", i
        assert (T.mask(f"{label} 23456789012"[:len(label) + 1 + i] + sep + "23456789012"[i:]) == f"{label} {T.PID_MASK}") == (i != 9), i


@pytest.mark.parametrize("sep", ["", " ", "-", "   ", " - ", "\n", "-\n"])
@pytest.mark.parametrize("label", ["ოქმი", "განცხადების ნომერი", "საქმე №", "რეესტრის ნომერი:", "განცხადების საიდენტიფიკაციო ნომერი"])
def test_a_work_number_is_never_masked_wherever_it_is_broken(label, sep):
    for i in range(1, 11):
        raw = f"{label} {PID[:i]}{sep}{PID[i:]}"
        assert T.mask(raw) == raw, i


BESIDE = ["12 მაისი", "12 მაისს", "1 მარტი", "12-მაისის", "31 დეკემბერი", "12/05/2026", "12-05-2026", "12:30", "45 კვ.მ", "45 მ²",
          "12 მეტრი", "12 ჰა", "45 %"]


@pytest.mark.parametrize("sep", [" ", "\u00a0", "\n"], ids=["space", "nbsp", "line"])
@pytest.mark.parametrize("beside", BESIDE)
@pytest.mark.parametrize("code", ["ს/კ 205123456", "საიდენტიფიკაციო კოდი: 505123456", "საიდენტიფიკაციო ნომერი 205123456"])
def test_a_date_time_or_size_next_to_a_code_stays(code, beside, sep):
    raw = f"{code}{sep}{beside}, ნაკვეთი 99.88.77.066.055"
    assert T.mask(raw) == raw


@pytest.mark.parametrize("raw, masked", [
    ("დარეკეთ 599000001 12 მაისი", f"დარეკეთ {T.NUMBER_MASK} 12 მაისი"),                 # the phone alone, the date stays
    ("ტელ 599 000 001 12:30", f"ტელ {T.PHONE_MASK} 12:30"),
    ("პირადი ტელ: 599000001 12 მაისი", f"პირადი ტელ: {T.PHONE_MASK} 12 მაისი"),
    ("ნახაზი 9100001 2026 წელი", "ნახაზი 9100001 2026 წელი"),
    ("საიდენტიფიკაციო ნომერი 9100001 2026 წლის", "საიდენტიფიკაციო ნომერი 9100001 2026 წლის"),
    ("პირადი საქმე 9100001 2026 წელი", "პირადი საქმე 9100001 2026 წელი"),
    ("ფართობი 123456 12345 კვ.მ", "ფართობი 123456 12345 კვ.მ"),
    ("ოთახი 100 12-05-2026, 12-05-2026 100, 2026-05-12 100", "ოთახი 100 12-05-2026, 12-05-2026 100, 2026-05-12 100"),
    # a surname is neither a month nor a unit; 45 is not a day; a personal label always wins
    ("მესაკუთრე 000000000 19 მაისურაძე", f"მესაკუთრე {T.PID_MASK} მაისურაძე"),
    ("საიდენტიფიკაციო ნომერი 000000000 19 მეტრეველი", f"საიდენტიფიკაციო ნომერი {T.PID_MASK} მეტრეველი"),
    ("მესაკუთრე 000000 00019 ლარისა", f"მესაკუთრე {T.PID_MASK} ლარისა"),
    ("საიდენტიფიკაციო ნომერი 000000000 45 მაისი", f"საიდენტიფიკაციო ნომერი {T.PID_MASK} მაისი"),
    ("პ/ნ 000000000 19 მაისს", f"პ/ნ {T.PID_MASK} მაისს"),
    ("პირადი ნომერი \u2013 000000000 \u2013 19", f"პირადი ნომერი \u2013 {T.PID_MASK}"),
    ("საიდენტიფიკაციო ნომერი 000\n000\n00019", "საიდენტიფიკაციო ნომერი 000\n000\n00019"),      # two breaks: the script reports it
])
def test_only_the_personal_value_is_masked_next_to_other_numbers(raw, masked):
    assert T.mask(raw) == masked and T.mask(masked) == masked


def test_mask_is_linear_on_hostile_text():
    import time
    t = time.perf_counter()
    for raw in ("1 " * 60000, "1" + " " * 120000 + "2", "პ/ნ " + "1 - \n" * 20000, "1   " * 30000):
        T.mask(raw)
    assert time.perf_counter() - t < 10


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


def test_script_masks_9_plus_2_and_reports_what_stays_open(db, notes, capsys):
    """QA PR #63: „საიდენტიფიკაციო ნომერი“ + 9 + 2 through the script; the neighbouring date is neither changed nor reported."""
    texts = {"a": "საიდენტიფიკაციო ნომერი 000000000 19, ოქმი 9100001", "b": "საიდენტიფიკაციო ნომერი 000000000\n19",
             "c": "საიდენტიფიკაციო ნომერი 205123456 12 მაისი", "d": "ს/კ 205123456 78", "e": "მესაკუთრე 000000 \u2013 00019"}
    vid = {k: add(db, n, t) for n, (k, t) in enumerate(texts.items(), 11)}
    before = state(db)
    assert S.main([]) == 0
    changed, left = capsys.readouterr().out.split("still open)")
    assert "to change: 5" in changed and vid["a"] in changed and vid["b"] in changed
    assert left.startswith(": 2") and vid["d"] in left and vid["e"] in left and vid["c"] not in changed + left
    assert S.main(["--apply", "--expect", "5", "--expect-left", "2"]) == 0
    after = state(db)
    assert json.loads(after[0][vid["a"]][0]) == f"საიდენტიფიკაციო ნომერი {T.PID_MASK}, ოქმი 9100001"
    assert json.loads(after[0][vid["b"]][0]) == f"საიდენტიფიკაციო ნომერი {T.PID_MASK}"
    assert all(after[0][vid[k]] == before[0][vid[k]] for k in "cde")


# ── Desktop → Hosted: the same mask on both sides ──────────────────────────────────────────────────
def desktop_f2(vid, text, mask):
    """= Desktop receiver_payload.f2(): mask first, then char_count and SHA-256 of the masked text."""
    t = mask(text)
    return {"schema_version": "preqc.pilot.f2.v1", "validation_id": vid, "state": "present", "text": t, "char_count": len(t),
            "text_sha256": hashlib.sha256(t.encode("utf-8", "surrogatepass")).hexdigest()}


@pytest.mark.parametrize("raw", ["პ/ნ 000000\n00019, ოქმი 9100001", "საიდენტიფიკაციო ნომერი 000000000 19", "პ/ნ 000\u00a00000\u00a00019"])
def test_desktop_with_the_same_mask_new_note_and_resend_of_a_masked_old_note(db, notes, raw):
    def put(vid, mask, text=raw):
        return F2.receive(db, desktop_f2(vid, text, mask), vid, vid, db.get(PreqcValidation, vid).token_id)

    def outdated(t):                                              # a Desktop whose mask does not know this form yet
        return t
    old = add(db, 11, raw)                                        # received before the update, open
    assert S.main(["--apply", "--expect", "4", "--expect-left", "0"]) == 0
    stored = state(db)[0][old]
    assert json.loads(stored[0]) == T.mask(raw) != raw
    assert put(old, T.mask) is True                               # updated Desktop: the same note, no 409
    for mask, text in ((outdated, raw), (T.mask, raw + " შეცვლილი"), (T.mask, raw.replace("19", "27") + ".")):
        with pytest.raises(HTTPException) as e:                   # 🔒 different content is never accepted silently
            put(old, mask, text)
        assert e.value.status_code == 409
    assert state(db)[0][old] == stored

    new = add(db, 12, "ღია")
    db.delete(db.get(PreqcF2Note, new))
    db.commit()
    assert put(new, T.mask) is False and put(new, T.mask) is True        # a new note: stored masked, resend = duplicate
    assert json.loads(state(db)[0][new][0]) == T.mask(raw)
