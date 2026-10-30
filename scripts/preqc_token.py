"""Local machine token issuance/revocation. Never run against production without approval."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import Base, engine, SessionLocal
from app.models import PreqcApiToken
from app.services.preqc_ingest import issue_token

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description="Pre-QC machine credentials; issue prints the secret ONCE")
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--issue", metavar="MACHINE_LABEL")
    group.add_argument("--revoke", type=int, metavar="TOKEN_ID")
    args=parser.parse_args()
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if args.issue:
            ident,raw=issue_token(db,args.issue)
            print(f"Token ID: {ident}; store the following secret securely; do not log it")
            print(raw)
        else:
            token=db.get(PreqcApiToken,args.revoke)
            if token is None: parser.error("Unknown token ID")
            token.revoked=True; db.commit()
            print("Token revoked")
