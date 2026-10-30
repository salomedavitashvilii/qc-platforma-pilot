"""Fresh synthetic Pre-QC receiver demo; no sender/Hosted Sync integration."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser()
    parser.add_argument("--serve",action="store_true")
    parser.add_argument("--port",type=int,default=8235)
    args=parser.parse_args()
    demo=Path(tempfile.mkdtemp(prefix="qcp-preqc-demo-"))/"demo"
    os.environ.update(QCP_AGENT="1",QCP_DEMO_LOGIN="1",QCP_API_DOCS="1",QCP_BASE_URL="",QCP_SMTP_HOST="",
                      QCP_DATA_DIR=str(demo),QCP_DATABASE_URL="sqlite:///"+(demo/"platform.db").as_posix(),
                      QCP_DISTRIBUTOR_DB=str(demo/"distributor.sqlite"),QCP_QC_WORKBOOK=str(demo/"no-workbook.xlsx"))
    subprocess.run([sys.executable,str(ROOT/"scripts/build_demo_db.py"),"--out",str(demo)],check=True)
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.main import app
    from app.db import SessionLocal
    from app.models import QcItem,PreqcApiToken,User
    from app.scope import field_visible
    from app.services.preqc_ingest import issue_token,ENDPOINT
    payload=json.loads((ROOT/"tests/preqc-example.json").read_text(encoding="utf-8"))
    with SessionLocal() as db:
        item=db.scalar(select(QcItem).where(field_visible(), QcItem.field_manager_id.is_not(None)).order_by(QcItem.id))
        payload["protocol"]["protocol_number"]=item.protocol_number
        item_id=item.id
        manager_name=db.get(User,item.field_manager_id).full_name
        token_id,secret=issue_token(db,"synthetic-local-demo")
    with TestClient(app) as client:
        headers={"Authorization":"Bearer "+secret,"Idempotency-Key":payload["validation_id"]}
        response=client.post(ENDPOINT,json=payload,headers=headers)
        assert response.status_code==201,response.status_code
        assert client.post(ENDPOINT,json=payload,headers=headers).json()["duplicate"] is True
    with SessionLocal() as db:
        db.get(PreqcApiToken,token_id).revoked=True; db.commit()
    print("Pre-QC synthetic API smoke: 2 PASS; temporary machine token revoked")
    print(f"Demo data: {demo}")
    print(f"Login as field manager: {manager_name}")
    print(f"Open http://127.0.0.1:{args.port}/preqc then /preqc/validator/{item_id}")
    if args.serve:
        import uvicorn
        uvicorn.run(app,host="127.0.0.1",port=args.port,access_log=False)

if __name__=="__main__": main()
