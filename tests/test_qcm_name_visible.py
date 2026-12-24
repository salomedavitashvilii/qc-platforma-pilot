# -*- coding: utf-8 -*-
"""✅ სალომე, 2026-12-24: QC მენეჯერის როლით შესრულებული მოქმედება ამზომველს და საველე მენეჯერს ავტორის სრული
სახელით და როლით („QC მენეჯერი“) უჩანს. წესი მოქმედების როლს ეყრდნობა (`actor_role`), არა ადამიანს, სახელს ან ID-ს.

  • QC ოპერატორი და ადმინი — ისევ „ხარისხის კონტროლი“;
  • მოქმედების როლი უცნობია (ძველი ჩანაწერი) — ანონიმური, მომხმარებლის დღევანდელი QC მენეჯერის როლის მიუხედავად;
  • „ამ ოქმს ახლა ხსნის“ (presence) მოქმედება არ არის — QC მენეჯერიც ანონიმურია.

არხები: ოქმის ისტორია (HTML), API, სისტემის შიდა ფოსტა, ელფოსტა, რეაგირების ისტორია. მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import domain as D
from app.main import app
from app.models import Presence, QcEvent, QcItem
from app.services import mail, notify, response_history
from tests.conftest import ctx as mk_ctx, make_item, make_user
from tests.test_decision_change import _do

ORIGIN = {"origin": "http://testserver"}
FIELD = [("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)]
QCM = "Levan Qcm-Named"
QCM2 = "Nato Qcm-Second"                      # „მომავალი“ QC მენეჯერი — კოდში არსად არ არის ჩამოთვლილი
OP = "Tamar Qcop-Hidden"
ADMIN = "Irakli Admin-Hidden"
OLD_NOTE = "ძველი ჩანაწერი როლის გარეშე"
WHO = re.compile(r'<div class="who">(.*?)</div>', re.S)


def sign(name):
    return f"{name} · {D.ROLE_SHORT[D.QC_MANAGER]}"


def client(user, role):
    c = TestClient(app)
    r = c.post("/login/demo", data={"user_id": str(user.id), "role": role}, headers=ORIGIN, follow_redirects=False)
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    return c


@pytest.fixture(autouse=True)
def no_smtp(monkeypatch):
    monkeypatch.setattr(notify, "SMTP_HOST", "")

    def _boom(msg):
        raise AssertionError("SMTP-ზე გაგზავნა ტესტში არ უნდა მოხდეს")
    monkeypatch.setattr(notify, "_send", _boom)


@pytest.fixture()
def qw(db, people):
    people["qcm"].full_name = QCM
    op = make_user(db, OP, D.QC_OPERATOR)
    admin = make_user(db, ADMIN, D.ADMIN)
    qcm2 = make_user(db, QCM2, D.QC_MANAGER)
    db.commit()
    it = make_item(db, people, protocol="6300001", cad="202.51.12.40.630.001")
    it.kind = D.SPORADIC                                       # ამზომველის შიდა ფოსტა: sv_needs
    it.operator_id = op.id
    db.commit()
    _do(db, it, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია")
    _do(db, it, people["qcm"], D.QC_MANAGER, "comment", comment="QC მენეჯრის შენიშვნა", once="q1")
    _do(db, it, qcm2, D.QC_MANAGER, "comment", comment="მეორე QC მენეჯრის შენიშვნა", once="q2")
    _do(db, it, admin, D.ADMIN, "comment", comment="ადმინის შენიშვნა", once="a1")
    _do(db, it, op, D.QC_OPERATOR, "comment", comment="ოპერატორის შენიშვნა", once="o1")
    db.refresh(it)
    at = dt.datetime.now()
    # ძველი ჩანაწერი: ავტორი დღეს QC მენეჯერია, მოქმედების როლი კი ჩაწერილი არ არის
    old = QcEvent(item_id=it.id, at=at, actor_id=people["qcm"].id, actor_role=None, action="comment",
                  from_state=it.state, to_state=it.state, comment=OLD_NOTE)
    # QC მენეჯრის ველზე გაგზავნა (sporadic → awaiting_field) — ამზომველის „სპორადული ოქმი შემოწმდა“ წერილი
    sent = QcEvent(item_id=it.id, at=at, actor_id=people["qcm"].id, actor_role=D.QC_MANAGER, action="qc_returned",
                   from_state=D.AWAITING_QC, to_state=D.AWAITING_FIELD, comment="ისევ აკლია")
    sent_old = QcEvent(item_id=it.id, at=at, actor_id=people["qcm"].id, actor_role=None, action="qc_returned",
                       from_state=D.AWAITING_QC, to_state=D.AWAITING_FIELD, comment="ისევ აკლია (ძველი)")
    db.add_all([old, sent, sent_old,
                Presence(item_id=it.id, user_id=people["qcm"].id, role=D.QC_MANAGER, last_seen=at)])
    db.commit()
    return {"it": it, "op": op, "admin": admin, "qcm2": qcm2, "old": old, "sent": sent, "sent_old": sent_old}


def _who_lines(html):
    return [" ".join(re.sub(r"<[^>]+>", " ", m).split()) for m in WHO.findall(html)]


@pytest.mark.parametrize("who,role", FIELD)
def test_item_history_names_qc_managers_only(db, people, qw, who, role):
    html = client(people[who], role).get(f"/items/{qw['it'].id}").text
    lines = _who_lines(html)
    assert any(ln.startswith(sign(QCM)) for ln in lines), lines
    assert any(ln.startswith(sign(QCM2)) for ln in lines), lines           # ახალი QC მენეჯერიც — ავტომატურად
    flat = " ".join(html.split())
    for name in (OP, ADMIN):                                                 # ოპერატორი / ადმინი — ისევ ანონიმური
        assert name not in flat
    # QC მენეჯრის სახელი მხოლოდ „სახელი · QC მენეჯერი“ ფორმით: ძველი (როლის გარეშე) ჩანაწერი და presence — არა
    assert flat.replace(sign(QCM), "").count(QCM) == 0
    assert sum(ln.startswith(sign(QCM)) for ln in lines) == 2              # კომენტარი + qc_returned; ძველი ორი — არა
    anon_lines = [ln for ln in lines if ln.startswith(D.QC_ANON_LABEL)]
    assert len(anon_lines) >= 5                                              # გაგზავნა, ადმინი, ოპერატორი, ძველი ორი
    assert not [ln for ln in anon_lines if D.ROLE_SHORT[D.QC_MANAGER] in ln or D.ROLE_SHORT[D.QC_OPERATOR] in ln]


@pytest.mark.parametrize("who,role", FIELD)
def test_api_history_role_only_for_known_qc_manager_role(db, people, qw, who, role):
    c = client(people[who], role)
    hist = c.get(f"/api/items/{qw['it'].id}").json()["history"]
    by_comment = {h["comment"]: h for h in hist}
    assert by_comment["QC მენეჯრის შენიშვნა"].get("role") == D.QC_MANAGER
    assert by_comment["მეორე QC მენეჯრის შენიშვნა"].get("role") == D.QC_MANAGER
    for c_ in ("ადმინის შენიშვნა", "ოპერატორის შენიშვნა", OLD_NOTE):
        assert "role" not in by_comment[c_], c_
    others = c.get(f"/api/presence?ids={qw['it'].id}").json()[str(qw["it"].id)]
    assert {"name": D.QC_ANON_LABEL} in others and QCM not in str(others)   # presence — ანონიმური


def test_inbox_letters_author(db, people, qw, monkeypatch):
    rows = [x for x in mail.letters(db, mk_ctx(people["sv"], D.SURVEYOR)) if x["kind"] == "sv_needs"]
    authors = {x["id"]: x["author"] for x in rows}
    by = {e.id: e for e in db.scalars(select(QcEvent).where(QcEvent.item_id == qw["it"].id))}
    assert f"e{qw['sent'].id}" in authors and f"e{qw['sent_old'].id}" not in authors   # უცნობი როლი — წერილი არც იქმნება
    for lid, author in authors.items():
        e = by[int(lid[1:])]
        if e.actor_role == D.QC_MANAGER:
            assert author == sign(e.actor.full_name), lid
        else:
            assert author == D.QC_ANON_LABEL, lid
    assert {a for a in authors.values()} == {sign(QCM), sign(QCM2), D.QC_ANON_LABEL}
    monkeypatch.setattr(mail, "ENABLED", True)
    page = client(people["sv"], D.SURVEYOR).get("/mail")
    assert page.status_code == 200
    flat = " ".join(page.text.split())
    assert sign(QCM) in flat and OP not in flat and ADMIN not in flat


def test_email_sender_name_follows_action_role(db, people, qw):
    to = [people["mgr"]]
    assert notify.sender_name(qw["sent"], people["qcm"], to) == sign(QCM)
    assert notify.sender_name(qw["sent_old"], people["qcm"], to) == D.QC_ANON_LABEL
    op_ev = db.scalar(select(QcEvent).where(QcEvent.item_id == qw["it"].id, QcEvent.action == "sent"))
    assert notify.sender_name(op_ev, qw["op"], to) == D.QC_ANON_LABEL
    assert notify.sender_name(qw["sent"], people["qcm"], [people["op2"]]) == QCM   # QC ადრესატი — როლის მინაწერი არა
    msg = notify.queue(db, db.get(QcItem, qw["it"].id), qw["sent"], people["qcm"], "qc_returned",
                       base_url="http://x/")
    db.commit()
    assert msg is not None
    for body in (msg.text, msg.html):
        assert f"გამომგზავნი: {sign(QCM)}" in body and OP not in body and ADMIN not in body


@pytest.mark.parametrize("who,role", FIELD)
def test_response_history_author(db, people, qw, who, role):
    rh = response_history.history(db, mk_ctx(people[who], role), qw["it"])
    authors = {x["comment"]: x["author"] for x in rh if x["kind"] == "qc_return"}
    assert authors["ისევ აკლია"] == sign(QCM)
    assert authors["ისევ აკლია (ძველი)"] == D.QC_ANON_LABEL


def test_qc_side_unchanged(db, people, qw):
    rh = response_history.history(db, mk_ctx(people["qcm"], D.QC_MANAGER), qw["it"])
    assert {x["author"] for x in rh if x["kind"] == "qc_return"} == {QCM}     # QC-ს — სახელი, მინაწერის გარეშე
    html = client(people["qcm"], D.QC_MANAGER).get(f"/items/{qw['it'].id}").text
    flat = " ".join(html.split())
    assert sign(QCM) in flat and OP in flat and ADMIN in flat
