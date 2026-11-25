"""ისტორია: „შეიცვალა გაგზავნის შემდეგ“ — რა შეიცვალა (სალომე, 2026-11-25). მხოლოდ გამოგონილი მონაცემი."""
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import QcEvent, QcItem
from app.services import edit_changes as EC
from app.workflow import apply
from conftest import make_item


def _sent(db, people, surveyors=("sv", "sv2")):
    it = make_item(db, people, surveyors=surveyors)
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE,
                                                         "qc_comment": "ძველი შენიშვნა"})
    db.commit()
    return db.get(QcItem, it.id)


def _edit(db, people, it, ids, comment):
    apply(db, it, people["op"], D.QC_OPERATOR, "edit", {"version": it.version, "qc_comment": comment,
                                                         "surveyors": [str(i) for i in ids]})
    db.commit()
    return db.scalars(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "edited")
                      .order_by(QcEvent.id.desc())).first()


def _page(people, item, who, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": people[who].id, "role": role},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    return c.get(f"/items/{item.id}").text


def test_one_record_lists_all_changes(db, people):
    it = _sent(db, people)
    ev = _edit(db, people, it, [people["sv"].id, people["sv2"].id, people["other"].id], "ახალი შენიშვნა")
    lines = EC.lines_for(db, ev, field_side=False)
    assert "დაემატა ამზომველი: სხვა ამზომველი" in lines
    assert "შეიცვალა QC კომენტარი: „ძველი შენიშვნა“ → „ახალი შენიშვნა“" in lines
    assert ev.actor_id == people["op"].id and ev.actor_role == D.QC_OPERATOR       # ავტორი / როლი — უცვლელი
    html = _page(people, it, "op", D.QC_OPERATOR)
    assert html.count('class="small tl-diff"') == 1                                   # ერთი ჩანაწერი
    assert "<li>დაემატა ამზომველი: სხვა ამზომველი</li>" in html


def test_removed_and_primary_changed(db, people):
    it = _sent(db, people)
    ev = _edit(db, people, it, [people["sv2"].id], "ძველი შენიშვნა")
    lines = EC.lines_for(db, ev, field_side=False)
    assert lines == ["მოიხსნა ამზომველი: ამზომველი F", "შეიცვალა შემდგენი ამზომველი: ამზომველი F → ამზომველი G"]


def test_field_side_sees_people_not_codes(db, people):
    it = _sent(db, people)
    _edit(db, people, it, [people["sv"].id, people["sv2"].id, people["other"].id], "ახალი შენიშვნა")
    html = _page(people, it, "sv", D.SURVEYOR)
    assert "<li>დაემატა ამზომველი: სხვა ამზომველი</li>" in html
    assert "შეიცვალა კოდები" not in html
    e = SimpleNamespace(action="edited", data={"before": {"comment": "a", "codes": ["A1"]}, "codes": ["B2"],
                                               "after": {"comment": "a"}})
    assert EC.lines_for(db, e, field_side=True) == []
    assert EC.lines_for(db, e, field_side=False) == ["შეიცვალა კოდები: A1 → B2"]


def test_field_manager_line(db, people):
    e = SimpleNamespace(action="edited", data={"field_manager": {"from": None, "to": people["mgr"].id}})
    assert EC.lines_for(db, e, field_side=False) == ["შეიცვალა საველე მენეჯერი: — → საველე მენეჯერი"]
    e.data["field_manager"] = {"from": people["mgr"].id, "to": people["mgr2"].id}
    assert EC.lines_for(db, e, field_side=True) == ["შეიცვალა საველე მენეჯერი: საველე მენეჯერი → სხვა მენეჯერი"]


def test_old_record_without_details_unchanged(db, people):
    """ძველ ჩანაწერში ახალი კომენტარი არ ინახება → კომენტარის ხაზი არ იგონება; დეტალი არ არის → ხაზი არ არის."""
    old = SimpleNamespace(action="edited", data={"before": {"comment": "ა", "codes": []}, "codes": []})
    assert EC.lines_for(db, old, field_side=False) == []
    assert EC.lines_for(db, SimpleNamespace(action="edited", data=None), field_side=False) == []
    it = _sent(db, people)
    db.add(QcEvent(item_id=it.id, actor_id=people["op"].id, actor_role=D.QC_OPERATOR, action="edited",
                   from_state=it.state, to_state=it.state, data=old.data))
    db.commit()
    html = _page(people, it, "op", D.QC_OPERATOR)
    assert "შეიცვალა გაგზავნის შემდეგ" in html and "tl-diff" not in html


def test_no_change_no_lines(db, people):
    it = _sent(db, people)
    ev = _edit(db, people, it, [people["sv"].id, people["sv2"].id], "ძველი შენიშვნა")
    assert EC.lines_for(db, ev, field_side=False) == []
