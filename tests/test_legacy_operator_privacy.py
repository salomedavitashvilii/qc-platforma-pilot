# -*- coding: utf-8 -*-
"""🔐 ისტორიული Excel: QC ოპერატორის ვინაობა (ფურცლის სახელი) ამზომველს / საველე მენეჯერს არც HTML-ში, არც API-ში
არ გადაეცემა; QC / ადმინს — უცვლელად; ბაზაში არაფერი იცვლება (2026-11-17). მხოლოდ გამოგონილი მონაცემი."""
import json

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import QcEvent
from app.services import legacy_privacy as P
from test_legacy_e2e import env, visible  # noqa: F401 — fixture
from test_legacy_review import OP


def _client(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    return c


def _with_extra_events(db, item):
    """Excel-ის შენიშვნა (ოპერატორის სახელით) და ისტორიის ხაზი raw-ით — ორივე გზა უნდა დაიხუროს."""
    db.add(QcEvent(item_id=item.id, action="legacy_history", approx=True, comment=f"შენიშვნა: {OP}",
                   data={"import_run": 1, "row": f"{OP}:9", "date_unknown": True, "excel_note": "B", "header": "x"}))
    db.add(QcEvent(item_id=item.id, action="legacy_history", approx=True, comment="ველის პასუხი",
                   data={"import_run": 1, "row": f"{OP}:9", "status": "უარყოფითი", "raw": [OP, "x"]}))
    db.add(QcEvent(item_id=item.id, action="legacy_note", approx=True, comment=f"ისტორიული Excel — {OP}, სტრიქონი 9",
                   data={"import_run": 1, "row": f"{OP}:9"}))
    db.commit()


def test_field_roles_never_receive_the_historical_operator(db, env):  # noqa: F811
    item = env["items"]["1"]                                  # ველზე — ამზომველს და მენეჯერს უჩანს
    _with_extra_events(db, item)
    before = sorted((e.id, e.comment, json.dumps(e.data, sort_keys=True, ensure_ascii=False))
                    for e in db.scalars(select(QcEvent).where(QcEvent.item_id == item.id)))
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert "1" in visible(db, env[who], role)
        c = _client(env[who], role)
        html = c.get(f"/items/{item.id}").text
        api = c.get(f"/api/items/{item.id}")
        assert api.status_code == 200
        body = api.text + json.dumps(api.json(), ensure_ascii=False)
        for out in (html, body):
            assert OP not in out, role                        # სახელი, ფურცელი, row, raw — არსად
            assert "xlsx:" not in out
            assert P.NEUTRAL in out
        assert "ველის პასუხი" in html                         # ველის საკუთარი ისტორიის პასუხი რჩება
    db.expire_all()                                           # 🔐 ბაზაში არაფერი შეცვლილა
    after = sorted((e.id, e.comment, json.dumps(e.data, sort_keys=True, ensure_ascii=False))
                   for e in db.scalars(select(QcEvent).where(QcEvent.item_id == item.id)))
    assert after == before
    assert db.get(type(item), item.id).legacy_source == f"xlsx:{OP}"


def test_qc_and_admin_still_see_the_source(db, env):  # noqa: F811
    item = env["items"]["1"]
    _with_extra_events(db, item)
    for who, role in (("admin", D.ADMIN), ("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR)):
        c = _client(env[who], role)
        html = c.get(f"/items/{item.id}").text
        assert f"xlsx:{OP}" in html, role                     # წყარო: ფურცელი და სტრიქონი
        assert f"ისტორიული Excel — {OP}" in html, role
        hist = c.get(f"/api/items/{item.id}").json()["history"]
        assert any(OP in (h["comment"] or "") for h in hist), role


def test_new_items_untouched_for_field():
    e = type("E", (), {"action": "sent", "data": {"verdict": "negative"}, "comment": "x"})()
    assert P.events_for(D.SURVEYOR, [e]) == [e]               # არაისტორიული მოვლენა — იგივე ობიექტი


def test_operator_name_inside_field_texts_is_masked_for_field_only(db, env):  # noqa: F811
    item = env["items"]["1"]
    item.qc_comment = f"ხარვეზი. {OP}"
    db.add(QcEvent(item_id=item.id, action="legacy_history", approx=True,
                   comment="გავასწორე, ოპერატორმა დაადასტურა",
                   data={"import_run": 1, "row": f"{OP}:7", "status": "უარყოფითი"}))
    db.commit()
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = _client(env[who], role)
        pages = [c.get(f"/items/{item.id}").text, c.get("/field?tab=systematic").text,
                 json.dumps(c.get(f"/api/items/{item.id}").json(), ensure_ascii=False),
                 json.dumps(c.get("/api/items").json(), ensure_ascii=False)]
        for out in pages:
            assert OP not in out and "ოპერატორმა" not in out, (role, [out[max(0, out.find(x) - 80):out.find(x) + 40] for x in (OP, "ოპერატორმა") if x in out])
        assert "ხარვეზი. " + D.QC_ANON_LABEL in pages[0]                  # სამუშაო ტექსტი რჩება
        assert "გავასწორე, " + D.QC_ANON_LABEL + " დაადასტურა" in pages[0]
    db.expire_all()
    assert db.get(type(item), item.id).qc_comment == f"ხარვეზი. {OP}"      # 🔐 ბაზა უცვლელია
    c = _client(env["qcm"], D.QC_MANAGER)
    assert f"ხარვეზი. {OP}" in c.get(f"/items/{item.id}").text                # QC — უცვლელად


def test_masker_georgian_case_endings():
    m = P.masker({"თეკლა ხუნდაძე", "ნიკა ბერიშვილი"})
    assert m("თეკლამ და ხუნდაძის შენიშვნა, ბერიშვილმა ნახა") == \
        f"{D.QC_ANON_LABEL} და {D.QC_ANON_LABEL} შენიშვნა, {D.QC_ANON_LABEL} ნახა"
    assert m("თეკლა ხუნდაძე") == D.QC_ANON_LABEL
    assert m("ნიკანორი და თეკლატი") == "ნიკანორი და თეკლატი"               # სხვა სიტყვა — არა
    assert m(None) is None


def test_field_email_masks_historical_operator(db, env):  # noqa: F811
    from app.services import notify
    item = env["items"]["1"]
    item.qc_comment = f"ხარვეზი. {OP}"
    db.commit()
    msg = notify.queue(db, item, None, env["qcm"], "sent")
    assert msg is not None
    assert OP not in msg.html and OP not in msg.text and D.QC_ANON_LABEL in msg.text
    db.rollback()
