"""Video guide demo: a fresh synthetic database, nothing else. argv: app root, data dir, meta.json.

Builds scripts/build_demo_db.py into the data dir, then adds what the videos need through the real code paths:
Pre-QC validations for one surveyor's sent protocols (real Receiver logic) and two earlier notes. Every name, number and code is invented.
Run through run-demo.ps1: QCP_AGENT=1 and a temporary QCP_DATA_DIR keep the app away from any real database."""
import copy
import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT, DATA, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
subprocess.run([sys.executable, "-B", str(ROOT / "scripts/build_demo_db.py"), "--out", str(DATA)], check=True, stdout=subprocess.DEVNULL)
sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app import domain as D  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import ItemPerson, QcEvent, QcItem, User  # noqa: E402
from app.security import Ctx  # noqa: E402
from app.services import feedback, preqc_ingest as I  # noqa: E402

CATALOG = json.loads((ROOT / "app/seed/code_catalog.json").read_text(encoding="utf-8"))
CATALOG = CATALOG.get("codes", CATALOG) if isinstance(CATALOG, dict) else CATALOG
BASE = json.loads((ROOT / "tests/preqc-example.json").read_text(encoding="utf-8"))
SURVEYOR_NAME = "ამზომველი 02"


def finding(code, severity, official, critical=False, advisory=False):
    title = (CATALOG.get(official) or {}).get("name") if official else None
    return dict(code=code, severity=severity, critical=critical, advisory=advisory, official_code=official if title else None, official_title=title)


FAILING = [finding("GIS_OVERLAP", "fail", "GEO-02", True), finding("GIS_GAP", "warn", "GEO-03", False, True), finding("DOC_001", "unknown", None),
           finding("GIS_CORNER", "pass", "GEO-01"), finding("ATR_002", "pass", "ATR-04")]
GOOD = [finding("GIS_CORNER", "pass", "GEO-01"), finding("ATR_002", "pass", "ATR-04"), finding("GIS_GAP", "pass", "GEO-03")]

with SessionLocal() as db:
    me = db.scalar(select(User).where(User.full_name == SURVEYOR_NAME))
    assert me is not None
    mine = db.scalars(select(QcItem).join(ItemPerson).where(ItemPerson.user_id == me.id, ItemPerson.kind == D.P_SURVEYOR,
                                                            QcItem.first_sent_at.is_not(None)).order_by(QcItem.id)).all()
    # the plainest case: sent once as negative, no earlier round of answers
    fresh = [i for i in mine if i.state == D.AWAITING_FIELD and i.verdict == D.NEGATIVE and i.field_response is None and i.qc_comment]
    respond = min(fresh, key=lambda i: db.scalar(select(func.count(QcEvent.id)).where(QcEvent.item_id == i.id)))
    other = next(i for i in mine if i.id != respond.id and i.state != D.CLOSED)
    token_id, _ = I.issue_token(db, "video-guide-demo")
    vids = []
    # protocols not yet in QC: Pre-QC comes first, and only this page has the note buttons in this version
    for n, (number, findings, status, score) in enumerate((("9700101", FAILING, "fail", 62), ("9700102", GOOD, "pass", 98), ("9700103", FAILING[1:2] + GOOD, "warn", 84))):
        p = copy.deepcopy(BASE)
        p["protocol"]["protocol_number"] = number
        p["protocol"]["surveyor_name"] = me.full_name
        p["checked_at"] = f"2026-10-2{n + 3}T10:30:00+04:00"
        p["findings"] = findings
        p["result"] = dict(status=status, score=score, blocking=status == "fail",
                           counts={s: sum(f["severity"] == s for f in findings) for s in ("fail", "warn", "unknown")})
        p["gis"] = dict(status="checked", fail_codes=[f["code"] for f in findings if f["severity"] == "fail"],
                        warn_codes=[f["code"] for f in findings if f["severity"] == "warn"], unknown_codes=[])
        p["f2"] = dict(present=False)
        p["validation_id"] = "pqv1-" + hashlib.sha1(f"video-{n}".encode()).hexdigest()
        I.receive(db, p, p["validation_id"], token_id)
        vids.append(p["validation_id"])
    ctx = Ctx(me, D.SURVEYOR)
    feedback.create(db, ctx, "workflow", "idea", "სინთეტიკური იდეა: სიაში ოქმის ასაკი ჩანდეს.")
    feedback.create(db, ctx, "qc", "other", "სინთეტიკური შენიშვნა: ხარვეზის კოდის განმარტება მინდა.", item_id=other.id)
    db.commit()
    meta = dict(user=me.id, name=me.full_name, respond_item=respond.id, respond_protocol=respond.protocol_number, respond_cad=respond.cadcode,
                preqc=vids, preqc_protocol="9700101", other_item=other.id)
OUT.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
print("seeded", {k: v for k, v in meta.items() if k != "preqc"}, dt.date.today())
