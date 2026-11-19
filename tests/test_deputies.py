# -*- coding: utf-8 -*-
"""მენეჯერის დროებითი მონაცვლე (2026-11-19): დანიშვნის უფლება, ტიპის შეზღუდვა, scope (მხოლოდ ჩანაცვლებული მენეჯრის
ოქმები), ვადა / გაუქმება — მაშინვე (გახსნილ სესიაშიც), audit, ავტორი — რეალური მონაცვლე, View As, ესკალაცია / ჯაჭვი.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, ManagerDeputy, QcEvent
from app.services import deputies as DP
from app.workflow import apply
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login

NOW = dt.datetime.now()
H = dt.timedelta(hours=1)


def assign(db, people, kind, principal, deputy, start=None, end=None, by="admin", role=D.ADMIN, **kw):
    a = DP.create(db, people[by], role, kind, people[principal].id, people[deputy].id,
                  start or NOW - H, end or NOW + 8 * H, **kw)
    db.commit()
    return a


def as_role(client, role):
    return client.post("/role", data={"role": role}, headers=ORIGIN, follow_redirects=False)


def sent_negative(db, people, proto, mgr="mgr"):
    it = make_item(db, people, protocol=proto, managers=(mgr,))
    apply(db, it, people["op"], D.QC_OPERATOR, "send", {"version": it.version, "verdict": D.NEGATIVE,
                                                         "qc_comment": "ფოტო აკლია — გამოგონილი"})
    db.commit()
    return it


def test_type_rules_and_who_may_assign(db, people):
    with pytest.raises(DP.DeputyError):                                    # საველე მენეჯერს — მხოლოდ ამზომველი
        assign(db, people, D.FIELD_MANAGER, "mgr", "op")
    with pytest.raises(DP.DeputyError):                                    # QC მენეჯერს — მხოლოდ QC ოპერატორი
        assign(db, people, D.QC_MANAGER, "qcm", "sv")
    with pytest.raises(DP.DeputyError):                                    # სხვისი მონაცვლე — არა
        assign(db, people, D.FIELD_MANAGER, "mgr2", "sv", by="mgr", role=D.FIELD_MANAGER)
    with pytest.raises(DP.DeputyError):                                    # ვადის გარეშე / უკუღმა
        DP.create(db, people["admin"], D.ADMIN, D.FIELD_MANAGER, people["mgr"].id, people["sv"].id, None, None)
    with pytest.raises(DP.DeputyError):
        assign(db, people, D.FIELD_MANAGER, "mgr", "sv", start=NOW + H, end=NOW)
    a = assign(db, people, D.FIELD_MANAGER, "mgr", "sv", by="mgr", role=D.FIELD_MANAGER)    # საკუთარი — კი
    b = assign(db, people, D.QC_MANAGER, "qcm", "op", by="qcm", role=D.QC_MANAGER)
    au = db.scalars(select(AuditLog).where(AuditLog.action == "deputy_assigned")).all()
    assert {x.entity_id for x in au} == {a.id, b.id} and au[0].detail["principal_id"] == people["mgr"].id


def test_field_deputy_sees_only_principals_items_and_actor_is_real(db, people):
    own = sent_negative(db, people, "7990101", mgr="mgr")
    other = sent_negative(db, people, "7990102", mgr="mgr2")
    assign(db, people, D.FIELD_MANAGER, "mgr", "other")                    # „სხვა ამზომველი“ — არცერთ ოქმზე
    c = login(people["other"], D.SURVEYOR)
    assert c.get(f"/items/{own.id}").status_code == 404                   # ამზომველის როლით — საკუთარი scope
    assert as_role(c, D.FIELD_MANAGER).status_code == 303
    assert c.get(f"/items/{own.id}").status_code == 200                    # მენეჯრის ოქმი — კი
    assert c.get(f"/items/{other.id}").status_code == 404                  # სხვა მენეჯრის — არა
    r = c.post(f"/items/{own.id}/action", headers=ORIGIN, follow_redirects=False,
               data={"action": "field_respond", "version": own.version, "response": D.R_CORRECTED})
    assert r.status_code == 303
    ev = db.scalars(select(QcEvent).where(QcEvent.item_id == own.id, QcEvent.action == "field_responded")).one()
    assert ev.actor_id == people["other"].id and ev.actor_role == D.FIELD_MANAGER          # ავტორი — მონაცვლე
    assert people["other"].role_set == {D.SURVEYOR}                                         # მუდმივი როლი უცვლელი


def test_qc_deputy_gets_qc_manager_view(db, people):
    assign(db, people, D.QC_MANAGER, "qcm", "op2")
    c = login(people["op2"], D.QC_OPERATOR)
    assert c.get("/qc/requests").status_code == 403                      # QC მენეჯრის გვერდი — ჯერ არა
    assert as_role(c, D.QC_MANAGER).status_code == 303
    assert c.get("/qc/requests").status_code == 200


def test_expiry_and_revoke_cut_access_in_open_session(db, people):
    a = assign(db, people, D.FIELD_MANAGER, "mgr", "sv2")
    c = login(people["sv2"], D.SURVEYOR)
    as_role(c, D.FIELD_MANAGER)
    assert c.get("/field").status_code == 200 and "(მონაცვლე)" in c.get("/").text
    a.ends_at = NOW - dt.timedelta(minutes=1)                               # ვადა გავიდა — იმავე სესიაში
    a.starts_at = NOW - 2 * H
    db.commit()
    page = c.get("/")
    assert "(მონაცვლე)" not in page.text and page.context["ctx"].role == D.SURVEYOR
    b = assign(db, people, D.FIELD_MANAGER, "mgr", "sv2", start=NOW)       # ვადაგასულს დროში არ ფარავს
    as_role(c, D.FIELD_MANAGER)
    assert c.get("/").context["ctx"].deputy_for.id == people["mgr"].id
    DP.revoke(db, people["mgr"], D.FIELD_MANAGER, b.id)
    db.commit()
    assert c.get("/").context["ctx"].role == D.SURVEYOR                     # გაუქმება — მაშინვე
    assert as_role(c, D.FIELD_MANAGER).status_code == 403                    # ხელახლა ჩართვა — აღარ
    assert db.scalars(select(AuditLog).where(AuditLog.action == "deputy_revoked")).one().actor_id == people["mgr"].id


def test_no_chain_no_double_no_escalation_and_view_as_read_only(db, people):
    assign(db, people, D.FIELD_MANAGER, "mgr", "sv")
    with pytest.raises(DP.DeputyError):                                    # ერთ მონაცვლეს — ორი მენეჯერი არა
        assign(db, people, D.FIELD_MANAGER, "mgr2", "sv")
    with pytest.raises(DP.DeputyError):                                    # გადაფარვა — მხოლოდ „შეცვლით“
        assign(db, people, D.FIELD_MANAGER, "mgr", "sv2")
    assign(db, people, D.FIELD_MANAGER, "mgr", "sv2", replace=True)        # შეცვლა — ძველი უქმდება
    assert db.scalars(select(ManagerDeputy).where(ManagerDeputy.deputy_id == people["sv"].id)).one().revoked_at
    c = login(people["sv2"], D.SURVEYOR)
    as_role(c, D.FIELD_MANAGER)
    r = c.post("/deputies", headers=ORIGIN, follow_redirects=False,         # მონაცვლე მონაცვლეს ვერ ნიშნავს
               data={"deputy_id": str(people["other"].id), "starts_at": (NOW - H).isoformat(),
                     "ends_at": (NOW + H).isoformat()})
    assert "err=" in r.headers["location"] and len(db.scalars(select(ManagerDeputy)).all()) == 2
    assert as_role(c, D.ADMIN).status_code == 403 and as_role(c, D.QC_MANAGER).status_code == 403
    a = login(people["admin"], D.ADMIN)
    a.post("/view-as/start", data={"user_id": str(people["mgr"].id), "role": D.FIELD_MANAGER}, headers=ORIGIN,
           follow_redirects=False)
    r = a.post("/deputies", headers=ORIGIN, follow_redirects=False,
               data={"deputy_id": str(people["other"].id), "starts_at": NOW.isoformat(),
                     "ends_at": (NOW + H).isoformat()})
    assert r.status_code == 403                                             # View As — ჩაწერა დაბლოკილი
