"""Pilot: Excel → ორი სამენეჯერო / ორი QC ოპერატორი → ოქმები პლატფორმაზე. მხოლოდ სინთეტიკური Excel."""
import re

import pytest
from sqlalchemy import func, select

from app import domain as D
from app.models import ImportRun, PersonAlias, QcEvent, QcItem, QcReview, User, UserRole
from app.services.people import name_key
from distributor_fixtures import MANAGERS, OPERATORS, excel_row, make_xlsx
from test_distributor_import import ORIGIN, create_people, login

BASE = "/distribution/import"


@pytest.fixture
def pilot(db):
    return create_people(db)


def upload(c, path):
    with open(path, "rb") as f:
        r = c.post(BASE + "/preview", files={"file": (path.name, f.read(),
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}, headers=ORIGIN)
    assert r.status_code == 200
    m = re.search(r'name="token" value="([0-9a-f]{32})"', r.text)
    return r.text, (m.group(1) if m else None)


def run_import(c, tmp_path, rows):
    html, token = upload(c, make_xlsx(tmp_path, rows))
    assert token, "preview did not offer confirmation"
    r = c.post(BASE + "/confirm", data={"token": token, "final_confirmed": "1"}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code == 303 and "/runs/" in r.headers["location"]
    return html


def four_way_rows():
    """2 ოპერატორი × 2 მენეჯერი; ოქმი 9000001 ორ სხვადასხვა საკადასტროზე."""
    rows = [excel_row(n, operator=OPERATORS[(n - 1) % 2], manager=MANAGERS[((n - 1) // 2) % 2]) for n in range(1, 9)]
    rows.append(excel_row(9, protocol=9_000_001, operator=OPERATORS[1], manager=MANAGERS[1]))
    return rows


def items(db):
    db.expire_all()
    return db.scalars(select(QcItem).order_by(QcItem.protocol_number, QcItem.cadcode)).all()


def test_excel_to_two_managers_two_operators_visible_on_platform(db, pilot, tmp_path):
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, four_way_rows())
    got = items(db)
    assert len(got) == 9
    pairs = {(i.operator_id, i.field_manager_id) for i in got}
    assert pairs == {(pilot[o].id, pilot[m].id) for o in ("op0", "op1") for m in ("mgr0", "mgr1")}
    same_number = [i for i in got if i.protocol_number == "9000001"]
    assert len(same_number) == 2 and len({i.cadcode for i in same_number}) == 2   # number + cadcode
    for i in got:
        assert i.state == D.PENDING
        assert [p.user_id for p in i.people if p.kind == D.P_MANAGER] == [i.field_manager_id]
    mine = {k: [i for i in got if i.operator_id == pilot[k].id] for k in ("op0", "op1")}
    for key, other in (("op0", "op1"), ("op1", "op0")):
        with login(pilot[key], D.QC_OPERATOR) as c:
            assert c.get(f"/items/{mine[key][0].id}").status_code == 200
            assert c.get(f"/items/{mine[other][0].id}").status_code in (403, 404)


def test_reupload_creates_no_duplicates_and_keeps_qc_work(db, pilot, tmp_path):
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, four_way_rows())
    first = items(db)[0]
    db.add(QcReview(item_id=first.id, reviewer_id=pilot["qcm"].id, marks=[], comment="synthetic finding"))
    first.draft_saved_at = first.assigned_at
    db.commit()
    events = db.scalar(select(func.count()).select_from(QcEvent))
    with login(pilot["admin"], D.ADMIN) as c:
        html, token = upload(c, make_xlsx(tmp_path, four_way_rows()))
        if token:
            c.post(BASE + "/confirm", data={"token": token, "final_confirmed": "1"}, headers=ORIGIN)
    assert len(items(db)) == 9
    assert db.scalar(select(func.count()).select_from(QcEvent)) == events
    assert db.scalar(select(QcReview.comment)) == "synthetic finding"
    assert db.get(QcItem, first.id).draft_saved_at is not None
    assert all((r.report or {}).get("created", 0) == 0 for r in db.scalars(select(ImportRun)).all()[1:])


@pytest.mark.parametrize("change,outcome", [
    (dict(manager="უცნობი მენეჯერი"), "unknown_manager"),
    (dict(operator="უცნობი ოპერატორი"), "unknown_operator"),
    (dict(manager=MANAGERS[2]), "out_of_pilot_manager"),
    (dict(operator=OPERATORS[2]), "out_of_pilot_operator"),
    (dict(manager=""), "empty_manager"),
    (dict(protocol="ABC"), "invalid_protocol"),
    (dict(cadcode=""), "invalid_cadcode"),
])
def test_unknown_or_unclear_rows_are_not_assigned(db, pilot, tmp_path, change, outcome):
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, [excel_row(1), excel_row(2, **change)])
    assert [i.protocol_number for i in items(db)] == ["9000001"]
    run = db.scalar(select(ImportRun))
    assert run.report["counts"][outcome] == 1


@pytest.mark.parametrize("kind", ["namesake", "alias"])
def test_ambiguous_person_name_is_not_assigned(db, pilot, tmp_path, kind):
    if kind == "namesake":                              # second active operator with the same name
        db.add(User(full_name=OPERATORS[0], name_key=name_key(OPERATORS[0]), email="twin@example.com",
                    roles=[UserRole(role=D.QC_OPERATOR)]))
    else:                                               # alias of another user equals a manager's name
        db.add(PersonAlias(user_id=pilot["mgr1"].id, alias_key=name_key(MANAGERS[0])))
    db.commit()
    with login(pilot["admin"], D.ADMIN) as c:
        html = run_import(c, tmp_path, [excel_row(1), excel_row(2, operator=OPERATORS[1], manager=MANAGERS[1])])
    assert "რამდენიმე მომხმარებელს ემთხვევა" in html
    assert [i.protocol_number for i in items(db)] == ["9000002"]
    run = db.scalar(select(ImportRun))
    assert run.report["counts"]["unknown_operator" if kind == "namesake" else "unknown_manager"] == 1
