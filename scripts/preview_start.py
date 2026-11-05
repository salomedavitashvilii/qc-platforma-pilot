# -*- coding: utf-8 -*-
"""
Hosted UI Preview — სინთეზური მონაცემი, ახალი SQLite ბაზა ყოველ გაშვებაზე, დემო შესვლა PIN-ით.

    python scripts/preview_start.py                  # ლოკალურად: http://127.0.0.1:8310 (PIN არჩევითია)
    python scripts/preview_start.py --seed-only      # მხოლოდ ბაზა და seed, სერვერის გარეშე (ტესტები)
    Render Start Command:  python scripts/preview_start.py

🔐 იზოლაცია — ყველაფერი აპლიკაციის იმპორტამდე მოწმდება (`plan`), შეცდომისას სკრიპტი არ ირთვება:
  • ბაზა, ფაილები და განაწილების წყარო — მხოლოდ ახალ `mkdtemp` საქაღალდეში (სისტემის temp). გარემოში
    მითითებული სხვა ბაზა (PostgreSQL, `DATABASE_URL`, `QCP_DATABASE_EXPECT`) → უარი, ჩუმი ჩანაცვლება არა;
  • Google, SMTP, API docs — აკრძალულია; Production-ის არცერთი მისამართი/გასაღები არ გამოიყენება;
  • `QCP_AGENT=1` — მეორე ფენა: `app/config.py` დემო/temp-ის გარეთ არსებულ ყველა მისამართს დემოთი ცვლის;
  • seed-ის machine token პროცესის შიგნით იქმნება, არსად იბეჭდება და seed-ის ბოლოს **უქმდება** —
    Preview-ის Receiver გარედან მონაცემს ვერ მიიღებს.
🔐 Hosted (Render, ან არა-loopback host): PIN სავალდებულოა (≥ 24 სიმბოლო), სესიის გასაღები ≥ 32,
   მისამართი მხოლოდ https. PIN/გასაღები ლოგში არასოდეს იბეჭდება.
"""
import argparse
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SINCE = "2026-01-01T00:00:00+04:00"
PIN_MIN, SECRET_MIN = 24, 32
FORBIDDEN = ("DATABASE_URL", "QCP_DATABASE_EXPECT", "QCP_GOOGLE_CLIENT_ID", "QCP_GOOGLE_CLIENT_SECRET",
             "QCP_GOOGLE_ALLOWED_DOMAIN", "QCP_SMTP_HOST", "QCP_SMTP_USER", "QCP_SMTP_PASSWORD",
             "QCP_API_DOCS", "QCP_DEV_PAGES")
OWNED = ("QCP_DATA_DIR", "QCP_DATABASE_URL", "QCP_DISTRIBUTOR_DB", "QCP_QC_WORKBOOK")


class Refused(SystemExit):
    """გარემო Preview-სთვის უსაფრთხო არ არის. ტექსტში მხოლოდ ცვლადის სახელია, მნიშვნელობა — არასოდეს."""


def plan(env, host, data_dir):
    """გარემო → Preview-ის ცვლადები. არაფერს ცვლის; უარისას `Refused`."""
    hosted = bool(env.get("RENDER")) or host not in ("127.0.0.1", "localhost", "::1")
    for key in FORBIDDEN:
        if env.get(key, "").strip():
            raise Refused(f"Preview refused: {key} must not be set")
    for key in OWNED:
        if env.get(key, "").strip():
            raise Refused(f"Preview refused: {key} is set by the script itself — remove it")
    pin = env.get("QCP_DEMO_PIN", "").strip()
    secret = env.get("QCP_SESSION_SECRET", "")
    base = (env.get("QCP_BASE_URL") or env.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if hosted:
        if len(pin) < PIN_MIN or len(set(pin)) < 8:
            raise Refused(f"Preview refused: QCP_DEMO_PIN needs at least {PIN_MIN} random characters")
        if len(secret) < SECRET_MIN:
            raise Refused(f"Preview refused: QCP_SESSION_SECRET needs at least {SECRET_MIN} characters")
        if not base.startswith("https://"):
            raise Refused("Preview refused: QCP_BASE_URL (or RENDER_EXTERNAL_URL) must be https")
    d = Path(data_dir)
    out = {"QCP_AGENT": "1", "QCP_DEMO_LOGIN": "1", "QCP_BASE_URL": base,
           "QCP_DATA_DIR": str(d), "QCP_DATABASE_URL": "sqlite:///" + (d / "platform.db").as_posix(),
           "QCP_DISTRIBUTOR_DB": str(d / "distributor.sqlite"), "QCP_QC_WORKBOOK": str(d / "no-workbook.xlsx"),
           "QCP_PREQC_MAP": "1", "QCP_PREQC_F2": "1", "QCP_PREQC_FIELD_VISIBLE": "1",
           "QCP_PREQC_MAP_SINCE": SINCE, "QCP_PREQC_F2_SINCE": SINCE}
    if hosted:
        out["QCP_COOKIE_SECURE"] = "1"
    return out, hosted


# ══════════════════════════════════════════════════════════════════════
#  სინთეზური seed — handoff/map-v2/ui-tools/v2_seed.py + handoff/preview/preview_seed.py, რეპოს შიგნით
# ══════════════════════════════════════════════════════════════════════

def seed(data_dir):
    """დემო ბაზა + Pre-QC სცენარები რეალური endpoint-ებით. აბრუნებს {admin, ids}; token ბოლოს უქმდება."""
    import subprocess
    subprocess.run([sys.executable, str(ROOT / "scripts/build_demo_db.py"), "--out", str(data_dir)],
                   check=True, stdout=subprocess.DEVNULL)
    sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
    from fastapi.testclient import TestClient
    from sqlalchemy import select, update
    from app import config, domain as D
    from app.db import SessionLocal
    from app.main import app
    from app.models import PreqcApiToken, QcItem, User, UserRole
    from app.scope import field_visible
    from app.services import preqc_present as PP
    from app.services.preqc_demo import CHECKS
    from app.services.preqc_ingest import ENDPOINT, issue_token
    import preqc_f2_fixture as F2
    import preqc_map_fixture as M

    # 🔐 config-მა ზუსტად ჩვენი საქაღალდე უნდა აირჩიოს — სხვა შემთხვევაში არაფერი იწერება
    if Path(config.DATA_DIR).resolve() != Path(data_dir).resolve() or not config.DATABASE_URL.startswith("sqlite:///"):
        raise Refused("Preview refused: the app did not select the preview database")

    base = json.loads((ROOT / "tests/preqc-example.json").read_text(encoding="utf-8"))
    cat = json.loads((ROOT / "app/seed/code_catalog.json").read_text(encoding="utf-8"))
    cat = cat.get("codes", cat) if isinstance(cat, dict) else cat
    LON, LAT, DX, DY = M.LON, M.LAT, M.DX, M.DY

    def feat(geom, **p):
        return dict(type="Feature", properties=p, geometry=geom)

    def line(*pts):
        return dict(type="LineString", coordinates=[list(x) for x in pts])

    OVER, NB1, NB2 = "000.00.00.00.000.002", "000.00.00.00.000.011", "000.00.00.00.000.012"
    rect = M._rect

    def context():
        n = [feat(rect(LON - DX, LAT, LON - 0.00004, LAT + DY), role="neighbour", cadcode=NB1),
             feat(rect(LON, LAT + DY + 0.00004, LON + DX, LAT + 2 * DY), role="neighbour", cadcode=NB2),
             feat(rect(LON - DX, LAT - DY, LON - 0.00004, LAT - 0.00004), role="neighbour", cadcode=None)]
        b = [feat(rect(LON + 0.00006, LAT + 0.00006, LON + 0.00016, LAT + 0.00014), role="building", id="B1", number="1"),
             feat(rect(LON + 0.0002, LAT + 0.00006, LON + 0.0003, LAT + 0.00014), role="building", id="B2", number=None),
             feat(rect(LON + 0.00006, LAT + 0.0002, LON + 0.00016, LAT + 0.00028), role="building", id="B3", number="3"),
             feat(rect(LON + 0.0002, LAT + 0.0002, LON + 0.0003, LAT + 0.00028), role="building", id="B3", number="3a"),
             feat(dict(type="Point", coordinates=[LON + 0.00018, LAT + 0.00032]), role="building", id="B4", number="4")]
        s = [feat(line((LON, LAT), (LON + DX, LAT)), role="boundary", type="ღობე"),
             feat(dict(type="MultiLineString", coordinates=[[[LON, LAT + DY], [LON + DX, LAT + DY]],
                                                             [[LON, LAT], [LON, LAT + DY]]]), role="boundary", type=None)]
        w = [feat(line((LON - 0.0002, LAT - 0.0001), (LON + 0.0006, LAT - 0.0001)), role="windbreak",
                  object_id="88", alt_code=None, overlap_m2=None),
             feat(rect(LON + 0.0001, LAT - 0.00008, LON + 0.0003, LAT + 0.00002), role="windbreak",
                  object_id="89", alt_code="WB-9", overlap_m2=12.5)]
        return dict(neighbour=n, building=b, boundary=s, windbreak=w)

    def v2doc(vid, layers=None, links=(), drop=()):
        d = M.build(vid)
        d["schema_version"] = "preqc.pilot.map.v2"
        d["features"] = [x for x in d["features"] if x["properties"]["role"] in ("parcel", "overlap", "pin")]
        lay = dict(d["layers"])
        for role, feats in context().items():
            feats = [] if role in drop else feats
            d["features"] += feats
            lay[role] = dict(status="ok", count=len(feats), total=len(feats))
        for role, extra in (layers or {}).items():
            lay[role] = dict(lay[role], **extra)
        d["layers"] = lay
        d["bounds"] = [[LAT - 0.00012, LON - DX], [LAT + 0.00034, LON + 0.0006]]
        d["links"] = list(d["links"]) + [dict(x) for x in links]
        return d

    L_ALL = [dict(code="GIS_BLD_OUT", role="building", ref="B1"), dict(code="GIS_BOUNDARY_TYPE", role="neighbour", ref=NB1),
             dict(code="GIS_ADJ_SAME_PERSON", role="overlap", ref=OVER)]

    def f(code, sev="fail", oc="GEO-02", crit=True, adv=False):
        return dict(code=code, severity=sev, critical=crit, advisory=adv, official_code=oc, official_title="სინთეტიკური ხარვეზი")

    FIND_ALL = [f("GIS_BLD_OUT", oc="ATR-04"), f("GIS_BOUNDARY_TYPE", "warn", "GEO-04", False, True),
                f("GIS_ADJ_SAME_PERSON", "warn", "PRC-02", False, True), f("GIS_OVERLAP"),
                f("GIS_GAP", "warn", "GEO-03", False, True), f("GIS_WINDBREAK", oc="GEO-05", crit=False, adv=True)]

    official = {c[0]: c[1] for c in CHECKS}
    official.update(GIS_BLD_OUT="ATR-04", GIS_BOUNDARY_TYPE="GEO-04", GIS_ADJ_SAME_PERSON="PRC-02",
                    GIS_OVERLAP="GEO-02", GIS_GAP="GEO-03", GIS_WINDBREAK="GEO-01")

    def fnd(code, sev, crit=False, adv=False):
        oc = official.get(code)
        nm = (cat.get(oc) or {}).get("name")
        return dict(code=code, severity=sev, critical=crit, advisory=adv, official_code=oc if nm else None, official_title=nm)

    problems = [fnd("GIS_BLD_OUT", "fail", True), fnd("GIS_OVERLAP", "fail", True), fnd("GIS_BOUNDARY_TYPE", "warn", False, True),
                fnd("GIS_ADJ_SAME_PERSON", "warn", False, True), fnd("GIS_GAP", "warn", False, True),
                fnd("GIS_WINDBREAK", "fail", False, True), fnd("DOC_001", "unknown")]
    codes = [c for c in PP.catalog()["code_label_ok"] if c not in ("GIS_CORNER", "TRANSACTION_SCOPE")]
    skip = {x["code"] for x in problems}

    def passes(skip_, n):
        return [fnd(c, "pass") for c in codes if c not in skip_][:n]

    tail = [fnd("GIS_CORNER", "pass"), dict(fnd("TRANSACTION_SCOPE", "warn"), official_code=None, official_title=None)]
    note = ("სინთეტიკური F2 შენიშვნა დემონსტრაციისთვის.\nმოსარგებლე: ტესტ ტესტიშვილი, პ/ნ 00000000000.\n"
            "ნაკვეთი ზედდებაშია მეზობელთან 000.00.00.00.000.002, მიზეზი: საზღვრის დაზუსტება.\nშენობა B1 ნაკვეთის საზღვართან დგას.")
    long_note = "\n".join(f"{i}. სინთეტიკური აბზაცი F2-ის სრული ჩვენების შესამოწმებლად, ტესტ ტესტიშვილი, "
                          f"ნაკვეთი 000.00.00.00.000.001." for i in range(1, 81)) + "\nბოლო ხაზი F2-END"

    with SessionLocal() as db:
        admin = db.scalar(select(User).join(UserRole).where(UserRole.role == D.ADMIN, User.active.is_(True)).order_by(User.id)).id
        _, secret = issue_token(db, "preview-seed")
        first = db.scalar(select(QcItem).where(field_visible(), QcItem.field_manager_id.is_not(None)).order_by(QcItem.id))
        proto = first.protocol_number
        free = list(dict.fromkeys(db.scalars(select(QcItem.protocol_number).where(
            field_visible(), QcItem.field_manager_id.is_not(None), QcItem.protocol_number != proto)
            .order_by(QcItem.id).limit(40)).all()))

    def vid(n):
        return "pqv1-" + format(n, "040x")

    def counts(fi):
        return {s: sum(x["severity"] == s for x in fi) for s in ("fail", "warn", "unknown")}

    at = "2026-10-10T09:00:00+04:00"
    # name: (n, protocol, checked_at, findings, status, score, blocking, map builder, F2 text)
    scenarios = {
        "FULL": (1, "9990401", at, FIND_ALL, "fail", 40, True, lambda v: v2doc(v, links=L_ALL), None),
        "AMBIG": (2, "9990402", at, [f("GIS_BLD_OUT", oc="ATR-04")], "fail", 40, True,
                  lambda v: v2doc(v, links=[dict(code="GIS_BLD_OUT", role="building", ref="B3")]), None),
        "MISSING": (3, "9990403", at, [f("GIS_BLD_OUT", oc="ATR-04"), f("GIS_BOUNDARY_TYPE", "warn", "GEO-04", False, True),
                                       f("GIS_WINDBREAK", oc="GEO-05", crit=False, adv=True)], "fail", 40, True,
                    lambda v: v2doc(v, drop=("windbreak",)), None),
        "LIMITED": (4, "9990404", at, [f("GIS_OVERLAP")], "fail", 40, True,
                    lambda v: v2doc(v, layers={r: dict(status="limited", total=t) for r, t in
                                               (("neighbour", 9), ("building", 8), ("boundary", 7), ("windbreak", 6))}), None),
        "BAD": (5, "9990405", at, [f("GIS_OVERLAP")], "fail", 40, True,
                lambda v: v2doc(v, drop=("neighbour", "building", "boundary", "windbreak"),
                                layers=dict(neighbour=dict(status="timeout"), building=dict(status="unavailable"),
                                            boundary=dict(status="no_data"), windbreak=dict(status="ok"))), None),
        "V1": (6, "9990406", at, [f("GIS_OVERLAP"), f("GIS_GAP", "warn", "GEO-03", False, True), f("GIS_BLD_OUT", oc="ATR-04")],
               "fail", 40, True, M.build, None),
        "X": (7, proto, "2026-10-11T09:00:00+04:00", FIND_ALL, "fail", 40, True, lambda v: v2doc(v, links=L_ALL), None),
        "Y": (8, proto, "2026-10-12T09:00:00+04:00", [f("GIS_OVERLAP")], "fail", 40, True, M.build, None),
        "DEMO": (70, free[0], "2026-10-20T09:00:00+04:00", problems + passes(skip, 33) + tail, "fail", 40, True,
                 lambda v: v2doc(v, links=L_ALL), note),
        "PASS40": (71, free[1], "2026-10-21T09:00:00+04:00", passes(set(), 40) + tail, "pass", 98, False, v2doc, note),
        "F2LONG": (72, free[2], "2026-10-22T09:00:00+04:00", problems[:2] + passes(skip, 10), "fail", 60, True,
                   lambda v: v2doc(v, links=L_ALL), long_note),
    }
    ids = {}
    with TestClient(app) as c:
        def h(k):
            return {"Authorization": "Bearer " + secret, "Idempotency-Key": k}
        for name, (n, pn, when, fi, st, score, blocking, build, text) in scenarios.items():
            p = copy.deepcopy(base)
            v = ids[name] = vid(n)
            p.update(validation_id=v, checked_at=when, findings=fi,
                     result=dict(status=st, score=score, blocking=blocking, counts=counts(fi)))
            p["protocol"]["protocol_number"] = pn
            p["gis"] = dict(status="checked", fail_codes=[], warn_codes=[], unknown_codes=[])
            p["f2"] = dict(present=True)
            for method, path, body in (("post", ENDPOINT, p), ("put", f"{ENDPOINT}/{v}/map", build(v)),
                                       ("put", f"{ENDPOINT}/{v}/f2", F2.build(v, text or "სინთეტიკური F2-" + name))):
                r = getattr(c, method)(path, content=json.dumps(body, ensure_ascii=True),
                                       headers=dict(h(v), **{"Content-Type": "application/json"}))
                if r.status_code != 201:
                    raise SystemExit(f"Preview seed failed: {name} {path.rsplit('/', 1)[-1]} → {r.status_code}")
    with SessionLocal() as db:                    # 🔐 seed-ის შემდეგ აქტიური machine token არ რჩება
        db.execute(update(PreqcApiToken).values(revoked=True))
        db.commit()
        if db.scalar(select(PreqcApiToken.id).where(PreqcApiToken.revoked.is_(False))) is not None:
            raise SystemExit("Preview seed failed: a machine token is still active")
    return {"admin": admin, "ids": ids}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hosted UI Preview on synthetic data")
    ap.add_argument("--host", default=None, help="default: 0.0.0.0 on Render, else 127.0.0.1")
    ap.add_argument("--port", type=int, default=None, help="default: $PORT or 8310")
    ap.add_argument("--seed-only", action="store_true", help="build and seed, do not serve")
    a = ap.parse_args(argv)
    host = a.host or ("0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1")
    port = a.port or int(os.environ.get("PORT") or 8310)
    data = tempfile.mkdtemp(prefix="qcp-preview-")
    values, hosted = plan(os.environ, host, data)
    os.environ.update(values)
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)     # Render-ის ლოგი ხაზ-ხაზ, ბუფერის გარეშე
    with contextlib.redirect_stdout(io.StringIO()):
        meta = seed(data)
    (Path(data) / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    print(f"Preview ready ({'hosted' if hosted else 'local'}), data in a new temp folder; "
          f"{len(meta['ids'])} synthetic Pre-QC records; machine tokens revoked.")
    for k in ("DEMO", "PASS40", "LIMITED", "BAD", "F2LONG", "X", "Y"):
        print(f"  {k:7} /preqc/received/{meta['ids'][k]}")
    if a.seed_only:
        print("META " + str(Path(data) / "meta.json"))
        return 0
    import uvicorn
    from app.main import app
    uvicorn.run(app, host=host, port=port, log_level="warning",
                proxy_headers=hosted, forwarded_allow_ips="*" if hosted else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
