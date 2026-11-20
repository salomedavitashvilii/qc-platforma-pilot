# -*- coding: utf-8 -*-
"""QC მენეჯერის „მომხმარებლის ხედი“ (2026-11-20): იგივე მექანიზმი, რაც ადმინისა — არაადმინის როლები; ადმინის ხედი —
არა; მხოლოდ ნახვა (ჩაწერა სერვერზე იბლოკება); დაბრუნებისას — საკუთარი ხედი; audit. მხოლოდ გამოგონილი მონაცემი."""
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, QcItem
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login


def start(c, user, role):
    return c.post("/view-as/start", data={"user_id": str(user.id), "role": role}, headers=ORIGIN,
                  follow_redirects=False)


def test_qcm_page_and_roles(db, people):
    c = login(people["qcm"], D.QC_MANAGER)
    r = c.get("/admin/view-as")
    assert r.status_code == 200
    for who, role in (("op", D.QC_OPERATOR), ("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        assert start(c, people[who], role).status_code in (302, 303), who
        assert "view-as-bar" in c.get("/").text, who
        c.post("/view-as/stop", headers=ORIGIN, follow_redirects=False)
    assert login(people["op"], D.QC_OPERATOR).get("/admin/view-as").status_code in (302, 303, 403)


def test_qcm_cannot_view_as_admin(db, people):
    c = login(people["qcm"], D.QC_MANAGER)
    r = start(c, people["admin"], D.ADMIN)
    assert "err=" in r.headers.get("location", "")
    assert "view-as-bar" not in c.get("/").text
    assert c.get("/admin").status_code in (302, 303, 403)                    # ადმინის გვერდი — არა


def test_qcm_view_as_is_read_only_and_audited(db, people):
    it = make_item(db, people, protocol="6950001")
    v = it.version
    c = login(people["qcm"], D.QC_MANAGER)
    start(c, people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{it.id}/action", data={"action": "comment", "comment": "x", "version": v}, headers=ORIGIN,
               follow_redirects=False)
    assert r.status_code in (403, 303) and "ok=" not in r.headers.get("location", "")
    db.expire_all()
    assert db.get(QcItem, it.id).version == v                                        # არაფერი შეიცვალა
    c.post("/view-as/stop", headers=ORIGIN, follow_redirects=False)
    acts = db.scalars(select(AuditLog.action).where(AuditLog.actor_id == people["qcm"].id)).all()
    assert "view_as_start" in acts and "view_as_stop" in acts


def test_stop_restores_own_view_and_admin_unchanged(db, people):
    c = login(people["qcm"], D.QC_MANAGER)
    start(c, people["sv"], D.SURVEYOR)
    assert "view-as-bar" in c.get("/").text
    c.post("/view-as/stop", headers=ORIGIN, follow_redirects=False)
    c.cookies.pop("qcp_view_as", None)
    assert "view-as-bar" not in c.get("/").text
    a = login(people["admin"], D.ADMIN)
    assert start(a, people["qcm"], D.QC_MANAGER).status_code in (302, 303)          # ადმინი — როგორც დღემდე
    assert "view-as-bar" in a.get("/").text


# ── UI (2026-11-21): მენიუს ბმული, ადმინის ჩანართები დამალული, დაბრუნების ღილაკის ტექსტი ──
def _nav(html):
    return html.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]


def test_qcm_ui_menu_tabs_and_return_label(db, people):
    c = login(people["qcm"], D.QC_MANAGER)
    assert 'href="/admin/view-as"' in _nav(c.get("/").text)
    page = c.get("/admin/view-as").text
    assert 'href="/admin/teams"' not in page and "მომხმარებლები და როლები" not in page   # ადმინის ჩანართები — არა
    start(c, people["op"], D.QC_OPERATOR)
    home = c.get("/").text
    assert "საკუთარ ხედზე დაბრუნება" in home and "ადმინისტრატორის ხედზე დაბრუნება" not in home
    assert 'href="/admin/view-as"' not in _nav(home)                                   # ხედში — ბმული არა
    a = login(people["admin"], D.ADMIN)
    assert 'href="/admin/teams"' in a.get("/admin/view-as").text                       # ადმინი — უცვლელი
    start(a, people["op"], D.QC_OPERATOR)
    assert "ადმინისტრატორის ხედზე დაბრუნება" in a.get("/").text
    assert 'href="/admin/view-as"' not in _nav(login(people["op"], D.QC_OPERATOR).get("/").text)
