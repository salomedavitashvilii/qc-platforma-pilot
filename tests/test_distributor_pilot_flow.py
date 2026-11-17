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


def add_user(db, name, role, email):
    u = User(full_name=name, name_key=name_key(name), email=email, roles=[UserRole(role=role)])
    db.add(u)
    db.commit()
    return u


def send_defect(c, item, comment="სინთეტიკური ხარვეზი: ხელმოწერა აკლია"):
    return c.post(f"/items/{item.id}/action", headers=ORIGIN, follow_redirects=False,
                  data={"action": "send", "verdict": D.NEGATIVE, "qc_comment": comment,
                        "version": str(item.version), "notify": "on"})


def test_full_chain_excel_operator_defect_to_surveyor(db, pilot, tmp_path):
    """Excel → QC ოპერატორი → ხარვეზი → ამზომველის ანგარიში (და საველე მენეჯერი) — სხვას არ უჩანს."""
    from app.models import EmailMessage
    other_sv = add_user(db, "ამზომველი 02", D.SURVEYOR, "sv2@example.com")
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, four_way_rows())
    item = next(i for i in items(db) if i.protocol_number == "9000001" and i.cadcode == excel_row(1)[1])
    assert (item.operator_id, item.field_manager_id, item.protocol_creator_id) == \
        (pilot["op0"].id, pilot["mgr0"].id, pilot["sv"].id)
    with login(pilot["sv"], D.SURVEYOR) as c:                       # not sent yet → hidden from the field
        assert c.get(f"/items/{item.id}").status_code in (403, 404)
    with login(pilot["op1"], D.QC_OPERATOR) as c:                    # other operator cannot act
        assert c.get(f"/items/{item.id}").status_code in (403, 404)
    with login(pilot["op0"], D.QC_OPERATOR) as c:
        assert send_defect(c, item).status_code == 303
    db.refresh(item)
    assert item.state == D.AWAITING_FIELD and item.first_sent_at is not None
    with login(pilot["sv"], D.SURVEYOR) as c:
        page = c.get(f"/items/{item.id}")
        assert page.status_code == 200 and "ხელმოწერა აკლია" in page.text
        r = c.post(f"/items/{item.id}/action", headers=ORIGIN, follow_redirects=False,
                   data={"action": "field_respond", "response": D.R_CORRECTED, "version": str(item.version)})
        assert r.status_code == 303 and "err=" not in r.headers["location"]
    db.refresh(item)
    assert item.field_response == D.R_CORRECTED and item.field_responder_id == pilot["sv"].id
    for user, role in ((other_sv, D.SURVEYOR), (pilot["mgr1"], D.FIELD_MANAGER), (pilot["op1"], D.QC_OPERATOR)):
        with login(user, role) as c:
            assert c.get(f"/items/{item.id}").status_code in (403, 404)
    with login(pilot["mgr0"], D.FIELD_MANAGER) as c:
        assert c.get(f"/items/{item.id}").status_code == 200
    # არსებული წესი: პირველ გაგზავნაზე წერილი არ იქმნება — ამზომველი ხარვეზს ანგარიშში ხედავს
    # (წერილები მხოლოდ საველე მენეჯერს: დაბრუნება / QC მენეჯერის გადაწყვეტილება / კომენტარი)
    assert db.scalars(select(EmailMessage).where(EmailMessage.item_id == item.id)).all() == []


def test_ambiguous_surveyor_name_is_not_linked(db, pilot, tmp_path):
    twin = add_user(db, excel_row(1)[5], D.SURVEYOR, "twin-sv@example.com")      # same name as the surveyor
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, [excel_row(1)])
    item = items(db)[0]
    assert item.protocol_creator_id is None
    assert [(p.user_id, p.name) for p in item.surveyors] == [(None, excel_row(1)[5])]
    with login(pilot["op0"], D.QC_OPERATOR) as c:
        assert send_defect(c, item).status_code == 303
    for user in (pilot["sv"], twin):
        with login(user, D.SURVEYOR) as c:
            assert c.get(f"/items/{item.id}").status_code in (403, 404)


def test_preview_warns_about_unlinked_surveyors(db, pilot, tmp_path):
    add_user(db, "ამზომველი ტყუპი", D.SURVEYOR, "twin1@example.com")
    add_user(db, "ამზომველი ტყუპი", D.SURVEYOR, "twin2@example.com")
    rows = [excel_row(1),                                              # linked: no warning
            excel_row(2, surveyor="უცნობი ამზომველი"),
            excel_row(3, surveyor="ამზომველი ტყუპი"),
            excel_row(4, surveyor=MANAGERS[0]),                        # a manager, not a surveyor
            excel_row(5, surveyor=""),
            excel_row(6, manager="უცნობი მენეჯერი")]                   # not imported at all
    with login(pilot["admin"], D.ADMIN) as c:
        html, token = upload(c, make_xlsx(tmp_path, rows))
    assert token and 'data-surveyor-issues="4"' in html and 'data-person-issues="1"' in html
    section = html.split('id="imp-sv-h"', 1)[1].split("</section>", 1)[0]
    for text in ("ვერ მოიძებნა", "რამდენიმე მომხმარებელს ემთხვევა", "აქტიური ამზომველი არ არის", "არ არის მითითებული"):
        assert text in section
    assert "9000001" not in section and "9000006" not in section


def test_clean_file_has_no_surveyor_warning(db, pilot, tmp_path):
    with login(pilot["admin"], D.ADMIN) as c:
        html, _ = upload(c, make_xlsx(tmp_path, [excel_row(1), excel_row(2)]))
    assert "data-surveyor-issues" not in html and "data-person-issues" not in html


def test_manual_surveyor_link_delivers_defect_to_that_account_only(db, pilot, tmp_path):
    other_sv = add_user(db, "ამზომველი 02", D.SURVEYOR, "sv2@example.com")
    with login(pilot["admin"], D.ADMIN) as c:
        run_import(c, tmp_path, [excel_row(1, surveyor="უცნობი ამზომველი")])
    item = items(db)[0]
    assert item.protocol_creator_id is None and [p.user_id for p in item.surveyors] == [None]
    base = {"action": "send", "verdict": D.NEGATIVE, "qc_comment": "სინთეტიკური ხარვეზი", "surveyors_present": "1"}
    with login(pilot["op0"], D.QC_OPERATOR) as c:                  # a non-surveyor cannot be linked
        r = c.post(f"/items/{item.id}/action", headers=ORIGIN, follow_redirects=False,
                   data={**base, "surveyors": str(pilot["op1"].id), "version": str(item.version)})
        assert r.status_code == 200 and r.context["err"]               # 2026-11-17: იმავე გვერდზე, form_restore
        db.refresh(item)
        assert item.first_sent_at is None and [p.user_id for p in item.surveyors] == [None]
        r = c.post(f"/items/{item.id}/action", headers=ORIGIN, follow_redirects=False,
                   data={**base, "surveyors": str(pilot["sv"].id), "version": str(item.version)})
        assert r.status_code == 303 and "err=" not in r.headers["location"]
    db.refresh(item)
    assert [p.user_id for p in item.surveyors] == [pilot["sv"].id] and item.state == D.AWAITING_FIELD
    with login(pilot["sv"], D.SURVEYOR) as c:
        assert c.get(f"/items/{item.id}").status_code == 200
        r = c.post(f"/items/{item.id}/action", headers=ORIGIN, follow_redirects=False,
                   data={"action": "field_respond", "response": D.R_CORRECTED, "version": str(item.version)})
        assert "err=" not in r.headers["location"]
    with login(other_sv, D.SURVEYOR) as c:
        assert c.get(f"/items/{item.id}").status_code in (403, 404)
