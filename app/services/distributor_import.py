# -*- coding: utf-8 -*-
"""
NAPR_Distributor-ის Excel-ის იმპორტი (T-035) — უკვე გაკეთებული განაწილება შემოდის **ზუსტად ისე, როგორც არის**.

  read_file()  xlsx → ნორმალიზებული ხაზები (ფურცელი „განაწილება", სათაურები A–H ზუსტად)
  classify()   ხაზები → შედეგები (D.IMPORT_OUTCOMES); მხოლოდ კითხვა. წყაროსგან დამოუკიდებელია (S2b)
  prepare()    გადახედვა — ბაზაში არაფერი იწერება; შედეგი მეხსიერებაში 30 წთ
  confirm()    „საბოლოო განაწილების" დადასტურებით — მხოლოდ ახალი ოქმები, ერთ ტრანზაქციაში

წესები: შემთხვევითი განაწილება არ ხდება; ოპერატორი — H, მენეჯერი — G; მომხმარებელი არ იქმნება;
არსებული ოქმი, მისი შეფასება, სტატუსი და ისტორია არასოდეს იცვლება (კონფლიქტი — მხოლოდ ანგარიშში).
"""
import datetime as dt
import hashlib
import re
import threading
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

import openpyxl
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import domain as D
from . import cad_guard as G
from ..models import ImportRun, ItemPerson, PersonAlias, QcEvent, QcItem, Setting, User, UserRole
from ..security import audit
from .distribution import algo
from .people import clean_name, name_key
from .seed import People

SHEET = "განაწილება"
HEADER = ("ნახაზის შეტანის დრო", "საკადასტრო", "ბლოკი", "პირველი ოქმის N", "ოქმების რაოდენობა",
          "ამზომველი", "მენეჯერი", "კონტროლის სპეციალისტი")
FIELDS = ("drawing_at", "cadcode", "block_key", "protocol", "protocol_count", "surveyor", "manager",
          "operator")
PROTOCOL_RE = re.compile(r"^\d{4,9}$")
_DT_FORMATS = ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S",
               "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")
# ხაზის ვალიდაციის შედეგები — რიგი = შემოწმების რიგი
_PERSON_FAIL = {"operator": ("empty_operator", "unknown_operator", "out_of_pilot_operator"),
                "manager": ("empty_manager", "unknown_manager", "out_of_pilot_manager")}

_PREVIEWS: dict[str, dict] = {}
_LOCK = threading.Lock()
PREVIEW_TTL = 30 * 60


# ── წაკითხვა ───────────────────────────────────────────────────────────
def _norm(v) -> str:
    return " ".join(str("" if v is None else v).split())


def norm_protocol(v) -> str | None:
    """`1234567` · `1234567.0` · `"1234567"` → `"1234567"`; არასწორი → None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        s = str(int(round(float(str(v).strip()))))
    except (TypeError, ValueError, OverflowError):
        return None
    return s if PROTOCOL_RE.match(s) else None


def _parse_dt(v):
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    s = _norm(v)
    for fmt in _DT_FORMATS:
        try:
            return dt.datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _int(v):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError, OverflowError):
        return None


def check_header(cells) -> None:
    """სათაურები ზუსტად A–H; შეუსაბამობა → ValueError გასაგები ტექსტით."""
    got = [_norm(c) for c in cells]
    while got and not got[-1]:
        got.pop()
    if got == list(HEADER):
        return
    missing = [h for h in HEADER if h not in got]
    extra = [h for h in got if h not in HEADER]
    parts = []
    if missing:
        parts.append("აკლია: " + ", ".join(f"„{h}“" for h in missing))
    if extra:
        parts.append("ზედმეტია: " + ", ".join(f"„{h or '(ცარიელი)'}“" for h in extra))
    if not parts:
        parts.append("სვეტების რიგი სხვაა")
    raise ValueError("სათაურები Distributor-ის ფორმატს არ ემთხვევა — " + "; ".join(parts) +
                     ". მოსალოდნელია: " + " · ".join(HEADER) + ".")


def read_file(path) -> list[dict]:
    """xlsx → [{row, drawing_at, cadcode, block_key, protocol, protocol_raw, protocol_count, surveyor,
    manager, operator, blank}]. ფაილის დონის შეცდომა → ValueError."""
    # Own the outer stream: openpyxl can fail before returning a Workbook and
    # otherwise leave its archive handle open, preventing unlink on Windows.
    with Path(path).open("rb") as stream:
        return _read_workbook(stream)


def _read_workbook(stream):
    try:
        wb = openpyxl.load_workbook(stream, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — დაზიანებული / არა-xlsx ფაილი: openpyxl სხვადასხვა შეცდომას აგდებს
        raise ValueError("ფაილი Excel-ის (.xlsx) ფორმატში არ არის ან დაზიანებულია.") from e
    try:
        if SHEET not in wb.sheetnames:
            raise ValueError(f"ფაილში ფურცელი „{SHEET}“ არ არის — ეს Distributor-ის განაწილების ფაილი არ ჩანს.")
        if wb[SHEET].max_column != len(HEADER):
            raise ValueError("ფაილში ზუსტად 8 სვეტი უნდა იყოს — ზედმეტი ან აკლებული სვეტი დაუშვებელია.")
        rows = wb[SHEET].iter_rows(values_only=True)
        check_header(next(rows, ()))
        out, data_rows = [], 0
        for i, r in enumerate(rows, start=2):
            cells = list(r[:8]) + [None] * (8 - len(r[:8]))
            if all(_norm(c) == "" for c in cells):
                out.append({"row": i, "blank": True})
                continue
            data_rows += 1
            if data_rows > D.IMPORT_MAX_ROWS:
                raise ValueError(f"ფაილში {D.IMPORT_MAX_ROWS:,}-ზე მეტი ხაზია.".replace(",", " "))
            v = dict(zip(FIELDS, cells))
            cad = _norm(v["cadcode"])
            out.append({
                "row": i, "blank": False,
                "drawing_at": _parse_dt(v["drawing_at"]),
                "cadcode": cad,
                "block_key": _norm(v["block_key"]) or (algo.block_key(cad) if cad else ""),
                "protocol": norm_protocol(v["protocol"]),
                "protocol_raw": _norm(v["protocol"]),
                "protocol_count": _int(v["protocol_count"]),
                "surveyor": clean_name(v["surveyor"]),
                "manager": clean_name(v["manager"]),
                "operator": clean_name(v["operator"]),
            })
        return out
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("ფაილის მონაცემები დაზიანებულია — ატვირთეთ სწორი .xlsx ფაილი.") from exc
    finally:
        wb.close()


# ── მონაწილეები ────────────────────────────────────────────────────────
def _role_users(db, role):
    return db.scalars(select(User).join(UserRole).where(UserRole.role == role, User.active.is_(True))
                      .order_by(User.full_name)).all()


def candidates(db) -> dict:
    """ვისი არჩევაა შესაძლებელი: აქტიური QC ოპერატორები და საველე მენეჯერები."""
    return {"operators": _role_users(db, D.QC_OPERATOR), "managers": _role_users(db, D.FIELD_MANAGER)}


def participants(db) -> dict:
    """Setting-ის სია, გაფილტრული მიმდინარე როლებით (გამორთული / როლმოხსნილი აღარ ითვლება)."""
    s = db.get(Setting, D.PILOT_IMPORT_SETTING)
    val = s.value if s and isinstance(s.value, dict) else {}
    cand = candidates(db)
    out = {}
    for key in ("operators", "managers"):
        want = {int(x) for x in val.get(key) or [] if str(x).isdigit()}
        out[key] = [(u.id, u.full_name) for u in cand[key] if u.id in want]
    return out


def save_participants(db, operator_ids, manager_ids) -> dict:
    cand = candidates(db)
    ok_ops = {u.id for u in cand["operators"]}
    ok_mgrs = {u.id for u in cand["managers"]}
    value = {"operators": sorted({int(x) for x in operator_ids if str(x).isdigit()} & ok_ops),
             "managers": sorted({int(x) for x in manager_ids if str(x).isdigit()} & ok_mgrs)}
    s = db.get(Setting, D.PILOT_IMPORT_SETTING)
    if s is None:
        db.add(Setting(key=D.PILOT_IMPORT_SETTING, value=value))
    else:
        s.value = value
    return value


# ── კლასიფიკაცია (წყაროსგან დამოუკიდებელი) ──────────────────────────────
def _locked(item: QcItem) -> bool:
    return item.state != D.PENDING or item.verdict is not None or item.draft_saved_at is not None


def _ambiguous_names(db) -> set:
    """name_key-ები, რომლებიც (სახელით ან ალიასით) ერთზე მეტ მომხმარებელს ემთხვევა — ავტომატურად არ ნაწილდება."""
    owners = defaultdict(set)
    for uid, key in db.execute(select(User.id, User.name_key)):
        owners[key].add(uid)
    for uid, key in db.execute(select(PersonAlias.user_id, PersonAlias.alias_key)):
        owners[key].add(uid)
    return {k for k, ids in owners.items() if k and len(ids) > 1}


def _existing(db, keys) -> dict:
    """{(protocol, ნორმალიზებული cadcode): QcItem} — ოქმის ნომრებით ნაწილ-ნაწილ (IN ≤ 900). T-043: კოდი
    whitespace-ის გარეშე (cad_guard.norm_code) — „202.1 .2“ და „202.1.2“ ერთი კოდია."""
    protos = sorted({p for p, _ in keys})
    found = {}
    for i in range(0, len(protos), 900):
        for it in db.scalars(select(QcItem).where(QcItem.protocol_number.in_(protos[i:i + 900]))):
            k = (it.protocol_number, G.norm_code(it.cadcode))
            if k in keys:
                found.setdefault(k, it)
    return found


def classify(db, rows, parts=None) -> dict:
    """
    ხაზები → {counts, matrix, samples, participants, new_rows}. **მხოლოდ კითხვა.**
    `new_rows` — შიდა: ჩასაწერი ხაზები გადაწყვეტილი `operator_id` / `manager_id` / `creator_id`-ით.
    """
    if parts is None:
        parts = participants(db)
    else:
        # The classify contract accepts participant IDs, while the UI receives
        # (id, name) pairs. Resolve both through current active role membership.
        normalized = {}
        for key, role in (("operators", D.QC_OPERATOR), ("managers", D.FIELD_MANAGER)):
            ids = {int(v[0] if isinstance(v, (list, tuple)) else v) for v in parts.get(key, [])}
            normalized[key] = [(u.id, u.full_name) for u in _role_users(db, role) if u.id in ids]
        parts = normalized
    allowed = {"operator": {i for i, _ in parts["operators"]}, "manager": {i for i, _ in parts["managers"]}}
    ppl = People(db)
    ambiguous = _ambiguous_names(db)
    users = {}
    counts = Counter({k: 0 for k in D.IMPORT_OUTCOMES})
    samples = defaultdict(list)

    def note(outcome, r, detail="", operator=None, manager=None):
        counts[outcome] += 1
        if outcome != "blank" and len(samples[outcome]) < D.IMPORT_SAMPLE_LIMIT:
            samples[outcome].append({"row": r["row"], "protocol": r.get("protocol") or r.get("protocol_raw", ""),
                                     "cadcode": r.get("cadcode", ""),
                                     "operator": operator if operator is not None else r.get("operator", ""),
                                     "manager": manager if manager is not None else r.get("manager", ""),
                                     "detail": detail})

    # 1. ხაზის ვალიდაცია
    valid = []
    for r in rows:
        if r.get("blank"):
            note("blank", r)
            continue
        if not r["protocol"]:
            note("invalid_protocol", r, f"ჩაწერილია: „{r.get('protocol_raw') or '(ცარიელი)'}“")
            continue
        if not r["cadcode"] or len(r["cadcode"]) > 64:
            note("invalid_cadcode", r, "ცარიელია" if not r["cadcode"] else "64 სიმბოლოზე გრძელია")
            continue
        resolved, failed = {}, None
        for who in ("operator", "manager"):
            empty, unknown, outside = _PERSON_FAIL[who]
            name = r[who]
            if not name:
                failed = (empty, "")
                break
            if name_key(name) in ambiguous:
                failed = (unknown, f"„{name}“ რამდენიმე მომხმარებელს ემთხვევა — ავტომატურად არ ნაწილდება")
                break
            u = ppl.get(name)
            if u is None:
                failed = (unknown, f"„{name}“ სისტემაში ვერ მოიძებნა")
                break
            if u.id not in allowed[who]:
                failed = (outside, f"„{u.full_name}“ Pilot-ის მონაწილეებში არ არის")
                break
            users[u.id] = u
            resolved[who] = u.id
        if failed:
            note(failed[0], r, failed[1])
            continue
        creator, sv_issue = _surveyor(ppl, ambiguous, r["surveyor"])
        valid.append(dict(r, operator_id=resolved["operator"], manager_id=resolved["manager"],
                          creator_id=creator.id if creator else None, surveyor_issue=sv_issue))

    # 2. ფაილის შიდა დუბლიკატი
    groups = defaultdict(list)
    for r in valid:
        groups[(r["protocol"], G.norm_code(r["cadcode"]))].append(r)
    candidates_ = []
    for key, rs in groups.items():
        if len(rs) == 1:
            candidates_.append(rs[0])
            continue
        lines = ", ".join(str(x["row"]) for x in rs)
        if len({(x["operator_id"], x["manager_id"]) for x in rs}) > 1:
            for x in rs:
                note("dup_in_file_conflict", x, f"ხაზები {lines}")
        else:
            candidates_.append(rs[0])
            for x in rs[1:]:
                note("dup_in_file", x, f"იგივეა, რაც ხაზი {rs[0]['row']}")

    # 2ბ. T-043: ერთი (ნორმალიზებული) კოდი ფაილში რამდენიმე ოქმით → ორაზროვანია, არცერთი შემოდის
    by_nc = defaultdict(list)
    for r in candidates_:
        by_nc[G.norm_code(r["cadcode"])].append(r)
    multi = {nc for nc, rs in by_nc.items() if len({x["protocol"] for x in rs}) > 1}
    for nc in multi:
        lines = ", ".join(str(x["row"]) for x in by_nc[nc])
        for x in by_nc[nc]:
            note("dup_in_file_conflict", x, f"ერთი საკადასტრო კოდი სხვადასხვა ოქმით — ხაზები {lines}")
    candidates_ = [r for r in candidates_ if G.norm_code(r["cadcode"]) not in multi]

    # 3. ბაზასთან შედარება
    existing = _existing(db, {(r["protocol"], G.norm_code(r["cadcode"])) for r in candidates_})
    by_code = G.existing_by_code(db, [r["cadcode"] for r in candidates_])      # T-043: ერთი ჯგუფური მოთხოვნა
    matrix = defaultdict(lambda: {"new": 0, "same": 0})
    new_rows = []
    for r in candidates_:
        it = existing.get((r["protocol"], G.norm_code(r["cadcode"])))
        if it is None and G.norm_code(r["cadcode"]) in by_code:
            # T-043: კოდი უკვე განაწილებულია სხვა ოქმით (ნებისმიერი kind / state) — გამოტოვება, არა შეცდომა
            x = by_code[G.norm_code(r["cadcode"])][0]
            note("exists_other_protocol", r, f"ბაზაში: ოქმი {x.protocol_number} — "
                                             f"{D.STATE_LABELS.get(x.state, x.state)}")
        elif it is None:
            note("new", r)
            new_rows.append(r)
            matrix[(r["operator_id"], r["manager_id"])]["new"] += 1
        elif _locked(it):
            note("locked", r, f"მდგომარეობა: {D.STATE_LABELS.get(it.state, it.state)}"
                              + (" · შეფასება შენახულია" if it.verdict or it.draft_saved_at else ""))
        elif it.operator_id != r["operator_id"]:
            note("conflict_operator", r,
                 f"ბაზაში: {it.operator.full_name if it.operator else '— (ოპერატორის გარეშე)'}")
        elif it.field_manager_id != r["manager_id"]:
            note("conflict_manager", r,
                 f"ბაზაში: {it.field_manager.full_name if it.field_manager else '— (მენეჯერის გარეშე)'}")
        else:
            note("same", r)
            matrix[(r["operator_id"], r["manager_id"])]["same"] += 1

    mx = sorted(({"operator_id": o, "operator": users[o].full_name, "manager_id": m,
                  "manager": users[m].full_name, **v} for (o, m), v in matrix.items()),
                key=lambda x: (x["operator"], x["manager"]))
    return {"counts": dict(counts), "matrix": mx, "samples": dict(samples),
            "participants": {k: [list(p) for p in v] for k, v in parts.items()}, "new_rows": new_rows,
            "surveyor_issues": _surveyor_issues(new_rows)}


# ── ამზომველი (F) — ხაზს არ ბლოკავს, მაგრამ ორაზროვანს/უცნობს არასოდეს მიაბამს ─────────────
SURVEYOR_ISSUES = {
    "ambiguous": "სახელი რამდენიმე მომხმარებელს ემთხვევა — არ მიება",
    "unknown": "ამზომველი რეგისტრირებულ მომხმარებლებში ვერ მოიძებნა",
    "not_surveyor": "მომხმარებელი აქტიური ამზომველი არ არის — არ მიება",
    "empty": "ამზომველი არ არის მითითებული",
}


def _surveyor(ppl, ambiguous, name):
    """(User | None, პრობლემის კოდი | None). მიება მხოლოდ ერთადერთ აქტიურ ამზომველს."""
    if not name:
        return None, "empty"
    if name_key(name) in ambiguous:
        return None, "ambiguous"
    u = ppl.get(name)
    if u is None:
        return None, "unknown"
    if not u.active or not u.has_role(D.SURVEYOR):
        return None, "not_surveyor"
    return u, None


def _surveyor_issues(rows) -> dict:
    """მხოლოდ შემოსატან ხაზებზე: {counts, samples}. ასეთ ოქმს ამზომველი ვერ ხედავს, სანამ
    QC ოპერატორი ბარათიდან ხელით არ მიაბამს."""
    counts = Counter(r["surveyor_issue"] for r in rows if r.get("surveyor_issue"))
    samples = [{"row": r["row"], "protocol": r["protocol"], "cadcode": r["cadcode"],
                "surveyor": r["surveyor"] or "", "detail": SURVEYOR_ISSUES[r["surveyor_issue"]]}
               for r in rows if r.get("surveyor_issue")][:D.IMPORT_SAMPLE_LIMIT]
    return {"counts": dict(counts), "total": sum(counts.values()), "samples": samples}


# ── გადახედვა ──────────────────────────────────────────────────────────
def _prune():
    now = time.time()
    for t in [t for t, p in _PREVIEWS.items() if p["_exp"] < now]:
        _PREVIEWS.pop(t, None)


def _previous_run(db, sha256):
    for run in db.scalars(select(ImportRun).where(ImportRun.kind == D.IMPORT_KIND_DISTRIBUTOR)
                          .order_by(ImportRun.id.desc())):
        if (run.source or {}).get("sha256") == sha256:
            return run.id
    return None


def prepare(db, path, filename, user, *, content: bytes | None = None) -> dict:
    """გადახედვა: ფაილი → შედეგები. ბაზაში არაფერი იწერება (მხოლოდ SELECT)."""
    if content is None:
        content = Path(path).read_bytes()
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("მხოლოდ .xlsx ფაილი მიიღება.")
    if len(content) > D.IMPORT_MAX_MB * 1024 * 1024:
        raise ValueError(f"ფაილი {D.IMPORT_MAX_MB} MB-ზე დიდია.")
    rows = read_file(path)
    if not any(not r.get("blank") for r in rows):
        raise ValueError("ფაილში მონაცემი არ არის — მხოლოდ სათაურია.")
    sha = hashlib.sha256(content).hexdigest()
    res = classify(db, rows)
    token = uuid.uuid4().hex
    pv = {
        "token": token, "filename": filename, "size": len(content), "sha256": sha, "sheet": SHEET,
        "rows_total": sum(1 for r in rows if not r.get("blank")),
        "duplicate_of_run": _previous_run(db, sha),
        "expires_at": dt.datetime.now() + dt.timedelta(seconds=PREVIEW_TTL),
        "counts": res["counts"], "matrix": res["matrix"], "samples": res["samples"],
        "participants": res["participants"], "surveyor_issues": res["surveyor_issues"],
        "no_participants": not (res["participants"]["operators"] and res["participants"]["managers"]),
        "user_id": user.id, "confirmed_run": None,
        "_rows": rows,                                  # ნორმალიზებული ხაზები — თავად ფაილი არ ინახება
        "_exp": time.time() + PREVIEW_TTL,
    }
    with _LOCK:
        _prune()
        _PREVIEWS[token] = pv
    return pv


def get_preview(token):
    with _LOCK:
        _prune()
        return _PREVIEWS.get(token or "")


# ── დადასტურება ───────────────────────────────────────────────────────
def _new_item(r, now, run_id, user, role):
    item = QcItem(
        protocol_number=r["protocol"], cadcode=r["cadcode"], kind=D.SYSTEMATIC, state=D.PENDING,
        block_key=r["block_key"] or algo.block_key(r["cadcode"]), zone=algo.zone_of(r["cadcode"]),
        sector=algo.sector_of(r["cadcode"]), drawing_date=r["drawing_at"],
        protocol_creator_name=r["surveyor"] or None, protocol_creator_id=r["creator_id"],
        operator_id=r["operator_id"], assigned_at=now, field_manager_id=r["manager_id"])
    people = []
    if r["surveyor"]:
        people.append(ItemPerson(kind=D.P_SURVEYOR, user_id=r["creator_id"],
                                 name=None if r["creator_id"] else r["surveyor"], position=0,
                                 is_primary=True, source="import"))
    people.append(ItemPerson(kind=D.P_MANAGER, user_id=r["manager_id"], position=0, is_primary=True,
                             source="import"))
    item.people = people
    item.events = [QcEvent(at=now, actor_id=user.id, actor_role=role, action="assigned", to_state=D.PENDING,
                           data={"source": D.IMPORT_SOURCE_DISTRIBUTOR, "import_run": run_id, "row": r["row"],
                                 "protocol_count": r["protocol_count"]})]
    return item


def confirm(db, token, user, role, final_confirmed: bool, request=None) -> ImportRun:
    """
    „საბოლოო განაწილების" დადასტურებით: ხელახლა კლასიფიკაცია მიმდინარე ბაზით → მხოლოდ `new`.
    იგივე token-ით მეორე გამოძახება აბრუნებს იმავე იმპორტს.
    """
    if role not in (D.ADMIN, D.QC_MANAGER) or role not in user.role_set or not user.active:
        raise ValueError("იმპორტის დადასტურების უფლება არ გაქვთ.")
    if final_confirmed is not True:
        raise ValueError("მონიშნეთ, რომ ფაილი საბოლოოდ შესრულებულ განაწილებას შეესაბამება.")
    pv = get_preview(token)
    if pv is None:
        raise ValueError("გადახედვის ვადა ამოიწურა ან ის ვერ მოიძებნა — ატვირთეთ ფაილი ხელახლა.")
    if pv["user_id"] != user.id:
        raise ValueError("ამ გადახედვის დადასტურება მხოლოდ ამტვირთველს შეუძლია.")
    with _LOCK:                                         # ერთი token — ერთი იმპორტი (პროცესის შიგნით)
        if pv.get("confirmed_run"):
            run = db.get(ImportRun, pv["confirmed_run"])
            if run is not None:
                return run
        if not final_confirmed:
            raise ValueError("მონიშნეთ, რომ ფაილი საბოლოოდ შესრულებულ განაწილებას შეესაბამება.")
        # 🔐 T-043: საერთო საკეტი (ოთხივე გზა) — ხელახალ კლასიფიკაციამდე (preview ძველია), commit-მდე
        G.begin_locked(db, "t035")
        res = classify(db, pv["_rows"])
        now = dt.datetime.now()
        source = {"filename": pv["filename"], "size": pv["size"], "sha256": pv["sha256"], "sheet": pv["sheet"],
                  "uploaded_by": user.id, "uploaded_by_name": user.full_name, "role": role,
                  "final_confirmed": True, "confirmed_text": D.IMPORT_FINAL_CONFIRM_TEXT,
                  "confirmed_at": now.isoformat(timespec="seconds")}
        run = ImportRun(at=now, kind=D.IMPORT_KIND_DISTRIBUTOR, source=source, report={}, item_count=0)
        db.add(run)
        db.flush()
        counts = dict(res["counts"])
        created = race = 0
        for r in res["new_rows"]:
            try:
                with db.begin_nested():
                    db.add(_new_item(r, now, run.id, user, role))
                created += 1
            except IntegrityError:                     # სხვამ იმავე წამს ჩაწერა — unique დაიცვა
                race += 1
                counts["new"] -= 1
                counts["race_skipped"] += 1
                for cell in res["matrix"]:
                    if (cell["operator_id"], cell["manager_id"]) == (r["operator_id"], r["manager_id"]):
                        cell["new"] -= 1
                res["samples"]["new"] = [s for s in res["samples"].get("new", []) if s["row"] != r["row"]]
                skipped = res["samples"].setdefault("race_skipped", [])
                if len(skipped) < D.IMPORT_SAMPLE_LIMIT:
                    skipped.append({"row": r["row"], "protocol": r["protocol"], "cadcode": r["cadcode"],
                                    "operator": r["operator"], "manager": r["manager"],
                                    "detail": "ჩაწერისას ოქმი უკვე არსებობდა — არ შეცვლილა."})
        run.item_count = created
        run.report = {"filename": pv["filename"], "size": pv["size"], "sha256": pv["sha256"], "sheet": pv["sheet"],
                      "rows_total": pv["rows_total"], "duplicate_of_run": pv["duplicate_of_run"],
                      "counts": counts, "matrix": res["matrix"], "samples": res["samples"],
                      "participants": res["participants"], "surveyor_issues": res["surveyor_issues"],
                      "created": created, "race_skipped": race}
        audit(db, user, "distributor_import_confirmed", "import_run", run.id,
              {"sha256": pv["sha256"], "filename": pv["filename"], "counts": counts, "created": created,
               "final_confirmed": True}, request)
        db.commit()
        pv["confirmed_run"] = run.id
        return run
