# -*- coding: utf-8 -*-
"""Pre-QC: ახალი შედეგი ძველს ანაცვლებს, Admin საბოლოოდ შლის (ერთი ოქმი / ჯგუფი / ყველა), წაშლილი აღარ აღდგება,
რეალური QC კი ბაიტ-ბაიტ უცვლელია (2026-12-16). მხოლოდ გამოგონილი მონაცემი."""
import copy
import datetime as dt
import html
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select

from app import config, domain as D
from app.db import Base
from app.main import app
from app.models import (AuditLog, FeedbackNote, FeedbackNoteContext, PreqcDeletedResult, PreqcDeletion, PreqcF2Note, PreqcMap, PreqcNameMapping,
                        PreqcSurveyorLink, PreqcSurveyorName, PreqcSurveyorRef, PreqcValidation, QcEvent)
from app.services import preqc_delete as X, preqc_review as R
from app.services.preqc_ingest import ENDPOINT, issue_token
from conftest import make_item
from test_preqc_access import login
from test_preqc_review import approve, original, payload
import test_preqc_f2 as F2
import test_preqc_map as MAP

pytestmark = pytest.mark.usefixtures("preqc_case_refs")
BASE = "/admin/preqc-results"
H = {"origin": "http://testserver"}
T0, T1, T2 = "2026-11-16T08:00:00+04:00", "2026-11-16T09:00:00+04:00", "2026-11-16T10:00:00+04:00"
CHILDREN = (PreqcMap, PreqcF2Note, PreqcSurveyorLink, PreqcSurveyorRef, PreqcSurveyorName)
P1, P2, P3 = "6100001", "6100002", "7200003"


def vid(n):
    return "pqv1-" + format(n, "040x")


@pytest.fixture
def token(db):
    return issue_token(db, "synthetic-replace")[1]


@pytest.fixture
def extras(monkeypatch):
    monkeypatch.setattr(config, "PREQC_MAP", True)
    monkeypatch.setattr(config, "PREQC_MAP_SINCE", dt.datetime(2026, 11, 1))
    monkeypatch.setattr(config, "PREQC_F2", True)
    monkeypatch.setattr(config, "PREQC_F2_SINCE", dt.datetime(2026, 11, 1))


def post(token, p):
    with TestClient(app) as c:
        return c.post(ENDPOINT, json=copy.deepcopy(p), headers={"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]})


def check(protocol, n, at=T1, name=None):
    p = payload(protocol, n=n, checked_at=at)
    if name:
        p["protocol"]["surveyor_name"] = name
    return p


def send(token, protocol, n, at=T1, name=None):
    r = post(token, check(protocol, n, at, name))
    assert r.status_code == 201, r.text
    return vid(n)


def parts(token, v):
    """რუკა და F2 ამ შედეგზე → HTTP კოდები."""
    doc, note = MAP.fixture.build(), F2.fixture.build()
    doc["validation_id"] = note["validation_id"] = v
    return (MAP.put(doc, token, url=f"{ENDPOINT}/{v}/map", key=v).status_code, F2.put(note, token, vid=v).status_code)


def stored(db, model=PreqcValidation):
    db.expire_all()
    return sorted(db.scalars(select(model.validation_id)).all())


def old_duplicate(db, source, n, at):
    """2026-12-16-მდე მიღებული ძველი შედეგი იმავე ოქმზე (მაშინ არ იშლებოდა)."""
    row = db.get(PreqcValidation, source)
    p = dict(copy.deepcopy(row.payload), validation_id=vid(n))
    db.add(PreqcValidation(validation_id=vid(n), item_id=row.item_id, token_id=row.token_id, checked_at=at, payload=p,
                           payload_digest=format(n, "064x")))
    db.commit()
    return vid(n)


def qc_snapshot(db):
    """ყველა ცხრილი, გარდა Pre-QC-ისა, აუდიტისა და შენიშვნის ბმულისა — სრული შიგთავსით. გეგმის შესრულების ფონური
    scheduler (plan_shortfall) ტესტის პარალელურად თავის ჩანაწერებს თვითონ წერს — მხოლოდ ისინი გამოირიცხება."""
    db.expire_all()
    out = {}
    for t in Base.metadata.sorted_tables:
        if not t.name.startswith("preqc_") and t.name not in ("audit_log", "feedback_note_context", "plan_shortfalls"):
            out[t.name] = sorted(repr(tuple(r)) for r in db.execute(select(t)))
    out["settings"] = [r for r in out["settings"] if "backfill_started_at" not in r]
    return out


def ask(c, **form):
    r = c.post(BASE + "/confirm", data=form, headers=H, follow_redirects=False)
    tok = re.search(r'name="token" value="([0-9a-f]{64})"', r.text)
    return r, tok and tok.group(1)


def wipe(c, typed="", tok=None, **form):
    if tok is None:
        _, tok = ask(c, **form)
    return c.post(BASE + "/delete", data=dict(form, token=tok, typed=typed), headers=H, follow_redirects=False)


# ── ჩანაცვლება ────────────────────────────────────────────────────────────────
def test_newer_result_replaces_the_older_one_with_everything_it_owned(db, people, item, token, extras):
    a = send(token, item.protocol_number, 1, T1, "გამოგონილი სახელი")
    assert parts(token, a) == (201, 201)
    assert all(stored(db, m) for m in CHILDREN)
    b = send(token, item.protocol_number, 2, T2)
    assert stored(db) == [b]
    for m in CHILDREN:
        assert a not in stored(db, m), m.__name__
    assert db.get(PreqcValidation, b).item_id == item.id
    page = login(people["admin"], D.ADMIN).get(f"/preqc/received/{b}").text
    assert "წინა შემოწმებები" not in page
    assert login(people["admin"], D.ADMIN).get(f"/preqc/received/{a}").status_code == 404


def test_old_duplicates_from_before_are_cleared_by_the_next_result_only(db, people, token):
    a = send(token, P1, 5, T1)
    old = [old_duplicate(db, a, 1, dt.datetime(2026, 11, 10)), old_duplicate(db, a, 2, dt.datetime(2026, 11, 11))]
    other = send(token, P2, 9)
    assert stored(db) == sorted([a, other, *old])                  # სხვა ოქმი მათ არ ეხება
    b = send(token, P1, 6, T2)
    assert stored(db) == sorted([b, other])


def test_older_late_result_is_refused_and_changes_nothing(db, token):
    b = send(token, P1, 2, T2)
    for n, at in ((1, T1), (3, T0)):
        r = post(token, check(P1, n, at))
        assert r.status_code == 409 and r.json()["error"] == X.OLDER
    assert stored(db) == [b]


def test_resend_of_the_stored_result_stays_idempotent_and_protected(db, token):
    p = check(P1, 2, T2)
    assert post(token, p).status_code == 201
    assert post(token, p).json() == {"validation_id": vid(2), "duplicate": True}
    p["result"]["score"] = 7
    r = post(token, p)
    assert r.status_code == 409 and "different data" in r.json()["error"]
    assert stored(db) == [vid(2)]


def test_replaced_result_cannot_return_and_its_parts_are_not_stored(db, token, extras):
    a = send(token, P1, 1, T1)
    b = send(token, P1, 2, T2)
    assert post(token, check(P1, 1, T1)).status_code == 409
    assert parts(token, a) == (404, 404)
    assert stored(db) == [b] and not stored(db, PreqcMap) and not stored(db, PreqcF2Note)


def test_a_failed_save_keeps_the_old_result(db, token, monkeypatch):
    a = send(token, P1, 1, T1)
    real = X.remove

    def broken(s, ids):
        real(s, ids)
        raise RuntimeError("synthetic")
    monkeypatch.setattr(X, "remove", broken)
    with pytest.raises(RuntimeError):
        post(token, check(P1, 2, T2))
    assert stored(db) == [a]


def test_a_date_far_in_the_future_is_refused_so_it_cannot_block_the_protocol(db, token):
    ahead = dt.datetime.now(dt.timezone.utc)
    r = post(token, check(P1, 1, (ahead + dt.timedelta(days=2)).isoformat()))
    assert r.status_code == 422 and stored(db) == []
    send(token, P1, 2, (ahead + dt.timedelta(hours=12)).isoformat())   # დროის სარტყლის შეცდომა — მისაღებია


def test_parallel_results_of_one_protocol_leave_exactly_the_newest(db, token):
    base = dt.datetime(2026, 11, 16, tzinfo=dt.timezone.utc)
    ps = [check(P1, n, (base + dt.timedelta(minutes=n)).isoformat()) for n in range(1, 9)]
    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(lambda p: post(token, p).status_code, ps))
    assert set(codes) <= {201, 409} and codes[-1] == 201
    assert stored(db) == [vid(8)]


# ── წაშლა ─────────────────────────────────────────────────────────────────────
def test_delete_one_protocol_removes_every_stored_check_of_it(db, people, token, extras):
    a = send(token, P1, 5, T1, "გამოგონილი სახელი")
    assert parts(token, a) == (201, 201)
    old_duplicate(db, a, 1, dt.datetime(2026, 11, 10))
    keep = send(token, P2, 9)
    c = login(people["admin"], D.ADMIN)
    assert 'data-preqc-delete' in c.get(f"/preqc/received/{a}").text
    r, tok = ask(c, n=P1)
    assert r.status_code == 200 and P1 in r.text and P2 not in r.text and 'name="typed"' not in r.text
    assert len(stored(db)) == 3                                       # დადასტურების გვერდი არაფერს შლის
    r = wipe(c, tok=tok, n=P1)
    assert r.status_code == 303 and r.headers["location"].startswith(BASE + "?ok=")
    assert stored(db) == [keep]
    assert all(a not in stored(db, m) for m in CHILDREN)
    log = db.scalar(select(AuditLog).where(AuditLog.action == X.AUDIT_ACTION))
    assert log.actor_id == people["admin"].id
    assert log.detail == {"mode": "selected", "protocols": 1, "results": 2, "maps": 1, "f2": 1, "numbers": [P1]}
    assert "გამოგონილი" not in str(log.detail)


def test_delete_a_selected_group_needs_the_exact_phrase(db, people, token):
    for n, number in enumerate((P1, P2, P3), 1):
        send(token, number, n)
    c = login(people["admin"], D.ADMIN)
    for typed in ("", "წაშლა", "წაშლა 3"):
        r = wipe(c, typed=typed, n=[P1, P3])
        assert r.status_code == 422 and "არაფერი წაშლილა" in html.unescape(r.text)
    assert len(stored(db)) == 3
    assert wipe(c, typed="წაშლა 2", n=[P1, P3]).status_code == 303
    assert stored(db) == [vid(2)]


def test_delete_everything_found_by_a_filter_then_everything(db, people, token):
    for n, (number, at) in enumerate(((P1, T1), (P2, "2026-11-20T01:00:00+04:00"), (P3, T1)), 1):
        send(token, number, n, at)
    c = login(people["admin"], D.ADMIN)
    page = c.get(BASE, params={"q": "61"}).text
    assert P1 in page and P2 in page and P3 not in page
    day = c.get(BASE, params={"day_from": "2026-11-20", "day_to": "2026-11-20"}).text     # 01:00 თბილისით = წინა დღე UTC-ით
    assert P2 in day and P1 not in day
    assert wipe(c, mode="filter", q="61", day_to="2026-11-16").status_code == 303
    assert stored(db) == [vid(2), vid(3)]
    r, _ = ask(c, mode="filter")
    assert "ყველა Pre-QC შედეგი?" in r.text
    assert wipe(c, typed="წაშლა 2", mode="filter").status_code == 303
    assert stored(db) == []
    assert [x.detail["mode"] for x in db.scalars(select(AuditLog).where(AuditLog.action == X.AUDIT_ACTION).order_by(AuditLog.id))] == ["filter", "all"]
    assert "Pre-QC შედეგი ვერ მოიძებნა" in c.get(BASE).text


@pytest.mark.parametrize("bad", [{"q": "61x"}, {"q": "%"}, {"day_from": "x"}, {"day_to": "2026-13-01"}])
def test_a_broken_filter_never_means_everything(db, people, token, bad):
    send(token, P1, 1)
    c = login(people["admin"], D.ADMIN)
    assert P1 not in c.get(BASE, params=bad).text
    r, tok = ask(c, mode="filter", **bad)
    assert r.status_code == 303 and tok is None
    good = ask(c, mode="filter")[1]
    assert wipe(c, tok=good, mode="filter", **bad).status_code == 303
    assert stored(db) == [vid(1)]


def test_nothing_is_deleted_when_the_list_changed_after_the_confirmation(db, people, token):
    send(token, P1, 1, T1)
    c = login(people["admin"], D.ADMIN)
    _, tok = ask(c, n=P1)
    b = send(token, P1, 2, T2)                                        # სანამ ადასტურებდა, ახალი შედეგი მოვიდა
    r = wipe(c, tok=tok, n=P1)
    assert r.status_code == 409 and X.CHANGED in html.unescape(r.text) and stored(db) == [b]
    assert db.scalar(select(func.count()).select_from(PreqcDeletion)) == 0
    assert wipe(c, n=P1).status_code == 303 and stored(db) == []
    assert wipe(c, tok=tok, n=P1).status_code == 303 and stored(db) == []          # განმეორება უვნებელია


# ── წაშლილი აღარ აღდგება ──────────────────────────────────────────────────────
def test_deleted_result_does_not_come_back_but_a_new_check_is_accepted(db, people, token, extras):
    a = send(token, P1, 2, T1)
    c = login(people["admin"], D.ADMIN)
    assert wipe(c, n=P1).status_code == 303
    for p in (check(P1, 2, T1), check(P1, 1, T0), check(P1, 3, T2)):                # იგივე, უფრო ძველი, გაუგზავნელი წაშლამდელი
        r = post(token, p)
        assert r.status_code == 409 and r.json()["error"] == X.DELETED
    assert parts(token, a) == (404, 404)
    assert stored(db) == [] and stored(db, PreqcMap) == []
    fresh = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=1)).isoformat()
    assert stored(db) == [] and send(token, P1, 4, fresh) == vid(4)
    assert stored(db) == [vid(4)]
    send(token, P2, 9)                                                # სხვა ოქმს აკრძალვა არ ეხება


def test_second_deletion_moves_the_barrier(db, people, token):
    send(token, P1, 1, T1)
    c = login(people["admin"], D.ADMIN)
    wipe(c, n=P1)
    first = db.get(PreqcDeletion, P1).checked_until
    fresh = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat()   # კომპიუტერის საათი წინ არის
    send(token, P1, 2, fresh)
    assert wipe(c, n=P1).status_code == 303
    assert post(token, check(P1, 2, fresh)).status_code == 409                       # „მომავლის“ წაშლილიც არ ბრუნდება
    db.expire_all()
    assert db.get(PreqcDeletion, P1).checked_until > first
    assert [x.name for x in PreqcDeletion.__table__.columns] == ["protocol_number", "checked_until"]   # შინაარსი არ ინახება


def later(monkeypatch, days):
    """სერვერის საათი `days` დღით წინ."""
    real = X.now_utc
    monkeypatch.setattr(X, "now_utc", lambda: real() + dt.timedelta(days=days))


@pytest.mark.parametrize("group", [False, True])
def test_deleted_result_with_a_future_date_never_returns_when_that_date_comes(db, people, token, monkeypatch, group):
    """QA NO-GO #1: ამ ცვლილებამდე შენახული შედეგი შორეული თარიღით — ზღვარი მას ვერ ფარავს, ID კი ფარავს."""
    day = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).replace(microsecond=0)
    future = check(P1, 1, day.isoformat())
    with monkeypatch.context() as m:
        later(m, 30)                                                  # მიღება მაშინ, როცა თარიღის შემოწმება არ არსებობდა
        assert post(token, future).status_code == 201
    send(token, P2, 9)
    c = login(people["admin"], D.ADMIN)
    assert (wipe(c, typed="წაშლა 2", n=[P1, P2]) if group else wipe(c, n=P1)).status_code == 303
    for days in (0, 29, 30, 31, 400):
        with monkeypatch.context() as m:
            later(m, days)
            r = post(token, future)
            assert r.status_code == 409 and r.json()["error"] == X.DELETED, days
    assert vid(1) not in stored(db)
    with monkeypatch.context() as m:
        later(m, 2)                                                   # ოქმი დაბლოკილი არ რჩება: ნამდვილი ახალი შემოწმება შედის
        send(token, P1, 2, (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)).isoformat())


def test_deleted_id_is_refused_with_any_new_date_content_or_protocol(db, people, token):
    send(token, P1, 1, T1)
    assert wipe(login(people["admin"], D.ADMIN), n=P1).status_code == 303
    fresh = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    for p in (check(P1, 1, fresh), check(P2, 1, fresh)):
        r = post(token, p)
        assert r.status_code == 409 and r.json()["error"] == X.DELETED
    assert stored(db) == [] and stored(db, PreqcDeletedResult) == [vid(1)]
    assert [x.name for x in PreqcDeletedResult.__table__.columns] == ["validation_id"]        # შინაარსი არ ინახება


# ── დადასტურება ძალაშია მხოლოდ უცვლელ მდგომარეობაზე (QA NO-GO #2) ──────────────
def add_map(db, people, token, v):
    doc = MAP.fixture.build()
    doc["validation_id"] = v
    assert MAP.put(doc, token, url=f"{ENDPOINT}/{v}/map", key=v).status_code == 201


def add_f2(db, people, token, v):
    note = F2.fixture.build()
    note["validation_id"] = v
    assert F2.put(note, token, vid=v).status_code == 201


def change_content(db, people, token, v):
    db.get(PreqcValidation, v).payload_digest = "e" * 64


def add_ref(db, people, token, v):
    db.add(PreqcSurveyorRef(validation_id=v, surveyor_ref="hs1-" + "0" * 64))


def change_link(db, people, token, v):
    link = db.get(PreqcSurveyorLink, v)
    link.status, link.surveyor_id = "matched", people["sv"].id


def add_name(db, people, token, v):
    db.add(PreqcSurveyorName(validation_id=v, name_key="სხვა", name="სხვა"))


def add_note_link(db, people, token, v):
    note = FeedbackNote(author_id=people["sv"].id, author_role=D.SURVEYOR, section="preqc", kind="idea", text="სინთეტიკური")
    db.add(note)
    db.flush()
    db.add(FeedbackNoteContext(note_id=note.id, validation_id=v))


@pytest.mark.parametrize("mode", ["selected", "filter"])
@pytest.mark.parametrize("change", [add_map, add_f2, change_content, add_ref, change_link, add_name, add_note_link])
def test_group_confirmation_is_void_after_any_change(db, people, token, extras, change, mode):
    a, b = send(token, P1, 1, T1, "გამოგონილი სახელი"), send(token, P2, 2, T1)
    form = {"n": [P1, P2]} if mode == "selected" else {"mode": "filter", "q": "61"}
    c = login(people["admin"], D.ADMIN)
    _, tok = ask(c, **form)
    assert ask(c, **form)[1] == tok                                   # უცვლელ მდგომარეობაზე სტაბილურია
    change(db, people, token, a)
    db.commit()
    r = wipe(c, typed="წაშლა 2", tok=tok, **form)
    assert r.status_code == 409 and X.CHANGED in html.unescape(r.text)
    assert stored(db) == [a, b] and stored(db, PreqcDeletedResult) == []
    assert db.scalar(select(func.count()).select_from(PreqcDeletion)) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == X.AUDIT_ACTION)) == 0
    new = re.search(r'name="token" value="([0-9a-f]{64})"', r.text).group(1)
    assert new != tok and wipe(c, typed="წაშლა 2", tok=new, **form).status_code == 303 and stored(db) == []


def test_group_confirmation_survives_a_change_in_another_protocol(db, people, token, extras):
    send(token, P1, 1)
    send(token, P2, 2)
    other = send(token, P3, 3)
    c = login(people["admin"], D.ADMIN)
    _, tok = ask(c, n=[P1, P2])
    add_map(db, people, token, other)
    assert wipe(c, typed="წაშლა 2", tok=tok, n=[P1, P2]).status_code == 303 and stored(db) == [other]


# ── რეალური QC და მომხმარებლის ჩანაწერები ─────────────────────────────────────
def test_real_qc_is_untouched_by_replacement_and_deletion(db, people, item, token, extras):
    other = make_item(db, people, protocol=P3, cad="synthetic-other")
    db.execute(insert(QcEvent).values(item_id=item.id, action="comment", comment="სინთეტიკური ხარვეზი", at=dt.datetime(2026, 11, 1)))
    user = people["sv"]
    note = FeedbackNote(author_id=user.id, author_role=D.SURVEYOR, section="preqc", kind="idea", text="სინთეტიკური შენიშვნა")
    db.add(note)
    db.add(PreqcNameMapping(name_key="გამოგონილი", user_id=user.id, approved_by=people["admin"].id))
    db.commit()
    a = send(token, item.protocol_number, 1, T1, "გამოგონილი სახელი")
    send(token, other.protocol_number, 7)
    parts(token, a)
    db.add(FeedbackNoteContext(note_id=note.id, intent="idea", validation_id=a, rules=["GIS_GAP"]))
    db.commit()
    admin = login(people["admin"], D.ADMIN)
    assert approve(admin, a, 0, text=original(db, a, 0)).status_code == 303
    decisions = select(func.count()).select_from(AuditLog).where(AuditLog.action == R.ACTION)
    before, decided = qc_snapshot(db), db.scalar(decisions)
    assert before["qc_items"] and before["qc_events"] and before["feedback_notes"]

    b = send(token, item.protocol_number, 2, T2)
    assert qc_snapshot(db) == before
    assert wipe(admin, typed="წაშლა 2", mode="filter").status_code == 303
    assert stored(db) == [] and b not in stored(db, PreqcSurveyorRef)
    assert qc_snapshot(db) == before
    left = db.get(FeedbackNoteContext, note.id)
    assert left.validation_id is None and left.rules == ["GIS_GAP"] and left.intent == "idea"
    assert db.scalar(select(func.count()).select_from(PreqcNameMapping)) == 1 and db.scalar(decisions) == decided
    for url in ("/preqc", "/admin/preqc-suspicious", "/admin/preqc-names", f"/items/{item.id}", "/notes", "/admin/audit"):
        assert admin.get(url).status_code == 200, url


# ── წვდომა ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,role", [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER),
                                      ("coord", D.COORDINATOR), ("head", D.HEAD_OF_SERVICE)])
def test_only_an_admin_can_open_or_delete(db, people, token, who, role):
    v = send(token, P1, 1)
    tok = ask(login(people["admin"], D.ADMIN), n=P1)[1]
    c = login(people[who], role)
    assert c.get(BASE, follow_redirects=False).status_code == 403
    assert c.post(BASE + "/confirm", data={"n": P1}, headers=H).status_code == 403
    assert c.post(BASE + "/delete", data={"n": P1, "token": tok}, headers=H).status_code == 403
    assert stored(db) == [v]


def test_anonymous_foreign_origin_and_machine_token_cannot_delete(db, people, token):
    v = send(token, P1, 1)
    admin = login(people["admin"], D.ADMIN)
    tok = ask(admin, n=P1)[1]
    form = {"n": P1, "token": tok}
    assert admin.post(BASE + "/delete", data=form, headers={"origin": "https://evil.example.com"}).status_code == 403
    anon = TestClient(app)
    anon.post(BASE + "/delete", data=form, headers=H, follow_redirects=False)
    anon.post(BASE + "/delete", data=form, headers={**H, "Authorization": "Bearer " + token}, follow_redirects=False)
    assert stored(db) == [v]


def test_delete_and_upload_at_the_same_time_leave_no_orphans(db, people, token, extras):
    """პარალელურად: წაშლა, რუკა და F2. შედეგი ან სრულად წაშლილია, ან (დანართმა დაასწრო) სრულად რჩება და წაშლა 409-ია."""
    c = login(people["admin"], D.ADMIN)
    for n in range(1, 6):
        number = str(6200000 + n)
        v = send(token, number, n)
        tok = ask(c, n=number)[1]
        with ThreadPoolExecutor(2) as ex:
            up, gone = ex.submit(parts, token, v), ex.submit(wipe, c, "", tok, n=number)
            codes, code = up.result(), gone.result().status_code
        assert set(codes) <= {201, 404} and code in (303, 409)
        left = [v in stored(db, m) for m in (PreqcValidation, PreqcMap, PreqcF2Note)]
        assert left == ([False] * 3 if code == 303 else [True] * 3), (codes, code)
