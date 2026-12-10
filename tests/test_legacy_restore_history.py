# -*- coding: utf-8 -*-
"""ძველი სისტემიდან აღდგენილი საველე პასუხი (2026-12-09) — Codex QA-ს რეგრესიები. მხოლოდ გამოგონილი მონაცემი.

P1: ძველი ცხრილის J სვეტი (`jstatus`) თავისუფალი ტექსტია — QC თანამშრომლის სახელი ველს არც HTML-ში, არც API-ში არ
    უნდა გადაეცეს; ველი ხედავს მხოლოდ წინასწარ განსაზღვრულ საველე სტატუსს, QC — უცვლელად.
P2: ბარათის ნიშანი „აღდგენილია ძველი სისტემიდან“ ეკუთვნის კონკრეტულ აღდგენის მოვლენას — მის შემდეგ ჩვეულებრივი
    პასუხი (თუნდაც იგივე სტატუსით) აღდგენილად არ ჩანს."""
import json

from fastapi.testclient import TestClient

from app import domain as D
from app.main import app
from app.models import QcEvent
from app.services import legacy_privacy as P
from test_legacy_e2e import env  # noqa: F401 — fixture
from test_legacy_review import OP

OTHER_QC = "ფიქტიური ქცევაძე"                     # QC თანამშრომლის სახელი, რომელიც პლატფორმაში არ არის
TAG = "აღდგენილია ძველი სისტემიდან"
LABEL = "აღდგენილი საველე პასუხი (ძველი სისტემა)"


def _client(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role},
                  headers={"origin": "http://testserver"}, follow_redirects=False).status_code == 303
    return c


def _page(user, role, item):
    c = _client(user, role)
    html = c.get(f"/items/{item.id}").text
    api = c.get(f"/api/items/{item.id}")
    assert api.status_code == 200
    return html, api.text + json.dumps(api.json(), ensure_ascii=False)


def _restore(db, item, response=D.R_ACKNOWLEDGE, jstatus="გავითვალისწინებთ"):
    """აღდგენის სკრიპტის შედეგის იმიტაცია: მიმდინარე პასუხი ავტორის გარეშე + legacy_history მოვლენა."""
    item.field_response, item.field_comment, item.field_responded_at = response, "გავითვალისწინებთ შემდეგში", None
    item.field_responder_id, item.state = None, D.AWAITING_QC
    db.add(QcEvent(item_id=item.id, action="legacy_history", approx=True, comment="გავითვალისწინებთ შემდეგში",
                   from_state=D.AWAITING_FIELD, to_state=D.AWAITING_QC,
                   data={"import_run": 7, "row": f"{OP}:5", "restored_field_response": True, "response": response,
                         "date_unknown": True, "status": "უარყოფითი", "jstatus": jstatus, "raw": [OP],
                         "restore": {"kind": "field_response_restore", "key": "k1", "current_response_restored": True,
                                     "status_by_decision": False}}))
    db.commit()


# ── P1: jstatus — QC თანამშრომლის სახელი ────────────────────────────────────────────────────────────────────────
def test_free_text_field_status_with_qc_name_never_reaches_field_roles(db, env):  # noqa: F811
    item = env["items"]["1"]
    for js in (f"{OP} — დაადასტურა", f"ნახა {OTHER_QC}", "ნაწილობრივ   შესწორდა "):
        db.add(QcEvent(item_id=item.id, action="legacy_history", approx=True, comment="ველის პასუხი",
                       data={"import_run": 1, "row": f"{OP}:9", "status": "უარყოფითი", "jstatus": js}))
    db.commit()
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html, api = _page(env[who], role, item)
        for out in (html, api):
            assert OP not in out and OTHER_QC not in out, role
        assert "„ნაწილობრივ შესწორდა“ (ძველი ცხრილი)" in html, role   # წინასწარ განსაზღვრული სტატუსი — ჩანს
        assert "დაადასტურა" not in html, role
    html, _ = _page(env["qcm"], D.QC_MANAGER, item)                    # QC — სრული ისტორია უცვლელად
    assert f"„{OP} — დაადასტურა“" in html and f"„ნახა {OTHER_QC}“" in html


def test_field_safe_keeps_only_known_values():
    ev = type("E", (), {})()
    ev.__dict__.update(id=1, item_id=1, item=None, at=None, approx=True, action="legacy_history", actor=None,
                       actor_id=None, actor_role=None, from_state=None, to_state=None, comment="x",
                       data={"jstatus": f"{OP} შესწორდა", "response": f"{OP}", "restored_field_response": "yes",
                             "date_unknown": True, "row": f"{OP}:1", "restore": {"key": "k"},
                             "snapshot": {"jstatus": OTHER_QC, "added": "2026-11-01"}})
    assert P.field_safe(ev).data == {"date_unknown": True, "snapshot": {"added": "2026-11-01"}}
    ev.data = {"jstatus": " შესწორდა ", "response": D.R_CORRECTED, "restored_field_response": True}
    assert P.field_safe(ev).data == {"jstatus": "შესწორდა", "response": D.R_CORRECTED, "restored_field_response": True}
    assert P.field_status("ნაწილობრივ შესწორდა") == "ნაწილობრივ შესწორდა" and P.field_status(OP) is None


# ── P2: ნიშანი მიბმულია აღდგენის მოვლენას ──────────────────────────────────────────────────────────────────────
def test_restored_tag_is_bound_to_the_restore_event(db, env):  # noqa: F811
    item = env["items"]["1"]
    _restore(db, item)
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        html, _ = _page(env[who], role, item)
        assert TAG in html and LABEL in html, role
    # შემდეგ — ჩვეულებრივი პასუხი იგივე სტატუსით, რეალური ავტორით
    item.field_responder_id = env["sv"].id
    db.add(QcEvent(item_id=item.id, action="field_responded", actor_id=env["sv"].id, actor_role=D.SURVEYOR,
                   from_state=D.AWAITING_FIELD, to_state=D.AWAITING_QC, comment="ხელახლა",
                   data={"response": D.R_ACKNOWLEDGE}))
    db.commit()
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("qcm", D.QC_MANAGER)):
        html, _ = _page(env[who], role, item)
        assert TAG not in html, role                                    # ახალი პასუხი აღდგენილად არ ჩანს
        assert LABEL in html, role                                      # აღდგენის მოვლენა ისტორიაში რჩება


def test_later_response_event_alone_removes_the_tag(db, env):  # noqa: F811
    item = env["items"]["1"]
    _restore(db, item)
    db.add(QcEvent(item_id=item.id, action="manager_responded", actor_id=env["mgr"].id, actor_role=D.FIELD_MANAGER,
                   from_state=D.AWAITING_FIELD, to_state=D.AWAITING_QC, data={"response": D.R_ACKNOWLEDGE}))
    db.commit()
    html, _ = _page(env["op"], D.QC_OPERATOR, item)
    assert TAG not in html and LABEL in html


def test_rolled_back_restore_shows_no_tag(db, env):  # noqa: F811
    item = env["items"]["1"]
    _restore(db, item)
    item.field_response, item.field_comment, item.state = None, None, D.AWAITING_FIELD
    db.add(QcEvent(item_id=item.id, action="legacy_history", from_state=D.AWAITING_QC, to_state=D.AWAITING_FIELD,
                   data={"import_run": 8, "restore_rolled_back": True,
                         "restore_rollback": {"kind": "field_response_restore_rollback", "key": "k1"}}))
    db.commit()
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR)):
        html, _ = _page(env[who], role, item)
        assert TAG not in html and LABEL in html and "აღდგენის გაუქმება (ტექნიკური)" in html, role
