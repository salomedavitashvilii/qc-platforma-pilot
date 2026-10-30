"""T-035 live HTTP smoke on an explicitly marked SYNTHETIC demo only.

QCP_AGENT=1 QCP_DATA_DIR=<new synthetic demo> QCP_PORT=8303
python scripts/smoke_distributor_import.py [--confirm]
Exit 2 means Backend/UI dependency unverified, never a successful import smoke.
"""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from html.parser import HTMLParser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Inputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name"):
            self.values[attrs["name"]] = attrs.get("value", "")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--confirm", action="store_true", help="Create one synthetic item in marked demo")
    options = args.parse_args()
    if os.environ.get("QCP_AGENT") != "1" or not os.environ.get("QCP_DATA_DIR"):
        raise SystemExit("QCP_AGENT=1 and an explicit synthetic QCP_DATA_DIR are required")
    import requests
    from openpyxl import Workbook
    from sqlalchemy import select
    from app import domain as D
    from app.db import SessionLocal
    from app.models import QcItem, Setting, User, UserRole
    with SessionLocal() as db:
        assert db.get(Setting, "demo_dataset"), "Refuse unmarked database: generate a NEW synthetic demo first"
    # Critical all-role page regression remains runnable before Import Backend exists.
    result = subprocess.run([sys.executable, str(ROOT/"scripts/smoke_pages.py")], cwd=ROOT)
    if result.returncode:
        raise SystemExit(result.returncode)
    if importlib.util.find_spec("app.services.distributor_import") is None:
        print(json.dumps({"baseline_smoke": "PASS", "T035": "UNVERIFIED", "reason": "Backend not integrated"}))
        return 2
    port = int(os.environ.get("QCP_PORT", "8303"))
    base = f"http://127.0.0.1:{port}"
    with SessionLocal() as db:
        def role_user(role):
            return db.scalar(select(User).join(UserRole).where(UserRole.role == role, User.active.is_(True)))
        users = {role: role_user(role) for role in (D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR,
                    D.FIELD_MANAGER, D.SURVEYOR, D.COORDINATOR, D.HEAD_OF_SERVICE)}
        people = db.get(Setting, D.PILOT_IMPORT_SETTING)
        if not people or not people.value.get("operators") or not people.value.get("managers"):
            print("UNVERIFIED: configure synthetic Pilot participants through the admin form first")
            return 2
        op = db.get(User, people.value["operators"][0])
        mgr = db.get(User, people.value["managers"][0])
        data = (op.id, op.full_name, mgr.full_name, users[D.SURVEYOR].full_name)
        user_ids = {role: user.id for role, user in users.items()}
    def login(role):
        s = requests.Session()
        s.headers.update({"Origin": base})
        r = s.post(base+"/login/demo", data={"user_id": user_ids[role], "role": role}, timeout=15, allow_redirects=False)
        assert r.status_code == 303 and "err=" not in r.headers["location"]
        return s
    checks = 0
    for role in (D.QC_OPERATOR, D.FIELD_MANAGER, D.SURVEYOR, D.COORDINATOR, D.HEAD_OF_SERVICE):
        s = login(role)
        for method, route in [("GET", ""), ("POST", "/preview"), ("POST", "/confirm"), ("GET", "/runs/999999")]:
            r = s.request(method, base+"/distribution/import"+route, timeout=15, allow_redirects=False)
            assert r.status_code == 403, (role, route, r.status_code)
            checks += 1
    sys.path.insert(0, str(ROOT/"tests"))
    from distributor_fixtures import HEADER, SHEET, excel_row
    protocol = 9_000_000 + time.time_ns() % 900_000
    book = Workbook()
    book.active.title = SHEET
    book.active.append(list(HEADER))
    book.active.append(excel_row(1, protocol=protocol, cadcode=f"999.01.01.01.999.{protocol}",
                                 operator=data[1], manager=data[2], surveyor=data[3]))
    content = io.BytesIO()
    book.save(content)
    book.close()
    s = login(D.ADMIN)
    r = s.post(base+"/distribution/import/preview", files={"file": ("synthetic-smoke.xlsx", content.getvalue())}, timeout=30)
    assert r.status_code == 200
    parser = Inputs()
    parser.feed(r.text)
    if not parser.values.get("token"):
        print("UNVERIFIED: preview template/token missing; Backend/UI integration required")
        return 2
    token = parser.values["token"]
    r = s.post(base+"/distribution/import/confirm", data={"token": token}, timeout=30, allow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]
    if not options.confirm:
        print(json.dumps({"checks": checks+2, "preview": "PASS", "confirm": "UNVERIFIED: --confirm not supplied"}))
        return 2
    destinations = []
    for _ in range(2):
        r = s.post(base+"/distribution/import/confirm", data={"token": token, "final_confirmed": "1"}, timeout=30, allow_redirects=False)
        assert r.status_code == 303 and "/distribution/import/runs/" in r.headers["location"]
        destinations.append(r.headers["location"])
    assert destinations[0].split("?")[0] == destinations[1].split("?")[0]
    assert s.get(base+destinations[0], timeout=15).status_code == 200
    with SessionLocal() as db:
        item = db.scalar(select(QcItem).where(QcItem.protocol_number == str(protocol)))
        assert item and item.operator_id == data[0]
    print(json.dumps({"checks": checks+6, "T035": "PASS", "data": "synthetic only"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
