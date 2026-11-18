# -*- coding: utf-8 -*-
"""2026-11-18: (1) ერთი მენიუს პუნქტი „სტატუსის მოთხოვნები“ სამი განყოფილებით და მრიცხველებით; (2) არქივი ნებისმიერი
მდგომარეობიდან (გარდა არქივისა), ღია მოთხოვნების დახურვა, სტატისტიკა / ექსპორტი; (3) დაბრუნებული პასუხის გადამოწმება —
შემდეგზე გადასვლა გადაწყვეტილების გარეშე, რიგით წინ, ციკლის გარეშე. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, ItemArchive, ItemDeleteRequest, QcEvent, QcItem, VerdictRequest
from app.services import archive as A
from app.services import decision_change as C
from app.services import stats as S
from tests.conftest import make_item
from tests.test_decision_change import confirmed, returned_item
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def post(c, url, **form):
    return c.post(url, data=form, headers=SAME, follow_redirects=False)


def sidebar(html):
    return html.split('<nav class="nav"', 1)[1].split("</nav>", 1)[0]


# ── 1. ერთი მენიუს პუნქტი ──
def test_one_sidebar_entry_with_sum_and_section_badges(db, people, on):
    a = make_item(db, people, "8100001", "c1")
    A.request(db, a, people["op"], D.QC_OPERATOR, "წაშლა")                          # 1 წაშლის
    b = confirmed(db, people, "8100002")
    C.request(db, b, people["op"], D.QC_OPERATOR, "შეცვლა")                         # 1 გადაწყვეტილების
    db.add(VerdictRequest(item_id=b.id, requested_by_id=people["op"].id, from_verdict=D.NEGATIVE,
                          to_verdict=D.POSITIVE, comment="სტატუსი"))               # 1 სტატუსის
    db.commit()
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        c = login(people[who], role)
        nav = sidebar(c.get("/").text)
        assert nav.count('href="/qc/requests"') == 1, who
        assert 'href="/qc/delete-requests"' not in nav and 'href="/qc/decision-changes"' not in nav, who
        m = re.search(r'href="/qc/requests"[^>]*>.*?<span class="cnt hot"[^>]*>(\d+)</span>', nav, re.S)
        assert m and m.group(1) == "3", who                                       # ჯამი, ორმაგად არა
        for url, active in (("/qc/requests", "/qc/requests"), ("/qc/delete-requests", "/qc/delete-requests"),
                            ("/qc/decision-changes", "/qc/decision-changes")):
            page = c.get(url)
            assert page.status_code == 200 and page.context["active"] == "requests", (who, url)
            tabs = page.text.split('class="wtabs rq-sections"', 1)[1].split("</nav>", 1)[0]
            for href in ("/qc/requests", "/qc/delete-requests", "/qc/decision-changes"):
                assert re.search(rf'href="{href}">[^<]*<span class="cnt hot"[^>]*>1</span>', tabs), (who, url, href)
            assert f'aria-current="page" href="{active}"' in tabs
    assert 'href="/qc/requests"' not in sidebar(login(people["op"], D.QC_OPERATOR).get("/").text)


def test_sections_hidden_when_features_off(db, people, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", False)
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", False)
    tabs = login(people["qcm"], D.QC_MANAGER).get("/qc/requests").text.split('rq-sections', 1)[1].split("</nav>")[0]
    assert "/qc/delete-requests" not in tabs and "/qc/decision-changes" not in tabs and "/qc/requests" in tabs


# ── 2. არქივი ნებისმიერი მდგომარეობიდან ──
def test_archive_any_state_closes_open_requests_keeps_history(db, people, on):
    it = confirmed(db, people, "8100011")                                         # დასრულებული, გადაწყვეტილებით
    it.is_legacy = True
    db.commit()
    C.request(db, it, people["op"], D.QC_OPERATOR, "შეცვლა")
    db.add(VerdictRequest(item_id=it.id, requested_by_id=people["op"].id, from_verdict=D.NEGATIVE,
                          to_verdict=D.POSITIVE, comment="სტატუსი"))
    db.commit()
    before = (it.close_reason, it.verdict, it.return_count, it.checked_at)
    ev_before = db.scalars(select(QcEvent.id).where(QcEvent.item_id == it.id)).all()
    op = login(people["op"], D.QC_OPERATOR)
    assert 'arch-btn">წაშლა<' in op.get(f"/items/{it.id}").text                    # ოპერატორი — საკუთარ დასრულებულზე
    assert "ok=" in post(op, f"/items/{it.id}/delete-request", reason="დუბლიკატია").headers["location"]
    assert "err=" in post(login(people["op2"], D.QC_OPERATOR), f"/items/{it.id}/delete-request",
                          reason="x").headers.get("location", "err=")             # სხვისი — არა
    rid = A.pending_request(db, it.id).id
    assert "ok=" in post(login(people["qcm"], D.QC_MANAGER), f"/qc/delete-requests/{rid}/approve",
                         reason="დამტკიცდა").headers["location"]
    db.expire_all()
    i = db.get(QcItem, it.id)
    assert i.state == D.ARCHIVED and (i.close_reason, i.verdict, i.return_count, i.checked_at) == before
    assert db.get(ItemArchive, it.id).previous_state == D.CLOSED
    assert set(ev_before) <= set(db.scalars(select(QcEvent.id).where(QcEvent.item_id == it.id)))   # ისტორია რჩება
    assert db.scalar(select(VerdictRequest.status).where(VerdictRequest.item_id == it.id)) == "rejected"
    assert db.scalar(select(DecisionChangeRequest.status).where(DecisionChangeRequest.item_id == it.id)) == "void"
    assert db.get(ItemDeleteRequest, rid).status == "approved"


def test_qcm_admin_direct_archive_every_state_and_view_as(db, people, on):
    states = (D.PENDING, D.AWAITING_FIELD, D.AWAITING_MANAGER, D.AWAITING_QC, D.AWAITING_QCM,
              D.RETURNED_TO_MANAGER, D.CLOSED)
    items = []
    for n, s_ in enumerate(states):
        it = make_item(db, people, f"81002{n:02d}", f"c{n}")
        it.state = s_
        items.append(it)
    db.commit()
    for n, it in enumerate(items):
        who, role = (("qcm", D.QC_MANAGER), ("admin", D.ADMIN))[n % 2]
        c = login(people[who], role)
        assert 'arch-btn">წაშლა (არქივი)<' in c.get(f"/items/{it.id}").text, (who, it.state)
        assert "ok=" in post(c, f"/items/{it.id}/archive", reason="პირდაპირ").headers["location"], it.state
    db.expire_all()
    assert all(db.get(QcItem, i.id).state == D.ARCHIVED for i in items)
    assert [db.get(ItemArchive, i.id).previous_state for i in items] == list(states)
    assert "err=" in post(login(people["qcm"], D.QC_MANAGER), f"/items/{items[0].id}/archive",
                          reason="ორჯერ").headers["location"]                     # უკვე არქივი
    x = make_item(db, people, "8100299", "cx")
    x.state = D.CLOSED
    db.commit()
    a = login(people["admin"], D.ADMIN)
    a.post("/view-as/start", data={"user_id": str(people["qcm"].id), "role": D.QC_MANAGER}, headers=SAME,
           follow_redirects=False)
    assert "arch-btn" not in a.get(f"/items/{x.id}").text
    assert post(a, f"/items/{x.id}/archive", reason="View As").status_code == 403


def test_archived_closed_item_leaves_stats_and_export(db, people, on):
    keep = confirmed(db, people, "8100031")
    gone = confirmed(db, people, "8100032")
    from app.security import Ctx
    ctx = Ctx(people["qcm"], D.QC_MANAGER)
    f = S.parse_filters({})
    n0 = db.scalar(select(__import__("sqlalchemy").func.count(QcItem.id)).where(*S.conditions(ctx, f)))
    A.archive_direct(db, gone, people["qcm"], D.QC_MANAGER, "სტატისტიკა")
    db.commit()
    n1 = db.scalar(select(__import__("sqlalchemy").func.count(QcItem.id)).where(*S.conditions(ctx, f)))
    assert n1 == n0 - 1
    db.expire_all()
    assert db.get(QcItem, keep.id).close_reason == D.CR_CORRECTED                   # სხვა ოქმი უცვლელი
    r = login(people["qcm"], D.QC_MANAGER).get("/qc/export.xlsx")
    if r.status_code == 200:
        import io, openpyxl
        cells = {str(c.value) for row in openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows() for c in row}
        assert "8100032" not in cells


# ── 3. დაბრუნებული — გამოტოვება ──
def _ret(db, people, n, op="op"):
    it = returned_item(db, people, f"81004{n:02d}")
    it.field_responded_at = dt.datetime(2026, 11, 10, 9, n)
    it.operator_id = people[op].id
    db.commit()
    return it


def _loc(r):
    u = urlsplit(r.headers["location"])
    return u.path, parse_qs(u.query)


def test_skip_returned_moves_forward_without_state_change(db, people):
    a, b, c_ = (_ret(db, people, n) for n in (1, 2, 3))
    _ret(db, people, 0, op="op2")                                                   # სხვისი — არასოდეს
    cl = login(people["op"], D.QC_OPERATOR)
    page = cl.get(f"/items/{a.id}?back=%2Fqc%3Ftab%3Dreturned").text
    assert "/qc/returned/next?after=" in page                                     # ბმული ოქმზე
    path, q = _loc(cl.get(f"/qc/returned/next?after={a.id}&back=/qc%3Ftab%3Dreturned", follow_redirects=False))
    assert path == f"/items/{b.id}" and q["back"] == ["/qc?tab=returned"]
    path, _ = _loc(cl.get(f"/qc/returned/next?after={b.id}&back=/qc%3Ftab%3Dreturned", follow_redirects=False))
    assert path == f"/items/{c_.id}"
    path, q = _loc(cl.get(f"/qc/returned/next?after={c_.id}&back=/qc%3Ftab%3Dreturned", follow_redirects=False))
    assert path == "/qc" and "აღარ არის" in q["ok"][0]                             # ბოლო — სიაში, a-ზე ციკლი არა
    db.expire_all()
    assert {db.get(QcItem, i.id).state for i in (a, b, c_)} == {D.AWAITING_QC}       # არაფერი შეიცვალა
    # a გამოტოვებულია → b-ზე გადაწყვეტილების შემდეგ — c (არა a)
    r = cl.post(f"/items/{b.id}/action", headers=SAME, follow_redirects=False,
                data={"action": "qc_confirm", "version": db.get(QcItem, b.id).version, "back": "/qc?tab=returned"})
    assert _loc(r)[0] == f"/items/{c_.id}"


def test_skip_link_only_for_returned_review_not_pending(db, people):
    p = make_item(db, people, "8100501", "p1")
    cl = login(people["op"], D.QC_OPERATOR)
    assert "/qc/returned/next" not in cl.get(f"/items/{p.id}?back=%2Fqc%3Ftab%3Dtodo&queue=1").text
    r = _ret(db, people, 5)
    assert "/qc/returned/next" not in login(people["sv"], D.SURVEYOR).get(f"/items/{r.id}").text


# ── 4. „განმეორებითი ხარვეზი“ ბლოკი აღარ ჩანს (2026-11-18) ──
def test_repeat_defect_block_hidden_everywhere_logic_kept(db, people):
    from app.models import DefectCode, QcItemCode
    from app.services import repeat_codes
    db.add(DefectCode(code="GEO-01", name="გეომეტრია", group="g", severity="Critical"))
    now = dt.datetime.now()
    for n in range(3):
        it = make_item(db, people, f"81006{n:02d}", f"r{n}")
        it.verdict, it.first_sent_at, it.state = D.NEGATIVE, now, D.CLOSED
        db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    cur = make_item(db, people, "8100699", "r99")
    db.add(QcItemCode(item_id=cur.id, code="GEO-01"))
    db.commit()
    assert repeat_codes.warnings(db, cur)                                         # გამოთვლა უცვლელია
    for who, role in (("op", D.QC_OPERATOR), ("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        html = login(people[who], role).get(f"/items/{cur.id}").text
        assert "repeat-sum" not in html and "განმეორებითი ხარვეზი" not in html, who
    closed = db.scalar(select(QcItem).where(QcItem.protocol_number == "8100600"))
    assert "repeat-sum" not in login(people["qcm"], D.QC_MANAGER).get(f"/items/{closed.id}").text


# ── 5. Codex blocker: არქივი QCP_DECISION_CHANGE=0-ზე ღია მოთხოვნას ხურავს (ცხრილით და ცხრილის გარეშე) ──
def test_archive_voids_decision_request_with_flag_off_and_badge_stays_zero(db, people, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)
    it = confirmed(db, people, "8100701")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შეცვლა — გამოგონილი")
    db.commit()
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", False)                  # ფუნქცია გამორთულია
    qcm = login(people["qcm"], D.QC_MANAGER)
    assert "ok=" in post(qcm, f"/items/{it.id}/archive", reason="არქივი").headers["location"]
    db.expire_all()
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert req.status == "void" and req.decision_comment == "ოქმი არქივირებულია." and req.decided_by_id == people["qcm"].id
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_change_void"))
    assert ev is not None and ev.data["request_id"] == req.id
    from app.models import AuditLog
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "decision_change_void")) is not None
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)                   # ხელახლა ჩართვა
    page = qcm.get("/qc/decision-changes")
    assert page.context["pending"] == 0
    nav = sidebar(qcm.get("/").text)
    m = re.search(r'href="/qc/requests"[^>]*>.*?</a>', nav, re.S)
    assert m and 'class="cnt hot"' not in m.group(0)                               # მრიცხველი არ დაბრუნდა


def test_archive_works_without_decision_change_table(db, people, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", False)
    DecisionChangeRequest.__table__.drop(db.get_bind())                           # migration ჯერ არ გაშვებულა
    db.commit()
    assert C.table_present(db) is False
    it = make_item(db, people, "8100702", "t1")
    it.state = D.CLOSED
    db.commit()
    assert "ok=" in post(login(people["admin"], D.ADMIN), f"/items/{it.id}/archive", reason="ცხრილის გარეშე")\
        .headers["location"]
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.ARCHIVED and db.get(ItemArchive, it.id).previous_state == D.CLOSED


def test_archive_cleanup_rolls_back_with_archive(db, people, monkeypatch):
    """გასუფთავება იმავე ტრანზაქციაშია: შეცდომა → არც არქივი, არც void."""
    monkeypatch.setattr(config, "ARCHIVE_ENABLED", True)
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)
    it = confirmed(db, people, "8100703")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შეცვლა")
    db.commit()

    def boom(*a, **k):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(C, "_log", boom)
    with pytest.raises(RuntimeError):
        A.archive_direct(db, it, people["qcm"], D.QC_MANAGER, "x")
    db.rollback()
    db.expire_all()
    assert db.get(QcItem, it.id).state == D.CLOSED and db.get(ItemArchive, it.id) is None
    assert C.pending(db, it.id) is not None
