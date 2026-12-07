# -*- coding: utf-8 -*-
"""
სპორადული: IT-ის ყოველდღიური სია (xlsx) → ფილტრი → განაწილება ოპერატორებზე.

ფაილი (sporaduli_datvaliereba.xlsx, შემოწმდა 2026-10-20): FLD_PAPER_ID = ოქმის ნომერი
(ძველი სპორადულის 2 908-დან 2 907 ემთხვევა), CADCODE, SURVEY_DAY — დათვალიერების დღე,
CALL_STATUS, ST_NAME (საველე სტატუსი), TR_NAME (სამუშაოს ტიპი), USER_REAL_NAME (დამგეგმავი).
ოქმის ნამდვილი ამზომველი REGFIELDALL-ის MOXAZ_CREATOR-ია (OQMI = „სისტემური სერვისი").

🔐 განმცხადებლების პირადი ნომრები, ტელეფონები და მისამართი (APPLICS, APP_PERSONS, REG_EMP,
   ADDRESS) **არ იკითხება** — პლატფორმას არ სჭირდება. ატვირთული ფაილი დამუშავებისთანავე იშლება.

⚠️ ფილტრები დასაზუსტებელია (მომხმარებელი შემდეგ ეტაპზე უპასუხებს) — ამიტომ პარამეტრებია:
   SURVEY_DAY (მხოლოდ გუშინ / გუშინ და ადრე), CALL_STATUS, ღია სტატუსი, TR_NAME, ოპერატორები.
"""
import datetime as dt
import random
import threading
import time
import uuid
from collections import Counter

import openpyxl
from sqlalchemy import select

from . import cad_guard as G

from .. import domain as D
from ..models import QcEvent, QcItem, SporadicImport, User
from .directory import NOT_FIELD, UNSORTED, FieldDirectory
from .distribution import algo, source
from .distribution.service import build_people
from .people import clean_name

NEEDED = ("FLD_PAPER_ID", "CADCODE", "SURVEY_DAY", "SURVEY_TIME", "CALL_STATUS", "ST_NAME",
          "TR_NAME", "USER_REAL_NAME", "REGNUMBER", "CREATE_DATE")
COMPLETED = "ადგილზე დათვალიერება დასრულებულია"
OPEN_STATUSES = ("შედგენილია -საველე განცხადება მიღებულია", "აღწერის პროცესი-საველე განცხადება")
SYSTEM = "სისტემური სერვისი"

_PREVIEWS: dict[str, tuple[float, dict]] = {}
_LOCK = threading.Lock()
PREVIEW_TTL = 30 * 60


def _norm(s):
    return " ".join(str(s or "").split())


def _day(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s[:19], fmt).date()
        except ValueError:
            continue
    return None


def read_file(path) -> list[dict]:
    """xlsx → მხოლოდ საჭირო სვეტები (პირადი მონაცემის გარეშე)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        header = [str(h or "").strip().upper() for h in next(rows, [])]
        if "SURVEY_DAY" not in header and all(c in header for c in LIST_COLUMNS):
            return _read_list(rows, header)
        missing = [c for c in ("FLD_PAPER_ID", "CADCODE", "SURVEY_DAY") if c not in header]
        if missing:
            raise ValueError("ფაილში არ არის სვეტები: " + ", ".join(missing))
        idx = {c: header.index(c) for c in NEEDED if c in header}
        out = []
        for r in rows:
            rec = {c: (r[i] if i < len(r) else None) for c, i in idx.items()}
            pid = str(rec.get("FLD_PAPER_ID") or "").strip()
            if not pid:
                continue
            try:
                pid = str(int(float(pid)))
            except ValueError:
                pass
            out.append({"protocol": pid, "cadcode": _norm(rec.get("CADCODE")),
                        "survey_day": _day(rec.get("SURVEY_DAY")),
                        "survey_time": _norm(rec.get("SURVEY_TIME")),
                        "call_status": _norm(rec.get("CALL_STATUS")),
                        "st_name": _norm(rec.get("ST_NAME")), "tr_name": _norm(rec.get("TR_NAME")),
                        "scheduler": clean_name(rec.get("USER_REAL_NAME")),
                        "regnumber": _norm(rec.get("REGNUMBER"))})
        return out
    finally:
        wb.close()


def prepare(db, rows, params, today=None) -> dict:
    t0 = time.time()
    today = today or dt.date.today()
    yesterday = today - dt.timedelta(days=1)
    mode = params.get("survey_day_mode") or "upto_yesterday"
    lookback = int(params.get("lookback_days") or 7)
    seed = int(params.get("seed") or random.randrange(1, 2_000_000_000))
    rnd = random.Random(seed)

    funnel = Counter()
    sel = []
    for r in rows:
        d = r["survey_day"]
        if d is None:
            continue
        funnel["with_day"] += 1
        if mode == "yesterday" and d != yesterday:
            continue
        if mode != "yesterday" and not (yesterday - dt.timedelta(days=lookback) <= d <= yesterday):
            continue
        funnel["day_ok"] += 1
        if params.get("call_status_completed_only", True) and r["call_status"] != COMPLETED:
            funnel["call_status"] += 1
            continue
        if params.get("exclude_open_status", True) and r["st_name"] in OPEN_STATUSES:
            funnel["open_status"] += 1
            continue
        if params.get("tr_names") and r["tr_name"] not in params["tr_names"]:
            funnel["tr_name"] += 1
            continue
        sel.append(r)

    existing = {(i.protocol_number, i.cadcode): i for i in db.scalars(
        select(QcItem).where(QcItem.protocol_number.in_([r["protocol"] for r in sel] or ["-"])))}
    convert, ready = [], []
    by_code, seen_codes = G.existing_by_code(db, [r["cadcode"] for r in sel]), set()   # T-043
    for r in sel:
        it = existing.get((r["protocol"], r["cadcode"]))
        nc = G.norm_code(r["cadcode"])
        if it is None and (nc in by_code or nc in seen_codes):
            funnel["already"] += 1                     # T-043: კოდი უკვე განაწილებულია (სხვა ოქმით) / ფაილში მეორდება
            funnel["other_protocol"] += 1
            continue
        seen_codes.add(nc)
        if it is None:
            ready.append(r)
        elif it.kind == D.SYSTEMATIC and it.state == D.PENDING and not it.is_legacy:
            r["convert_item_id"] = it.id                  # სისტემურში გაუვლელია → სპორადულში (ისტორიული — არასოდეს)
            convert.append(r)
            ready.append(r)
        else:
            funnel["already"] += 1
            if it.state == D.ARCHIVED:                 # არქივირებული — ხელახლა არ იქმნება (მიზეზი — ცალკე)
                funnel["archived"] += 1

    found = source.lookup_protocols([r["protocol"] for r in ready])
    directory = FieldDirectory(db)
    ok, not_field, unsorted, missing = [], [], [], []
    for r in ready:
        hits = found.get(r["protocol"]) or []
        hit = next((h for h in hits if h["cadcode"] == r["cadcode"]), hits[0] if hits else None)
        if hit is None:
            missing.append(r)
            continue
        names = [hit["moxaz"]] + ([hit["oqmi"]] if _norm(hit["oqmi"]) != SYSTEM else [])
        res = directory.resolve(names)
        r["creator"] = clean_name(hit["moxaz"])
        r["surveyors"] = [[n, u.id if u else None] for n, u in res.surveyors]
        r["creator_id"] = next((uid for n, uid in r["surveyors"] if n == r["creator"]), None)
        r["manager_ids"] = [m.id for m in res.managers]
        r["manager_id"] = res.primary.id if res.primary else None
        r["manager"] = res.primary.full_name if res.primary else ""
        r["departed"] = res.departed
        r["field_status"] = hit["status"]
        r["created"] = hit["created"]
        r["zone"] = algo.zone_of(r["cadcode"])
        if res.status == NOT_FIELD:                     # ამზომველი ვერ მოიძებნა → მაინც ნაწილდება, ამზომველის გარეშე
            _unresolved(r, clean_name(hit["moxaz"]))
            not_field.append(r)
            ok.append(r)
        else:
            (unsorted if res.status == UNSORTED else ok).append(r)

    ops_in = {int(k): (int(v) if str(v).strip().isdigit() else 0)
              for k, v in (params.get("operators") or {}).items()}
    picked = [o for o in ops_in]
    if not picked:
        raise ValueError("მონიშნეთ მინიმუმ ერთი ოპერატორი.")
    quotas = {o: q for o, q in ops_in.items() if q > 0} or algo.split_even(len(ok), picked)
    ops = {u.id: u for u in db.scalars(select(User).where(User.id.in_(quotas)))}
    take, overflow, assign, loads, op_blocks, blocks = distribute(ok, quotas, rnd, lambda r: str(r["survey_day"]),
                                                                  even=not any(q > 0 for q in ops_in.values()))
    out_rows = []
    for k in take:
        for rec in blocks[k]["recs"]:
            r = dict(rec)
            r["operator_id"] = assign[k]
            r["operator"] = ops[assign[k]].full_name
            r["survey_day"] = r["survey_day"].isoformat()
            out_rows.append(r)
    out_rows.sort(key=lambda x: (x["operator"], x["survey_day"], x["cadcode"]))
    overflow_n = sum(blocks[k]["n"] for k in overflow)
    preview = {
        "token": uuid.uuid4().hex, "seed": seed, "params": {k: v for k, v in params.items()},
        "today": today.isoformat(), "yesterday": yesterday.isoformat(),
        "counts": {"rows": len(rows), "with_day": funnel["with_day"], "day_ok": funnel["day_ok"],
                   "call_status": funnel["call_status"], "open_status": funnel["open_status"],
                   "tr_name": funnel["tr_name"], "already": funnel["already"], "archived": funnel["archived"],
                   "other_protocol": funnel["other_protocol"],
                   "convert": len(convert), "missing": len(missing), "not_field": 0,
                   "without_surveyor": len(not_field),     # ამზომველი ვერ მოიძებნა — ნაწილდება, ამზომველს QC ირჩევს
                   "unsorted": len(unsorted), "ready": len(ok), "assigned": len(out_rows),
                   "overflow": overflow_n},
        "days": sorted(Counter(r["survey_day"].isoformat() for r in sel).items()),
        "tr_names": Counter(r["tr_name"] for r in sel).most_common(),
        "unsorted_top": Counter(n for r in unsorted for n in r["departed"][:1]).most_common(10),
        "missing_sample": [(r["protocol"], r["cadcode"]) for r in missing[:10]],
        "operators": [{"operator_id": o, "operator": ops[o].full_name, "quota": q,
                       "protocols": loads.get(o, 0), "blocks": sorted(op_blocks[o])} for o, q in quotas.items()],
        "rows": out_rows, "seconds": round(time.time() - t0, 1),
    }
    _store(preview)
    return preview


def _cut_cost(a, b):
    """ჭრის „ფასი“ ორ მეზობელ (დალაგებულ) საკადასტრო კოდს შორის: ერთ ბლოკში ჭრა ყველაზე ძვირია, ზონაში — ყველაზე
    იაფი, სხვადასხვა ზონას შორის — უფასო."""
    pa, pb = a.split("."), b.split(".")
    for parts, cost in ((5, 8), (4, 4), (3, 2), (2, 1)):
        if len(pa) >= parts and len(pb) >= parts and pa[:parts] == pb[:parts]:
            return cost
    return 0


def _even_sizes(cads, n):
    """n ნაწილი, თითო base ან base+1 (სხვაობა ≤ 1 — სალომე, 2026-11-17), ისე რომ ჭრის ჯამური ფასი მინიმალური იყოს
    (dynamic programming: რომელ ნაწილს ერგოს +1). აბრუნებს ზომების სიას რიგით."""
    total = len(cads)
    base, extra = divmod(total, n)
    cut = lambda p: _cut_cost(cads[p - 1], cads[p]) if 0 < p < total else 0
    inf = float("inf")
    best = {(0, 0): (0, None)}                          # (ნაწილები, +1-ები) → (ფასი, წინა მდგომარეობა)
    for k in range(n):
        for b in range(min(k, extra) + 1):
            if (k, b) not in best:
                continue
            c0 = best[(k, b)][0]
            for big in (0, 1):
                nb = b + big
                if nb > extra or (k + 1 - nb) > n - extra:
                    continue
                size = base + big
                pos = (k + 1) * base + nb
                c = c0 + (cut(pos) if size else 0)
                if c < best.get((k + 1, nb), (inf,))[0]:
                    best[(k + 1, nb)] = (c, (k, b))
    sizes, state = [], (n, extra)
    while state != (0, 0):
        prev = best[state][1]
        sizes.append(base + (state[1] - prev[1]))
        state = prev
    return sizes[::-1]


def cad_key(cadcode):
    """იერარქიული დალაგება: ზონა → სექტორი → ბლოკი → დანარჩენი; ციფრული ნაწილი — რიცხვით (9 < 10), სხვა — ტექსტით."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in str(cadcode or "").strip().split("."))


def _capped_sizes(total, caps):
    """მითითებული მაქსიმუმებით: რაც შეიძლება თანაბრად, თითოეული ≤ თავის მაქსიმუმზე (წყლის შევსება); ჯამი = total
    (total ≤ sum(caps) — ზედმეტი უკვე overflow-შია)."""
    sizes = [0] * len(caps)
    left = total
    order = sorted(range(len(caps)), key=lambda i: caps[i])
    for n, i in enumerate(order):
        rest = len(order) - n
        s = min(caps[i], -(-left // rest))
        sizes[i] = s
        left -= s
    return sizes


def distribute(recs, quotas, rnd, first_dt=lambda r: "", even=True):
    """სპორადულის განაწილება (ორივე რეჟიმი; შესწორება 2026-11-17, სალომე): კოდები რიგით (ზონა → სექტორი → ბლოკი) და
    თანმიმდევრულ ნაწილებად — თითო ოპერატორს ერთმანეთის გვერდით მდებარე კოდები.
      • თანაბრად (რაოდენობის გარეშე): ოპერატორებს შორის სხვაობა ≤ 1; ამ ზღვარში ჭრა ირჩევა ისე, რომ ბლოკი / სექტორი /
        ზონა რაც შეიძლება ნაკლებად გაიყოს (_even_sizes).
      • მითითებული რაოდენობით: თითო ოპერატორს — მისი რაოდენობა (ჯერ ძველი დათვალიერება); ზედმეტი → overflow.
    ვინ რომელ ნაწილს იღებს — შემთხვევით (seed). preview-ში დანიშნული ოპერატორი = საბოლოო (confirm იგივე სტრიქონებს
    წერს). აბრუნებს (take, overflow, assign, loads, {ოპერატორი: {ბლოკი}}, blocks) — ძველი ფორმით."""
    ops = list(quotas)
    rnd.shuffle(ops)
    if even:
        chosen, rest = list(recs), []
    else:
        cap = sum(q for q in quotas.values() if q > 0)
        by_age = sorted(recs, key=lambda r: (first_dt(r), cad_key(r["cadcode"])))
        chosen, rest = by_age[:cap], by_age[cap:]
    chosen.sort(key=lambda r: cad_key(r["cadcode"]))
    if even:
        sizes = _even_sizes([r["cadcode"] for r in chosen], len(ops)) if ops else []
    else:
        sizes = _capped_sizes(len(chosen), [quotas[o] for o in ops])
    blocks, take, assign, loads, op_blocks, i = {}, [], {}, {o: 0 for o in quotas}, {o: set() for o in quotas}, 0
    for o, size in zip(ops, sizes):
        part = chosen[i:i + size]
        i += size
        if not part:
            continue
        k = f"op{o}"
        blocks[k] = {"n": len(part), "recs": part, "block": algo.block_key(part[0]["cadcode"])}
        take.append(k)
        assign[k] = o
        loads[o] = len(part)
        op_blocks[o] = {algo.block_key(r["cadcode"]) for r in part}
    overflow = []
    if rest:
        blocks["overflow"] = {"n": len(rest), "recs": rest, "block": ""}
        overflow = ["overflow"]
    return take, overflow, assign, loads, op_blocks, blocks


def _store(preview):
    over = (preview.get("counts") or {}).get("overflow") or 0
    if over:                                           # მაქსიმუმის გამო სრული განაწილება შეუძლებელია → დადასტურება არა
        preview["blocked"] = (f"{over} ოქმი ოპერატორების მითითებულ მაქსიმუმში არ ჩაეტია — დადასტურება შეჩერებულია. "
                              "გაზარდეთ მაქსიმუმი, დაამატეთ ოპერატორი ან დატოვეთ „თანაბრად“ და გადახედეთ ხელახლა.")
    with _LOCK:
        now = time.time()
        for k in [k for k, (t_, _) in _PREVIEWS.items() if now - t_ > PREVIEW_TTL]:
            _PREVIEWS.pop(k, None)
        _PREVIEWS[preview["token"]] = (now, preview)


# ── სიის რეჟიმი (2026-11-17): FLD_PAPER_ID / CADCODE / USER_REAL_NAME — მხოლოდ ეს სამი სვეტი ─────────────
# ფაილში ამზომველი (USER_REAL_NAME) პირდაპირაა — იდენტიფიკაცია პლატფორმის მომხმარებლებით და Field Group-ით
# (FieldDirectory), REGFIELDALL-ის გარეშე. დღის / სტატუსის ფილტრი ამ ფაილს არ აქვს — ყველა ვალიდური სტრიქონი ნაწილდება.
# ცარიელი / დუბლიკატი / უკვე არსებული / ამოუცნობი ამზომველი → „პრობლემური“ (ჩუმად არაფერი ემატება და არ იკარგება).
LIST_COLUMNS = ("FLD_PAPER_ID", "CADCODE", "USER_REAL_NAME")
P_EMPTY = "ოქმის ნომერი ან საკადასტრო კოდი ცარიელია"
P_DUP = "ფაილში განმეორებულია (იგივე ოქმი და საკადასტრო კოდი)"
P_EXISTS = "ოქმი უკვე არსებობს პლატფორმაში"
P_EXISTS_LEGACY = "ოქმი უკვე არსებობს — ისტორიული (არ იცვლება)"
P_EXISTS_ARCHIVED = "ოქმი არქივირებულია (წაშლილი) — ხელახალი იმპორტი დაბლოკილია"
P_NO_SURVEYOR = "ამზომველი არ არის მითითებული"
P_UNKNOWN = "ამზომველი ვერ მოიძებნა პლატფორმის მომხმარებლებში / Field Group-ში"
P_NO_MANAGER = "ამზომველის საველე მენეჯერი ვერ დადგინდა"
P_OVERFLOW = "ოპერატორების მითითებულ რაოდენობაში არ ჩაეტია"
P_EXISTS_OTHER = "საკადასტრო კოდი უკვე განაწილებულია სხვა ოქმით — ახალი არ შეიქმნება"            # T-043
P_DUP_CODE = "ფაილში ერთი საკადასტრო კოდი რამდენიმე ოქმითაა — არცერთი არ შეიქმნება"              # T-043


def _protocol(v):
    p = str(v if v is not None else "").strip()
    try:
        return str(int(float(p))) if p else ""
    except ValueError:
        return p


def _read_list(rows, header):
    idx = {c: header.index(c) for c in LIST_COLUMNS}
    out = []
    for n, r in enumerate(rows, start=2):
        rec = {c: (r[i] if i < len(r) else None) for c, i in idx.items()}
        if all(v in (None, "") for v in rec.values()):
            continue                                   # სრულიად ცარიელი სტრიქონი (ფაილის ბოლო)
        out.append({"mode": "list", "row": n, "protocol": _protocol(rec["FLD_PAPER_ID"]),
                    "cadcode": _norm(rec["CADCODE"]), "surveyor": clean_name(rec["USER_REAL_NAME"]) or "",
                    "survey_day": None, "survey_time": "", "call_status": "", "st_name": "", "tr_name": "",
                    "scheduler": "", "regnumber": ""})
    return out


def _unresolved(r, file_name):
    """ამზომველი ვერ მოიძებნა: ოქმი ნაწილდება ამზომველის / მენეჯერის გარეშე (NULL); ფაილის სახელი → sporadic_meta.
    ახალი მომხმარებელი არ იქმნება და სხვა ამზომველი არ ენიჭება."""
    r.update(creator=None, creator_id=None, surveyors=[], manager_ids=[], manager_id=None, manager="",
             field_status=r.get("field_status"), created=r.get("created"),
             file_surveyor=(file_name or "").strip() or None, unresolved=True)


def _problem(r, reason):
    return {"row": r.get("row"), "protocol": r.get("protocol"), "cadcode": r.get("cadcode"),
            "surveyor": r.get("surveyor"), "reason": reason}


def active_operator_ids(db) -> set:
    from ..models import UserRole
    return set(db.scalars(select(User.id).join(UserRole).where(UserRole.role == D.QC_OPERATOR,
                                                               User.active.is_(True))))


def prepare_list(db, rows, params) -> dict:
    """სიის რეჟიმის გადახედვა (ბაზაში არაფერი იწერება). ბლოკი (algo.block_key) ერთ ოპერატორთან რჩება; ბლოკი, რომელიც
    თანაბარ წილზე დიდია, წილის ზომის ნაწილებად იყოფა — რომ ბალანსი არ დაირღვეს."""
    t0 = time.time()
    seed = int(params.get("seed") or random.randrange(1, 2_000_000_000))
    rnd = random.Random(seed)
    problems, seen, valid = [], set(), []
    for r in rows:
        if not r["protocol"] or not r["cadcode"]:
            problems.append(_problem(r, P_EMPTY))
            continue
        k = (r["protocol"], r["cadcode"])
        if k in seen:
            problems.append(_problem(r, P_DUP))
            continue
        seen.add(k)
        valid.append(r)
    # T-043: ერთი (ნორმალიზებული) კოდი ფაილში რამდენიმე ოქმით → ორაზროვანია, არცერთი
    by_nc = {}
    for r in valid:
        by_nc.setdefault(G.norm_code(r["cadcode"]), set()).add(r["protocol"])
    multi = {nc for nc, ps in by_nc.items() if len(ps) > 1}
    problems += [_problem(r, P_DUP_CODE) for r in valid if G.norm_code(r["cadcode"]) in multi]
    valid = [r for r in valid if G.norm_code(r["cadcode"]) not in multi]
    existing = {(i.protocol_number, i.cadcode): i for i in db.scalars(
        select(QcItem).where(QcItem.protocol_number.in_([r["protocol"] for r in valid] or ["-"])))}
    by_code = G.existing_by_code(db, [r["cadcode"] for r in valid])
    ready, convert = [], 0
    for r in valid:
        it = existing.get((r["protocol"], r["cadcode"]))
        if it is None and G.norm_code(r["cadcode"]) in by_code:
            problems.append(_problem(r, P_EXISTS_OTHER))
        elif it is None:
            ready.append(r)
        elif it.kind == D.SYSTEMATIC and it.state == D.PENDING and not it.is_legacy:
            r["convert_item_id"] = it.id                  # სისტემურში გაუვლელი → სპორადულში (არსებული წესი)
            convert += 1
            ready.append(r)
        else:
            problems.append(_problem(r, P_EXISTS_ARCHIVED if it.state == D.ARCHIVED else
                                     P_EXISTS_LEGACY if it.is_legacy else P_EXISTS))
    directory = FieldDirectory(db)
    ok = []
    without_surveyor = 0
    for r in ready:
        res = directory.resolve([r["surveyor"]]) if r["surveyor"] else None
        if res is None or res.status == NOT_FIELD or not res.surveyors or res.surveyors[0][1] is None:
            # ამზომველი არ არის / ვერ მოიძებნა → განაწილება არ ჩერდება (სალომე, 2026-11-17): ოქმი ოპერატორთან მიდის
            # ამზომველისა და მენეჯერის გარეშე; ფაილის სახელი ინახება, ამზომველს QC ოპერატორი ირჩევს ხელით
            _unresolved(r, r["surveyor"])
            r["zone"] = algo.zone_of(r["cadcode"])
            ok.append(r)
            without_surveyor += 1
            continue
        if res.status == UNSORTED:
            problems.append(_problem(r, P_NO_MANAGER))
            continue
        name, u = res.surveyors[0]
        r.update(creator=name, creator_id=u.id, surveyors=[[name, u.id]], manager_ids=[m.id for m in res.managers],
                 manager_id=res.primary.id, manager=res.primary.full_name, field_status=None, created=None,
                 zone=algo.zone_of(r["cadcode"]))
        ok.append(r)

    ops_in = {int(k): (int(v) if str(v).strip().isdigit() else 0)
              for k, v in (params.get("operators") or {}).items()}
    if not ops_in:
        raise ValueError("მონიშნეთ მინიმუმ ერთი ოპერატორი.")
    if set(ops_in) - active_operator_ids(db):
        raise ValueError("არჩეულია არააქტიური ან არა-QC-ოპერატორი მომხმარებელი.")
    quotas = {o: q for o, q in ops_in.items() if q > 0} or algo.split_even(len(ok), list(ops_in))
    take, overflow, assign, loads, op_blocks, blocks = distribute(ok, quotas, rnd,
                                                                  even=not any(q > 0 for q in ops_in.values()))
    ops = {u.id: u for u in db.scalars(select(User).where(User.id.in_(quotas)))}
    out_rows = []
    for k in take:
        for r in blocks[k]["recs"]:
            out_rows.append({**r, "operator_id": assign[k], "operator": ops[assign[k]].full_name})
    for k in overflow:
        for r in blocks[k]["recs"]:
            problems.append(_problem(r, P_OVERFLOW))
    out_rows.sort(key=lambda x: (x["operator"], x["cadcode"]))
    reasons = Counter(p["reason"] for p in problems)
    preview = {
        "mode": "list", "token": uuid.uuid4().hex, "seed": seed, "params": dict(params),
        "counts": {"rows": len(rows), "valid": len(valid), "empty": reasons[P_EMPTY],
                   "duplicates": reasons[P_DUP] + reasons[P_DUP_CODE],
                   "already": reasons[P_EXISTS] + reasons[P_EXISTS_LEGACY] + reasons[P_EXISTS_ARCHIVED]
                   + reasons[P_EXISTS_OTHER], "other_protocol": reasons[P_EXISTS_OTHER],
                   "archived": reasons[P_EXISTS_ARCHIVED], "convert": convert,
                   "unknown_surveyor": 0, "without_surveyor": without_surveyor,   # აღარ არის პრობლემა — ნაწილდება
                   "no_manager": reasons[P_NO_MANAGER], "overflow": reasons[P_OVERFLOW],
                   "problems": len(problems), "ready": len(ok), "assigned": len(out_rows),
                   # სრული ფორმატის მრიცხველები — არსებული შაბლონისთვის (სიის რეჟიმში ფილტრი არ არის)
                   "with_day": len(rows), "day_ok": len(rows), "call_status": 0, "open_status": 0, "tr_name": 0,
                   "missing": 0, "not_field": 0,
                   "unsorted": reasons[P_NO_MANAGER]},
        "problems": problems, "problem_reasons": reasons.most_common(),
        "operators": [{"operator_id": o, "operator": ops[o].full_name, "quota": q, "protocols": loads.get(o, 0),
                       "blocks": sorted(op_blocks[o])} for o, q in quotas.items()],
        "rows": out_rows, "seconds": round(time.time() - t0, 1),
        "days": [], "tr_names": [], "unsorted_top": [], "missing_sample": [],     # სრული ფორმატის ველები — ცარიელი
    }
    _store(preview)
    return preview


def get_preview(token):
    with _LOCK:
        hit = _PREVIEWS.get(token)
    return hit[1] if hit else None


def confirm(db, token, user, role, filename=None, audit_fn=None) -> SporadicImport:
    """ერთი ტრანზაქცია: ოქმები, მოვლენები, იმპორტის ჩანაწერი და audit (audit_fn) — ყველა ერთად ან არცერთი.
    დადასტურებისას თავიდან მოწმდება: გადახედვის შემდეგ დამატებული ოქმი გამოტოვდება (დუბლიკატი არა) და აღირიცხება;
    ისტორიული ოქმი არასოდეს იცვლება. იგივე token მეორედ — იგივე იმპორტი, ახალი ოქმების გარეშე."""
    preview = get_preview(token)
    if preview is None:
        raise ValueError("გადახედვის ვადა ამოიწურა — ატვირთეთ ფაილი ხელახლა.")
    with _LOCK:
        if preview.get("confirmed"):
            return db.get(SporadicImport, preview["confirmed"])
        if preview.get("blocked"):                     # ჩუმი ნაწილობრივი დადასტურება — არა (სალომე, 2026-11-17)
            raise ValueError(preview["blocked"])
        try:
            G.begin_locked(db, "sporadic")             # 🔐 T-043: საერთო საკეტი — საბოლოო შემოწმებამდე, commit-მდე
            imp = _confirm(db, preview, user, role, filename)
            if audit_fn is not None:
                audit_fn(imp)
            db.commit()
        except Exception:
            db.rollback()
            raise
        preview["confirmed"] = imp.id
        return imp


def _confirm(db, preview, user, role, filename) -> SporadicImport:
    user_ids = {uid for (uid,) in db.execute(select(User.id))}
    now_exists = {(p, c) for p, c in db.execute(select(QcItem.protocol_number, QcItem.cadcode).where(
        QcItem.protocol_number.in_([r["protocol"] for r in preview["rows"]] or ["-"])))}
    skipped = skipped_cadcode = 0
    taken = set(G.existing_by_code(db, [r["cadcode"] for r in preview["rows"]]))       # T-043: ერთი მოთხოვნა
    imp = SporadicImport(created_by_id=user.id, filename=filename, params=preview["params"],
                         summary={"counts": preview["counts"], "operators": preview["operators"],
                                  "days": preview["days"], "mode": preview.get("mode", "full")})
    db.add(imp)
    db.flush()
    now = dt.datetime.now()
    n = 0
    by_op = {}                                         # T-073 FIX2 P2-4: ვის რამდენი მიეცა (წერილი „გაგინაწილდათ N“)
    for r in preview["rows"]:
        meta = {"survey_day": r["survey_day"], "survey_time": r["survey_time"],
                "call_status": r["call_status"], "tr_name": r["tr_name"],
                "scheduler": r["scheduler"], "regnumber": r["regnumber"], "import": imp.id}
        if r.get("mode") == "list":
            meta = {"import": imp.id, "mode": "list", "row": r.get("row")}
        if r.get("unresolved"):                        # ამზომველი ვერ მოიძებნა — QC ოპერატორი ირჩევს ხელით
            meta.update(surveyor_unresolved=True, file_surveyor=r.get("file_surveyor"))
        if r.get("convert_item_id"):
            item = db.get(QcItem, r["convert_item_id"])
            if item is None or item.state != D.PENDING or item.is_legacy or item.kind != D.SYSTEMATIC:
                skipped += 1
                continue
            item.kind = D.SPORADIC
            item.operator_id = r["operator_id"]
            if item.surveyors:                         # არსებულ ოქმს ამზომველი უკვე ჰყავს — ნიშანი არ სჭირდება
                meta = {k: v for k, v in meta.items() if k not in ("surveyor_unresolved", "file_surveyor")}
            item.sporadic_meta = meta
            taken.add(G.norm_code(item.cadcode))       # არსებული ოქმი (ახალი არ იქმნება) — ამ batch-ში კოდი დაკავებულია
            db.add(QcEvent(item_id=item.id, at=now, actor_id=user.id, actor_role=role,
                           action="converted_to_sporadic", from_state=D.PENDING,
                           to_state=D.PENDING, data={"import": imp.id, "operator": r["operator"],
                                                     "operator_id": r["operator_id"]}))
        else:
            if (r["protocol"], r["cadcode"]) in now_exists:     # გადახედვის შემდეგ დაემატა — დუბლიკატი არა
                skipped += 1
                continue
            nc = G.norm_code(r["cadcode"])
            if nc in taken:                            # T-043: კოდი უკვე განაწილებულია (სხვა ოქმით / სხვა გზით / batch-ში)
                skipped_cadcode += 1
                continue
            taken.add(nc)
            item = QcItem(protocol_number=r["protocol"], cadcode=r["cadcode"], kind=D.SPORADIC,
                          block_key=algo.block_key(r["cadcode"]), zone=r["zone"],
                          sector=algo.sector_of(r["cadcode"]), field_status=r["field_status"],
                          drawing_date=_parse(r.get("created")),
                          protocol_creator_name=r["creator"] or None,
                          protocol_creator_id=r["creator_id"] if r["creator_id"] in user_ids else None,
                          operator_id=r["operator_id"], assigned_at=now,
                          field_manager_id=r["manager_id"], state=D.PENDING, sporadic_meta=meta)
            item.people = build_people(r, user_ids)
            db.add(item)
            db.flush()
            db.add(QcEvent(item_id=item.id, at=now, actor_id=user.id, actor_role=role,
                           action="assigned", to_state=D.PENDING,
                           data={"sporadic_import": imp.id, "operator": r["operator"],
                                 "operator_id": r["operator_id"]}))           # T-073 FIX3: მიმღები — იმპორტის მომენტისა
        n += 1
        if item.operator_id is not None:
            by_op[str(item.operator_id)] = by_op.get(str(item.operator_id), 0) + 1
    imp.item_count = n
    imp.summary = {**imp.summary, "skipped_at_confirm": skipped, "skipped_cadcode": skipped_cadcode,
                   "by_operator": by_op}
    return imp


def _parse(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "")[:19])
    except ValueError:
        return None
