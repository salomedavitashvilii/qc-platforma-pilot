# -*- coding: utf-8 -*-
"""მენეჯერის დროებითი მონაცვლე (2026-11-19): დანიშვნის უფლება, ტიპის შეზღუდვა, scope (მხოლოდ ჩანაცვლებული მენეჯრის
ოქმები), ვადა / გაუქმება — მაშინვე (გახსნილ სესიაშიც), audit, ავტორი — რეალური მონაცვლე, View As, ესკალაცია / ჯაჭვი.
მხოლოდ გამოგონილი მონაცემი."""
import datetime as dt

import pytest
from sqlalchemy import select

from app import domain as D
from app.models import AuditLog, ManagerDeputy, QcEvent, Team, TeamMember
from app.services import deputies as DP
from app.workflow import apply
from tests.conftest import make_item
from tests.test_workflow_2026_11 import ORIGIN, login

NOW = dt.datetime.now()
H = dt.timedelta(hours=1)


@pytest.fixture(autouse=True)
def teams(db, people):
    """საველე გუნდები: mgr — sv, sv2, other; mgr2 — sv (მონაცვლე მხოლოდ საკუთარი გუნდიდან, 2026-11-19)."""
    for mgr, members in (("mgr", ("sv", "sv2", "other")), ("mgr2", ("sv",))):
        t = Team(name=f"გუნდი {mgr}", manager_id=people[mgr].id, kind="field", active=True)
        db.add(t)
        db.flush()
        for m in members:
            db.add(TeamMember(team_id=t.id, user_id=people[m].id))
    db.commit()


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



def test_team_rule_30_days_and_deputy_cannot_manage(db, people):
    """2026-11-19: საველე მენეჯრის მონაცვლე — მხოლოდ მისი გუნდიდან; მაქს. 30 დღე; მონაცვლე ვერ მართავს მონაცვლეობას
    (სერვერზე), ჩვეულებრივი მენეჯერული მოქმედება — კი; თვითდამტკიცება დასაშვებია (აკრძალვა არ არის)."""
    with pytest.raises(DP.DeputyError, match="გუნდის"):                    # sv2 — mgr2-ის გუნდში არაა
        assign(db, people, D.FIELD_MANAGER, "mgr2", "sv2")
    assert [u.id for u in DP.candidates(db, D.FIELD_MANAGER, people["mgr2"].id)] == [people["sv"].id]
    with pytest.raises(DP.DeputyError, match="30"):
        assign(db, people, D.FIELD_MANAGER, "mgr", "sv", start=NOW, end=NOW + dt.timedelta(days=30, minutes=1))
    a = assign(db, people, D.FIELD_MANAGER, "mgr", "sv", start=NOW - H, end=NOW + dt.timedelta(days=29))
    assign(db, people, D.QC_MANAGER, "qcm", "op2")                          # QC — ნებისმიერი QC ოპერატორი
    c = login(people["sv"], D.SURVEYOR)
    as_role(c, D.FIELD_MANAGER)
    r = c.post(f"/deputies/{a.id}/revoke", headers=ORIGIN, follow_redirects=False)
    assert "err=" in r.headers["location"]                                   # გაუქმება — არა
    db.expire_all()
    assert db.get(ManagerDeputy, a.id).revoked_at is None
    with pytest.raises(DP.DeputyError):                                      # სერვისის დონეზეც
        DP.revoke(db, people["sv"], D.FIELD_MANAGER, a.id, deputy_for=people["mgr"])
    db.rollback()
    it = sent_negative(db, people, "7990150")                               # მენეჯერული მოქმედება — კი
    r = c.post(f"/items/{it.id}/action", headers=ORIGIN, follow_redirects=False,
               data={"action": "field_respond", "version": it.version, "response": D.R_CORRECTED})
    assert r.status_code == 303 and "err=" not in r.headers["location"]
    q = login(people["qcm"], D.QC_MANAGER)                                   # ძირითადი მენეჯერი — უფლებები რჩება
    assert q.get("/deputies").status_code == 200


# ── Codex NO-GO (2026-11-19) ──
def test_team_exit_cuts_field_deputy_at_once(db, people):
    assign(db, people, D.FIELD_MANAGER, "mgr", "sv2")
    assert DP.acting(db, people["sv2"], D.FIELD_MANAGER) is not None
    t = db.scalar(select(Team).where(Team.manager_id == people["mgr"].id))
    db.query(TeamMember).filter(TeamMember.team_id == t.id, TeamMember.user_id == people["sv2"].id).delete()
    db.commit()
    assert DP.acting(db, people["sv2"], D.FIELD_MANAGER) is None                  # იმავე სესიაში — მაშინვე
    c = login(people["sv2"], D.SURVEYOR)
    assert as_role(c, D.FIELD_MANAGER).status_code in (303, 403) and c.get("/api/me").json()["role"] != D.FIELD_MANAGER


def test_create_locks_both_people_rows_for_concurrent_assignments(db, people, monkeypatch):
    from sqlalchemy.dialects import postgresql
    seen = []
    real = db.execute

    def spy(stmt, *a, **kw):
        try:
            seen.append(str(stmt.compile(dialect=postgresql.dialect())))
        except Exception:
            pass
        return real(stmt, *a, **kw)
    monkeypatch.setattr(db, "execute", spy)
    assign(db, people, D.FIELD_MANAGER, "mgr", "sv2")
    locks = [q for q in seen if "FOR UPDATE" in q and "FROM users" in q]
    assert locks, seen                                                            # ორივე მონაწილე — FOR UPDATE


# ── UI: ერთი ფორმა (2026-11-20) — ველების კონტრაქტი უცვლელია ──
def test_deputies_page_single_form(db, people):
    import re
    h = login(people["admin"], D.ADMIN).get("/deputies").text
    assert h.count('action="/deputies" class="dp-form') == 1
    assert re.findall(r'name="kind" value="(\w+)"', h) == [D.FIELD_MANAGER, D.QC_MANAGER]
    assert h.count('class="dp-kindset"') == 2 and 'data-kind="qc_manager" hidden disabled' in h
    assert h.count('name="starts_at"') == 1 and h.count('name="ends_at"') == 1 and 'name="replace"' in h
    m = login(people["mgr"], D.FIELD_MANAGER).get("/deputies").text
    assert '<input type="hidden" name="kind" value="field_manager">' in m and 'type="radio" name="kind"' not in m
    assert 'name="principal_id"' not in m and "dp-form dp-3" in m
