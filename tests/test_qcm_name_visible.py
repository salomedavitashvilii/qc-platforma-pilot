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
from app.services import anon, mail, notify, response_history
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
    # conftest-ის სახელები („ოპერატორი ერთი“, „ადმინი“) როლის სიტყვებს ემთხვევა — ნიღაბი ტექსტში მათაც ფარავს
    people["op"].full_name, people["op2"].full_name, people["admin"].full_name = \
        "Oto Qcop-Conf", "Ia Qcop-Conf", "Ada Admin-Conf"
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


# ── Codex QA NO-GO (2026-12-24): P1 — API-ის თავისუფალი ტექსტი და უცნობი როლი; P2 — ავტორი API-ის ისტორიაში ──────────
EXQC = "Gela Exqc-Former"                     # ყოფილი QC თანამშრომელი — დღეს მხოლოდ ამზომველია
UNKNOWN = {"U1": None, "U2": "", "U3": "bogus", "U4": "system"}


@pytest.fixture()
def pw(db, people, qw):
    op, admin = qw["op"], qw["admin"]
    exqc = make_user(db, EXQC, D.SURVEYOR)
    db.commit()
    it = make_item(db, people, protocol="6300002", cad="202.51.12.40.630.002")
    it.operator_id = op.id
    db.commit()
    _do(db, it, op, D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment=f"საზღვარი არასწორია — {OP} და {ADMIN} შეამოწმეს")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment=f"{OP}-ს ვუთხარით")
    _do(db, it, admin, D.ADMIN, "comment", comment=f"ადმინი: {OP}-მა იცის", once="pa")
    _do(db, it, people["qcm"], D.QC_MANAGER, "comment", comment=f"QC მენეჯერი: {ADMIN} ეთანხმება", once="pq")
    db.refresh(it)
    at = dt.datetime.now()
    who = {"U1": exqc, "U2": op, "U3": people["qcm"], "U4": exqc}
    db.add_all([QcEvent(item_id=it.id, at=at, actor_id=who[k].id, actor_role=r, action="comment",
                        from_state=it.state, to_state=it.state, comment=k) for k, r in UNKNOWN.items()])
    db.commit()
    return {"it": it, "exqc": exqc}


def _no_qc_staff_names(text):
    return [t for t in ("Tamar", "Qcop-Hidden", "Irakli", "Admin-Hidden") if t in text]


@pytest.mark.parametrize("who,role", FIELD)
def test_api_masks_qc_staff_names_in_free_text(db, people, pw, who, role):
    r = client(people[who], role).get(f"/api/items/{pw['it'].id}")
    assert r.status_code == 200
    d = r.json()
    assert not _no_qc_staff_names(r.text), _no_qc_staff_names(r.text)
    assert d["qc_comment"].startswith("საზღვარი არასწორია") and d["qc_comment"].count(D.QC_ANON_LABEL) == 2
    assert d["field_comment"].endswith("ვუთხარით") and D.QC_ANON_LABEL in d["field_comment"]
    adm = next(h["comment"] for h in d["history"] if (h["comment"] or "").startswith("ადმინი:"))
    qcm = next(h["comment"] for h in d["history"] if (h["comment"] or "").startswith("QC მენეჯერი:"))
    assert D.QC_ANON_LABEL in adm and D.QC_ANON_LABEL in qcm


def test_api_qc_side_text_unchanged(db, people, pw):
    d = client(people["qcm"], D.QC_MANAGER).get(f"/api/items/{pw['it'].id}").json()
    assert OP in d["qc_comment"] and ADMIN in d["qc_comment"] and OP in d["field_comment"]
    assert {h.get("author") for h in d["history"]} >= {OP, ADMIN, QCM}


@pytest.mark.parametrize("who,role", FIELD)
def test_api_history_author_follows_page_rule(db, people, pw, who, role):
    hist = client(people[who], role).get(f"/api/items/{pw['it'].id}").json()["history"]
    by = {h["action"] + ":" + str(h.get("comment")): h for h in hist}
    qcm_ev = next(h for h in hist if (h["comment"] or "").startswith("QC მენეჯერი:"))
    assert qcm_ev["author"] == QCM and qcm_ev["role"] == D.QC_MANAGER
    adm_ev = next(h for h in hist if (h["comment"] or "").startswith("ადმინი:"))
    assert adm_ev["author"] == D.QC_ANON_LABEL and "role" not in adm_ev
    sent = next(h for h in hist if h["action"] == "sent")
    assert sent["author"] == D.QC_ANON_LABEL and "role" not in sent
    resp = next(h for h in hist if h["action"] == "field_responded")
    assert resp["author"] == people["sv"].full_name and resp["role"] == D.SURVEYOR
    assert by                                                               # ისტორია ცარიელი არ არის


@pytest.mark.parametrize("who,role", FIELD)
def test_unknown_or_invalid_role_stays_anonymous(db, people, pw, who, role):
    """ცარიელი / უცნობი / არავალიდური როლი — ანონიმური, დღევანდელი როლის მიუხედავად (ყოფილი QC = დღეს ამზომველი)."""
    for r in UNKNOWN.values():
        assert anon.actor_name(role, pw["exqc"], r) == D.QC_ANON_LABEL
        assert anon.actor_label(role, pw["exqc"], r) == D.QC_ANON_LABEL
    c = client(people[who], role)
    hist = c.get(f"/api/items/{pw['it'].id}").json()["history"]
    for k in UNKNOWN:
        h = next(x for x in hist if x["comment"] == k)
        assert h["author"] == D.QC_ANON_LABEL and "role" not in h, (k, h)
    html = c.get(f"/items/{pw['it'].id}").text
    flat = " ".join(html.split())
    assert EXQC not in flat
    lines = _who_lines(html)
    assert sum(ln.startswith(D.QC_ANON_LABEL) for ln in lines) >= 6         # 4 უცნობი + გაგზავნა + ადმინი
    assert not any(ln.startswith(sign(QCM)) and "U3" in ln for ln in lines)
    # ცნობილი არა-QC როლი — სახელით, როგორც დღემდე
    assert anon.actor_name(role, pw["exqc"], D.SURVEYOR) == EXQC


# ── UI = API (სალომე, 2026-12-24): ნიღაბი ახალ ოქმზეც — ბარათი, ისტორია, შიდა ფოსტა, ელფოსტა ──────────────────────────
@pytest.mark.parametrize("who,role", FIELD)
def test_ui_masks_qc_staff_names_like_api(db, people, pw, who, role):
    c = client(people[who], role)
    d = c.get(f"/api/items/{pw['it'].id}").json()
    html = c.get(f"/items/{pw['it'].id}").text
    flat = " ".join(html.split())
    assert not _no_qc_staff_names(flat), _no_qc_staff_names(flat)
    assert d["qc_comment"] in flat and d["field_comment"] in flat            # იგივე ნიღბიანი ტექსტი, რაც API-ში
    for h in d["history"]:
        if h["comment"] and h["comment"] not in UNKNOWN:
            assert " ".join(h["comment"].split()) in flat, h["comment"]
    assert sign(QCM) in flat                                                  # QC მენეჯერის მოქმედება — სახელით
    qc = " ".join(client(people["qcm"], D.QC_MANAGER).get(f"/items/{pw['it'].id}").text.split())
    assert OP in qc and ADMIN in qc                                           # QC-ს — უცვლელად


@pytest.mark.parametrize("who,role", FIELD)
def test_inbox_and_email_text_masked(db, people, pw, who, role, monkeypatch):
    it = db.get(QcItem, pw["it"].id)
    ev = QcEvent(item_id=it.id, at=dt.datetime.now(), actor_id=people["mgr"].id, actor_role=D.FIELD_MANAGER,
                 action="manager_rejected", from_state=it.state, to_state=it.state, comment=f"{OP}-მა თქვა, გაასწორეთ")
    db.add(ev)
    db.commit()
    rows = [x for x in mail.letters(db, mk_ctx(people["sv"], D.SURVEYOR)) if x["id"] == f"e{ev.id}"]
    assert rows and D.QC_ANON_LABEL in rows[0]["comment"] and not _no_qc_staff_names(rows[0]["comment"])
    adm = db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.actor_role == D.ADMIN))
    msg = notify.queue(db, it, adm, adm.actor, "comment", base_url="http://x/")
    db.commit()
    assert msg is not None
    for body in (msg.text, msg.html, msg.subject):
        assert not _no_qc_staff_names(body), _no_qc_staff_names(body)
    assert D.QC_ANON_LABEL in msg.text
    monkeypatch.setattr(mail, "ENABLED", True)
    page = " ".join(client(people[who], role).get("/mail").text.split())
    assert not _no_qc_staff_names(page)


# ── Codex QA (2026-12-24): manager_visa_comment და ავტორის გარეშე ძველი მოვლენა უცნობი როლით ──────────────────────────
VISA = "ვიზა დადასტურდა"


def _who_of(html, comment):
    """ისტორიის ის „who“ ხაზი, რომელსაც უშუალოდ ეს კომენტარი მოსდევს (ტეგების გარეშე)."""
    m = re.search(r'<div class="who">((?:(?!<div class="who">).)*?)</div>\s*<div class="text quote u-fs13">'
                  + re.escape(comment) + "</div>", html, re.S)
    assert m, comment
    return " ".join(re.sub(r"<[^>]+>", " ", m.group(1)).split())


@pytest.mark.parametrize("who,role", FIELD)
def test_manager_visa_comment_masked_like_api(db, people, pw, who, role):
    it = pw["it"]
    it.manager_visa_comment = f"{VISA} — {OP} და {ADMIN} ინფორმირებულია"
    db.commit()
    from app.services import legacy_privacy
    view = legacy_privacy.item_for(role, db, it)
    assert view.manager_visa_comment.startswith(VISA) and view.manager_visa_comment.count(D.QC_ANON_LABEL) == 2
    assert not _no_qc_staff_names(view.manager_visa_comment)
    flat = " ".join(client(people[who], role).get(f"/items/{it.id}").text.split())
    assert view.manager_visa_comment in flat                                  # გვერდზე — იგივე ნიღბიანი ტექსტი
    assert not _no_qc_staff_names(flat), _no_qc_staff_names(flat)
    qc = " ".join(client(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text.split())
    assert f"{VISA} — {OP} და {ADMIN}" in qc                                  # QC-ს — უცვლელად
    assert legacy_privacy.item_for(D.QC_MANAGER, db, it).manager_visa_comment == it.manager_visa_comment


@pytest.fixture()
def nw(db, pw):
    """ავტორის გარეშე ძველი მოვლენები: უცნობი / არავალიდური როლი (N1, N2) და სისტემის მოვლენა — როლიც ცარიელი (N0)."""
    it = pw["it"]
    at = dt.datetime.now()
    db.add_all([QcEvent(item_id=it.id, at=at, actor_id=None, actor_role=r, action="comment",
                        from_state=it.state, to_state=it.state, comment=k)
                for k, r in (("N1", "unknown"), ("N2", "bogus"), ("N0", None))])
    db.commit()
    return pw


@pytest.mark.parametrize("who,role", FIELD)
def test_actorless_unknown_role_is_anonymous(db, people, nw, who, role):
    for r in ("unknown", "bogus", D.QC_OPERATOR, D.ADMIN):
        assert anon.hidden(role, None, r) and anon.actor_name(role, None, r) == D.QC_ANON_LABEL
    assert not anon.hidden(role, None, None) and not anon.hidden(role, None, "")    # სისტემის მოვლენა
    c = client(people[who], role)
    hist = c.get(f"/api/items/{nw['it'].id}").json()["history"]
    for k in ("N1", "N2"):
        h = next(x for x in hist if x["comment"] == k)
        assert h["author"] == D.QC_ANON_LABEL and "role" not in h, (k, h)
    n0 = next(x for x in hist if x["comment"] == "N0")
    assert "author" not in n0 and n0.get("role") is None
    assert not any(h.get("role") in ("unknown", "bogus") for h in hist)
    html = c.get(f"/items/{nw['it'].id}").text
    for k in ("N1", "N2"):
        assert _who_of(html, k) == D.QC_ANON_LABEL, (k, _who_of(html, k))
    assert _who_of(html, "N0") == "სისტემა"
    assert not any("unknown" in ln or "bogus" in ln for ln in _who_lines(html))


def test_actorless_unknown_role_qc_side_no_raw_role(db, people, nw):
    html = client(people["qcm"], D.QC_MANAGER).get(f"/items/{nw['it'].id}").text
    for k in ("N1", "N2", "N0"):
        assert _who_of(html, k) == "სისტემა", (k, _who_of(html, k))         # ნედლი „unknown“ არც QC-ს გვერდზე
