# -*- coding: utf-8 -*-
"""სამუშაო პროცესის გაუმჯობესება (2026-11-17): სპორადული სიის იმპორტი, „შენახული“ / დავის ფილტრები, დავის დროს
ოპერატორის შეზღუდვა, QC Excel-ის სტატუსის ფილტრი, ოპერატორების შედარება, განმეორებითი ხარვეზი, დუბლიკატების აუდიტი,
ოპერატორის ვინაობის დაფარვა ველისთვის. მხოლოდ გამოგონილი მონაცემი (example.com, ყალბი ნომრები)."""
import datetime as dt
import importlib.util
import io
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import domain as D
from app.main import app
from app.models import AuditLog, ItemPerson, QcEvent, QcItem, QcItemCode, DefectCode, Team, TeamMember
from app.services import operator_stats as OS
from app.services import repeat_codes, sporadic
from app.workflow import available_actions
from tests.conftest import make_item, make_user
from tests._list_rows import listed, listed_like, row_protos  # T-068b: სიაში ოქმის ნომერი აღარ ჩანს

ORIGIN = {"origin": "http://testserver"}


def login(user, role):
    c = TestClient(app)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers=ORIGIN,
                  follow_redirects=False).status_code == 303
    return c


def _team(db, people):
    t = Team(name="გუნდი", manager_id=people["mgr"].id, kind="field", active=True)
    db.add(t)
    db.flush()
    for k in ("sv", "sv2"):
        db.add(TeamMember(team_id=t.id, user_id=people[k].id))
    db.commit()


def _xlsx(path, rows, header=("FLD_PAPER_ID", "CADCODE", "USER_REAL_NAME")):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    wb.save(path)
    return path


# ── 1. სპორადული: სიის რეჟიმი ─────────────────────────────────────────────────────────────────────────
def test_sporadic_list_mode_validates_groups_blocks_and_is_idempotent(db, people, tmp_path):
    _team(db, people)
    legacy = make_item(db, people, "7000009", "202.01.01.01.009.001")
    legacy.is_legacy = True                                            # ისტორიული გასავლელი — არასოდეს იცვლება
    db.commit()
    sv, sv2 = people["sv"].full_name, people["sv2"].full_name
    rows = [(7000001, "202.01.01.01.001.001", sv), (7000002, "202.01.01.01.001.002", sv),
            (7000003, "202.01.01.01.001.003", sv2), (7000004, "202.01.01.01.002.001", sv2),
            (7000005, "202.01.01.01.003.001", sv), (7000006, "202.01.01.01.003.002", sv2),
            ("7000001", "202.01.01.01.001.001", sv),                   # ფაილში დუბლიკატი
            (None, "202.01.01.01.004.001", sv),                        # ცარიელი ნომერი
            (7000007, "202.01.01.01.005.001", "უცნობი პიროვნება"),      # ამოუცნობი ამზომველი
            (7000009, "202.01.01.01.009.001", sv)]                     # ისტორიული უკვე არსებობს
    recs = sporadic.read_file(_xlsx(tmp_path / "s.xlsx", rows))
    assert all(r["mode"] == "list" for r in recs) and recs[0]["protocol"] == "7000001"
    ops = {str(people["op"].id): 0, str(people["op2"].id): 0}
    pv = sporadic.prepare_list(db, recs, {"operators": ops, "seed": 7})
    c = pv["counts"]
    assert (c["ready"], c["duplicates"], c["empty"], c["unknown_surveyor"], c["already"]) == (7, 1, 1, 0, 1)
    assert c["without_surveyor"] == 1                                  # უცნობი ამზომველი — ნაწილდება (2026-11-17)
    assert c["assigned"] == 7 and c["problems"] == 3 and db.scalar(select(func.count()).select_from(QcItem)) == 1
    per_op = {o["operator_id"]: o["protocols"] for o in pv["operators"]}
    assert sorted(per_op.values()) == [3, 4]                           # თანაბრად (სხვაობა ≤ 1)
    owner = {}
    for r in pv["rows"]:                                               # ბლოკი ერთ ოპერატორთან
        owner.setdefault(r["cadcode"].rsplit(".", 1)[0], set()).add(r["operator_id"])
    assert all(len(v) == 1 for v in owner.values())

    imp = sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER,
                           audit_fn=lambda i: db.add(AuditLog(actor_id=people["qcm"].id, action="sporadic_distributed",
                                                              entity="sporadic_import", entity_id=i.id)))
    assert imp.item_count == 7
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.entity_id == imp.id)) == 1
    new = db.scalars(select(QcItem).where(QcItem.kind == D.SPORADIC)).all()
    assert len(new) == 7 and all(i.state == D.PENDING and not i.is_legacy and i.operator_id for i in new)
    assert {p.user_id for i in new for p in i.people if p.kind == D.P_SURVEYOR} == {people["sv"].id, people["sv2"].id}
    assert db.get(QcItem, legacy.id).kind == D.SYSTEMATIC                # ისტორიული — უცვლელი
    assert sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER).id == imp.id      # მეორედ — იგივე
    again = sporadic.prepare_list(db, recs, {"operators": ops, "seed": 7})                 # იგივე ფაილი თავიდან
    assert again["counts"]["ready"] == 0 and again["counts"]["already"] == 8
    assert db.scalar(select(func.count()).select_from(QcItem)) == 8


def test_sporadic_list_mode_rejects_non_operators_and_confirm_skips_new_duplicates(db, people, tmp_path):
    _team(db, people)
    recs = sporadic.read_file(_xlsx(tmp_path / "s.xlsx", [(7100001, "202.02.01.01.001.001", people["sv"].full_name)]))
    with pytest.raises(ValueError):
        sporadic.prepare_list(db, recs, {"operators": {str(people["mgr"].id): 0}})
    pv = sporadic.prepare_list(db, recs, {"operators": {str(people["op"].id): 0}})
    make_item(db, people, "7100001", "202.02.01.01.001.001")              # სხვა გზით დაემატა გადახედვის შემდეგ
    imp = sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    assert imp.item_count == 0 and imp.summary["skipped_at_confirm"] == 1


def test_sporadic_routes_preview_problems_and_confirm(db, people, tmp_path):
    _team(db, people)
    path = _xlsx(tmp_path / "s.xlsx", [(7200001, "202.03.01.01.001.001", people["sv"].full_name),
                                       (7200001, "202.03.01.01.001.001", people["sv"].full_name)])   # დუბლიკატი
    c = login(people["qcm"], D.QC_MANAGER)
    with open(path, "rb") as fh:
        r = c.post("/distribution/sporadic/preview", headers=ORIGIN,
                   data={f"op_on_{people['op'].id}": "on", f"op_q_{people['op'].id}": ""},
                   files={"file": ("s.xlsx", fh, "application/octet-stream")})
    assert r.status_code == 200
    token = next(t for t, (_, pv) in sporadic._PREVIEWS.items() if pv.get("mode") == "list"
                 and pv["rows"] and pv["rows"][0]["protocol"] == "7200001")
    x = c.get(f"/distribution/sporadic/problems/{token}.xlsx")
    assert x.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    assert ws.max_row == 2 and ws.cell(2, 5).value == sporadic.P_DUP
    assert login(people["op"], D.QC_OPERATOR).get(f"/distribution/sporadic/problems/{token}.xlsx").status_code == 403
    r = c.post("/distribution/sporadic/confirm", headers=ORIGIN, data={"token": token}, follow_redirects=False)
    assert r.status_code == 303
    assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "sporadic_distributed")) == 1


# ── 8. დავა: ოპერატორი ხედავს და წერს კომენტარს, მაგრამ ვერ ცვლის ─────────────────────────────────────
def test_operator_in_dispute_can_only_comment(db, people):
    it = make_item(db, people)
    it.state, it.verdict, it.first_sent_at = D.AWAITING_QCM, D.NEGATIVE, dt.datetime.now()
    db.commit()
    acts = available_actions(db, it, people["op"], D.QC_OPERATOR)
    assert "comment" in acts and not {"edit", "request_verdict_change", "qcm_stand", "change_verdict"} & set(acts)
    assert {"qcm_stand", "change_verdict", "edit"} <= set(available_actions(db, it, people["qcm"], D.QC_MANAGER))
    it.state = D.AWAITING_FIELD                                            # დავის გარეთ — როგორც ადრე
    db.commit()
    assert "edit" in available_actions(db, it, people["op"], D.QC_OPERATOR)
    c = login(people["op"], D.QC_OPERATOR)
    it.state = D.AWAITING_QCM
    db.commit()
    r = c.post(f"/items/{it.id}/action", headers=ORIGIN, data={"action": "comment", "comment": "არგუმენტი მენეჯერს", "once": "synthetic-once-1"},
               follow_redirects=False)
    assert r.status_code == 303
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "comment"))
    assert ev.actor_id == people["op"].id and ev.at is not None
    assert "არგუმენტი მენეჯერს" in login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert login(people["op2"], D.QC_OPERATOR).get(f"/items/{it.id}").status_code == 404       # სხვისი — არა


# ── 9. „შენახული“ + დავის ქვე-ფილტრი სიაში ───────────────────────────────────────────────────────────
def test_saved_and_dispute_filters(db, people):
    a = make_item(db, people, "6200001", "c1")
    b = make_item(db, people, "6200002", "c2")
    d = make_item(db, people, "6200003", "c3")
    a.draft_saved_at = dt.datetime.now()
    d.state, d.first_sent_at, d.verdict = D.AWAITING_QCM, dt.datetime.now(), D.NEGATIVE
    db.commit()
    c = login(people["op"], D.QC_OPERATOR)
    saved = c.get("/qc?tab=todo&draft=saved").text
    assert listed(saved, "6200001") and not listed(saved, "6200002")
    unsaved = c.get("/qc?tab=todo&draft=unsaved").text
    assert listed(unsaved, "6200002") and not listed(unsaved, "6200001")
    both = c.get("/qc?tab=todo").text
    assert listed(both, "6200001") and listed(both, "6200002")                     # ნაგულისხმევი — უცვლელი
    disp = c.get("/qc?tab=sent&state=awaiting_qcm").text
    assert listed(disp, "6200003")
    assert not listed(c.get("/qc?tab=sent&state=awaiting_field").text, "6200003")
    assert listed(login(people["op"], D.QC_OPERATOR).get("/qc?tab=todo&draft=bogus").text, "6200002")     # უცნობი → ფილტრი არა


# ── 7. QC Excel: სტატუსის ფილტრი ─────────────────────────────────────────────────────────────────────
def test_qc_export_status_filter(db, people):
    now = dt.datetime.now()
    p = make_item(db, people, "6300001", "c1")                            # გასავლელი, შეუნახავი
    s = make_item(db, people, "6300002", "c2")                            # შენახული
    f = make_item(db, people, "6300003", "c3")                            # ველზე
    x = make_item(db, people, "6300004", "c4")                            # სხვა ოპერატორის
    for it in (p, s, x):
        it.assigned_at = now
    s.draft_saved_at = now
    f.state, f.first_sent_at, f.verdict = D.AWAITING_FIELD, now, D.NEGATIVE
    x.operator_id = people["op2"].id
    db.commit()
    c = login(people["op"], D.QC_OPERATOR)

    def protos(q):
        r = c.get("/qc/export.xlsx?" + q)
        assert r.status_code == 200
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        return {ws.cell(i, 1).value for i in range(2, ws.max_row + 1)}
    today = dt.date.today().isoformat()
    assert protos(f"date_from={today}") == {"6300003"}                                     # ძველი ქცევა
    assert protos(f"date_from={today}&state=pending_saved") == {"6300002"}
    assert protos(f"date_from={today}&state=pending_unsaved&state=awaiting_field") == {"6300001", "6300003"}
    assert "6300004" not in protos(f"date_from={today}&state=pending_unsaved")             # როლის წვდომა


# ── 4. ოპერატორების შედარება ─────────────────────────────────────────────────────────────────────────
def test_operator_series_metrics_and_roles(db, people):
    db.add(DefectCode(code="GEO-01", name="გეომეტრია", group="g", severity="Critical"))
    db.add(DefectCode(code="DOC-01", name="დოკუმენტი", group="g", severity="Major"))
    now = dt.datetime.now()
    a = make_item(db, people, "6400001", "c1")
    b = make_item(db, people, "6400002", "c2")
    for it, v in ((a, D.NEGATIVE), (b, D.POSITIVE)):
        it.state, it.verdict, it.checked_at, it.first_sent_at = D.AWAITING_FIELD, v, now, now
    db.add_all([QcItemCode(item_id=a.id, code="GEO-01"), QcItemCode(item_id=a.id, code="DOC-01")])
    db.add(QcEvent(item_id=a.id, action="qc_returned", actor_id=people["op"].id, actor_role=D.QC_OPERATOR, at=now))
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    j = c.get("/api/stats/operators?by=day&source=all").json()
    me = next(o for o in j["operators"] if o["id"] == people["op"].id)
    t = me["totals"]
    assert (t["passed"], t["checked"], t["negative"], t["defects"], t["rechecked"]) == (2, 2, 1, 2, 1)
    assert t["negative_rate"] == 50.0 and t["daily_avg"] == 2.0 and t["active_days"] == 1     # აქტიური დღის საშუალო
    assert any(o["id"] == people["op2"].id and o["totals"]["passed"] == 0 for o in j["operators"])   # ყველა ჩანს
    assert sum(me["series"]["passed"]) == 2 and len(me["series"]["passed"]) == len(j["buckets"])
    assert c.get("/api/stats/operators?by=week&state=closed&source=all").json()["operators"][0]["totals"]["passed"] == 0
    for role, user in ((D.COORDINATOR, "coord"), (D.HEAD_OF_SERVICE, "head"), (D.ADMIN, "admin")):
        assert login(people[user], role).get("/api/stats/operators").status_code == 200
    for role, user in ((D.QC_OPERATOR, "op"), (D.SURVEYOR, "sv"), (D.FIELD_MANAGER, "mgr")):
        assert login(people[user], role).get("/api/stats/operators").status_code == 403
    x = c.get("/stats/export.xlsx?source=all")
    assert "ოპერატორები (შედარება)" in openpyxl.load_workbook(io.BytesIO(x.content)).sheetnames


# ── 2. განმეორებითი ხარვეზი (საინფორმაციო) ──────────────────────────────────────────────────────────
def test_repeat_code_warning_after_three_prior_cases(db, people):
    db.add(DefectCode(code="GEO-01", name="გეომეტრია", group="g", severity="Critical"))
    now = dt.datetime.now()
    for n in range(3):
        it = make_item(db, people, f"65000{n}", f"c{n}")
        it.verdict, it.first_sent_at, it.state = D.RECOMMENDATION if n else D.NEGATIVE, now, D.CLOSED
        db.add(QcItemCode(item_id=it.id, code="GEO-01"))
    cur = make_item(db, people, "6500099", "c99")
    db.commit()
    w = repeat_codes.warnings(db, cur)
    assert {(x["surveyor_id"], x["code"], x["count"]) for x in w} ==         {(people["sv"].id, "GEO-01", 3), (people["sv2"].id, "GEO-01", 3)}       # ოქმის ორივე ამზომველზე
    assert len(w[0]["recent"]) == 3
    assert cur.state == D.PENDING and cur.verdict is None                  # არაფერი შეცვლილა
    assert login(people["op"], D.QC_OPERATOR).get(f"/items/{cur.id}").status_code == 200


# ── 3. დუბლიკატების აუდიტი ────────────────────────────────────────────────────────────────────────────
def test_duplicates_audit_categories(db, people, tmp_path):
    spec = importlib.util.spec_from_file_location(
        "qc_duplicates_audit", Path(__file__).resolve().parents[1] / "scripts" / "qc_duplicates_audit.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    rows = [
        {"id": 1, "protocol_number": "100", "cadcode": "A.1", "state": "closed", "is_legacy": True},
        {"id": 2, "protocol_number": "100", "cadcode": "A.2", "state": "closed", "is_legacy": True},      # A
        {"id": 3, "protocol_number": "0200", "cadcode": "b.1 ", "state": "pending", "is_legacy": False},
        {"id": 4, "protocol_number": "200.0", "cadcode": "B.1", "state": "pending", "is_legacy": True},   # B + C?
        {"id": 5, "protocol_number": "300", "cadcode": "C.1", "state": "closed", "is_legacy": True},
        {"id": 6, "protocol_number": "301", "cadcode": "C.1", "state": "closed", "is_legacy": False},     # C
        {"id": 7, "protocol_number": "400", "cadcode": "D.1", "state": "pending", "is_legacy": False},
        {"id": 8, "protocol_number": "401", "cadcode": "D.1", "state": "awaiting_field", "is_legacy": False},  # C!
    ]
    for r in rows:
        r.update(kind="systematic", verdict=None, created_at=None, first_sent_at=None, legacy_row=None)
    s, g = m.analyze(rows)
    assert len(g["A"]) == 1 and len(g["B"]) == 1 and set(g["C"]) == {"C.1", "D.1"} and set(g["C!"]) == {"D.1"}
    assert s["B — ისტორიული + ახალი"] == 1
    m.write_xlsx(tmp_path / "d.xlsx", s, g)
    assert "B კანდიდატები" in openpyxl.load_workbook(tmp_path / "d.xlsx").sheetnames


# ── 5. QC ოპერატორის ვინაობა ველისთვის (ახალი ოქმები) ─────────────────────────────────────────────────
def test_field_roles_never_see_the_operator_name(db, people):
    op = make_user(db, "ზურაბ ტესტოპერატორი", D.QC_OPERATOR, email="op9@example.com")
    it = make_item(db, people, "6600001", "202.09.09.09.001.001")
    now = dt.datetime.now()
    it.operator_id, it.state, it.verdict, it.first_sent_at, it.sent_at, it.checked_at = \
        op.id, D.AWAITING_FIELD, D.NEGATIVE, now, now, now
    it.qc_comment = "გეომეტრია გასასწორებელია"
    db.add(QcEvent(item_id=it.id, action="sent", actor_id=op.id, actor_role=D.QC_OPERATOR, to_state=D.AWAITING_FIELD,
                   comment="გეომეტრია გასასწორებელია", at=now))
    db.add(QcEvent(item_id=it.id, action="comment", actor_id=op.id, actor_role=D.QC_OPERATOR, comment="დამატება",
                   at=now))
    db.commit()
    from app.services import notify
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "comment"))
    msg = notify.queue(db, it, ev, op, "comment", base_url="http://testserver/")
    db.commit()
    assert msg is None or ("ტესტოპერატორი" not in (msg.html or "") + (msg.text or "") + msg.subject)
    urls = ["/", "/field", "/field?tab=sporadic", "/field?tab=manager", f"/items/{it.id}", "/api/items",
            f"/api/items/{it.id}", "/api/me", "/notes", "/notes/items", "/stats", "/api/stats?source=all", "/help"]
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[who], role)
        assert "6600001" in c.get(f"/items/{it.id}").text
        for u in urls:
            r = c.get(u)
            assert r.status_code in (200, 404), (role, u, r.status_code)
            assert "ტესტოპერატორი" not in r.text, (role, u)
        assert D.QC_ANON_LABEL in c.get(f"/items/{it.id}").text
    for who, role in (("qcm", D.QC_MANAGER), ("admin", D.ADMIN)):
        assert "ტესტოპერატორი" in login(people[who], role).get(f"/items/{it.id}").text     # QC / ადმინს — სახელით


# ── „შენახული“ / „ყველა“ ჩანართები, რამდენიმე სტატუსი, pagination ─────────────────────────────────────
def test_saved_and_all_tabs_with_multi_state(db, people):
    now = dt.datetime.now()
    items = {}
    for n, (st, draft) in enumerate([(D.PENDING, True), (D.PENDING, False), (D.AWAITING_FIELD, False),
                                     (D.AWAITING_QCM, False), (D.CLOSED, False)]):
        it = make_item(db, people, f"68000{n}", f"c{n}")
        it.state, it.draft_saved_at = st, (now if draft else None)
        it.first_sent_at = None if st == D.PENDING else now
        items[n] = it
    other = make_item(db, people, "6800099", "c99")
    other.operator_id = people["op2"].id                                 # სხვისი — არსად
    db.commit()
    c = login(people["op"], D.QC_OPERATOR)
    saved = c.get("/qc?tab=saved").text
    assert listed_like(saved, "680000") and not listed_like(saved, "680001")
    allp = c.get("/qc?tab=all").text
    assert all(listed_like(allp, f"68000{n}") for n in range(5)) and not listed(allp, "6800099")
    multi = c.get("/qc?tab=all&state=pending_saved&state=awaiting_qcm&state=bogus").text
    assert listed_like(multi, "680000") and listed_like(multi, "680003") and not listed_like(multi, "680001") and not listed_like(multi, "680002")
    from app.routes.common import qs                                     # pagination-ის ბმული — ყველა სტატუსით
    assert qs({"tab": "all", "state": ["pending_saved", "awaiting_qcm"]}, page=2) ==         "tab=all&state=pending_saved&state=awaiting_qcm&page=2"
    assert qs({"tab": "todo", "kind": ""}, page=3) == "tab=todo&page=3"                    # ძველი ქცევა
    two = c.get("/qc?tab=sent&state=awaiting_field&state=awaiting_qcm").text
    assert listed_like(two, "680002") and listed_like(two, "680003")
    todo = c.get("/qc?tab=todo").text
    assert listed_like(todo, "680000") and listed_like(todo, "680001")                         # „გასავლელი“ — უცვლელი


# ── რეპორტები A / B / C — UI-ის რიცხვებთან თანხვედრა ──────────────────────────────────────────────────
def test_reports_match_ui_numbers(db, people):
    from app.services import stats as S
    today = dt.datetime.now(S.TBILISI).date()
    now = dt.datetime.now()
    for n, (v, legacy) in enumerate([(D.NEGATIVE, False), (D.POSITIVE, False), (D.POSITIVE, False),
                                     (D.RECOMMENDATION, False), (D.NEGATIVE, True)]):
        it = make_item(db, people, f"69000{n}", f"c{n}")
        it.state, it.verdict, it.checked_at, it.first_sent_at, it.is_legacy = D.AWAITING_FIELD, v, now, now, legacy
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    q = f"date_from={today}&date_to={today}"
    dec = c.get(f"/api/stats/reports/decisions?{q}").json()              # ნაგულისხმევი წყარო — „ახალი“
    by = {r["key"]: r for r in dec["rows"]}
    assert (by["negative"]["total"], by["positive"]["total"], by["recommendation"]["total"], by["checked"]["total"]) \
        == (1, 2, 1, 4) and by["positive"]["pct"] == 50.0
    ui = c.get(f"/api/stats?{q}").json()
    day = next(d for d in ui["trend_daily"] if d["day"] == today.isoformat())
    assert (day["negative"], day["positive"], day["recommendation"], day["checked"]) == (1, 2, 1, 4)
    assert ui["kpi"]["checked"] == by["checked"]["total"]
    assert c.get(f"/api/stats/reports/decisions?{q}&source=all").json()["rows"][-1]["total"] == 5   # ისტორიული ცალკე
    daily = c.get(f"/api/stats/reports/daily?{q}").json()
    me = next(r for r in daily["rows"] if r["operator_id"] == people["op"].id)
    assert me["values"] == [4] and me["total"] == 4 and me["active_days"] == 1 and me["active_day_avg"] == 4.0
    assert me["negative_pct"] == 25.0 and daily["leave"] == "მონაცემი არ არის"
    tb = next(o for o in ui["trend_by_operator"] if o["id"] == people["op"].id)        # = UI-ის ოპერატორის დღე
    assert tb["checked"] == me["total"] and tb["days"][0]["checked"] == me["values"][0]
    assert me["total"] == S.operator_daily(db, people["op"].id)["today"] - 1      # UI მრიცხველი: ახალი + ისტორიული
    weekly = c.get(f"/api/stats/reports/weekly?{q}").json()
    assert next(r for r in weekly["rows"] if r["operator_id"] == people["op"].id)["total"] == 4
    for kind in ("daily", "weekly", "decisions"):
        x = c.get(f"/stats/reports/{kind}.xlsx?{q}")
        assert x.status_code == 200 and openpyxl.load_workbook(io.BytesIO(x.content)).active.max_row > 2
    assert login(people["op"], D.QC_OPERATOR).get("/stats/reports/daily.xlsx").status_code == 403
    assert login(people["head"], D.HEAD_OF_SERVICE).get("/api/stats/reports/weekly").status_code == 200



# ── „არ ვეთანხმები“: ოპერატორის კომენტარი QC მენეჯერს (QC-ის შიდა) ─────────────────────────────────────
def test_operator_note_to_qcm_is_internal_and_changes_nothing(db, people):
    it = make_item(db, people, "6900101", "c1")
    other = make_item(db, people, "6900102", "c2")
    for x in (it, other):
        x.state, x.verdict, x.first_sent_at, x.qc_comment = D.AWAITING_QCM, D.NEGATIVE, dt.datetime.now(), "ხარვეზი"
    other.operator_id = people["op2"].id
    db.commit()
    before = (it.state, it.verdict, it.version, it.qc_comment, it.code_list)
    c = login(people["op"], D.QC_OPERATOR)
    r = c.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
               data={"action": "operator_note_to_qcm", "comment": "ჩემი არგუმენტი", "once": "synthetic-once-9"})
    assert r.status_code == 303
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert (it.state, it.verdict, it.version, it.qc_comment, it.code_list) == before
    ev = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "operator_note_to_qcm"))
    assert ev.actor_id == people["op"].id and ev.comment == "ჩემი არგუმენტი"
    assert "ჩემი არგუმენტი" in login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    for who, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        cc = login(people[who], role)
        assert "ჩემი არგუმენტი" not in cc.get(f"/items/{it.id}").text + cc.get(f"/api/items/{it.id}").text
    r2 = login(people["op2"], D.QC_OPERATOR).post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
                                                    data={"action": "operator_note_to_qcm", "comment": "x", "once": "o-2"})
    assert r2.status_code == 404                                           # სხვისი ოქმი
    lst = c.get("/qc/disagreements?sub=all")                              # T-067: „ყველა“ — ხედვის არე (საკუთარი)
    assert lst.status_code == 200 and listed(lst.text, "6900101") and not listed(lst.text, "6900102")
    it.state = D.AWAITING_FIELD
    db.commit()
    assert "operator_note_to_qcm" not in available_actions(db, it, people["op"], D.QC_OPERATOR)


def test_export_pending_verdict_alias_and_trend_by_operator(db, people):
    from app.services import stats as S
    now = dt.datetime.now()
    a = make_item(db, people, "6900201", "c1")
    b = make_item(db, people, "6900202", "c2")
    a.assigned_at = now
    a.draft_saved_at = now
    b.state, b.verdict, b.first_sent_at, b.checked_at = D.AWAITING_FIELD, D.RECOMMENDATION, now, now
    db.commit()
    c = login(people["op"], D.QC_OPERATOR)
    today = dt.date.today().isoformat()
    ws = openpyxl.load_workbook(io.BytesIO(c.get(f"/qc/export.xlsx?date_from={today}&state=pending").content)).active
    assert ws.max_row == 2 and ws.cell(2, 1).value == "6900201"
    ws = openpyxl.load_workbook(io.BytesIO(c.get(f"/qc/export.xlsx?date_from={today}&verdict=negative").content)).active
    assert ws.max_row == 1
    assert listed(c.get("/qc?tab=todo&saved=1").text, "6900201") and not listed(c.get("/qc?tab=todo&saved=0").text, "6900201")
    m = login(people["qcm"], D.QC_MANAGER)
    j = m.get(f"/api/stats?date_from={S.tbilisi_date(now)}").json()
    me = next(o for o in j["trend_by_operator"] if o["id"] == people["op"].id)
    assert me["days"][0]["recommendation"] == 1 and me["active_day_avg"] == 1.0
    assert set(j["report_exports"]) == {"daily", "weekly", "decisions"}
    assert "trend_by_operator" not in c.get("/api/stats").json()           # ოპერატორს — არა
    assert m.get("/stats/report.xlsx?type=weekly").status_code == 200


def test_report_export_links_carry_current_filters(db, people):
    j = login(people["qcm"], D.QC_MANAGER).get("/api/stats?source=all&zone=43&date_from=2026-11-01").json()
    url = j["report_exports"]["daily"]
    assert url.startswith("/stats/reports/daily.xlsx?") and "source=all" in url and "zone=43" in url \
        and "date_from=2026-11-01" in url


# ── სპორადული: ზონის / სექტორის მიხედვით, სხვაობა ≤ 1 (სალომე, 2026-11-17) ─────────────────────────────────
def test_sporadic_distribution_keeps_zones_together_with_max_difference_one():
    import random
    from app.services import sporadic as SP
    cads = ([f"202.10.01.01.{b:03d}.001" for b in range(5)] + [f"202.20.02.02.{b:03d}.001" for b in range(4)]
            + [f"202.30.03.03.{b:03d}.001" for b in range(3)] + [f"202.4{z}.01.01.001.001" for z in range(5)])
    recs = [{"cadcode": c} for c in cads]
    for n in (2, 3, 4, 5, 6):
        take, over, assign, loads, opb, blocks = SP.distribute(recs, {o: 0 for o in range(n)}, random.Random(n))
        got = [r["cadcode"] for k in take for r in blocks[k]["recs"]]
        assert sorted(got) == sorted(cads) and not over                       # არაფერი იკარგება / ორდება
        sizes = sorted(loads.values())
        assert sizes[-1] - sizes[0] <= 1, (n, sizes)                          # ბალანსი — მაქსიმუმ 1
        for k in take:                                                        # თითო ოპერატორს — თანმიმდევრული კოდები
            part = [r["cadcode"] for r in blocks[k]["recs"]]
            assert part == sorted(part)
    take, over, assign, loads, opb, blocks = SP.distribute(recs, {o: 0 for o in range(3)}, random.Random(1))
    owners = {}
    for k in take:
        for r in blocks[k]["recs"]:
            owners.setdefault(r["cadcode"].split(".")[1], set()).add(assign[k])
    assert len(owners["10"]) == 1 and len(owners["20"]) == 1      # 17 ოქმი / 3 = 6,6,5 — 5- და 4-ოქმიანი ზონა ერთად რჩება
    take, over, assign, loads, opb, blocks = SP.distribute(recs, {0: 4, 1: 4}, random.Random(1), even=False)
    assert sorted(loads.values()) == [4, 4] and blocks["overflow"]["n"] == 9  # მითითებული რაოდენობა — ზედმეტი ცალკე


def _structure_29():
    """რეალური 29-ოქმიანი ფაილის სტრუქტურა (სინთეტიკური კოდებით): ზონები 5,4,3,2,2 + 13 ერთეული; ზონებში
    სამი 3-ნაწილიანი ჯგუფი 2-ოქმიანი და ერთი 4-ნაწილიანი ჯგუფი 2-ოქმიანი; ბლოკი — ყველა განსხვავებული."""
    c = ["202.51.10.11.001.001", "202.51.10.11.002.001", "202.51.10.12.001.001", "202.51.11.10.001.001",
         "202.51.12.10.001.001",                                                        # ზონა 51 — 5
         "202.52.20.10.001.001", "202.52.20.20.001.001", "202.52.21.10.001.001", "202.52.22.10.001.001",  # 52 — 4
         "202.53.30.10.001.001", "202.53.30.20.001.001", "202.53.31.10.001.001",        # 53 — 3
         "202.54.10.10.001.001", "202.54.11.10.001.001", "202.55.10.10.001.001", "202.55.12.10.001.001"]
    c += [f"202.{60 + z}.10.10.001.001" for z in range(13)]
    return c


def test_sporadic_29_structure_balanced_and_grouped():
    import random
    from collections import defaultdict
    from app.services import sporadic as SP
    cads = _structure_29()
    assert len(cads) == 29
    for n in (12, 10, 7, 5, 3):
        take, over, assign, loads, opb, blocks = SP.distribute([{"cadcode": x} for x in cads], {o: 0 for o in range(n)},
                                                               random.Random(n))
        sizes = sorted(loads.values())
        assert not over and sum(sizes) == 29 and sizes[-1] - sizes[0] <= 1, (n, sizes)
        owner = defaultdict(set)
        for k in take:
            for r in blocks[k]["recs"]:
                for lvl in (4, 3, 2):
                    owner[(lvl, ".".join(r["cadcode"].split(".")[:lvl]))].add(assign[k])
        assert all(len(v) == 1 for (lvl, _), v in owner.items() if lvl >= 3), n      # სექტორი არასოდეს იყოფა
        # ოპტიმალურობა: ყველა დასაშვები ზომების რიგი (n ნაწილი, base / base+1) — უკეთესი ჭრა არ არსებობს
        from itertools import combinations
        srt = sorted(cads, key=SP.cad_key)
        base, extra = divmod(29, n)

        def cost(sz):
            cuts = [sum(sz[:i + 1]) for i in range(len(sz) - 1)]
            return sum(SP._cut_cost(srt[p - 1], srt[p]) for p in cuts if 0 < p < 29)
        best = min(cost([base + (i in big) for i in range(n)]) for big in combinations(range(n), extra))
        assert cost(SP._even_sizes(srt, n)) == best, n


def test_sporadic_hierarchical_sort_and_capped_sizes():
    from app.services import sporadic as SP
    xs = ["202.10.1.1.1.1", "202.9.1.1.1.1", "202.9.1.10.1.1", "202.9.1.2.1.1"]
    assert sorted(xs, key=SP.cad_key) == ["202.9.1.1.1.1", "202.9.1.2.1.1", "202.9.1.10.1.1", "202.10.1.1.1.1"]
    assert SP._capped_sizes(12, [10, 10, 10]) == [4, 4, 4]
    assert SP._capped_sizes(12, [2, 10, 10]) == [2, 5, 5]
    assert SP._capped_sizes(7, [3, 3, 3]) == [3, 2, 2] or sorted(SP._capped_sizes(7, [3, 3, 3])) == [2, 2, 3]


def test_sporadic_preview_equals_confirm_and_overflow_blocks_confirm(db, people, tmp_path):
    _team(db, people)
    sv, sv2 = people["sv"].full_name, people["sv2"].full_name
    rows = [(7300000 + n, f"202.{10 + n % 4}.01.{n:02d}.001.001", sv if n % 2 else sv2) for n in range(10)]
    recs = sporadic.read_file(_xlsx(tmp_path / "s.xlsx", rows))
    ops = {str(people["op"].id): 0, str(people["op2"].id): 0}
    pv = sporadic.prepare_list(db, recs, {"operators": ops, "seed": 11})
    assert sorted(o["protocols"] for o in pv["operators"]) == [5, 5] and not pv.get("blocked")
    planned = {r["protocol"]: r["operator_id"] for r in pv["rows"]}
    sporadic.confirm(db, pv["token"], people["qcm"], D.QC_MANAGER)
    made = {i.protocol_number: i.operator_id for i in db.scalars(select(QcItem).where(QcItem.kind == D.SPORADIC))}
    assert made == planned                                                  # preview = საბოლოო
    rows2 = [(7400000 + n, f"202.20.01.{n:02d}.001.001", sv) for n in range(6)]
    recs2 = sporadic.read_file(_xlsx(tmp_path / "s2.xlsx", rows2))
    pv2 = sporadic.prepare_list(db, recs2, {"operators": {str(people["op"].id): 2, str(people["op2"].id): 2}})
    assert pv2["counts"]["overflow"] == 2 and pv2["blocked"]
    with pytest.raises(ValueError, match="მაქსიმუმში"):
        sporadic.confirm(db, pv2["token"], people["qcm"], D.QC_MANAGER)
    assert db.scalar(select(func.count()).select_from(QcItem).where(QcItem.protocol_number.like("74000%"))) == 0
