# -*- coding: utf-8 -*-
"""ამზომველის PDF გზამკვლევი (/help) და „ველის პასუხის გადამოწმება“ სტატისტიკაში — სინთეტიკური მონაცემით."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcEvent
from app.routes import help as help_routes
from app.services import stats as S
from app.workflow import apply
from conftest import make_item

SAME = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303
    return c


@pytest.fixture
def pdf(tmp_path, monkeypatch):
    f = tmp_path / "surveyor_guide.pdf"
    f.write_bytes(b"%PDF-1.4\n% synthetic\n")
    monkeypatch.setattr(help_routes, "SURVEYOR_GUIDE", f)
    return f


def test_surveyor_pdf_open_download_and_role_limits(db, people, pdf):
    sv = login(people["sv"], D.SURVEYOR)
    page = sv.get("/help")
    assert "/help/guide/surveyor.pdf" in page.text and "ჩამოტვირთვა" in page.text
    r = sv.get("/help/guide/surveyor.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF") and r.headers["content-disposition"].startswith("inline")
    assert sv.get("/help/guide/surveyor.pdf?download=1").headers["content-disposition"].startswith("attachment")
    for user, role in ((people["op"], D.QC_OPERATOR), (people["qcm"], D.QC_MANAGER)):
        c = login(user, role)
        assert c.get("/help/guide/surveyor.pdf").status_code == 404
        page = c.get("/help").text
        assert "/help/guide/surveyor.pdf" not in page and 'id="surveyor-guide"' not in page
    m = login(people["mgr"], D.FIELD_MANAGER)              # ველის მენეჯერი — PDF და ამზომველის ილუსტრირებული, საკუთარ ინსტრუქციებთან ერთად
    assert m.get("/help/guide/surveyor.pdf").status_code == 200
    page = m.get("/help").text
    assert page.count('href="/help/guide/surveyor.pdf"') == 1 and 'id="surveyor-guide"' in page
    assert "/static/img/guide/sv-field_list.png" in page and 'id="sv-t-field-field-list"' in page
    assert page.count('id="t-field-field-list"') == 1 and page.count('id="t-start-login"') == 1   # საკუთარი ინსტრუქციები რჩება
    a = login(people["admin"], D.ADMIN)                     # ადმინი — ამზომველის ილუსტრირებული ვერსიაც (ჩაკეცილი)
    assert a.get("/help/guide/surveyor.pdf").status_code == 200
    page = a.get("/help").text
    assert 'id="surveyor-guide"' in page and "/static/img/guide/sv-field_list.png" in page
    assert 'id="sv-t-field-field-list"' in page and page.count('id="t-start-login"') == 1     # ID-ები არ ემთხვევა
    assert TestClient(app).get("/help/guide/surveyor.pdf", follow_redirects=False).status_code in (302, 303, 401)


def test_missing_pdf_hides_buttons(db, people, tmp_path, monkeypatch):
    monkeypatch.setattr(help_routes, "SURVEYOR_GUIDE", tmp_path / "absent.pdf")
    sv = login(people["sv"], D.SURVEYOR)
    assert "/help/guide/surveyor.pdf" not in sv.get("/help").text
    assert sv.get("/help/guide/surveyor.pdf").status_code == 404


def ev(db, item, user, role, action, at):
    db.add(QcEvent(item_id=item.id, actor_id=user.id, actor_role=role, action=action, at=at))


def test_rechecks_count_actions_not_views_per_actor_and_date(db, people):
    op, op2, qcm = people["op"], people["op2"], people["qcm"]
    now = dt.datetime.now().replace(microsecond=0)
    yesterday = now - dt.timedelta(days=1)
    a = make_item(db, people, protocol="6100001", cad="202.51.12.40.001.001")
    b = make_item(db, people, protocol="6100002", cad="202.51.12.40.001.002")
    a.first_sent_at = a.checked_at = yesterday
    a.verdict = D.NEGATIVE
    db.commit()
    ev(db, a, op, D.QC_OPERATOR, "qc_returned", yesterday)            # ციკლი 1 — ხელახლა დააბრუნა
    ev(db, a, op, D.QC_OPERATOR, "qc_confirmed", now)                 # ციკლი 2 — დაადასტურა
    ev(db, b, op2, D.QC_OPERATOR, "clarification_resolved", now)      # დაზუსტების პასუხი
    ev(db, b, qcm, D.QC_MANAGER, "qc_confirmed", now)                 # QC მენეჯერი — ოპერატორს არ ეთვლება
    ev(db, b, op2, D.QC_OPERATOR, "clarify_again", now)               # ახალი კითხვა — გადაწყვეტა არ არის
    for act in ("assigned", "comment", "sent", "reassigned", "legacy_import"):   # ნახვა / განაწილება / სხვა
        ev(db, b, op, D.QC_OPERATOR, act, now)
    db.commit()

    rc = S.rechecks_by_operator(db)
    assert rc[op.id] == {"rechecked": 2, "confirmed": 1, "returned": 1, "clarified": 0,
                       "closed_no_fix": 0}   # beb9d35: ცალკე კალათა „დაიხურა გამოსწორების გარეშე“
    assert rc[op2.id]["rechecked"] == 1 and rc[op2.id]["clarified"] == 1
    assert qcm.id not in rc
    d = S.operator_daily(db, op.id)
    assert (d["recheck_today"], d["recheck_yesterday"]) == (1, 1)
    assert d["yesterday"] == 1                                        # „გავლილი“ — უცვლელი, ოქმზე ერთხელ
    day = S.rechecks_by_operator(db, date_from=dt.datetime.combine(now.date(), dt.time.min))
    assert day[op.id]["rechecked"] == 1


def test_real_workflow_return_is_counted_once(db, people):
    op = people["op"]
    it = make_item(db, people)
    it.state, it.verdict, it.field_response = D.AWAITING_QC, D.NEGATIVE, D.R_CORRECTED
    it.first_sent_at = it.checked_at = dt.datetime.now()
    db.commit()
    apply(db, it, op, D.QC_OPERATOR, "qc_return", {"version": str(it.version), "comment": "არ გასწორდა"})
    db.commit()
    assert S.rechecks_by_operator(db)[op.id] == {"rechecked": 1, "confirmed": 0, "returned": 1, "clarified": 0,
                       "closed_no_fix": 0}   # beb9d35: ცალკე კალათა „დაიხურა გამოსწორების გარეშე“


def test_operator_table_has_recheck_columns(db, people):
    from app.security import Ctx
    op = people["op"]
    it = make_item(db, people)
    it.first_sent_at = it.checked_at = dt.datetime.now()
    it.verdict = D.NEGATIVE
    db.commit()
    ev(db, it, op, D.QC_OPERATOR, "qc_confirmed", dt.datetime.now())
    ev(db, it, people["op2"], D.QC_OPERATOR, "qc_returned", dt.datetime.now())   # მხოლოდ გადამოწმება
    db.commit()
    rows = {r["name"]: r for r in S.by_operator(db, Ctx(people["admin"], D.ADMIN), S.parse_filters({}))}
    assert rows[op.full_name]["recheck_rechecked"] == 1 and rows[op.full_name]["passed"] == 1
    assert rows[people["op2"].full_name]["recheck_returned"] == 1 and rows[people["op2"].full_name]["checked"] == 0


def test_uploads_disabled_but_text_and_viewing_work(db, people):
    """ახალი ფაილი არ იტვირთება (სერვერზე), ველი არ ჩანს; ტექსტური კომენტარი იგზავნება."""
    from app import workflow
    from app.models import QcEvent
    assert workflow.UPLOADS_ENABLED is False
    it = make_item(db, people)
    c = login(people["op"], D.QC_OPERATOR)
    page = c.get(f"/items/{it.id}").text
    assert 'type="file"' not in page
    tok = page.split('name="once" value="')[1].split('"')[0] if 'name="once" value="' in page else ""
    r = c.post(f"/items/{it.id}/action", headers=SAME, follow_redirects=False,
               data={"action": "comment", "comment": "მხოლოდ ტექსტი", "once": tok},
               files=[("files", ("a.png", b"PNG-synthetic", "image/png"))])
    assert "err=" in r.headers["location"]
    r = c.post(f"/items/{it.id}/action", headers=SAME, follow_redirects=False,
               data={"action": "comment", "comment": "მხოლოდ ტექსტი", "once": tok})
    assert "err=" not in r.headers["location"]
    db.expire_all()
    assert [e.comment for e in db.query(QcEvent).filter(QcEvent.item_id == it.id, QcEvent.action == "comment")] == ["მხოლოდ ტექსტი"]
