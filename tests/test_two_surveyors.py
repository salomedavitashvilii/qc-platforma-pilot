"""ოქმის ამზომველები: მაქსიმუმ 3 განსხვავებული (2026-11-25; ადრე 2); ნაგულისხმევად — ოქმის მენეჯერის გუნდი (team_members), „ყველა ამზომველის
ჩვენება“; უკვე შენახული არ იკარგება (2026-11-17). მხოლოდ გამოგონილი მონაცემი."""
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app import scope
from app.main import app
from app.models import ItemPerson, QcItem, Team, TeamMember
from app.workflow import WorkflowError, apply
from conftest import ctx, make_item, make_user


@pytest.fixture
def team(db, people):
    t = Team(name="გუნდი", kind="field", manager_id=people["mgr"].id, active=True)
    t.members = [TeamMember(user_id=people["sv"].id), TeamMember(user_id=people["sv2"].id)]
    db.add(t)
    db.commit()
    return t


def _ids(db, item):
    db.expire_all()
    it = db.get(QcItem, item.id)
    return [p.user_id for p in sorted(it.surveyors, key=lambda p: p.position)]


def _save(db, people, item, ids):
    apply(db, item, people["op"], D.QC_OPERATOR, "save_review",
          {"version": item.version, "verdict": D.NEGATIVE, "qc_comment": "x", "surveyors": [str(i) for i in ids]})
    db.commit()


def test_one_and_two_surveyors_saved_and_reopened(db, people):
    it = make_item(db, people, surveyors=("sv",))
    _save(db, people, it, [people["sv"].id])
    assert _ids(db, it) == [people["sv"].id]
    _save(db, people, it, [people["sv"].id, people["other"].id])            # სხვა გუნდის — დასაშვებია
    assert _ids(db, it) == [people["sv"].id, people["other"].id]
    p = {x.user_id: x for x in db.get(QcItem, it.id).surveyors}
    assert p[people["sv"].id].is_primary and not p[people["other"].id].is_primary


def test_duplicate_is_stored_once(db, people):
    it = make_item(db, people, surveyors=("sv",))
    _save(db, people, it, [people["sv"].id, people["sv2"].id, people["sv2"].id, people["sv"].id])
    assert _ids(db, it) == [people["sv"].id, people["sv2"].id]


def test_three_surveyors_saved_and_reopened(db, people):
    it = make_item(db, people, surveyors=("sv",))
    ids = [people["sv"].id, people["sv2"].id, people["other"].id]
    _save(db, people, it, ids)
    assert _ids(db, it) == ids
    it = db.get(QcItem, it.id)
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()
    it = db.get(QcItem, it.id)
    apply(db, it, people["op"], D.QC_OPERATOR, "edit", {"version": it.version, "qc_comment": "y",
                                                         "surveyors": [str(i) for i in ids]})
    db.commit()
    assert _ids(db, it) == ids                                               # ხელახლა შენახვა — უცვლელი
    p = {x.user_id: x for x in db.get(QcItem, it.id).surveyors}
    assert p[ids[0]].is_primary and not p[ids[1]].is_primary and not p[ids[2]].is_primary


def test_fourth_surveyor_rejected_server_side(db, people):
    fourth = make_user(db, "ამზომველი H", D.SURVEYOR)
    db.commit()
    it = make_item(db, people, surveyors=("sv", "sv2", "other"))
    ids = [people["sv"].id, people["sv2"].id, people["other"].id]
    for action, extra in (("save_review", {"verdict": D.NEGATIVE}), ("send", {"verdict": D.NEGATIVE}),
                          ("edit", {})):
        it = db.get(QcItem, it.id)
        if action == "edit":                                                 # რედაქტირება — გაგზავნის შემდეგ
            apply(db, it, people["op"], D.QC_OPERATOR, "send",
                  {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
            db.commit()
            it = db.get(QcItem, it.id)
        with pytest.raises(WorkflowError, match="მაქსიმუმ 3"):
            apply(db, it, people["op"], D.QC_OPERATOR, action,
                  {"version": it.version, "qc_comment": "x", **extra,
                   "surveyors": [str(i) for i in ids + [fourth.id]]})
        db.rollback()
        assert _ids(db, it) == ids


def test_existing_four_kept_when_untouched(db, people):
    """უკვე შენახული (მაგ. ისტორიული) 4 ამზომველი — შენახვისას არ იკარგება; ახლის დამატება — არა."""
    fourth = make_user(db, "ამზომველი H", D.SURVEYOR)
    db.commit()
    it = make_item(db, people, surveyors=("sv", "sv2", "other"))
    it.people.append(ItemPerson(kind=D.P_SURVEYOR, user_id=fourth.id, position=3, is_primary=False, source="import"))
    db.commit()
    ids = [people["sv"].id, people["sv2"].id, people["other"].id, fourth.id]
    _save(db, people, it, ids)
    assert _ids(db, it) == ids
    _save(db, people, it, ids[:3])                                           # შემცირება — დასაშვებია
    assert _ids(db, it) == ids[:3]


def test_inactive_or_non_surveyor_rejected(db, people):
    it = make_item(db, people, surveyors=("sv",))
    with pytest.raises(WorkflowError):
        _save(db, people, it, [people["sv"].id, people["coord"].id])
    db.rollback()
    gone = make_user(db, "გასული ამზომველი", D.SURVEYOR)
    gone.active = False
    db.commit()
    it = db.get(QcItem, it.id)
    with pytest.raises(WorkflowError):
        _save(db, people, it, [people["sv"].id, gone.id])


def test_both_surveyors_see_the_sent_item(db, people):
    it = make_item(db, people, surveyors=("sv",))
    _save(db, people, it, [people["sv"].id, people["other"].id])
    it = db.get(QcItem, it.id)
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()
    for who in ("sv", "other"):
        assert it.id in set(db.scalars(scope.items_query(ctx(people[who], D.SURVEYOR)).with_only_columns(QcItem.id)))
    assert it.id not in set(db.scalars(scope.items_query(ctx(people["sv2"], D.SURVEYOR)).with_only_columns(QcItem.id)))


def test_all_three_surveyors_see_and_can_respond(db, people):
    """სამივე ამზომველი ხედავს გაგზავნილ ოქმს და პასუხის მოქმედება აქვს (არსებული წესი, 1–2-ის მსგავსად)."""
    from app.workflow import available_actions
    it = make_item(db, people, surveyors=("sv",))
    _save(db, people, it, [people["sv"].id, people["sv2"].id, people["other"].id])
    it = db.get(QcItem, it.id)
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE, "qc_comment": "x"})
    db.commit()
    for who in ("sv", "sv2", "other"):
        assert it.id in set(db.scalars(scope.items_query(ctx(people[who], D.SURVEYOR)).with_only_columns(QcItem.id)))
        assert "field_respond" in available_actions(db, it, people[who], D.SURVEYOR)


def _page(people, item):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people["op"].id, "role": D.QC_OPERATOR},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    return c.get(f"/items/{item.id}").text


def _opt(html, uid):
    m = re.search(rf'<option value="{uid}"([^>]*)>', html)
    return m.group(1) if m else None


def test_picker_marks_manager_team_and_offers_all(db, people, team):
    it = make_item(db, people, surveyors=("sv",))
    html = _page(people, it)
    assert 'class="form-row sv-picker" data-max="3"' in html
    assert "— მაქსიმუმ 3; ყველა არჩეული ხედავს შემთხვევას და შეუძლია პასუხი." in html
    assert _opt(html, people["sv2"].id) == ' data-team="1"'                 # გუნდის წევრი — ნაგულისხმევ სიაში
    assert _opt(html, people["other"].id) == ""                              # სხვა — მხოლოდ „ყველა“-ით
    assert _opt(html, people["sv"].id) is None                               # უკვე არჩეული — სიაში აღარ არის
    assert re.search(r'<input type="checkbox" class="sv-all"> ყველა ამზომველის ჩვენება', html)
    assert re.search(r'<p class="hint sv-note" hidden>', html)


def test_picker_without_team_shows_message_and_all(db, people):
    it = make_item(db, people, surveyors=("sv",))
    html = _page(people, it)
    assert '<input type="checkbox" class="sv-all" checked> ყველა ამზომველის ჩვენება' in html
    assert '<p class="hint sv-note">' in html                                # შეტყობინება ჩანს
    assert _opt(html, people["other"].id) == ""


def test_picker_open_with_two(db, people, team):
    it = make_item(db, people, surveyors=("sv", "sv2"))
    html = _page(people, it)
    assert not re.search(r'<select name="surveyors" class="sv-select"[^>]* disabled>', html)
    assert '<p class="hint sv-full" hidden>' in html


def test_picker_full_with_three(db, people, team):
    it = make_item(db, people, surveyors=("sv", "sv2", "other"))
    html = _page(people, it)
    assert re.search(r'<select name="surveyors" class="sv-select"[^>]* disabled>', html)
    assert '<p class="hint sv-full">არჩეულია 3 ამზომველი' in html
