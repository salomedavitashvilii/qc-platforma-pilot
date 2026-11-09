"""Synthetic adversarial access matrix for write-only Pre-QC ingestion."""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app import domain as D, scope
from app.db import engine
from app.main import app
from app.models import ItemPerson, PreqcCheck, PreqcValidation, QcItem, UserRole
from app.security import Ctx
from app.services.preqc_ingest import ENDPOINT, history, issue_token, visible_validations
from conftest import make_item
from test_preqc_ingest import sent_case

MARKER="SYNTHETIC_PREQC_PRIVATE_FINDING_ONLY"


def login(user,role=None):
    c=TestClient(app)
    data={"user_id":user.id}
    if role: data["role"]=role
    assert c.post("/login/demo",data=data,headers={"origin":"http://testserver"},follow_redirects=False).status_code==303
    return c


@pytest.fixture
def private_result(db,people,item):
    sent_case(db,item)
    payload=json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    payload["protocol"]["protocol_number"]=item.protocol_number
    payload["findings"][0]["official_title"]=MARKER
    _,token=issue_token(db,"synthetic-access-test")
    with TestClient(app) as c:
        assert c.post(ENDPOINT,json=payload,headers={"Authorization":"Bearer "+token,
                      "Idempotency-Key":payload["validation_id"]}).status_code==201
    return payload,token


@pytest.mark.usefixtures("preqc_case_refs")
@pytest.mark.parametrize("key,role,allowed",[
    ("sv",D.SURVEYOR,True),("sv2",D.SURVEYOR,True),("other",D.SURVEYOR,False),
    ("mgr",D.FIELD_MANAGER,True),("mgr2",D.FIELD_MANAGER,False),
    ("op",D.QC_OPERATOR,False),("op2",D.QC_OPERATOR,False),
    ("qcm",D.QC_MANAGER,False),("admin",D.ADMIN,True),
    ("coord",D.COORDINATOR,False),("head",D.HEAD_OF_SERVICE,False),
])
def test_role_owner_matrix_and_backend_helpers(db,people,item,private_result,key,role,allowed):
    context=Ctx(people[key],role)
    assert bool(db.scalars(scope.preqc_items_query(context)).all())==allowed
    assert bool(db.scalars(visible_validations(context)).all())==allowed
    assert bool(history(db,item.id,context))==allowed
    with login(people[key],role) as c:
        page=c.get("/preqc")
        detail=c.get(f"/preqc/validator/{item.id}")
        home=c.get("/").text
    if scope.can_see_preqc(context):
        assert page.status_code==200
        assert ('href="/preqc"' in home)
        assert ((f'/preqc/validator/{item.id}' in page.text) or (f'/preqc/received/{private_result[0]["validation_id"]}' in page.text))==allowed
        assert detail.status_code==(200 if allowed else 404)
    else:
        assert page.status_code==403 and detail.status_code==403
        assert 'href="/preqc"' not in home
    assert (MARKER in detail.text)==allowed


@pytest.mark.parametrize("key",["op","qcm","coord","head"])
def test_no_indirect_result_or_statistics_reads(db,people,item,private_result,key):
    statements=[]
    def capture(conn,cursor,statement,parameters,context,executemany):
        statements.append(statement.lower())
    with login(people[key]) as c:
        event.listen(engine,"before_cursor_execute",capture)
        try:
            for path in ("/",f"/items/{item.id}","/api/items",f"/api/items/{item.id}",
                         "/stats","/api/stats","/stats/tabler-preview","/about"):
                response=c.get(path)
                assert MARKER not in response.text
                assert 'id="preqc-validation"' not in response.text
                assert 'data-preqc-outcome=' not in response.text
            about=c.get("/about").text
        finally:
            event.remove(engine,"before_cursor_execute",capture)
    assert not any("preqc_validations" in sql or "preqc_checks" in sql or "preqc_findings" in sql for sql in statements)
    # About previously exposed a global legacy Pre-QC count to all roles.
    template=(Path(__file__).parents[1]/"app/templates/about.html").read_text(encoding="utf-8")
    assert "counts.preqc is defined" in template


@pytest.mark.parametrize("key",["op","qcm","mgr","sv","admin","coord","head"])
def test_no_result_read_api_for_any_session(db,people,item,private_result,key):
    payload,token=private_result
    with login(people[key]) as c:
        assert c.get(ENDPOINT,headers={"Authorization":"Bearer "+token}).status_code==405
        for path in (ENDPOINT+"/"+payload["validation_id"],"/api/preqc",f"/api/preqc/{item.id}"):
            response=c.get(path)
            assert response.status_code in (404,405)
            assert MARKER not in response.text


def test_machine_token_never_authenticates_a_reader(db,people,item,private_result):
    payload,token=private_result
    h={"Authorization":"Bearer "+token}
    with TestClient(app) as c:
        for path in ("/preqc",f"/preqc/validator/{item.id}",f'/preqc/received/{payload["validation_id"]}',"/api/items",f"/api/items/{item.id}","/api/stats"):
            response=c.get(path,headers=h,follow_redirects=False)
            assert response.status_code in (303,401,403)
            assert MARKER not in response.text
        for method in ("get","head","put","patch","delete"):
            response=getattr(c,method)(ENDPOINT,headers=h)
            assert response.status_code in (403,405)
            assert MARKER not in response.text


# "unlinked" removed: a NULL stored link is matched at read time (tests/test_preqc_link.py), synthetic Pilot only.
@pytest.mark.parametrize("change",["later-ambiguous","protocol-changed","manager-revoked","surveyor-revoked","name-only","unsent","positive"])
def test_unsafe_or_revoked_link_fails_closed(db,people,item,private_result,change):
    role=D.FIELD_MANAGER; key="mgr"
    if change=="later-ambiguous":
        make_item(db,people,protocol=item.protocol_number,cad="synthetic-second-case")
    elif change=="protocol-changed": item.protocol_number="7777777"
    elif change=="unlinked": db.get(PreqcValidation,private_result[0]["validation_id"]).item_id=None
    elif change=="manager-revoked":
        item.field_manager_id=people["mgr2"].id
        item.people=[person for person in item.people if person.kind!=D.P_MANAGER]
    elif change=="surveyor-revoked":
        key="sv"; role=D.SURVEYOR
        item.protocol_creator_id=people["other"].id
        item.people=[person for person in item.people if person.user_id!=people["sv"].id]
    elif change=="name-only":
        item.field_manager_id=None
        item.people=[person for person in item.people if person.kind!=D.P_MANAGER]
        item.people.append(ItemPerson(kind=D.P_MANAGER,name=people["mgr"].full_name,position=0,is_primary=True))
    elif change=="unsent": item.first_sent_at=None
    elif change=="positive": item.close_reason=D.CR_POSITIVE
    db.commit()
    with login(people[key],role) as c:
        assert c.get(f"/preqc/validator/{item.id}").status_code==404
        assert f'/preqc/validator/{item.id}' not in c.get("/preqc").text
    assert history(db,item.id,Ctx(people[key],role))==[]


def test_role_query_cannot_override_session(db,people,item,private_result):
    with login(people["op"],D.QC_OPERATOR) as c:
        assert c.get("/preqc?role=field_manager&user_id="+str(people["mgr"].id)).status_code==403
        assert c.get(f"/preqc/validator/{item.id}?role=surveyor").status_code==403
        assert c.get("/preqc?role=admin&user_id="+str(people["admin"].id)).status_code==403
        assert c.get("/preqc/received/"+private_result[0]["validation_id"]+"?role=admin").status_code==403


@pytest.mark.usefixtures("preqc_case_refs")
def test_active_role_switch_does_not_cache_private_view(db,people,item,private_result,monkeypatch):
    from app import config
    from app.models import Team, TeamMember
    people["qcm"].roles.append(UserRole(role=D.FIELD_MANAGER))
    item.field_manager_id=people["qcm"].id
    team=Team(name="გადართვის გუნდი",manager_id=people["qcm"].id,active=True); db.add(team); db.flush()
    db.add(TeamMember(team_id=team.id,user_id=people["sv"].id)); db.commit()
    monkeypatch.setattr(config,"PREQC_PILOT_MANAGER_IDS",(people["qcm"].id,people["mgr"].id))
    with login(people["qcm"],D.QC_MANAGER) as c:
        assert c.get(f"/preqc/validator/{item.id}").status_code==403
        assert c.post("/role",data={"role":D.FIELD_MANAGER},headers={"origin":"http://testserver"},follow_redirects=False).status_code==303
        response=c.get(f"/preqc/validator/{item.id}")
        assert response.status_code==200 and MARKER in response.text
        assert response.headers["cache-control"]=="no-store"
        c.post("/role",data={"role":D.QC_MANAGER},headers={"origin":"http://testserver"})
        assert c.get(f"/preqc/validator/{item.id}").status_code==403


def test_legacy_scope_is_also_fail_closed(db,people):
    from app.routes.preqc import _scope
    db.add(PreqcCheck(protocol_number="6666666",surveyor_id=people["sv"].id,
                      field_manager_id=people["mgr"].id,score=40,status="fail")); db.commit()
    assert db.scalars(_scope(select(PreqcCheck),Ctx(people["op"],D.QC_OPERATOR))).all()==[]


def test_deactivated_user_cannot_reuse_session(db,people,item,private_result):
    with login(people["mgr"]) as c:
        people["mgr"].active=False; db.commit()
        response=c.get(f"/preqc/validator/{item.id}",follow_redirects=False)
        assert response.status_code in (303,401,403)
        assert MARKER not in response.text


@pytest.mark.parametrize("condition",["unlinked","ambiguous","renumbered","unsent","positive","other-owner"])
def test_admin_all_received_records_without_case_restrictions(db,people,item,private_result,condition):
    payload,token=private_result
    if condition=="unlinked": db.get(PreqcValidation,payload["validation_id"]).item_id=None
    elif condition=="ambiguous": make_item(db,people,protocol=item.protocol_number,cad="synthetic-admin-duplicate")
    elif condition=="renumbered": item.protocol_number="7777777"
    elif condition=="unsent": item.first_sent_at=None
    elif condition=="positive": item.close_reason=D.CR_POSITIVE
    elif condition=="other-owner":
        item.field_manager_id=people["mgr2"].id
        item.people=[person for person in item.people if person.kind!=D.P_MANAGER]
    db.commit()
    admin=Ctx(people["admin"],D.ADMIN)
    assert len(db.scalars(visible_validations(admin)).all())==1
    with login(people["admin"],D.ADMIN) as c:
        page=c.get("/preqc")
        assert page.status_code==200
        assert f'/preqc/received/{payload["validation_id"]}' in page.text
        detail=c.get(f'/preqc/received/{payload["validation_id"]}')
        assert detail.status_code==200 and MARKER in detail.text
        assert detail.headers["cache-control"]=="no-store"
        if condition!="unlinked": assert c.get(f"/preqc/validator/{item.id}").status_code==200
    with login(people["op"],D.QC_OPERATOR) as c:
        assert c.get(f'/preqc/received/{payload["validation_id"]}').status_code==403


@pytest.mark.parametrize("key,role,status",[("op",D.QC_OPERATOR,403),("qcm",D.QC_MANAGER,403),("coord",D.COORDINATOR,403),
                                            ("head",D.HEAD_OF_SERVICE,403),("mgr2",D.FIELD_MANAGER,404),("other",D.SURVEYOR,404)])
def test_admin_all_record_route_not_an_ownership_bypass(db,people,private_result,key,role,status):
    """The record route serves a field role only its own record (case or token owner); others: 403 / 404."""
    payload,_=private_result
    with login(people[key],role) as c:
        response=c.get(f'/preqc/received/{payload["validation_id"]}')
        assert response.status_code==status and MARKER not in response.text


@pytest.mark.usefixtures("preqc_case_refs")
@pytest.mark.parametrize("key,role",[("mgr",D.FIELD_MANAGER),("sv",D.SURVEYOR)])
def test_record_route_serves_the_owner_without_admin_details(db,people,private_result,key,role):
    payload,_=private_result
    with login(people[key],role) as c:
        response=c.get(f'/preqc/received/{payload["validation_id"]}')
    assert response.status_code==200 and "data-link-kind" not in response.text


def test_admin_unlinked_statistics_and_protocol_history(db,people,item,private_result):
    payload,token=private_result
    db.get(PreqcValidation,payload["validation_id"]).item_id=None; db.commit()
    other=copy.deepcopy(payload); other["protocol"]["protocol_number"]="9999999999"
    other["validation_id"]="pqv1-"+"d"*40
    newer=copy.deepcopy(other); newer["validation_id"]="pqv1-"+"e"*40
    newer["checked_at"]="2026-11-05T10:00:00Z"; newer["result"]["score"]=80
    with TestClient(app) as machine:
        for p in (other,newer):
            assert machine.post(ENDPOINT,json=p,headers={"Authorization":"Bearer "+token,
                                "Idempotency-Key":p["validation_id"]}).status_code==201
    with login(people["admin"],D.ADMIN) as c:
        page=c.get("/preqc").text
        assert '<strong data-validator-count>2</strong>' in page
        assert '<strong data-validator-records>3</strong>' in page
        for p in (payload,other,newer):
            detail=c.get('/preqc/received/'+p["validation_id"])
            assert detail.status_code==200
        html=c.get('/preqc/received/'+other["validation_id"]).text
        assert "80/100" in html and "40/100" in html
    with login(people["mgr"]) as c:
        assert "9999999999" not in c.get("/preqc").text


def test_admin_all_legacy_owners(db,people):
    checks=[]
    for n,key in enumerate(("mgr","mgr2")):
        c=PreqcCheck(protocol_number=str(8333300+n),field_manager_id=people[key].id,score=40,status="fail")
        db.add(c); checks.append(c)
    db.commit()
    with login(people["admin"],D.ADMIN) as c:
        page=c.get("/preqc").text
        for row in checks:
            assert row.protocol_number in page
            assert c.get(f"/preqc/{row.id}").status_code==200
    from app.routes.preqc import _scope
    assert len(db.scalars(_scope(select(PreqcCheck),Ctx(people["admin"],D.ADMIN))).all())==2
