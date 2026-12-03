# -*- coding: utf-8 -*-
"""T-068a (ლუკა, 2026-12-03): ოქმების ცხრილი — row.surveyor1 / surveyor2 / surveyors_extra და გვერდის ზომა
(per_page: 5 / 10 / 15 / 20 / 25, ნაგულისხმევი 10, დამახსოვრება cookie-ით). მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest

from app import domain as D
from app.models import ItemPerson
from app.services import surveyor_cols as SC
from conftest import make_item, make_user
from test_listfilter import ctx_of, login, mk, seen  # noqa: F401  (seen — fixture)

SENT = dt.datetime(2026, 1, 5, 9, 0)


@pytest.fixture()
def sv3(db):
    u = make_user(db, "ამზომველი H", D.SURVEYOR)
    u2 = make_user(db, "ამზომველი J", D.SURVEYOR)
    db.commit()
    return u, u2


def row_of(c, seen, url, protocol):  # noqa: F811
    rows = ctx_of(c, seen, url)["rows"]
    r = next(r for r in rows if r.protocol_number == protocol)
    return r.surveyor1, r.surveyor2, list(r.surveyors_extra)


F, G, OTHER = "ამზომველი F", "ამზომველი G", "სხვა ამზომველი"


# ── 1. ველის მნახველი ────────────────────────────────────────────────────
def test_field_viewer_is_compiler(db, people, seen):  # noqa: F811
    mk(db, people, "7681001", state=D.AWAITING_FIELD, surveyors=("sv", "sv2", "other"))   # შემდგენი = sv
    c = login(people["sv"], D.SURVEYOR)
    assert row_of(c, seen, "/field", "7681001") == (F, G, [OTHER])     # 1 = მე (შემდგენი), 2 = შემდეგი position-ით


def test_field_viewer_is_not_compiler(db, people, seen):  # noqa: F811
    mk(db, people, "7681002", state=D.AWAITING_FIELD, surveyors=("sv", "sv2", "other"))   # შემდგენი = sv
    c = login(people["other"], D.SURVEYOR)
    assert row_of(c, seen, "/field", "7681002") == (OTHER, F, [G])     # 1 = მე, 2 = შემდგენი, დანარჩენი — extra
    c2 = login(people["sv2"], D.SURVEYOR)
    assert row_of(c2, seen, "/field", "7681002") == (G, F, [OTHER])


def test_field_manager_sees_compiler_first(db, people, seen):  # noqa: F811
    mk(db, people, "7681003", state=D.AWAITING_FIELD, surveyors=("sv2", "sv"))
    c = login(people["mgr"], D.FIELD_MANAGER)
    assert row_of(c, seen, "/field", "7681003") == (G, F, [])          # მენეჯერი — შემდგენი პირველი


# ── 2. კონტროლი / მენეჯერი / ადმინი; 1 / 2 / 3+ ამზომველი ───────────────
def test_qc_roles_one_two_many(db, people, sv3, seen):  # noqa: F811
    h, j = sv3
    people = dict(people, h=h, j=j)
    mk(db, people, "7682001", surveyors=("sv",))
    mk(db, people, "7682002", surveyors=("sv2", "sv"))
    mk(db, people, "7682003", surveyors=("other", "sv", "sv2", "h", "j"))
    for who, role, url in (("qcm", D.QC_MANAGER, "/qc/disagreements?sub=all"), ("admin", D.ADMIN, "/qc?tab=all"),
                           ("op", D.QC_OPERATOR, "/qc/disagreements?sub=all"), ("coord", D.COORDINATOR, "/checked")):
        c = login(people[who], role)
        assert row_of(c, seen, url, "7682001") == (F, None, []), (who, url)
        assert row_of(c, seen, url, "7682002") == (G, F, []), (who, url)
        assert row_of(c, seen, url, "7682003") == (OTHER, F, [G, "ამზომველი H", "ამზომველი J"]), (who, url)


def test_compiler_not_first_by_position(db, people, seen):  # noqa: F811
    i = mk(db, people, "7683001", surveyors=("sv", "sv2", "other"))
    for p in i.people:                                     # შემდგენი — position-ით მესამე
        if p.kind == D.P_SURVEYOR:
            p.is_primary = p.user_id == people["other"].id
    i.protocol_creator_id = people["other"].id
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    assert row_of(c, seen, "/qc/disagreements?sub=all", "7683001") == (OTHER, F, [G])
    sv = login(people["sv2"], D.SURVEYOR)
    i.state = D.AWAITING_FIELD
    db.commit()
    assert row_of(sv, seen, "/field", "7683001") == (G, OTHER, [F])    # მე, შემდგენი, დანარჩენი


# ── 3. legacy — შემდგენის გარეშე ─────────────────────────────────────────
def test_legacy_without_compiler(db, people, seen):  # noqa: F811
    i = mk(db, people, "7684001", surveyors=("sv2", "sv"))
    for p in i.people:
        p.is_primary = False if p.kind == D.P_SURVEYOR else p.is_primary
    i.protocol_creator_id = None
    i.is_legacy = True
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    assert row_of(c, seen, "/qc/disagreements?sub=all", "7684001") == (G, F, [])     # position-ის რიგი


def test_legacy_creator_id_without_primary(db, people, seen):  # noqa: F811
    i = mk(db, people, "7684002", surveyors=("sv2", "sv"))
    for p in i.people:
        p.is_primary = False if p.kind == D.P_SURVEYOR else p.is_primary
    i.protocol_creator_id = people["sv"].id
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    assert row_of(c, seen, "/qc/disagreements?sub=all", "7684002") == (F, G, [])     # protocol_creator_id


def test_no_linked_surveyors_uses_creator_name(db, people, seen):  # noqa: F811
    i = mk(db, people, "7684003")
    i.people = [p for p in i.people if p.kind != D.P_SURVEYOR]
    i.protocol_creator_id = None
    i.protocol_creator_name = "გამოგონილი შემდგენი"
    db.commit()
    c = login(people["qcm"], D.QC_MANAGER)
    assert row_of(c, seen, "/qc/disagreements?sub=all", "7684003") == ("გამოგონილი შემდგენი", None, [])
    i.protocol_creator_name = None
    db.commit()
    assert row_of(c, seen, "/qc/disagreements?sub=all", "7684003") == (None, None, [])


def test_unlinked_name_kept(db, people):
    i = make_item(db, people, protocol="7684004", surveyors=("sv",))
    i.people.append(ItemPerson(kind=D.P_SURVEYOR, name="ტექსტური სახელი", position=5))
    db.commit()
    db.refresh(i)
    assert SC.ordered(i) == [F, "ტექსტური სახელი"]


# ── 4. per_page ──────────────────────────────────────────────────────────
LISTS = ("/qc?tab=sent", "/qc/disagreements", "/checked")


def test_per_page_default_and_options(db, people, seen):  # noqa: F811
    for n in range(30):
        mk(db, people, f"76850{n:02d}")
    c = login(people["qcm"], D.QC_MANAGER)
    for url in LISTS:
        ctx = ctx_of(c, seen, url)
        assert ctx["per_page"] == 10 and ctx["flt"]["per"] == 10 and len(ctx["rows"]) == 10, url
        assert ctx["per_page_options"] == [5, 10, 15, 20, 25]
        assert {"page", "pages", "total"} <= set(ctx)


@pytest.mark.parametrize("raw", ["26", "30", "100", "12", "0", "-5", "abc"])
def test_per_page_invalid_is_10(db, people, seen, raw):  # noqa: F811
    for n in range(30):
        mk(db, people, f"76860{n:02d}")
    c = login(people["qcm"], D.QC_MANAGER)
    ctx = ctx_of(c, seen, f"/qc/disagreements?per={raw}")
    assert ctx["per_page"] == 10 and len(ctx["rows"]) == 10


def test_per_page_remembered_per_user(db, people, seen):  # noqa: F811
    for n in range(30):
        mk(db, people, f"76870{n:02d}", state=D.AWAITING_FIELD)
    c = login(people["qcm"], D.QC_MANAGER)
    r = c.get("/qc/disagreements?per=25")
    assert r.status_code == 200 and "qcp_per" in r.headers.get("set-cookie", "")
    assert c.cookies.get("qcp_per") == f"{people['qcm'].id}:25"
    for url in LISTS:                                       # სხვა სია ?per=-ის გარეშე — დამახსოვრებული 25
        assert ctx_of(c, seen, url)["per_page"] == 25, url
    r2 = c.get("/checked")
    assert "qcp_per" not in r2.headers.get("set-cookie", "")   # ცვლილება არ არის — cookie თავიდან არ იწერება
    assert ctx_of(c, seen, "/checked?per=5")["per_page"] == 5
    assert ctx_of(c, seen, "/qc?tab=sent")["per_page"] == 5
    assert ctx_of(c, seen, "/checked?per=999")["per_page"] == 10    # არასწორი → 10 და ისიც ინახება
    assert ctx_of(c, seen, "/checked")["per_page"] == 10
    # სხვა მომხმარებელი იმავე ბრაუზერში — სხვისი არჩევანი არ ვრცელდება
    fm = login(people["mgr"], D.FIELD_MANAGER)
    fm.cookies.set("qcp_per", f"{people['qcm'].id}:25")
    assert ctx_of(fm, seen, "/field")["per_page"] == 10
    fm.cookies.delete("qcp_per")                            # (httpx: ხელით ჩასმული cookie სხვა domain-ით ინახება)
    assert ctx_of(fm, seen, "/field?per=15")["per_page"] == 15
    assert fm.cookies.get("qcp_per") == f"{people['mgr'].id}:15"
    assert ctx_of(fm, seen, "/field")["per_page"] == 15


def test_per_page_htmx_table(db, people, seen):  # noqa: F811
    for n in range(30):
        mk(db, people, f"76880{n:02d}")
    c = login(people["qcm"], D.QC_MANAGER)
    c.get("/qc?tab=sent&per=15")
    ctx = ctx_of(c, seen, "/qc?tab=sent", **{"hx-request": "true"})
    assert ctx["per_page"] == 15 and len(ctx["rows"]) == 15 and ctx["per_page_options"] == [5, 10, 15, 20, 25]


# ── T-068e (Codex NO-GO e43c6d9): შემდგენი-მნახველი, რომელიც item_people-ში არ არის ─────────────────
def _creator_only(db, people, protocol, others):
    i = mk(db, people, protocol, state=D.AWAITING_FIELD, surveyors=others)
    for p in i.people:
        if p.kind == D.P_SURVEYOR:
            p.is_primary = False
    i.protocol_creator_id = people["sv"].id                # sv — შემდგენი, მონაწილეებში კი არ არის
    db.commit()
    assert all(p.user_id != people["sv"].id for p in i.people)
    return i


def test_t068e_creator_only_viewer_is_surveyor1(db, people, seen):  # noqa: F811
    _creator_only(db, people, "7690001", ("sv2",))
    c = login(people["sv"], D.SURVEYOR)
    assert row_of(c, seen, "/field", "7690001") == (F, G, [])          # 1 = მე, 2 = სხვა მონაწილე


def test_t068e_creator_only_viewer_keeps_others_order(db, people, sv3, seen):  # noqa: F811
    h, j = sv3
    people = dict(people, h=h, j=j)
    _creator_only(db, people, "7690002", ("other", "sv2", "h"))
    c = login(people["sv"], D.SURVEYOR)
    assert row_of(c, seen, "/field", "7690002") == (F, OTHER, [G, "ამზომველი H"])   # +N — დანარჩენი position-ით
    # სხვა როლს — უცვლელი (შემდგენი მონაწილეებში არ არის → position-ის რიგი)
    assert row_of(login(people["mgr"], D.FIELD_MANAGER), seen, "/field", "7690002") == (OTHER, G, ["ამზომველი H"])
