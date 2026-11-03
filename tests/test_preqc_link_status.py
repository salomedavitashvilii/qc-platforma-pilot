"""Pre-QC (Admin): კავშირის ზუსტი მიზეზი წაკითხვისას, ქულისა და ბლოკირების ახსნა, GIS, F2.
მხოლოდ სინთეტიკური მონაცემი. გვერდის გახსნა ბაზაში არაფერს წერს."""
import copy

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import ItemPerson, PreqcValidation, QcEvent, QcItem
from app.services.preqc_ingest import LINK_AMBIGUOUS, LINK_NONE, LINK_UNIQUE, link_status, link_statuses
from conftest import make_item
from test_preqc_access import login
from test_preqc_ui_marks import UNLINKED_MARK, payload, receive_all, validator_rows


def add_case(db, people, protocol, cad, count=None):
    item = make_item(db, people, protocol=protocol, cad=cad)
    if count is not None:
        db.add(QcEvent(item_id=item.id, actor_id=people["admin"].id, action="assigned", to_state=D.PENDING,
                       data={"source": D.IMPORT_SOURCE_DISTRIBUTOR, "protocol_count": count}))
        db.commit()
    return item


def detail(people, vid):
    with login(people["admin"], D.ADMIN) as c:
        r = c.get("/preqc/received/" + vid)
    assert r.status_code == 200
    return r.text


def test_link_statuses_three_kinds(db, people):
    one = add_case(db, people, "7400001", "synthetic-a")
    add_case(db, people, "7400002", "synthetic-b")
    add_case(db, people, "7400002", "synthetic-c")
    st = link_statuses(db, ["7400001", "7400002", "7400003"])
    assert st["7400001"] == {"kind": LINK_UNIQUE, "count": 1, "item_id": one.id}
    assert st["7400002"]["kind"] == LINK_AMBIGUOUS and st["7400002"]["count"] == 2 and st["7400002"]["item_id"] is None
    assert st["7400003"] == {"kind": LINK_NONE, "count": 0, "item_id": None}


def test_range_hint_for_multi_protocol_excel_row(db, people):
    first = add_case(db, people, "7500010", "synthetic-range", count=3)       # covers 7500010..7500012
    assert link_status(db, "7500011")["range_items"] == [first.id]
    assert link_status(db, "7500012")["range_items"] == [first.id]
    assert link_status(db, "7500013")["range_items"] == []
    assert link_status(db, "7500010")["kind"] == LINK_UNIQUE                  # the first number is the case itself


def test_case_imported_after_validation_is_no_longer_unlinked(db, people):
    p = payload(1, "7600001", "fail", 100, True, (2, 2, 1))
    receive_all(db, p)
    assert db.get(PreqcValidation, p["validation_id"]).item_id is None       # arrived before the case
    item = add_case(db, people, "7600001", "synthetic-late")
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    assert UNLINKED_MARK not in rows["7600001"]
    html = detail(people, p["validation_id"])
    assert f'href="/items/{item.id}"' in html and "ხელით დადასტურებული არ არის" in html
    db.expire_all()
    assert db.get(PreqcValidation, p["validation_id"]).item_id is None       # reading never writes a link


def test_ambiguous_and_not_imported_reasons(db, people):
    add_case(db, people, "7700001", "synthetic-x")
    add_case(db, people, "7700001", "synthetic-y")
    amb, missing = payload(1, "7700001", "warn", 82, False, (0, 1, 0)), payload(2, "7700009", "warn", 82, False, (0, 1, 0))
    receive_all(db, amb, missing)
    with login(people["admin"], D.ADMIN) as c:
        _, rows = validator_rows(c.get("/preqc").text)
    assert UNLINKED_MARK in rows["7700001"] and UNLINKED_MARK in rows["7700009"]
    assert "ამ ნომრით 2 შემთხვევაა" in detail(people, amb["validation_id"])
    assert "იმპორტირებული არ არის" in detail(people, missing["validation_id"])


def test_range_hint_shown_but_not_linked(db, people):
    first = add_case(db, people, "7800010", "synthetic-range2", count=2)
    p = payload(1, "7800011", "pass", 95, False, (0, 0, 0))
    receive_all(db, p)
    html = detail(people, p["validation_id"])
    assert "მრავალოქმიანი ხაზის ნაწილია" in html and f'href="/items/{first.id}"' in html
    assert "ავტომატურად არ მიება" in html
    db.expire_all()
    assert db.get(PreqcValidation, p["validation_id"]).item_id is None


def test_score_explanation_and_blocking_rules(db, people):
    p = payload(1, "7900001", "fail", 100, True, (2, 1, 1))
    p["findings"].append({"code": "REPORT_FIELD", "severity": "fail", "critical": True, "advisory": False,
                          "official_code": "PRC-01", "official_title": "სინთეტიკური"})
    p["findings"].append({"code": "PHOTO_TAG", "severity": "fail", "critical": False, "advisory": False,
                          "official_code": None, "official_title": None})          # non-critical FAIL
    receive_all(db, p)
    html = detail(people, p["validation_id"])
    assert "100/100 და FAIL ერთად შესაძლებელია" in html
    rules = html.split("ბლოკირების წესები (კრიტიკული FAIL):", 1)[1].split("</div>", 1)[0]
    assert "<code>DOC-01</code>" in rules and "Validator-ის წესი DOC_001" in rules
    assert "<code>PRC-01</code>" in rules and "Validator-ის წესი REPORT_FIELD" in rules
    assert "PHOTO_TAG" not in rules and "GIS_OVERLAP" not in rules and "GIS_GAP" not in rules
    assert "WARN და UNKNOWN — არა" in html


def test_gis_details_and_f2_wording(db, people):
    p = payload(1, "7900002", "warn", 82, False, (0, 1, 1))
    receive_all(db, p)
    html = detail(people, p["validation_id"])
    assert "ნაწილობრივ შემოწმდა" in html
    assert "გაფრთხილება: <code>GIS_OVERLAP</code>" in html and "ვერ შემოწმდა: <code>GIS_GAP</code>" in html
    assert "F2 შენიშვნა" in html and "შინაარსი და ხარისხი აქ არ ფასდება" in html and "F2 არსებობს" not in html


def test_reading_pages_writes_nothing(db, people):
    add_case(db, people, "7900003", "synthetic-ro")
    p = payload(1, "7900003", "fail", 100, True, (1, 0, 0))
    receive_all(db, p)
    before = (db.scalar(select(func.count()).select_from(PreqcValidation)),
              db.scalar(select(func.count()).select_from(QcItem)),
              db.scalar(select(func.count()).select_from(ItemPerson)))
    with login(people["admin"], D.ADMIN) as c:
        assert c.get("/preqc").status_code == 200
        assert c.get("/preqc/received/" + p["validation_id"]).status_code == 200
    db.expire_all()
    after = (db.scalar(select(func.count()).select_from(PreqcValidation)),
             db.scalar(select(func.count()).select_from(QcItem)),
             db.scalar(select(func.count()).select_from(ItemPerson)))
    assert before == after and db.get(PreqcValidation, p["validation_id"]).payload == p
