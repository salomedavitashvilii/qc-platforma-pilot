# -*- coding: utf-8 -*-
"""Pre-QC „საეჭვო ხარვეზები“ — Admin-ის განხილვა თითო ხარვეზზე, საველე როლების ხედის ერთადერთი ფილტრი.

🔐 მიღებული payload არასოდეს იცვლება. ფილტრი მხოლოდ წაკითხვისას მუშაობს და ასლს ქმნის.
🔐 Admin ხედავს სრულ, ორიგინალ payload-ს. ამზომველი, საველე მენეჯერი და „მომხმარებლის ხედი“ (view-as) ხედავენ
   მხოლოდ `field_payload()`-ის შედეგს. ყველა წამკითხველი (სია, დეტალები, ისტორია, სტატისტიკა, რუკა, შენიშვნები)
   ამ მოდულს იძახებს.

წესის დონე (tier):
  trusted  — ხარვეზი ამზომველს ავტომატურად უჩანს, თუ ვალიდაცია წესის სანდოდ გამოცხადების შემდეგ შემოწმდა
             (`since`). Admin-ის მიერ მოგვიანებით სანდოდ გამოცხადებული წესი ძველ ვალიდაციებზე თავისით არაფერს აქვეყნებს.
  review   — ხარვეზი დამალულია, სანამ Admin კონკრეტულ ხარვეზს არ დაადასტურებს. ნაგულისხმევია ყველა უცნობი წესისთვის.
  disabled — არასოდეს უჩანს საველე როლს, დადასტურებაც შეუძლებელია.

⚠️ შეზღუდვა: payload-ში ხარვეზის ტექსტი და „განშტოება“ არ მოდის (მხოლოდ code/severity/critical/advisory). ამიტომ
   წესს, რომელსაც სანდო და საეჭვო განშტოებები აქვს (მაგ. GIS_OVERLAP: FAIL ცარიელ F2-ზე, WARN/UNKNOWN — ტექსტის
   შაბლონით), მთლიანად review ენიჭება.

გადაწყვეტილებები (approve / reject) ინახება `audit_log`-ში, action = `preqc_finding_review`, append-only:
ისტორია არ იშლება და არ იცვლება. მიმდინარე მდგომარეობა = ბოლო ჩანაწერი. საკვანძო = (validation_id, ინდექსი, code).
ხელახალი ვალიდაცია, რომლის შედეგი შეიცვალა, ახალ validation_id-ს იღებს (შიგთავსის ანაბეჭდი), ამიტომ ძველი
დამტკიცება ავტომატურად არ გადადის. (ცალკე ცხრილი არ შეიქმნა: `models.py` lead-ის ზონაა.)

სტატუსი / ქულა საველე ხედში: თუ არცერთი არა-PASS ხარვეზი არ დამალულა, Validator-ის შედეგი უცვლელია. სხვა შემთხვევაში
counts და blocking ხილული ხარვეზებით ითვლება (არსებული წესით). სტატუსი Validator-ის საკუთარი წესით (Desktop-ის აუდიტი,
2026-11-10): კრიტიკული FAIL → fail; კრიტიკული UNKNOWN → review; სხვა შემთხვევაში სტატუსს ქულა წყვეტს. ამ ბოლო
შემთხვევაში და ქულისთვის საერთოდ მნიშვნელობა არ ჩანს (None — „დაზუსტდება“): ქულის თავიდან დათვლა ახალ ფორმულას მოითხოვდა.
"""
import copy
import datetime as dt
import re

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from .. import config
from .. import domain as D
from ..models import AuditLog, PreqcValidation, Setting, User
from ..security import audit

TRUSTED, REVIEW, DISABLED = "trusted", "review", "disabled"
TIERS = (TRUSTED, REVIEW, DISABLED)
SETTING_KEY = "preqc_rule_tiers"
ACTION = "preqc_finding_review"
RULE_ACTION = "preqc_rule_tier"
ENTITY = "preqc_finding"
OPS = ("approve", "reject")
TEXT_MAX = 2000
REASON_MAX = 500
CODE_RE = re.compile(r"^[A-Z0-9_]{2,64}$")
EPOCH = dt.datetime(1970, 1, 1)

# ── საწყისი კლასიფიკაცია — Desktop-ის აუდიტი „Pre-QC Desktop — რას ამოწმებს პროგრამა ამ ეტაპზე“ (2026-11-10) ──
# trusted: დეტერმინისტული შედარება (რიცხვი, გეომეტრია, ატრიბუტი, ცარიელი ველი), ტექსტის შაბლონის გარეშე.
# review: ტექსტის შაბლონი / OCR / EXIF, აუდიტში აღნიშნული ხარვეზი, ან სანდო და საეჭვო განშტოებები ერთ წესში.
# disabled: Desktop-ში გათიშული ან ამოღებული — ამზომველს არ უნდა უჩანდეს, თუნდაც ძველ payload-ში იყოს.
BASELINE = {
    # ✅ trusted
    "NOTE_001": TRUSTED,           # F2 ცარიელია — შინაარსს არ აფასებს
    "SLR_002": TRUSTED,            # SLR განაცხადი მოიძებნა / ვერ მოიძებნა
    "SLR_003": TRUSTED,            # SLR დასრულებულია (რეკომენდაცია)
    "DOC_002": TRUSTED,            # ფოტოების რაოდენობა
    "A3_NONAGRI": TRUSTED,         # A3 დანიშნულება ↔ კატეგორია (ლექსიკონი)
    "GIS_CAT_MATCH": TRUSTED,
    "GIS_A3_WFS_MATCH": TRUSTED,
    "GIS_TOPO": TRUSTED,
    "GIS_GAP": TRUSTED,
    "GIS_PARCEL_INFO": TRUSTED,
    "GIS_BLD_MATCH": TRUSTED,
    "GIS_BLD_NUMBER": TRUSTED,
    "GIS_BLD_OUT": TRUSTED,
    "GIS_BLD_OVERLAP": TRUSTED,
    "GIS_BLD_LR_NUMBER": TRUSTED,
    "REG_PURPOSE": TRUSTED,
    # 🟠 review
    "REFUSAL_REASON": REVIEW,      # ქვესტრიქონის შაბლონი — ძალიან ადვილად იღებს PASS-ს (აუდიტი §5.3)
    "FORMLESS_DEAL_TIME": REVIEW,  # F2 ტექსტის შაბლონი
    "SELF_OCCUPIED_TIME": REVIEW,  # F2 ტექსტის შაბლონი
    "DOC_001": REVIEW,             # OCR / F6 ლეიბლი
    "PHOTO_TAG": REVIEW,           # EXIF ევრისტიკა
    "GIS_OVERLAP": REVIEW,         # FAIL (ცარიელი F2) სანდოა, WARN/UNKNOWN — ტექსტით; განშტოება payload-ში არ ჩანს
    "GIS_BOUNDARY_TYPE": REVIEW,   # F2 ფრაზა ხარვეზს აუქმებს
    "GIS_BLD_LR_MISSING": REVIEW,  # F2 ფრაზა ხარვეზს აუქმებს
    "REPORT_REGISTERED": REVIEW,   # F2 ტექსტი
    "REPORT_REGISTERED_NOTE": REVIEW,
    "STATE_PASTURE_CAT": REVIEW,   # REDI ანგარიში
    "REPORT_YELLOW_NOTE": REVIEW,  # სახელისა და გვარის ძიება ტექსტში
    "GIS_FOUND": REVIEW,           # კრიტიკულობა კოდსა და კომენტარში განსხვავდება (აუდიტი §5.4)
    # 2026-11-11 — Desktop v7 (PreQC-Desktop/PILOT-VERIFICATION.md §3) სხვაგვარად აფასებს → დაუდასტურებელია → review:
    "GIS_PROTO_PARCEL": REVIEW,    # Desktop: REVIEW (0.01 მმ იდენტურობა; GIS-ის შემდგომი რედაქტირება)
    "GIS_PROTO_BLD": REVIEW,       # Desktop: REVIEW
    "TAG_001": REVIEW,             # Desktop: TRUSTED, აუდიტი 11-10: გათიშული — შეუთანხმებელია
    # Desktop v7 აგზავნის და REVIEW-ად თვლის (აქამდე disabled — Admin-ის რიგშიც არ ჩანდა):
    **{c: REVIEW for c in ("SIG_001", "SIGN_BEFORE_TAG", "SLR_001", "SLR_004", "SLR_005", "PHOTO_DATE",
                           "GIS_AREA_MATCH")},   # GIS_*_SAME_PERSON, REPORT_YELLOW_INFO — სიაში არ არის → review
    # ⛔ disabled — Desktop-ში გათიშული / ამოღებული
    **{c: DISABLED for c in (
        "DISPUTE_093", "ATR_POSSESSION", "DOC_REQUIRED_INFO", "DOC_WRONG_FIELD", "EVD_DUPLICATE", "EVD_QUALITY",
        "GIS_CORNER", "GIS_BLD_ATTR", "GIS_WINDBREAK", "GEO-06", "GEO_06", "REPORT_FOREST", "REPORT_FOREST_NOTE",
        "REPORT_FIELD", "REPORT_FIELD_OK", "REPORT_CTRL", "REPORT_CTRL_OK", "REPORT_CTRL_INFO", "TEXT_QUALITY",
        "GIS_EASEMENT")},
}


def _utcnow():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


def _parse(s):
    try:
        return dt.datetime.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


# ══════════════════════════════════════════════════════════════════════
#  წესები
# ══════════════════════════════════════════════════════════════════════
def rules(db) -> dict:
    """code → {tier, since (UTC naive | None), source: baseline | admin}. უცნობი code ამ სიაში არ არის → review."""
    row = db.get(Setting, SETTING_KEY)
    return _table(row.value if row and isinstance(row.value, dict) else {})


def _table(stored) -> dict:
    out = {c: {"tier": t, "since": EPOCH if t == TRUSTED else None, "source": "baseline"} for c, t in BASELINE.items()}
    for code, v in (stored or {}).items():
        if isinstance(v, dict) and v.get("tier") in TIERS:
            out[code] = {"tier": v["tier"], "since": _parse(v.get("since")) if v["tier"] == TRUSTED else None,
                         "source": "admin"}
    return out


def rule_of(table, code):
    return table.get(code) or {"tier": REVIEW, "since": None, "source": "default"}


def _trusted_at(rule, checked_at):
    return rule["tier"] == TRUSTED and rule["since"] is not None and checked_at is not None and (
        rule["since"] == EPOCH or rule["since"] < checked_at)   # EPOCH = საწყისი სია; სხვა — მკაცრად ზღვრის შემდეგ


def _rule_json(r):
    return {"tier": r["tier"], "since": r["since"].isoformat() if r["since"] and r["since"] != EPOCH else None,
            "source": r["source"]}


def rules_json(db) -> list:
    return [{"code": c, "baseline": BASELINE.get(c, REVIEW), **_rule_json(r)} for c, r in sorted(rules(db).items())]


def set_rule(db, user, code, tier, expected, request=None) -> dict:
    """Admin: წესის დონის შეცვლა. expected = მიმდინარე დონე (ორმაგი/მოძველებული მოქმედებისგან დაცვა → 409).
    trusted-ზე გადასვლისას since = max(ახლა, უახლესი შენახული checked_at): უკვე მიღებულ ვალიდაციებზე წესი ავტომატურად
    არაფერს აქვეყნებს (მომავალი თარიღით მოსულზეც)."""
    if not CODE_RE.match(code or "") and code not in BASELINE:
        raise HTTPException(400, "წესის კოდი არასწორია.")
    if tier not in TIERS:
        raise HTTPException(400, "დონე არასწორია.")
    current = rule_of(rules(db), code)
    if expected != current["tier"]:
        raise HTTPException(409, "წესის დონე უკვე შეიცვალა — განაახლეთ გვერდი.")
    if tier == current["tier"]:
        return {"code": code, **_rule_json(current)}
    if db.get(Setting, SETTING_KEY) is None:                  # ჩასაკეტი სტრიქონი ჯერ უნდა არსებობდეს
        try:
            db.add(Setting(key=SETTING_KEY, value={}))
            db.commit()
        except IntegrityError:                                  # პარალელურმა მოთხოვნამ უკვე შექმნა
            db.rollback()
    since = None
    if tier == TRUSTED:
        # 🔐 ზღვარი = max(ახლა, უკვე მიღებული ვალიდაციების უახლესი checked_at): უკვე შენახული (მათ შორის მომავალი
        # თარიღით მოსული) ვალიდაცია ამ დონის ცვლილებით ავტომატურად არ ქვეყნდება — მხოლოდ Admin-ის დადასტურებით.
        latest = db.scalar(select(func.max(PreqcValidation.checked_at)))
        since = max(_utcnow(), latest) if latest else _utcnow()
    audit(db, user, RULE_ACTION, "preqc_rule", None, {"code": code, "from": current["tier"], "to": tier}, request)
    # 🔐 ორი ადმინი ერთდროულად: PostgreSQL — FOR UPDATE რიგში აყენებს; შემდეგ ახალი წაკითხვა (სხვისი commit-ის ჩათვლით),
    # ამიტომ სხვა წესის ცვლილება არ იკარგება. SQLite-ზე ჩაწერა ისედაც რიგდება (ზემოთ audit-ის flush იწყებს ჩაწერას).
    db.flush()
    row = db.scalars(select(Setting).where(Setting.key == SETTING_KEY).with_for_update()
                     .execution_options(populate_existing=True)).one()
    value = dict(row.value) if isinstance(row.value, dict) else {}
    if rule_of(_table(value), code)["tier"] != expected:
        db.rollback()
        raise HTTPException(409, "წესის დონე უკვე შეიცვალა — განაახლეთ გვერდი.")
    value[code] = {"tier": tier, "since": since.isoformat() if since else None, "at": _utcnow().isoformat(),
                   "by": user.id}
    row.value = value                                       # ახალი dict — JSON სვეტის ცვლილება ჩანს
    db.commit()
    return {"code": code, **_rule_json(rule_of(rules(db), code))}


# ══════════════════════════════════════════════════════════════════════
#  გადაწყვეტილებები (audit_log, append-only) და საველე ხედი
# ══════════════════════════════════════════════════════════════════════
def decisions(db, vids) -> dict:
    """(validation_id, index) → ისტორია (ძველიდან ახლისკენ): [{id, op, text, reason, code, by, at}]."""
    vids = sorted({v for v in vids if v})
    out = {}
    for start in range(0, len(vids), 500):
        q = (select(AuditLog.id, AuditLog.at, AuditLog.actor_id, AuditLog.detail)
             .where(AuditLog.action == ACTION, AuditLog.entity == ENTITY,
                    AuditLog.detail["vid"].as_string().in_(vids[start:start + 500]))
             .order_by(AuditLog.id))
        for rid, at, actor, d in db.execute(q):
            if not isinstance(d, dict) or not isinstance(d.get("index"), int):
                continue
            out.setdefault((d["vid"], d["index"]), []).append(
                {"id": rid, "op": d.get("op"), "text": d.get("text"), "reason": d.get("reason"),
                 "code": d.get("code"), "by": actor, "at": at})
    return out


# ══════════════════════════════════════════════════════════════════════
#  საწყისი რიგის არქივი (cutoff) — ერთჯერადი, Admin-ის დადასტურებით
# ══════════════════════════════════════════════════════════════════════
# REVIEW-ის ჩართვამდე მიღებული ძველი (v≤6) შედეგები აქტიურ რიგს არ ავსებს: Admin ერთხელ აყენებს ზღვარს
# (`settings`, CUTOFF_KEY). ზღვრამდე შემოწმებული, გადაუწყვეტელი არა-PASS ხარვეზი → `archived`: საველე როლს არ უჩანს
# (ზუსტად ისე, როგორც pending), რიგში და მრიცხველში არ ითვლება, approve/reject-ით არ აქტიურდება.
# 🔐 არაფერი იშლება და არ გადაიწერება: payload, audit_log და გადაწყვეტილებები უცვლელია. გასაღების წაშლა → ისევ pending.
# 🔐 ზღვარი ერთხელ დგება (settings-ის პირველადი გასაღები → მეორე მცდელობა/პარალელური მოთხოვნა უარდება) და
#    ახალი შემოწმებების შემდეგ არ ახლდება.
# 🔐 ARCHIVE_BELOW-ზე ახალი ruleset-ის (Desktop v7+) შედეგი არასოდეს არქივდება — მანქანის არასწორი საათის ან
#    გვიანი ატვირთვის მიუხედავად (`checked_at` Desktop-ის საათია; მიღების დრო ბაზაში არ ინახება).
CUTOFF_KEY = "preqc_review_cutoff"
CUTOFF_ACTION = "preqc_review_cutoff"
ARCHIVE_BELOW = 7
CUTOFF_SET = "ძველი რიგი უკვე დაარქივებულია — ზღვარი მეორედ არ დგება."
CUTOFF_HIDDEN = "ძველი შედეგები დამალულია — არქივირება არ შესრულდა, არაფერი შეცვლილა."


def cutoff(db):
    """დაყენებული ზღვარი (UTC naive) ან None."""
    row = db.get(Setting, CUTOFF_KEY)
    return _parse(row.value.get("before")) if row is not None and isinstance(row.value, dict) else None


def cutoff_info(db):
    row = db.get(Setting, CUTOFF_KEY)
    if row is None or not isinstance(row.value, dict) or _parse(row.value.get("before")) is None:
        return None
    v = row.value
    return {"before": _parse(v["before"]), "at": _parse(v.get("at")), "by": _names(db, [v.get("by")]).get(v.get("by")),
            "archived": v.get("archived")}


def legacy(cut, payload, checked_at) -> bool:
    """ვალიდაცია ზღვრამდეა და ძველი ruleset-ისაა (ან ruleset უცნობია) → მისი გადაუწყვეტელი ხარვეზები არქივშია."""
    if cut is None or checked_at is None or checked_at > cut:
        return False
    rs = ((payload or {}).get("source") or {}).get("ruleset_version")
    return not (isinstance(rs, int) and not isinstance(rs, bool) and rs >= ARCHIVE_BELOW)


def set_cutoff(db, user, request=None) -> int:
    """Admin: ერთჯერადი ზღვარი = max(ახლა, უახლესი შენახული checked_at) — ყველა უკვე მიღებული (მომავალი თარიღით
    მოსულიც) ზღვრამდე ხვდება. აბრუნებს დაარქივებული ხარვეზების რაოდენობას. ValueError(CUTOFF_SET) — უკვე დაყენებულია."""
    # 🕒 QCP_PREQC_RESULTS_SINCE ჩართულია: დამალული ხარვეზები არ არქივდება (ადრე გახსნილი ჩანართიდანაც) — ეს კვალი
    #    პარამეტრის მოხსნის შემდეგაც დარჩებოდა
    if config.PREQC_RESULTS_SINCE is not None:
        raise ValueError(CUTOFF_HIDDEN)
    if db.get(Setting, CUTOFF_KEY) is not None:
        raise ValueError(CUTOFF_SET)
    before = _proposed(db)
    n = _count(db, before)["archived"]
    try:
        db.add(Setting(key=CUTOFF_KEY, value={"before": before.isoformat(), "at": _utcnow().isoformat(),
                                              "by": user.id, "archived": n}))
        audit(db, user, CUTOFF_ACTION, "preqc_review", None, {"before": before.isoformat(), "archived": n}, request)
        db.commit()
    except IntegrityError:                                   # პარალელურმა მოთხოვნამ უკვე დააყენა
        db.rollback()
        raise ValueError(CUTOFF_SET)
    return n


def _proposed(db):
    latest = db.scalar(select(func.max(PreqcValidation.checked_at)))
    return max(_utcnow(), latest) if latest else _utcnow()


def cutoff_preview(db) -> int:
    """რამდენი ხარვეზი დაარქივდება, თუ ზღვარი ახლა დაყენდება (v7+ და გადაწყვეტილი არ ითვლება)."""
    return _count(db, _proposed(db))["archived"]


def _count(db, cut) -> dict:
    vals = db.scalars(select(PreqcValidation)).all()
    table = rules(db)
    hist = decisions(db, [v.validation_id for v in vals])
    counts = {k: 0 for k in STATES}
    for v in vals:
        old = legacy(cut, v.payload, v.checked_at)
        for i, f in enumerate(v.payload.get("findings") or []):
            s = _state(rule_of(table, f.get("code")), f, v.checked_at, hist.get((v.validation_id, i)), old)[0]
            if s in counts:
                counts[s] += 1
    return counts


def _state(rule, f, checked_at, hist, archived=False):
    """ერთი ხარვეზის მდგომარეობა: (state, field_visible, text, rev).
    state: disabled | approved | rejected | trusted | archived | pending | hidden_pass.
    archived = ვალიდაცია ზღვრამდეა (`legacy`): გადაუწყვეტელი არა-PASS ხარვეზი საველე როლს არ უჩანს — როგორც pending."""
    hist = [h for h in (hist or []) if h["code"] == f.get("code")]      # სხვა code-ის ჩანაწერი არ ითვლება
    rev = hist[-1]["id"] if hist else 0
    text = hist[-1]["text"] if hist else None
    verdict = next((h["op"] for h in reversed(hist) if h["op"] in OPS), None)
    if rule["tier"] == DISABLED:
        return "disabled", False, text, rev
    # 🔐 UNKNOWN (ავტომატურად ვერ შემოწმდა) ხარვეზი არ არის: ველზე არასოდეს ჩანს — არც TRUSTED-ით, არც დამტკიცებით;
    #    Admin-ის შიდა დიაგნოსტიკაა. ძველი გადაწყვეტილება და მონაცემი უცვლელია, PASS-ად არ იქცევა (2026-11-16).
    unknown = f.get("severity") == "unknown"
    if verdict == "approve":
        return "approved", not unknown, text, rev
    if verdict == "reject":
        return "rejected", False, text, rev
    if unknown:
        return "hidden_unknown", False, text, rev        # რიგში არ შედის: დამტკიცება ველზე მაინც არაფერს აქვეყნებს
    if _trusted_at(rule, checked_at):
        return "trusted", True, text, rev
    if f.get("severity") == "pass":
        return "hidden_pass", False, text, rev
    return ("archived" if archived else "pending"), False, text, rev


def _gis(findings):
    """= PreQC-pilot-sync contract._gis (Sender-ის იგივე წესი) — ხილული ხარვეზებით."""
    g = [f for f in findings if (f.get("code") or "").startswith("GIS_")]
    codes = {s: sorted({f["code"] for f in g if f.get("severity") == s}) for s in ("fail", "warn", "unknown")}
    if not g:
        status = "not_run"
    elif all(f.get("severity") == "unknown" for f in g):
        status = "unavailable"
    elif codes["unknown"]:
        status = "partial"
    else:
        status = "checked"
    return {"status": status, "fail_codes": codes["fail"], "warn_codes": codes["warn"], "unknown_codes": codes["unknown"]}


def _critical(f):
    return bool(f.get("critical")) and not f.get("advisory")


def field_payload(payload, vid, checked_at, table, hist_map, cut=None) -> dict:
    """საველე როლის payload-ის ასლი: მხოლოდ ხილული ხარვეზები (`_index` = თავდაპირველი ინდექსი, `_text` = Admin-ის ტექსტი).
    archived ხარვეზი pending-ის იდენტურად დამალულია: blocking/status/counts მხოლოდ ხილულით ითვლება, ქულა — არა."""
    p = copy.deepcopy(payload)
    visible, hidden_issue, hidden_any, hidden_unknown = [], False, False, False
    old = legacy(cut, payload, checked_at)
    for i, f in enumerate(payload.get("findings") or []):
        _, show, text, _ = _state(rule_of(table, f.get("code")), f, checked_at, hist_map.get((vid, i)), old)
        if not show:
            hidden_any = True
            hidden_unknown = hidden_unknown or f.get("severity") == "unknown"
            hidden_issue = hidden_issue or f.get("severity") in ("fail", "warn")
            continue
        g = dict(f, _index=i)
        if text:
            g["_text"] = text
        visible.append(g)
    p["findings"] = visible
    if hidden_any:
        p["gis"] = _gis(visible)
        if hidden_unknown and (payload.get("gis") or {}).get("status"):
            # დამალული UNKNOWN შემოწმებას „სრულად შემოწმებულად“ არ აქცევს: Validator-ის GIS სტატუსი რჩება, კოდების გარეშე
            p["gis"]["status"] = payload["gis"]["status"]
    if hidden_issue:
        counts = {s: sum(1 for f in visible if f.get("severity") == s) for s in ("fail", "warn", "unknown")}
        blocking = any(f.get("severity") == "fail" and _critical(f) for f in visible)
        if blocking:
            status = "fail"                                  # Validator: კრიტიკული FAIL → fail
        elif any(f.get("severity") == "unknown" and _critical(f) for f in visible):
            status = "review"                                # Validator: კრიტიკული UNKNOWN → review
        else:
            status = None                                    # ქულა წყვეტს — ქულა კი სანდოდ აღარ ითვლება
        p["result"] = {"status": status, "score": None, "blocking": blocking, "counts": counts}
    elif hidden_unknown:
        # მხოლოდ UNKNOWN დაიმალა (ხარვეზი არ არის): ქულა და სტატუსი რჩება; UNKNOWN-ის რაოდენობა, კრიტიკული UNKNOWN-ით
        # მიღებული „review“ და blocking ველზე აღარ ჩანს (PASS-ად არ იქცევა — status None, თუ review იყო)
        r = dict(p.get("result") or {})
        r["counts"] = dict(r.get("counts") or {}, unknown=0)
        r["blocking"] = bool(r.get("blocking")) and any(f.get("severity") == "fail" and _critical(f) for f in visible)
        if r.get("status") == "review":
            r["status"] = "fail" if r["blocking"] else None
        p["result"] = r
    return p


class Viewed:
    """ვალიდაციის რიგი (ან _Matched), რომლის `.payload` საველე ხედია. სხვა ატრიბუტი — ორიგინალიდან."""
    def __init__(self, row, payload):
        self._row, self.payload = row, payload

    def __getattr__(self, name):
        return getattr(self._row, name)


def for_ctx(db, ctx, rows):
    """Admin → რიგები უცვლელად. სხვა როლი → იგივე რიგები, ფილტრირებული payload-ით."""
    rows = list(rows)
    if ctx.role == D.ADMIN or not rows:
        return rows
    table, cut = rules(db), cutoff(db)
    hist = decisions(db, [r.validation_id for r in rows])
    return [Viewed(r, field_payload(r.payload, r.validation_id, r.checked_at, table, hist, cut)) for r in rows]


def one_for_ctx(db, ctx, row):
    return None if row is None else for_ctx(db, ctx, [row])[0]


def issue_hidden(db, row) -> bool:
    """არის თუ არა ამ ვალიდაციაში საველე როლისთვის დამალული FAIL/WARN ხარვეზი (რუკის დასამალად).
    UNKNOWN აქ არ ითვლება: ის ყოველთვის დამალულია და რუკას თავისთავად არ მალავს — მისი კოდი რუკის ბმულებიდან ცალკე
    იფილტრება (routes/preqc.received_map)."""
    table = rules(db)
    hist = decisions(db, [row.validation_id])
    old = legacy(cutoff(db), row.payload, row.checked_at)
    return any(not _state(rule_of(table, f.get("code")), f, row.checked_at, hist.get((row.validation_id, i)), old)[1]
               and f.get("severity") in ("fail", "warn") for i, f in enumerate(row.payload.get("findings") or []))


# ══════════════════════════════════════════════════════════════════════
#  Admin: „საეჭვო ხარვეზები“ (admin/preqc_suspicious.html — handoff/preqc-suspicious/CONTRACT.md)
# ══════════════════════════════════════════════════════════════════════
STATES = ("pending", "approved", "rejected", "archived")      # archived — მხოლოდ სანახავად (decide მხოლოდ pending-ზე)
TBILISI = dt.timedelta(hours=4)
ID_RE = re.compile(r"^(pqv1-[0-9a-f]{40})\.([0-9]{1,3})$")
ALREADY = "ეს ხარვეზი უკვე გადაწყვეტილია — გვერდი განაახლეთ."


def finding_id(vid, index):
    return f"{vid}.{index}"


def parse_id(fid):
    m = ID_RE.match(fid or "")
    return (m.group(1), int(m.group(2))) if m else (None, None)


def _names(db, ids):
    ids = {i for i in ids if i}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids))).all()) if ids else {}


def _original(f):
    """თავდაპირველი ტექსტი = Validator-ის კატალოგის სათაური (payload-ში ხარვეზის ტექსტი არ მოდის)."""
    from . import preqc_present
    sev = f.get("severity") if f.get("severity") in preqc_present.SEV_ORDER else "unknown"
    return preqc_present.title(f.get("code") or "", sev)[0], sev


def _cat(f):
    from . import preqc_present
    return preqc_present.category(f.get("code") or "")["label"]


def suspicious(db, status="pending", page=1, size=30) -> dict:
    """Admin: ხარვეზები, რომლებიც საველე როლს ავტომატურად არ უჩანს (REVIEW, ან სანდოდ გამოცხადებამდე შემოწმებული),
    თითო ხარვეზი ცალკე. PASS და გათიშული წესი აქ არ შედის. ახალი ზემოთ."""
    from .preqc_ingest import link_statuses
    from ..models import QcItem
    status = status if status in STATES else "pending"
    from .preqc_ingest import period
    vals = db.scalars(select(PreqcValidation).where(period()).order_by(PreqcValidation.checked_at.desc(),
                                                                       PreqcValidation.validation_id.desc())).all()
    # 🕒 აქტიური რიგი („მოლოდინში“) — მხოლოდ ოქმის მიმდინარე ვალიდაცია (preqc_ingest.current_only). ჩანაცვლებულის
    #    გადაუწყვეტელი ხარვეზი აღარ ფასდება; დამტკიცებული / უარყოფილი / არქივი — ისტორია, უცვლელად. audit_log არ იცვლება.
    from .preqc_ingest import current_only
    current = set(db.scalars(select(PreqcValidation.validation_id).where(current_only())))
    table, cut = rules(db), cutoff(db)
    hist = decisions(db, [v.validation_id for v in vals])
    counts = {k: 0 for k in STATES}
    picked = []
    for v in vals:
        old = legacy(cut, v.payload, v.checked_at)
        for i, f in enumerate(v.payload.get("findings") or []):
            state, _, text, rev = _state(rule_of(table, f.get("code")), f, v.checked_at,
                                         hist.get((v.validation_id, i)), old)
            if state == "pending" and v.validation_id not in current:
                continue
            if state in counts:
                counts[state] += 1
                if state == status:
                    picked.append((v, i, f, state, text, rev))
    try:
        page = int(page or 1)
    except (TypeError, ValueError):
        page = 1
    pages = max(1, (len(picked) + size - 1) // size)
    page = min(pages, max(1, page))
    part = picked[(page - 1) * size:page * size]
    links = link_statuses(db, [v.payload["protocol"]["protocol_number"] for v, *_ in part])
    item_ids = {x["item_id"] for x in links.values() if x["item_id"]}
    cad = dict(db.execute(select(QcItem.id, QcItem.cadcode).where(QcItem.id.in_(item_ids))).all()) if item_ids else {}
    names = _names(db, [h["by"] for v, i, *_ in part for h in hist.get((v.validation_id, i), [])])
    rows = []
    for v, i, f, state, text, rev in part:
        number = v.payload["protocol"]["protocol_number"]
        item_id = links.get(number, {}).get("item_id")
        original, sev = _original(f)
        own = [h for h in hist.get((v.validation_id, i), []) if h["code"] == f.get("code")]
        last = own[-1] if own else None
        history = [{"action": "created", "at": v.checked_at + TBILISI, "by": None, "text": None, "reason": None}]
        for h in own:
            if h["op"] == "approve" and h["text"]:
                history.append({"action": "edited", "at": h["at"], "by": names.get(h["by"]), "text": h["text"],
                                "reason": None})
            history.append({"action": "approved" if h["op"] == "approve" else "rejected", "at": h["at"],
                            "by": names.get(h["by"]), "text": (h["text"] or original) if h["op"] == "approve" else None,
                            "reason": h["reason"]})
        evidence = [{"label": "კატეგორია", "value": _cat(f), "url": None}]
        txt = f.get("text") if isinstance(f.get("text"), dict) else {}
        for k, lbl in (("message", "Validator-ის აღწერა"), ("recommendation", "Validator-ის რეკომენდაცია")):
            if txt.get(k):                        # Admin-მა დამტკიცებამდე კონკრეტული ტექსტი ნახოს (ფილტრირებული)
                evidence.append({"label": lbl, "value": txt[k], "url": None})
        if f.get("official_title"):
            evidence.append({"label": "ოფიციალური კრიტერიუმი", "value": f["official_title"], "url": None})
        evidence.append({"label": "კრიტიკული", "value": "კი" if _critical(f) else "არა", "url": None})
        rows.append({"id": finding_id(v.validation_id, i), "version": rev, "status": state, "protocol_number": number,
                     "cadcode": cad.get(item_id), "checked_at": v.checked_at + TBILISI, "item_id": item_id,
                     "code": f.get("code"), "official_code": f.get("official_code"), "severity": sev,
                     "title": original, "original_text": original, "edited_text": text,
                     "final_text": (text or original) if state == "approved" else None, "evidence": evidence,
                     "decided_by": names.get(last["by"]) if last else None, "decided_at": last["at"] if last else None,
                     "reason": last["reason"] if last and last["op"] == "reject" else None, "history": history,
                     "validation_id": v.validation_id})
    # counts — არსებული კონტრაქტი (pending/approved/rejected) უცვლელია; არქივი ცალკე
    return {"status": status, "counts": {k: counts[k] for k in ("pending", "approved", "rejected")},
            "archived": counts["archived"], "rows": rows, "page": page, "pages": pages, "total": len(picked)}


def _rows_for(db, vid, index):
    return (select(AuditLog.id).where(AuditLog.action == ACTION, AuditLog.entity == ENTITY, AuditLog.entity_id == index,
                                      AuditLog.detail["vid"].as_string() == vid))


def decide(db, user, fid, op, version, text=None, reason=None, request=None) -> str:
    """Admin: approve / reject ერთ ხარვეზზე. მხოლოდ pending-იდან და მხოლოდ მიმდინარე version-ით (ორმაგი დაჭერა,
    ორი ჩანართი, ორი ადმინი → ValueError(ALREADY), არაფერი იწერება). თავდაპირველი payload არ იცვლება.
    LookupError — ხარვეზი არ არსებობს; ValueError — შეცდომის ტექსტი მომხმარებლისთვის."""
    if op not in OPS:
        raise ValueError("მოქმედება არასწორია.")
    vid, index = parse_id(fid)
    row = db.get(PreqcValidation, vid) if vid else None
    findings = (row.payload.get("findings") or []) if row else []
    from .preqc_ingest import in_period
    if row is None or not in_period(row.checked_at) or not 0 <= index < len(findings):   # დამალული ძველი შედეგი → 404
        raise LookupError("ხარვეზი ვერ მოიძებნა.")
    f = findings[index]
    state, _, _, rev = _state(rule_of(rules(db), f.get("code")), f, row.checked_at, decisions(db, [vid]).get((vid, index)),
                              legacy(cutoff(db), row.payload, row.checked_at))      # archived → არა pending → ALREADY
    try:
        version = int(version)
    except (TypeError, ValueError):
        version = -1
    if state != "pending" or version != rev:
        raise ValueError(ALREADY)
    original, _ = _original(f)
    final = None
    if op == "approve":
        final = (text or "").replace("\r\n", "\n").strip()
        if not final:
            raise ValueError("ამზომველისთვის საჩვენებელი ტექსტი ცარიელია.")
        if len(final) > TEXT_MAX:
            raise ValueError(f"ტექსტი {TEXT_MAX} სიმბოლოზე გრძელია.")
        final = None if final == original else final          # edited_text — მხოლოდ თუ ორიგინალისგან განსხვავდება
    reason = (reason or "").strip()
    if len(reason) > REASON_MAX:
        raise ValueError(f"მიზეზი {REASON_MAX} სიმბოლოზე გრძელია.")
    audit(db, user, ACTION, ENTITY, index,
          {"vid": vid, "index": index, "code": f.get("code"), "op": op, "text": final,
           "reason": (reason or None) if op == "reject" else None, "rev": rev}, request)
    db.flush()
    # 🔐 ორი ერთდროული მოთხოვნა იგივე version-ით: მხოლოდ ერთი რჩება. PostgreSQL — FOR UPDATE ვალიდაციის სტრიქონზე
    # რიგში აყენებს, ხოლო შემდეგი SELECT (READ COMMITTED) სხვისი commit-ის შემდეგ ახალ მდგომარეობას ხედავს;
    # SQLite FOR UPDATE-ს უგულებელყოფს — იქ ჩაწერა ისედაც რიგდება (flush ზემოთ).
    db.execute(select(PreqcValidation.validation_id).where(PreqcValidation.validation_id == vid).with_for_update())
    after = db.scalars(_rows_for(db, vid, index).where(AuditLog.id > rev).order_by(AuditLog.id)).all()
    if len(after) != 1:
        db.rollback()
        raise ValueError(ALREADY)
    db.commit()
    return "ხარვეზი დადასტურდა — ამზომველს უჩანს." if op == "approve" else "ხარვეზი უარყოფილია — ამზომველს არ უჩანს."
