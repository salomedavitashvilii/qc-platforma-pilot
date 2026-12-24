# -*- coding: utf-8 -*-
"""HOTFIX 2026-12-09: QC მენეჯრის / ადმინის პირდაპირი „დაბრუნების“ მიზეზი ამზომველსა და საველე მენეჯერს ოქმის ბარათზე უჩანს
(„QC-ის შენიშვნა — რა დარჩა გასასწორებელი“), ავტორის გარეშე. ოპერატორის მოთხოვნის შიდა მიზეზი — არა. ბაზა არ იცვლება.
მხოლოდ გამოგონილი მონაცემი."""
import pytest
from sqlalchemy import select

from app import config
from app import domain as D
from app.models import DecisionChangeRequest, QcEvent, QcItem
from app.services import decision_change as C
from tests.test_decision_change import _do
from tests.test_decision_change_nofix import ack_item
from tests.test_preqc_access import login

SAME = {"origin": "http://testserver"}
REASON = "ოქმი ხელმოწერის გარეშეა — გამოგონილი მიზეზი 7311"
HEAD = "QC-ის შენიშვნა — რა დარჩა გასასწორებელი"


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(config, "DECISION_CHANGE_ENABLED", True)


def _direct_return(db, people, proto, who="qcm", role=D.QC_MANAGER, **extra):
    it = ack_item(db, people, proto)
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    r = login(people[who], role).post(f"/items/{it.id}/decision-change/direct",
                                      data={"to": C.RETURN, "reason": REASON, **extra},
                                      headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"], r.headers.get("location")
    db.expire_all()
    return db.get(QcItem, it.id)


@pytest.mark.parametrize("who,role", [("qcm", D.QC_MANAGER), ("admin", D.ADMIN)])
def test_direct_return_reason_visible_to_surveyor_and_field_manager(db, people, who, role):
    people["qcm"].full_name = "Levan Qcm-Direct"        # conftest-ის სახელი („QC მენეჯერი“) როლის წარწერას ემთხვევა
    db.commit()
    it = _direct_return(db, people, "7311001" if who == "qcm" else "7311002", who, role)
    assert it.state == D.AWAITING_FIELD and it.returned_comment is None           # ბაზა — უცვლელი წესით
    snap = (it.state, it.verdict, it.return_count, it.returned_comment, it.version)
    for key, r in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html = login(people[key], r).get(f"/items/{it.id}").text
        assert HEAD in html and REASON in html, key
        assert people["op"].full_name not in html, key                                  # 🔐 ოპერატორი — ანონიმური
        if who == "qcm":   # ✅ სალომე, 2026-12-24: QC მენეჯერის როლით შესრულებული მოქმედება — „სახელი · QC მენეჯერი“
            sign = f"{people['qcm'].full_name} · {D.ROLE_SHORT[D.QC_MANAGER]}"
            flat = " ".join(html.split())
            assert sign in flat, key
            assert people["qcm"].full_name not in flat.replace(sign, ""), key          # მხოლოდ ამ ფორმით
        else:                                                                           # 🔐 ადმინი — ანონიმური
            assert people[who].full_name not in html, key
    db.expire_all()
    it = db.get(QcItem, it.id)
    assert (it.state, it.verdict, it.return_count, it.returned_comment, it.version) == snap   # ჩვენება ბაზას არ ცვლის


def test_surveyor_note_still_wins_over_reason(db, people):
    it = _direct_return(db, people, "7311003", surveyor_note="ამზომველს — ცალკე განმარტება 7311")
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert "ამზომველს — ცალკე განმარტება 7311" in html and REASON not in html


def test_operator_request_internal_reason_stays_hidden(db, people):
    it = ack_item(db, people, "7311004")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    C.request(db, it, people["op"], D.QC_OPERATOR, "შიდა მიზეზი მენეჯერს 7311", to=C.RETURN)
    C.approve(db, C.pending(db, it.id).id, people["qcm"], D.QC_MANAGER)
    db.commit()
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert not req.direct and req.status == "approved"
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert "შიდა მიზეზი მენეჯერს 7311" not in html


def test_not_shown_after_later_confirm(db, people):
    it = _direct_return(db, people, "7311005")
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა")
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    db.expire_all()
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert HEAD not in html                                   # მიმდინარე შენიშვნა — არა
    assert REASON in html.split("<h2>ისტორია</h2>", 1)[1]     # ისტორიაში რჩება (HOTFIX 2026-12-09, ისტორია)


# ── QA NO-GO (2026-12-09) — რეგრესიული ტესტები ─────────────────────────────────────────────────────────────────────

def test_p1_legacy_item_masks_qc_names_for_field_keeps_defect_text(db, people):
    """P1: ისტორიულ ოქმზე პირდაპირი დაბრუნების მიზეზში QC-ის სახელი ველს დაფარული უჩანს (legacy_privacy-ის ნიღაბი);
    ხარვეზის შინაარსი სრულად ჩანს. QC-ს — უცვლელად."""
    from app.services import legacy_privacy as LP
    from tests.conftest import make_user
    qc = make_user(db, "ნინო ზოიძე", D.QC_OPERATOR)
    db.commit()
    it = ack_item(db, people, "7311006")
    it.is_legacy = True
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    reason = "ოქმი ხელმოწერის გარეშეა 7311. ნინო ზოიძემ შეამოწმა, ზოიძის შენიშვნა: დაკავშირება დაასაბუთეთ."
    r = login(people["qcm"], D.QC_MANAGER).post(f"/items/{it.id}/decision-change/direct",
                                                data={"to": C.RETURN, "reason": reason}, headers=SAME,
                                                follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html = login(people[key], role).get(f"/items/{it.id}").text
        assert HEAD in html, key
        assert "ოქმი ხელმოწერის გარეშეა 7311." in html and "დაკავშირება დაასაბუთეთ." in html, key   # შინაარსი სრულად
        assert "ნინო" not in html and "ზოიძე" not in html and "ზოიძის" not in html, key             # 🔐 სახელი — არა
        assert f"{LP.MASK} შეამოწმა" in html, key
    qhtml = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text
    assert "ნინო ზოიძემ შეამოწმა" in qhtml                                                         # QC — უცვლელად


def test_p2_after_qcm_field_right_old_return_reason_not_current(db, people):
    """P2: დაბრუნების შემდეგ QC მენეჯრის „ველი მართალია“ → ძველი მიზეზი მიმდინარე შენიშვნად აღარ ჩანს;
    ისტორია (decision_changed, მოთხოვნა) უცვლელია."""
    from app.models import QcEvent
    it = _direct_return(db, people, "7311007")
    assert REASON in login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text      # მანამდე — ჩანს
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_DISAGREE, comment="არ ვეთანხმები 7311")
    if it.state == D.AWAITING_MANAGER:
        _do(db, it, people["mgr"], D.FIELD_MANAGER, "manager_approve")
    if it.state != D.AWAITING_QCM:
        _do(db, it, people["op"], D.QC_OPERATOR, "operator_dispute_stand", comment="ხარვეზი რჩება 7311")
    assert it.state == D.AWAITING_QCM, it.state
    _do(db, it, people["qcm"], D.QC_MANAGER, "qcm_field_right", confirm_positive="on", comment="ველი მართალია 7311")
    assert it.state == D.CLOSED and it.qcm_decision == D.QCM_FIELD_RIGHT
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("qcm", D.QC_MANAGER)):
        html = login(people[key], role).get(f"/items/{it.id}").text
        assert HEAD not in html, key                     # მიმდინარე შენიშვნა — არა (ძველი დაბრუნება რეაგირების ისტორიაში რჩება)
        if key != "qcm":                                           # ველს — ისტორიაში რჩება (HOTFIX 2026-12-09)
            assert REASON in html.split("<h2>ისტორია</h2>", 1)[1], key
    assert "მიზეზი: " + REASON in html                                                           # QC-ის ისტორიაში რჩება
    assert db.scalar(select(QcEvent).where(QcEvent.item_id == it.id, QcEvent.action == "decision_changed"))
    req = db.scalar(select(DecisionChangeRequest).where(DecisionChangeRequest.item_id == it.id))
    assert req.reason == REASON and req.status == "approved"                                     # ჩანაწერი უცვლელი


# ── QA NO-GO, რაუნდი 2 (2026-12-09) ──────────────────────────────────────────────────────────────────────────────────

def _qc_staff(db):
    from tests.conftest import make_user
    s = {"op": make_user(db, "ნინო ზოიძე", D.QC_OPERATOR), "qcm": make_user(db, "თამარ კვარაცხელია", D.QC_MANAGER),
         "admin": make_user(db, "ლევან ბაქრაძე", D.ADMIN)}
    db.commit()
    return s


TEXT_R2 = ("ხელმოწერა აკლია 7312. თამარ კვარაცხელიამ და ლევან ბაქრაძემ გადაამოწმეს, ნინო ზოიძის შენიშვნა: "
           "დაკავშირება დაასაბუთეთ.")
NAMES_R2 = ("ნინო", "ზოიძ", "თამარ", "კვარაცხელია", "ლევან", "ბაქრაძ")


@pytest.mark.parametrize("source", ["reason", "surveyor_note"])
def test_r2_p1_qc_manager_admin_operator_names_masked_for_field_any_item(db, people, source):
    """R2-P1: ველის როლს — QC ოპერატორის, QC მენეჯრისა და ადმინის სახელები დაფარულია (არაისტორიულ ოქმზეც), ორივე
    წყაროში: ისტორიიდან ამოღებული მიზეზი (reason) და returned_comment (surveyor_note). შინაარსი სრულად; QC — უცვლელად."""
    from app.services import legacy_privacy as LP
    _qc_staff(db)
    extra = {"surveyor_note": TEXT_R2} if source == "surveyor_note" else {}
    it = ack_item(db, people, "7312001" if source == "reason" else "7312002")
    assert not it.is_legacy
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    r = login(people["qcm"], D.QC_MANAGER).post(
        f"/items/{it.id}/decision-change/direct",
        data={"to": C.RETURN, "reason": TEXT_R2 if source == "reason" else "შიდა 7312", **extra},
        headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    db.expire_all()
    assert (db.get(QcItem, it.id).returned_comment == TEXT_R2) == (source == "surveyor_note")
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        html = login(people[key], role).get(f"/items/{it.id}").text
        note = html.split('class="quote ret">', 1)[1].split("</div>", 1)[0]
        assert note.startswith("ხელმოწერა აკლია 7312.") and note.endswith("დაკავშირება დაასაბუთეთ."), (key, note)
        assert not any(n in note for n in NAMES_R2), (key, note)
        assert note.count(LP.MASK) >= 3, (key, note)                                     # სამივე პირი
    qnote = login(people["qcm"], D.QC_MANAGER).get(f"/items/{it.id}").text.split('class="quote ret">', 1)[1]
    assert qnote.startswith(TEXT_R2)                                                              # QC — უცვლელად


def test_r2_p2_returned_comment_hidden_once_cycle_completed_history_kept(db, people):
    """R2-P2: returned_comment-ზეც — ციკლის განმავლობაში ჩანს; დადასტურებით დახურვის შემდეგ მიმდინარე შენიშვნად აღარ;
    ბაზა (returned_comment) და ისტორია უცვლელია."""
    note = "ამზომველს: ხელმოწერა დაამატეთ 7313"
    it = _direct_return(db, people, "7313001", surveyor_note=note)
    assert it.returned_comment == note
    _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა 7313")
    assert it.state != D.CLOSED
    html = login(people["sv"], D.SURVEYOR).get(f"/items/{it.id}").text
    assert HEAD in html and note in html                                                          # ციკლი ღიაა — ჩანს
    n_events = len(list(db.scalars(select(QcEvent.id).where(QcEvent.item_id == it.id))))
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    assert it.state == D.CLOSED and it.returned_comment == note                                  # ბაზა უცვლელი
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER), ("qcm", D.QC_MANAGER)):
        assert HEAD not in login(people[key], role).get(f"/items/{it.id}").text, key
    assert len(list(db.scalars(select(QcEvent.id).where(QcEvent.item_id == it.id)))) == n_events + 1   # ისტორია — მხოლოდ +confirm


# ── QA NO-GO, რაუნდი 3 (2026-12-09): P1 — ერთიანი ნიღაბი სამივე გამოტანის გზაზე ─────────────────────────────────────
# ორივე საველე როლი × ისტორიული / ახალი ოქმი × მიზეზის ორივე წყარო (returned_comment: ჩვეულებრივი qc_return +
# რედაქტირება და surveyor_note; ისტორიიდან ამოღებული პირდაპირი დაბრუნების მიზეზი) × ბარათი / რეაგირების ისტორია / API.

TEXT_R3 = ("შესწორება 7314: თამარ კვარაცხელიამ შეამოწმა, ლევან ბაქრაძის მითითებით, ნინო ზოიძემ დაადასტურა — "
           "ხელმოწერა აკლია.")


def _r3_item(db, people, n, legacy, source):
    from tests.conftest import make_item
    if source == "qc_return":
        it = make_item(db, people, protocol=f"731400{n}", cad=f"202.51.12.40.731.{n:03d}")
        it.is_legacy = legacy
        db.commit()
        _do(db, it, people["op"], D.QC_OPERATOR, "send", verdict=D.NEGATIVE, qc_comment="ფოტო აკლია 7314")
        _do(db, it, people["sv"], D.SURVEYOR, "field_respond", response=D.R_CORRECTED, comment="გასწორდა 7314")
        _do(db, it, people["op"], D.QC_OPERATOR, "qc_return", comment="პირველი: " + TEXT_R3)
        _do(db, it, people["op"], D.QC_OPERATOR, "edit_return_note", comment=TEXT_R3)    # ძველი / ახალი — ისტორიაში
        assert it.returned_comment == TEXT_R3
        return it
    it = ack_item(db, people, f"731400{n}")
    it.is_legacy = legacy
    db.commit()
    _do(db, it, people["op"], D.QC_OPERATOR, "qc_confirm")
    data = {"to": C.RETURN, "reason": TEXT_R3 if source == "reason" else "შიდა 7314"}
    if source == "surveyor_note":
        data["surveyor_note"] = TEXT_R3
    r = login(people["qcm"], D.QC_MANAGER).post(f"/items/{it.id}/decision-change/direct", data=data, headers=SAME,
                                                follow_redirects=False)
    assert r.status_code == 303 and "ok=" in r.headers["location"]
    db.expire_all()
    return db.get(QcItem, it.id)


@pytest.mark.parametrize("legacy", [False, True], ids=["new", "legacy"])
@pytest.mark.parametrize("source", ["qc_return", "surveyor_note", "reason"])
def test_r3_p1_no_qc_staff_name_on_any_field_path(db, people, legacy, source):
    import json

    from app.services import legacy_privacy as LP, response_history
    from tests.conftest import ctx as mk_ctx
    _qc_staff(db)
    n = {"qc_return": 1, "surveyor_note": 2, "reason": 3}[source] + (3 if legacy else 0)
    it = _r3_item(db, people, n, legacy, source)
    assert it.state == D.AWAITING_FIELD and bool(it.is_legacy) == legacy
    for key, role in (("sv", D.SURVEYOR), ("mgr", D.FIELD_MANAGER)):
        c = login(people[key], role)
        html = c.get(f"/items/{it.id}").text
        assert not any(x in html for x in NAMES_R2), (key, [x for x in NAMES_R2 if x in html])  # ბარათი + ისტორია
        note = html.split('class="quote ret">', 1)[1].split("</div>", 1)[0]                     # ① მიმდინარე ბარათი
        assert note.startswith("შესწორება 7314:") and note.endswith("ხელმოწერა აკლია."), (key, note)
        assert note.count(LP.MASK) >= 3, (key, note)
        rh = response_history.history(db, mk_ctx(people[key], role), it)                       # ② რეაგირების ისტორია
        rh_text = json.dumps([x["comment"] for x in rh], ensure_ascii=False)
        assert not any(x in rh_text for x in NAMES_R2), (key, rh_text)
        api = c.get(f"/api/items/{it.id}")                                                      # ③ API
        assert api.status_code == 200
        api_text = json.dumps(api.json(), ensure_ascii=False)
        assert not any(x in api_text for x in NAMES_R2), (key, api_text)
        if source != "reason":                                                                  # ტექსტი ისტორიაშიც — დაფარული
            assert "ხელმოწერა აკლია." in rh_text and LP.MASK in rh_text, (key, rh_text)
            assert "ხელმოწერა აკლია." in api_text and LP.MASK in api_text, (key, api_text)
    for key, role in (("qcm", D.QC_MANAGER), ("op", D.QC_OPERATOR), ("admin", D.ADMIN)):       # QC — სრული ტექსტი
        c = login(people[key], role)
        html = c.get(f"/items/{it.id}").text
        assert html.split('class="quote ret">', 1)[1].startswith(TEXT_R3), key
        if source != "reason":
            assert TEXT_R3 in json.dumps(c.get(f"/api/items/{it.id}").json(), ensure_ascii=False), key
            assert any(x["comment"] and TEXT_R3 in x["comment"]
                       for x in response_history.history(db, mk_ctx(people[key], role), it)), key
    db.expire_all()
    assert db.get(QcItem, it.id).returned_comment in (TEXT_R3, None)                               # ბაზა უცვლელი
