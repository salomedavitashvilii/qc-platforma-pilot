# -*- coding: utf-8 -*-
"""T-058 §1 — PID-ის XLSX იმპორტი (dry-run / სტრიქონ-სტრიქონ apply). მხოლოდ სინთეზური workbook და გამოგონილი ნომრები."""
import io
import re

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, User
from app.services import pid_import as PI
from conftest import make_user
from test_workflow_2026_11 import ORIGIN, login

P1, P2, P3 = "01234567890", "00000000011", "99999999901"          # გამოგონილი, წამყვანი ნულებით


def xlsx(rows, header=("user_id", "personal_id", "name"), sheets=1, raw=()):
    """raw = {(row_idx, col_idx): value} — უჯრის პირდაპირი მნიშვნელობა (რიცხვი, ფორმულა)."""
    wb = Workbook()
    ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    for (ri, ci), v in dict(raw).items():
        ws.cell(row=ri + 2, column=ci + 1).value = v
    for _ in range(sheets - 1):
        wb.create_sheet()
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def ppl(db):
    p = {"admin": make_user(db, "ადმინი T058", D.ADMIN), "sv": make_user(db, "მარიამი ბერიძე", D.SURVEYOR),
         "sv2": make_user(db, "ამზომველი ორი T058", D.SURVEYOR), "mgr": make_user(db, "დავითი კაპანაძე", D.FIELD_MANAGER),
         "op": make_user(db, "ოპერატორი T058", D.QC_OPERATOR),
         "twin1": make_user(db, "გიორგი ტყუპი", D.SURVEYOR), "twin2": make_user(db, "გიორგი ტყუპი", D.QC_OPERATOR)}
    db.commit()
    return p


def by(p):
    return {x["row"]: x for x in p["rows"]}


# ── წაკითხვა: ტექსტი და რიცხვი ────────────────────────────────────────────────
def test_text_and_integer_cells(ppl):
    rows = PI.read(xlsx([(ppl["sv"].id, P1), (ppl["sv2"].id, "x"), (ppl["mgr"].id, "x"), (ppl["op"].id, "x"),
                         (ppl["admin"].id, "x"), (ppl["twin1"].id, "x"), (ppl["twin2"].id, "x"), (None, None)],
                        header=("user_id", "personal_id"),
                        raw={(1, 1): 1234567890, (2, 1): 12345678901, (3, 1): 1.5, (4, 1): -5, (5, 1): "=A1",
                             (6, 1): 123456789012}))
    r = {x["row"]: x for x in rows}
    assert r[2]["pid"] == P1 and not r[2]["padded"]                                         # ტექსტი, წამყვანი ნული
    assert r[3]["pid"] == "01234567890" and r[3]["padded"]                                  # რიცხვი → 11-მდე ნულებით
    assert r[4]["pid"] == "12345678901" and not r[4]["padded"]
    assert r[5]["code"] == "pid_fraction" and r[6]["code"] == "pid_negative" and r[7]["code"] == "pid_formula"
    assert r[8]["code"] == "pid_too_long" and r[9]["code"] == "empty_row"


def test_text_must_be_exactly_11(ppl):
    r = PI.read(xlsx([(ppl["sv"].id, "123"), (ppl["sv"].id, "0123456789a"), (ppl["sv"].id, "")],
                     header=("user_id", "personal_id")))
    assert [x["code"] for x in r] == ["pid_format", "pid_format", "pid_empty"]


@pytest.mark.parametrize("content,code", [(b"", "file_empty"), (b"not a zip", "file_invalid"),
                                          (b"x" * (PI.MAX_BYTES + 1), "file_too_large")])
def test_read_file_errors(content, code):
    with pytest.raises(PI.ImportError_) as e:
        PI.read(content)
    assert e.value.code == code


def test_read_structure_errors():
    with pytest.raises(PI.ImportError_) as e:
        PI.read(xlsx([(1, P1)], sheets=2))
    assert e.value.code == "sheet_count"
    with pytest.raises(PI.ImportError_) as e:
        PI.read(xlsx([(1, P1)], header=("id", "pid")))
    assert e.value.code == "headers"


# ── ამოცნობა: სახელი, რბილი შეთავაზება, ორაზროვნება, როლები ─────────────────────
def test_name_matching_groups(ppl, db):
    rows = PI.read(xlsx([("მარიამი ბერიძე", P1), ("დავით კაპანაძე", P2), ("გიორგი ტყუპი", P3),
                         ("უცნობი პირი", "11111111111")], header=("name", "personal_id")))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "ready" and x[2]["suggested"] == ppl["sv"].id                   # ზუსტი
    assert x[3]["group"] == "confirm" and x[3]["suggested"] == ppl["mgr"].id               # რბილი — შეთავაზება
    assert x[4]["group"] == "choose" and set(x[4]["candidates"]) == {ppl["twin1"].id, ppl["twin2"].id}
    assert x[5]["group"] == "choose" and x[5]["candidates"] == []
    rows = PI.read(xlsx([("მარიამი ბერიძე", P1), ("მარიამ ბერიძე", P2)], header=("name", "personal_id")))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "choose" and x[3]["group"] == "choose"                          # ორი სტრიქონი ერთ პირზე


def test_soft_match_only_suggestion(ppl, db):
    rows = PI.read(xlsx([("დავით კაპანაძე", P2)], header=("name", "personal_id")))
    x = by(PI.plan(db, rows))[2]
    assert x["group"] == "confirm" and x["suggested"] == ppl["mgr"].id                     # დადასტურების გარეშე — არა


def test_any_role_and_inactive_get_pid_without_activation_or_linking(ppl, db):
    """სალომე + ლუკა (2026-11-27): არააქტიურზეც PID იწერება — გააქტიურების, როლის ცვლილებისა და D-7 მიბმის გარეშე."""
    from app.models import ItemPerson, ItemPersonPid
    from conftest import make_item
    inactive = make_user(db, "არააქტიური T058", D.SURVEYOR)
    inactive.active = False
    db.commit()
    people = {"op": ppl["op"], "mgr": ppl["mgr"], "sv": ppl["sv"], "sv2": ppl["sv2"]}
    item = make_item(db, people, protocol="6158001", cad="202.58.01.01.001.001", surveyors=("sv",))
    ip = item.people[0]
    ip.user_id, ip.name = None, "არააქტიური T058"
    db.add(ItemPersonPid(item_person_id=ip.id, personal_id=P3))                             # ძველი ოქმი ამ PID-ით, მიუბმელი
    db.commit()
    roles_before = sorted(r.role for r in db.get(User, inactive.id).roles)
    rows = PI.read(xlsx([(ppl["op"].id, P1, ""), (ppl["admin"].id, P2, ""), (inactive.id, P3, "")]))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "ready" and x[3]["group"] == "ready" and x[4]["group"] == "ready"
    assert any("არააქტიური" in n for n in PI.public(PI.plan(db, rows), db)["rows"][2]["notes"])
    tok, _ = PI.preview(db, ppl["admin"], xlsx([(ppl["op"].id, P1, ""), (ppl["admin"].id, P2, ""), (inactive.id, P3, "")]))
    res = PI.apply(db, ppl["admin"], tok, {2: ppl["op"].id, 3: ppl["admin"].id, 4: inactive.id})
    assert res["set"] == 3 and res["linked"] == 0
    db.expire_all()
    u = db.get(User, inactive.id)
    assert u.personal_id == P3 and u.active is False and sorted(r.role for r in u.roles) == roles_before
    assert db.get(ItemPerson, ip.id).user_id is None                                       # ავტომატური მიბმა — არა
    rows = PI.read(xlsx([(ppl["sv"].id, P3, "")]))                                           # უნიკალურობა არააქტიურზეც
    assert by(PI.plan(db, rows))[2]["group"] == "blocked"

def test_conflicts_blocked_and_noop(ppl, db):
    ppl["sv2"].personal_id = P2
    db.commit()
    rows = PI.read(xlsx([(ppl["sv"].id, P1, ""), (ppl["sv2"].id, P2, ""), (ppl["mgr"].id, P2, ""),
                         (ppl["op"].id, P3, ""), (ppl["admin"].id, P3, "")]))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "ready"
    assert x[3]["group"] == "blocked" and x[4]["group"] == "blocked"                       # P2 ორჯერ ფაილში
    rows = PI.read(xlsx([(ppl["sv2"].id, P2, ""), (ppl["mgr"].id, P2 if False else P3, "")]))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "same" and x[3]["group"] == "ready"
    rows = PI.read(xlsx([(ppl["sv2"].id, P3, ""), (ppl["mgr"].id, P2, "")]))
    x = by(PI.plan(db, rows))
    assert x[2]["group"] == "blocked" and x[3]["group"] == "blocked"                       # სხვა PID / დაკავებული


# ── apply: მხოლოდ მონიშნული, ატომური, stale ───────────────────────────────────
def test_partial_selection_atomic_and_audit_without_pid(ppl, db):
    content = xlsx([("მარიამი ბერიძე", P1), ("უცნობი პირი", P2), ("დავით კაპანაძე", P3)], header=("name", "personal_id"))
    tok, p = PI.preview(db, ppl["admin"], content)
    assert P1 not in str(PI.public(p, db))
    res = PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id, 3: ppl["sv2"].id})              # უცნობი → ხელით; 4 — გამოტოვდა
    assert res["set"] == 2
    db.expire_all()
    assert db.get(User, ppl["sv"].id).personal_id == P1 and db.get(User, ppl["sv2"].id).personal_id == P2
    assert db.get(User, ppl["mgr"].id).personal_id is None                                 # დაუდასტურებელი რბილი — არა
    a = db.scalars(select(AuditLog).where(AuditLog.action == "user_pid_import")).one()
    assert a.detail["set"] == 2 and all(x not in str(a.detail) for x in (P1, P2, P3))
    with pytest.raises(PI.ImportError_) as e:
        PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id})                                 # ერთჯერადი
    assert e.value.code == "preview_expired"


def test_one_bad_selected_row_writes_nothing(ppl, db):
    ppl["sv2"].personal_id = P3
    db.commit()
    tok, _ = PI.preview(db, ppl["admin"], xlsx([(None, P1, "მარიამი ბერიძე"), (None, P2, "უცნობი")]))
    with pytest.raises(PI.ImportError_) as e:
        PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id, 3: ppl["sv2"].id})              # sv2-ს სხვა PID აქვს
    assert e.value.code == "conflicts" and e.value.rows == [3]
    db.expire_all()
    assert db.get(User, ppl["sv"].id).personal_id is None


def test_same_user_twice_and_dup_pid_rejected(ppl, db):
    tok, _ = PI.preview(db, ppl["admin"], xlsx([(None, P1, "უცნობი ა"), (None, P2, "უცნობი ბ")]))
    with pytest.raises(PI.ImportError_) as e:
        PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id, 3: ppl["sv"].id})
    assert e.value.code == "conflicts"


def test_stale_and_actor_binding(ppl, db):
    tok, _ = PI.preview(db, ppl["admin"], xlsx([(ppl["sv"].id, P1, "")]))
    ppl["sv2"].personal_id = P2
    db.commit()
    with pytest.raises(PI.ImportError_) as e:
        PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id})
    assert e.value.code == "stale"
    other = make_user(db, "ადმინი ორი T058", D.ADMIN)
    db.commit()
    tok, _ = PI.preview(db, ppl["admin"], xlsx([(ppl["sv"].id, P1, "")]))
    with pytest.raises(PI.ImportError_) as e:
        PI.apply(db, other, tok, {2: ppl["sv"].id})
    assert e.value.code == "preview_other_actor"
    assert PI.apply(db, ppl["admin"], tok, {2: ppl["sv"].id})["set"] == 1                  # სხვამ ვერ „მოიხმარა“


# ── HTTP: გვერდი, PID არსად, ადმინის სრული ჩვენება, View As ───────────────────────
def test_http_flow_and_full_pid_only_for_real_admin(ppl, db, caplog):
    a = login(ppl["admin"], D.ADMIN)
    content = xlsx([(None, P1, "მარიამი ბერიძე"), (None, P2, "უცნობი"), (None, None, None)],
                   raw={(1, 1): 11})                                                          # 11 → 00000000011, padded
    caplog.set_level("INFO")
    r = a.post("/admin/pid-import/preview", files={"file": ("pids.xlsx", content, "application/octet-stream")},
               headers=ORIGIN)
    assert r.status_code == 200 and P1 not in r.text and "00000000011" not in r.text
    assert 'name="inc_2" value="1" id="pi-2" checked' in r.text and 'name="pick_3"' in r.text
    tok = re.search(r'name="token" value="([^"]+)"', r.text).group(1)
    ok = a.post("/admin/pid-import/apply", data={"token": tok, "inc_2": "1", "pick_2": str(ppl["sv"].id),
                                                 "inc_3": "1", "pick_3": str(ppl["mgr"].id)},
                headers=ORIGIN, follow_redirects=False)
    assert ok.status_code == 303 and P1 not in ok.headers["location"] and "00000000011" not in ok.headers["location"]
    db.expire_all()
    assert db.get(User, ppl["sv"].id).personal_id == P1 and db.get(User, ppl["mgr"].id).personal_id == "00000000011"
    assert P1 not in caplog.text and "00000000011" not in caplog.text
    page = a.get(f"/admin/users/{ppl['sv'].id}").text
    assert f'<span class="mono">{P1}</span>' in page                                        # რეალური ადმინი — სრული
    v = login(ppl["admin"], D.ADMIN)
    v.post("/view-as/start", data={"user_id": str(ppl["sv"].id), "role": D.SURVEYOR}, headers=ORIGIN)
    assert P1 not in v.get(f"/admin/users/{ppl['sv'].id}").text                             # View As — არა
    assert v.post("/admin/pid-import/apply", data={"token": "x"}, headers=ORIGIN,
                  follow_redirects=False).status_code == 403
    assert login(ppl["op"], D.QC_OPERATOR).get("/admin/pid-import", follow_redirects=False).status_code in (303, 403)


# ── D-013: სახელით მიბმა მხოლოდ PID-ის არარსებობისას ────────────────────────────
def test_d013_name_fallback_only_without_pid(ppl, db):
    from app.services import distribution_api as S
    ppl["sv"].personal_id = P1
    ppl["sv2"].personal_id = P3
    dup = make_user(db, "დუბლი PID", D.SURVEYOR)
    dup.personal_id = P3                                                                    # P3 — ორ ანგარიშზე
    db.commit()
    people = S._People(db)
    assert people.resolve("ვინმე სხვა", P1) == (ppl["sv"].id, "by_personal_id")             # PID — ერთი
    assert people.resolve("მარიამი ბერიძე", "55555555555") == (None, "unlinked")            # ვარგისი, მაგრამ უცნობი PID
    assert people.resolve("მარიამი ბერიძე", "12ab") == (None, "unlinked")                   # არასწორი PID
    assert people.resolve("ამზომველი ორი T058", P3) == (None, "unlinked")                   # ორაზროვანი PID
    assert people.resolve("მარიამი ბერიძე", None) == (ppl["sv"].id, "by_name")              # PID არ არის — სახელი
    assert people.resolve("მარიამი ბერიძე", "  ") == (ppl["sv"].id, "by_name")
    assert people.resolve("გიორგი ტყუპი", None) == (ppl["twin1"].id, "by_name")             # QC-ს სეხნია — მიბმის კანდიდატი არაა
