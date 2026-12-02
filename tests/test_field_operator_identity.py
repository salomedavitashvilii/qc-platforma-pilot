# -*- coding: utf-8 -*-
"""🔐 P1 privacy (2026-11-20): ამზომველი და საველე მენეჯერი QC ოპერატორის ვინაობას (სახელი, გვარი, user ID) ვერ
იღებენ პლატფორმის არცერთი GET პასუხით — HTML (მათ შორის დამალული ელემენტები / data-*), JSON, HTMX ნაწილი, Excel —
და არც ელფოსტით. ყველა GET მარშრუტი ავტომატურად იკრიფება app.routes-იდან. ველის საკუთარი სახელები — რჩება.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import io
import re
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import config
from app import domain as D
from app.main import app
from app.models import EmailMessage, ItemPerson, Presence, QcEvent
from tests.conftest import make_item, make_user
from tests.test_decision_change import _do

OP_NAME = "ზურაბ ქვრივიშვილი"                         # გამოგონილი QC ოპერატორი — უნიკალური ტოკენები
TOKENS = ("ზურაბ", "ქვრივიშვილ")
FIELD = ((("sv",), D.SURVEYOR), (("mgr",), D.FIELD_MANAGER))
SKIP_PREFIX = ("/static", "/docs", "/redoc", "/openapi", "/logout", "/login", "/auth", "/view-as")


def login(user, role):
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/login/demo", data={"user_id": user.id, "role": role}, headers={"origin": "http://testserver"},
                  follow_redirects=False).status_code == 303
    return c


@pytest.fixture()
def world(db, people, monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)
    op = make_user(db, OP_NAME, D.QC_OPERATOR, email="opx@example.com")
    db.commit()
    items = []

    def mk(proto, cad):
        it = make_item(db, people, protocol=proto, cad=cad)
        it.operator_id = op.id
        db.commit()
        items.append(it)
        return it

    # 1) ჩვეულებრივი: გაგზავნა → „შესწორდა“ → QC-ის დაბრუნება (წერილით) → ველზე
    a = mk("6107001", "202.51.12.40.701.001")
    _do(db, a, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია")
    _do(db, a, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED)
    _do(db, a, op, D.QC_OPERATOR, "qc_return", comment="ისევ აკლია", notify="on")
    _do(db, a, op, D.QC_OPERATOR, "comment", comment="ოპერატორის კომენტარი", once="c1", notify="on")
    _do(db, a, op, D.QC_OPERATOR, "edit", qc_comment="ფოტო აკლია", surveyors=[str(people["sv"].id),
                                                                             str(people["sv2"].id)])
    # 2) დავა: „არ ვეთანხმები“ → მენეჯერი → QC მენეჯერი → ხარვეზი რჩება
    b = mk("6107002", "202.51.12.40.702.001")
    _do(db, b, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="საზღვარი")
    _do(db, b, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები")
    _do(db, b, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    _do(db, b, op, D.QC_OPERATOR, "operator_dispute_stand", comment="რჩება")       # T-063: ჯერ ოპერატორი
    _do(db, b, op, D.QC_OPERATOR, "operator_note_to_qcm", comment="შიდა შენიშვნა", once="n1")
    _do(db, b, people["qcm"], D.QC_MANAGER, "qcm_stand", comment="ხარვეზი რჩება")
    # 3) ისტორიული Excel: ფურცელი = ოპერატორის სახელი; სახელი თავისუფალ ტექსტში; მიგრაციის წინა პასუხი
    c = mk("6107003", "202.51.12.40.703.001")
    c.is_legacy, c.legacy_source, c.verdict = True, f"xlsx:{OP_NAME}", D.NEGATIVE
    c.first_sent_at = c.sent_at = dt.datetime(2026, 9, 1)
    c.state, c.manager_required = D.AWAITING_FIELD, True
    c.qc_comment = f"{OP_NAME}: საზღვარი არასწორია"
    c.returned_comment = f"ქვრივიშვილმა დააბრუნა — ისევ არ არის გასწორებული"
    c.field_comment = f"ზურაბს ვუთხარით"
    c.legacy_extra = {"operator_name": OP_NAME, "raw": [["A", "ოპერატორი", OP_NAME]]}
    db.add(QcEvent(item_id=c.id, at=dt.datetime(2026, 9, 1), action="legacy_import", to_state=D.AWAITING_FIELD,
                   approx=True, comment=f"ისტორიული Excel — {OP_NAME}, სტრიქონი 7",
                   data={"import_run": 1, "row": f"{OP_NAME}:7", "raw": [["A", "x", OP_NAME]]}))
    db.add(QcEvent(item_id=c.id, at=dt.datetime(2026, 11, 20), actor_role="system", action="state_migrated",
                   from_state=D.RETURNED_TO_MANAGER, to_state=D.AWAITING_FIELD,
                   data={"tag": "t", "prev": {"field_response": D.R_ACKNOWLEDGE,
                                              "field_comment": f"{OP_NAME}-ს ვუთხარით",
                                              "field_responder_id": people["sv"].id}}))
    # 4) ოპერატორი ახლა ხსნის ოქმს (presence)
    db.add(Presence(item_id=a.id, user_id=op.id, role=D.QC_OPERATOR, last_seen=dt.datetime.now()))
    db.commit()
    return {"op": op, "items": items}


def bodies(resp):
    ct = resp.headers.get("content-type", "")
    raw = resp.content
    if "spreadsheet" in ct or raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            return " ".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml"))
    return raw.decode("utf-8", "ignore")


def leaks(text, op):
    found = [t for t in TOKENS if t in text]
    oid = op.id
    for pat in (rf'operator_id"?\s*[:=]\s*"?{oid}\b', rf'/users/{oid}\b', rf'user_id={oid}\b',
                rf'data-(?:user|operator|uid|actor)[-a-z]*="{oid}"', rf'"(?:operator|actor)(?:_id)?":\s*{oid}\b'):
        if re.search(pat, text):
            found.append(pat)
    return found


def urls(items, op=None, db=None):
    """ყველა GET მარშრუტი: უპარამეტრო — პირდაპირ; {item_id}/{iid}/{id} — თითო ოქმზე; სხვა პარამეტრი — გამოტოვება."""
    def flat(routes):
        for r in routes:
            sub = getattr(r, "original_router", None)          # FastAPI: include_router → _IncludedRouter
            if sub is not None:
                yield from flat(sub.routes)
            else:
                yield r

    out, skipped = [], []
    for r in flat(app.routes):
        if "GET" not in (getattr(r, "methods", None) or ()) or r.path.startswith(SKIP_PREFIX):
            continue
        params = re.findall(r"{([^}:]+)", r.path)
        if not params:
            out.append(r.path)
        elif len(params) == 1 and params[0] in ("item_id", "iid", "id"):
            out += [re.sub(r"{[^}]+}", str(i.id), r.path) for i in items]
        else:
            skipped.append(r.path)
    extra = ["/field?tab=" + t for t in ("systematic", "sporadic", "disagree", "visa", "legacy", "cc")]
    extra += ["/field?tab=systematic&protocol=6107003", "/field?tab=systematic&state=closed",
              "/field?tab=systematic&rtype=migrated", "/api/items?per=50", "/stats?kind=systematic"]
    extra += [f"/items/{i.id}?back=/field" for i in items]
    # პარამეტრიანი: ოპერატორის პროფილი / ID, ელფოსტა, სტატისტიკის რეპორტები (JSON + Excel)
    from app.services import stat_reports as SR
    if op is not None:
        extra += [f"/admin/users/{op.id}", f"/api/users/{op.id}", f"/users/{op.id}"]
    for k in SR.KINDS:
        extra += [f"/api/stats/reports/{k}", f"/stats/reports/{k}.xlsx"]
    if db is not None:
        extra += [f"/admin/emails/{m.id}" for m in db.scalars(select(EmailMessage))]
    return list(dict.fromkeys(out + extra)), skipped


@pytest.mark.parametrize("who,role", [(w[0], r) for w, r in FIELD])
def test_field_role_never_receives_qc_operator_identity(db, people, world, who, role):
    op, items = world["op"], world["items"]
    c = login(people[who], role)
    targets, skipped = urls(items, op, db)
    bad, ok200 = {}, 0
    for u in targets:
        for hx in (False, True):
            r = c.get(u, headers={"hx-request": "true"} if hx else {}, follow_redirects=True)
            ok200 += r.status_code == 200
            f = leaks(bodies(r), op)
            if f:
                bad[f"{u}{' [hx]' if hx else ''} ({r.status_code})"] = f
    # ველის საკუთარი სახელი რჩება (შეზღუდვა მხოლოდ QC ოპერატორზეა)
    own = c.get(f"/items/{items[0].id}").text
    assert people["sv"].full_name in own
    # ელფოსტა ამ მომხმარებლისთვის
    for m in db.scalars(select(EmailMessage).where(EmailMessage.to_user_id == people[who].id)):
        f = leaks(f"{m.subject} {m.html} {m.text}", op)
        if f:
            bad[f"email #{m.id} {m.kind}"] = f
    print(f"\n{role}: {len(targets)} URL x2 (plain + HTMX), 200 OK = {ok200}; skipped (other params): {skipped}")
    assert not bad, bad


def test_qc_side_still_sees_operator_name(db, people, world):
    html = login(people["qcm"], D.QC_MANAGER).get(f"/items/{world['items'][0].id}").text
    assert OP_NAME in html
