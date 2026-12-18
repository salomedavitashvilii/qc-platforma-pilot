import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app.main import app
from app.db import SessionLocal
from app import domain as D
from app.models import ItemPerson, PreqcValidation, PreqcApiToken, QcItem
from app.services.preqc_ingest import ENDPOINT, issue_token
from conftest import make_item

pytestmark = pytest.mark.usefixtures("preqc_case_refs", "trust_all_preqc_rules")

@pytest.fixture
def setup(db, people, item):
    _, token = issue_token(db, "synthetic-machine")
    p = json.loads(Path(__file__).with_name("preqc-example.json").read_text(encoding="utf-8"))
    p["protocol"]["protocol_number"] = item.protocol_number
    return p, token

def send(p, token, **kwargs):
    h = {"Authorization": "Bearer " + token, "Idempotency-Key": p["validation_id"]}
    h.update(kwargs.pop("headers", {}))
    with TestClient(app) as c:
        return c.post(ENDPOINT, json=p, headers=h, **kwargs)

def test_create_duplicate_conflict(db, setup, item):
    p,t=setup
    assert send(p,t).status_code == 201
    assert send(dict(reversed(list(p.items()))),t).json()["duplicate"] is True
    q=copy.deepcopy(p); q["result"]["score"] = 1
    assert send(q,t).status_code == 409
    rows=db.scalars(select(PreqcValidation)).all()
    assert len(rows)==1 and rows[0].item_id==item.id and rows[0].payload==p

@pytest.mark.parametrize("path,value", [
    ("extra",1), ("f2.text","secret"), ("source.extra",1), ("protocol.extra",1),
    ("result.extra",1), ("gis.extra",1), ("result.score",101), ("result.score",True),
    ("result.blocking",1), ("result.status","bad"), ("schema_version","v2"),
    ("validation_id","bad"), ("checked_at","2026-11-03T10:00:00"),
    ("checked_at","bad"), ("protocol.protocol_number","123"), ("protocol.tag","bad tag"),
    ("result.counts.fail",-1), ("gis.status","bad"), ("source.ruleset_version",0),
])
def test_invalid_no_write(db,setup,path,value):
    p,t=setup
    target=p; keys=path.split(".")
    for k in keys[:-1]: target=target[k]
    target[keys[-1]]=value
    r=send(p,t)
    assert r.status_code==422
    assert db.scalar(select(func.count()).select_from(PreqcValidation))==0
    assert "secret" not in r.text

@pytest.mark.parametrize("mode",["missing","wrong","revoked","cookie","wrong-key","duplicate-auth","duplicate-key"])
def test_credentials(db,setup,mode):
    p,t=setup
    headers=[("content-type","application/json"),("authorization","Bearer "+t),("idempotency-key",p["validation_id"])]
    expected=401
    if mode=="missing": headers=[h for h in headers if h[0]!="authorization"]
    if mode=="wrong": headers[1]=("authorization","Bearer invalid")
    if mode=="revoked":
        row=db.scalar(select(PreqcApiToken)); row.revoked=True; db.commit()
    if mode=="cookie": headers.append(("cookie","qcp_session=invalid")); expected=403
    if mode=="wrong-key": headers[2]=("idempotency-key","wrong"); expected=422
    if mode=="duplicate-auth": headers.append(headers[1])
    if mode=="duplicate-key": headers.append(headers[2]); expected=422
    with TestClient(app) as c: r=c.post(ENDPOINT,content=json.dumps(p),headers=headers)
    assert r.status_code==expected
    assert db.scalar(select(func.count()).select_from(PreqcValidation))==0

@pytest.mark.parametrize("ambiguous",[False,True])
def test_unlinked(db,people,setup,ambiguous):
    p,t=setup
    if ambiguous: make_item(db,people,protocol=p["protocol"]["protocol_number"],cad="synthetic-other")
    else: p["protocol"]["protocol_number"]="9999999999"
    assert send(p,t).status_code==201
    assert db.get(PreqcValidation,p["validation_id"]).item_id is None

@pytest.mark.parametrize("role,key,allowed",[("qc_operator","op",False),("qc_operator","op2",False),("surveyor","sv",True),("surveyor","other",False),("field_manager","mgr",True),("field_manager","mgr2",False),("qc_manager","qcm",False),("admin","admin",True)])
@pytest.mark.usefixtures("preqc_kept_history")
def test_ui_access_history(db,people,item,setup,role,key,allowed):
    import datetime as dt
    item.first_sent_at=dt.datetime.now(); db.commit()
    p,t=setup; assert send(p,t).status_code==201
    p2=copy.deepcopy(p); p2["validation_id"]="pqv1-"+"a"*40; p2["checked_at"]="2026-11-04T01:00:00Z"; p2["result"]["score"]=99
    p2["findings"][0]["official_title"]="<script>alert(1)</script>"
    assert send(p2,t).status_code==201
    with TestClient(app) as c:
        assert c.post("/login/demo",data={"user_id":people[key].id,"role":role},headers={"origin":"http://testserver"}).status_code==200
        r=c.get(f"/preqc/validator/{item.id}")
    if allowed:
        assert r.status_code==200 and 'id="preqc-validation"' in r.text
        assert "99/100" in r.text and "40/100" in r.text
        assert r.text.index("99/100") < r.text.index("40/100")
        assert "<script>alert(1)</script>" not in r.text
        assert "&lt;script&gt;" in r.text
    else: assert r.status_code in (403,404)

def test_concurrent_identical(db,setup):
    p,t=setup
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:send(p,t).status_code,range(2)))
    assert sorted(results)==[200,201]
    assert db.scalar(select(func.count()).select_from(PreqcValidation))==1

def test_concurrent_conflict(db,setup):
    p,t=setup; q=copy.deepcopy(p); q["result"]["score"]=12
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda v:send(v,t).status_code,[p,q]))
    assert sorted(results)==[201,409]

def test_no_bearer_bypass_elsewhere(db,setup,people):
    p,t=setup
    with TestClient(app) as c:
        c.post("/login/demo",data={"user_id":people["op"].id},headers={"origin":"http://testserver"})
        assert c.post("/logout",headers={"authorization":"Bearer "+t}).status_code==403

def test_body_guards(db,setup):
    p,t=setup; h={"Authorization":"Bearer "+t,"Idempotency-Key":p["validation_id"],"Content-Type":"application/json"}
    with TestClient(app) as c:
        for body in ('{', '{"a":1,"a":2}', 'NaN'):
            assert c.post(ENDPOINT,content=body,headers=h).status_code==422
        assert c.post(ENDPOINT,content="x"*1048577,headers=h).status_code==413
        h["Content-Type"]="text/plain"
        assert c.post(ENDPOINT,content="{}",headers=h).status_code==415


def test_no_qc_mutations(db,setup,item,people):
    from app.models import QcEvent, QcReview
    event=QcEvent(item_id=item.id,actor_id=people["op"].id,action="saved",comment="synthetic history")
    review=QcReview(item_id=item.id,reviewer_id=people["qcm"].id,marks=[],comment="synthetic review")
    db.add_all([event,review]); db.commit()
    before={column.name:getattr(item,column.name) for column in QcItem.__table__.columns}
    p,t=setup
    assert send(p,t).status_code==201
    db.refresh(item); db.refresh(event); db.refresh(review)
    assert before=={column.name:getattr(item,column.name) for column in QcItem.__table__.columns}
    assert event.comment=="synthetic history" and review.comment=="synthetic review"
    assert db.scalar(select(func.count()).select_from(QcEvent))==1


@pytest.mark.usefixtures("preqc_kept_history")
def test_timezone_order_not_arrival(db,setup,item,people):
    from app.security import Ctx
    from app import domain as D
    sent_case(db,item)
    from app.services.preqc_ingest import history
    p,t=setup
    assert send(p,t).status_code==201
    q=copy.deepcopy(p); q["validation_id"]="pqv1-"+"b"*40
    # Later clock display but earlier UTC instant than 10:15 +04:00.
    q["checked_at"]="2026-11-03T11:00:00+06:00"
    assert send(q,t).status_code==201
    assert history(db,item.id,Ctx(people["mgr"],D.FIELD_MANAGER))[0].validation_id==p["validation_id"]


@pytest.mark.parametrize("role,key",[("surveyor","sv"),("field_manager","mgr")])
def test_unsent_case_stays_hidden(db,people,item,setup,role,key):
    p,t=setup; assert send(p,t).status_code==201
    with TestClient(app) as c:
        c.post("/login/demo",data={"user_id":people[key].id,"role":role},headers={"origin":"http://testserver"})
        r=c.get(f"/preqc/validator/{item.id}")
        assert r.status_code==404 and 'id="preqc-validation"' not in r.text


def test_lowercase_rfc3339(db,setup):
    p,t=setup; p["checked_at"]="2026-11-03t10:15:00z"
    assert send(p,t).status_code==201


def test_timestamp_overflow_is_validation_error(db,setup):
    p,t=setup; p["checked_at"]="9999-12-31T23:59:59-04:00"
    assert send(p,t).status_code==422
    assert db.scalar(select(func.count()).select_from(PreqcValidation))==0

def test_official_defect_component_preserved(db,people,item):
    from app.models import DefectCode,QcItemCode
    from app import domain as D
    db.add(DefectCode(code="DOC-01",name="Synthetic official defect",group="synthetic",severity="Critical"))
    item.codes.append(QcItemCode(code="DOC-01",source="manual"))
    item.state=D.AWAITING_FIELD
    db.commit()
    with TestClient(app) as c:
        c.post("/login/demo",data={"user_id":people["qcm"].id,"role":D.QC_MANAGER},headers={"origin":"http://testserver"})
        html=c.get(f"/items/{item.id}").text
    assert 'class="defect sev-Critical"' in html
    assert 'class="code sev-Critical" title="Synthetic official defect">DOC-01' in html
    assert "Synthetic official defect" in html
    assert 'data-preqc-outcome=' not in html

def field_client(people, key="mgr"):
    c=TestClient(app)
    assert c.post("/login/demo",data={"user_id":people[key].id},headers={"origin":"http://testserver"}).status_code==200
    return c


def sent_case(db,item):
    import datetime as dt
    item.first_sent_at=dt.datetime.now(); db.commit()


def test_preqc_georgian_source_and_placement(db,people,item,setup):
    sent_case(db,item)
    p,t=setup; assert send(p,t).status_code==201
    source=(Path(__file__).parents[1]/"app/templates/preqc/_validation.html").read_text(encoding="utf-8")
    assert "უახლესი შემოწმება" in source and "????" not in source and "\ufffd" not in source
    with field_client(people) as c:
        html=c.get(f"/preqc/validator/{item.id}").text
        item_html=c.get(f"/items/{item.id}").text
    for text in ("უახლესი შემოწმება","ბლოკირება (blocking)","შემოწმების შედეგები","F2 შენიშვნა","ნაწილობრივ შემოწმდა"):
        assert text in html
    assert "არა ხარვეზი" not in html          # 2026-11-16: UNKNOWN ველზე არასოდეს ჩანს (Admin-ის შიდა დიაგნოსტიკა)
    assert "????" not in html
    assert 'id="preqc-validation"' not in item_html
    assert 'class="tag tag-bad"' in html


def test_shared_defect_ui_without_official_mutation(db,people,item,setup):
    from app.models import QcItemCode
    sent_case(db,item)
    p,t=setup; assert send(p,t).status_code==201
    with field_client(people) as c:
        html=c.get(f"/preqc/validator/{item.id}").text
    for outcome in ("fail","warn","pass"):
        assert f'data-preqc-outcome="{outcome}"' in html
    assert 'data-preqc-outcome="unknown"' not in html     # 2026-11-16: UNKNOWN ველზე არასოდეს ჩანს
    assert html.count("Pre-QC · ავტომატური შემოწმება")>=4
    assert db.scalar(select(func.count()).select_from(QcItemCode))==0
    template=(Path(__file__).parents[1]/"app/templates/items/detail.html").read_text(encoding="utf-8")
    assert "defect_card(c.code" in template
    preqc=(Path(__file__).parents[1]/"app/templates/preqc/_validation.html").read_text(encoding="utf-8")
    assert "defect_card(f.official_code" in preqc


def test_validator_refresh_latest_and_legacy_preserved(db,people,item,setup):
    import datetime as dt
    from app.models import PreqcCheck
    sent_case(db,item)
    legacy=PreqcCheck(protocol_number="8888888",surveyor_id=people["sv"].id,
                      field_manager_id=people["mgr"].id,score=77,status="warn",
                      checked_on=dt.date(2026,11,3),protocol_date=dt.date(2026,11,1))
    db.add(legacy); db.commit()
    with field_client(people) as c:
        assert f"/preqc/validator/{item.id}" not in c.get("/preqc").text
        p,t=setup; assert send(p,t).status_code==201
        html=c.get("/preqc").text
        assert f"/preqc/validator/{item.id}" in html and f'/preqc/{legacy.id}' in html
        assert "8888888" in html
        newer=copy.deepcopy(p); newer["validation_id"]="pqv1-"+"c"*40
        newer["checked_at"]="2026-11-04T00:00:00Z"
        newer["result"].update(status="pass",score=100,blocking=False,counts={"fail":0,"warn":0,"unknown":0})
        newer["findings"]=[f for f in newer["findings"] if f["severity"]=="pass"]
        assert send(newer,t).status_code==201
        html=c.get("/preqc").text.split('<section id="validator-results"',1)[1].split("</section>",1)[0]
        assert "100/100" in html and "40/100" not in html
        assert '<strong data-validator-count>1</strong>' in html
        assert "გასასწორებელი: 0" in html and "მზადაა: 1" in html
        assert "100/100" in c.get(f"/preqc/validator/{item.id}").text
        assert "40/100" not in c.get(f"/preqc/validator/{item.id}").text      # the older result was replaced (2026-12-16)
    db.refresh(legacy)
    assert legacy.score==77 and legacy.status=="warn"
    assert db.scalar(select(func.count()).select_from(PreqcCheck))==1


@pytest.mark.parametrize("query,present",[
    ("v_status=fail",True),("v_status=pass",False),
    ("v_code=DOC-01",True),("v_code=GIS_GAP",False),("v_code=missing",False),   # GIS_GAP — UNKNOWN: ველზე არ ჩანს
    ("v_day=2026-11-03",True),("v_day=2026-11-04",False),("v_day=bad",True),
    ("v_protocol=6100001",True),("v_protocol=88888",False),
])
def test_validator_filters(db,people,item,setup,query,present):
    sent_case(db,item)
    p,t=setup; assert send(p,t).status_code==201
    with field_client(people) as c:
        html=c.get("/preqc?"+query).text
    assert (f"/preqc/validator/{item.id}" in html)==present


@pytest.mark.parametrize("key",["mgr2","other"])
def test_validator_list_does_not_leak_other_case(db,people,item,setup,key):
    sent_case(db,item)
    p,t=setup; assert send(p,t).status_code==201
    with field_client(people,key) as c:
        html=c.get("/preqc").text
        assert p["protocol"]["protocol_number"] not in html
        assert f"/preqc/validator/{item.id}" not in html
        assert c.get(f"/preqc/validator/{item.id}").status_code==404


@pytest.mark.parametrize("key",["op","op2","qcm","coord","head"])
def test_existing_preqc_role_guard_retained(db,people,item,setup,key):
    p,t=setup; assert send(p,t).status_code==201
    with field_client(people,key) as c:
        assert c.get("/preqc").status_code==403
        assert c.get(f"/preqc/validator/{item.id}").status_code==403


def test_unlinked_validator_is_not_public(db,people,item,setup):
    sent_case(db,item)
    p,t=setup; p["protocol"]["protocol_number"]="9999999999"
    assert send(p,t).status_code==201
    with field_client(people) as c:
        assert "9999999999" not in c.get("/preqc").text
        assert c.get(f"/preqc/validator/{item.id}").status_code==404


def test_validator_pagination_keeps_filters(db,people,item,setup):
    import datetime as dt
    from app.services.preqc_ingest import receive
    sent_case(db,item)
    p,t=setup
    token_id=db.scalar(select(PreqcApiToken.id))
    for n in range(31):
        case=QcItem(protocol_number=str(7000000+n),cadcode="synthetic-"+str(n),
                    kind="systematic",operator_id=people["op"].id,
                    field_manager_id=people["mgr"].id,first_sent_at=dt.datetime.now(),state="pending")
        case.people=[ItemPerson(kind=D.P_SURVEYOR,user_id=people["sv"].id,position=0,is_primary=True)]
        db.add(case); db.commit()
        payload=copy.deepcopy(p)
        payload["protocol"]["protocol_number"]=case.protocol_number
        payload["validation_id"]="pqv1-"+format(n,"040x")
        assert receive(db,payload,payload["validation_id"],token_id) is False
    with field_client(people) as c:
        page1=c.get("/preqc?v_status=fail&page=3").text
        assert "v_page=2" in page1 and "v_status=fail" in page1 and "page=3" in page1
        page2=c.get("/preqc?v_status=fail&v_page=2&page=3").text
    first=page1.split('<section id="validator-results"',1)[1].split('</section>',1)[0]
    second=page2.split('<section id="validator-results"',1)[1].split('</section>',1)[0]
    assert first.count('data-href="/preqc/validator/')==30
    assert second.count('data-href="/preqc/validator/')==1
