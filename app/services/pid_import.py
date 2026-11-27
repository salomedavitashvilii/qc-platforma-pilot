# -*- coding: utf-8 -*-
"""T-058 §1 — ადმინის PID-ის XLSX იმპორტი: წინასწარი შემოწმება და ცალკე დადასტურება (სტრიქონ-სტრიქონ).
კონტრაქტი: 03_DOCUMENTATION/api-contracts/T-058-pid-protocols-v1.4.md §1–2 + სალომე / ლუკა (2026-11-27, შესწორება db78cb0-ზე).

ფორმატი: ერთი ფურცელი, სათაურის სტრიქონი; სვეტები `user_id` და / ან `name` (ან „სახელი“, „სახელი გვარი“) + `personal_id`
(ან „პირადი ნომერი“). მომხმარებელი იძებნება `user_id`-ით, მისი არქონისას — სახელით (არსებული `name_key`).

უჯრა `personal_id`:
  • ტექსტი — ზუსტად 11 ASCII ციფრი (წამყვანი ნულები რჩება);
  • მთელი რიცხვი (Excel-ში რიცხვადაა შენახული) — არაუარყოფითი, ≤ 11 ციფრი → ტექსტი, ნაკლები ციფრი → მარცხნიდან ნულებით
    11-მდე; ასეთი სტრიქონი ინიშნება „padded“ — ადმინის ცალკე დადასტურების გარეშე არ ჩაიწერება;
  • ფორმულა, წილადი, უარყოფითი, > 11 ციფრი, ცარიელი, სხვა ტიპი → უარი (ჩუმი შესწორება არ ხდება).

ამოცნობა (მხოლოდ შეთავაზება, ჩაწერა — ადმინის გადაწყვეტილებით):
  • `user_id` → ის მომხმარებელი; სახელი → `name_key`-ის ზუსტი ერთი დამთხვევა → შეთავაზება „ზუსტი“;
  • ორი და მეტი → „ორაზროვანი“ (ადმინი ირჩევს); რბილი დამთხვევა (სიტყვის ბოლოს „ი“: მარიამ/მარიამი, დავით/დავითი) → „შეთავაზება“
    (ადმინის დადასტურების გარეშე არ იწერება); დამთხვევა არ არის → „უცნობი“ (ადმინს შეუძლია ხელით არჩევა ან გამოტოვება).
  • როლი: PID ენიჭება ნებისმიერ **აქტიურ** მომხმარებელს (QC, ადმინი, ველი). ოქმზე ავტომატური მიბმა (D-7, pid_store.link_by_pid)
    კვლავ მხოლოდ აქტიურ surveyor / field_manager-ზე. არააქტიური → PID იწერება (სალომე + ლუკა, 2026-11-27) გააქტიურების,
    როლის ცვლილებისა და ავტომატური მიბმის გარეშე; სახელით შეთავაზება მხოლოდ აქტიურებში. ახალი მომხმარებელი
    არ იქმნება, როლი არ იცვლება. არსებული **განსხვავებული** PID არ გადაიწერება.

🔐 ფაილი / ნედლი PID არ ინახება ჟურნალში, პასუხში, audit-ში, ლოგში; preview მეხსიერებაშია (TTL, ერთჯერადი, ავტორზე მიბმული).
გამოტანაში — სტრიქონის ნომერი, ფაილის სახელი, შეთავაზებული მომხმარებელი და კოდი; PID — არა.
apply: ერთი ტრანზაქცია, საერთო საკეტის ქვეშ; მდგომარეობის hash (მომხმარებლების PID-ის hash / აქტიურობა) → stale = უარი;
მონიშნული სტრიქონები ხელახლა მოწმდება; ერთი არასწორიც → არაფერი იწერება. შემდეგ — D-7, იმავე ტრანზაქციაში.
"""
from __future__ import annotations

import hashlib
import io
import secrets
import threading
import time
from collections import Counter, defaultdict

from sqlalchemy import select

from .. import domain as D
from ..models import AuditLog, User
from . import cad_guard as G
from . import pid_store
from .people import clean_name, name_key

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
PREVIEW_TTL = 15 * 60
DIGITS = "0123456789"
H_USER = ("user_id",)
H_PID = ("personal_id", "პირადი ნომერი", "პირადი №", "პ/ნ")
H_NAME = ("name", "სახელი", "სახელი გვარი", "სახელი, გვარი", "გვარი სახელი")

# სტრიქონის მდგომარეობა (UI-ის ჯგუფები)
READY, CONFIRM, CHOOSE, SAME, BLOCKED, EMPTY = "ready", "confirm", "choose", "same", "blocked", "empty"
LABELS = {
    "new": "ახალი — დაემატება", "same": "უცვლელი — უკვე იგივეა", "empty_row": "ცარიელი სტრიქონი",
    "padded": "რიცხვადაა შენახული — მარცხნიდან ნულებით შეივსო 11-მდე (დაადასტურეთ)",
    "name_exact": "სახელი ზუსტად ემთხვევა", "name_suggest": "მსგავსი სახელი — შეთავაზება (დაადასტურეთ)",
    "name_ambiguous": "რამდენიმე მომხმარებელი — აირჩიეთ", "name_unknown": "მომხმარებელი ვერ მოიძებნა — აირჩიეთ ან გამოტოვეთ",
    "no_identity": "არც user_id, არც სახელი",
    "user_id_invalid": "user_id არასწორია", "unknown_user": "მომხმარებელი ვერ მოიძებნა",
    "pid_empty": "personal_id ცარიელია", "pid_formula": "ფორმულა — დაუშვებელია",
    "pid_fraction": "წილადი რიცხვი — დაუშვებელია", "pid_negative": "უარყოფითი რიცხვი — დაუშვებელია",
    "pid_too_long": "11-ზე მეტი ციფრი", "pid_format": "ტექსტი უნდა იყოს ზუსტად 11 ციფრი", "pid_type": "უჯრის ტიპი დაუშვებელია",
    "dup_pid": "იგივე personal_id ფაილში რამდენჯერმე", "dup_user": "იგივე მომხმარებელი რამდენიმე სტრიქონზე",
    "inactive_user": "არააქტიური — PID შეინახება, გააქტიურება და ოქმებზე მიბმა არ მოხდება", "pid_taken": "ეს personal_id სხვა მომხმარებელს აქვს",
    "has_other_pid": "მომხმარებელს სხვა personal_id აქვს — არ გადაიწერება",
}


class ImportError_(Exception):
    def __init__(self, code, rows=None):
        super().__init__(code)
        self.code, self.rows = code, rows or []


# ── წაკითხვა ───────────────────────────────────────────────────────────────────
def _cell_pid(c):
    """→ (pid | None, padded: bool, code | None). ჩუმი შესწორება არ ხდება."""
    v = c.value
    if v is None or (isinstance(v, str) and not v.strip()):
        return None, False, "pid_empty"
    if c.data_type == "f" or (isinstance(v, str) and v.lstrip().startswith("=")):
        return None, False, "pid_formula"
    if isinstance(v, bool):
        return None, False, "pid_type"
    if isinstance(v, (int, float)):
        if isinstance(v, float) and not v.is_integer():
            return None, False, "pid_fraction"
        n = int(v)
        if isinstance(v, float) and abs(v) >= 2 ** 53:                # float-ის სიზუსტე აღარ არის საიმედო
            return None, False, "pid_too_long"
        if n < 0:
            return None, False, "pid_negative"
        s = str(n)
        if len(s) > 11:
            return None, False, "pid_too_long"
        return s.zfill(11), len(s) < 11, None
    if c.data_type not in ("s", "inlineStr", "str") or not isinstance(v, str):
        return None, False, "pid_type"
    s = v.strip()
    if len(s) != 11 or any(ch not in DIGITS for ch in s):
        return None, False, "pid_format"
    return s, False, None


def _cell_uid(c):
    v = c.value
    if v is None or (isinstance(v, str) and not v.strip()):
        return None, None
    if c.data_type == "f" or isinstance(v, bool):
        return None, "user_id_invalid"
    if isinstance(v, int) and v > 0:
        return v, None
    if isinstance(v, float) and v.is_integer() and v > 0:
        return int(v), None
    if isinstance(v, str) and v.strip().isascii() and v.strip().isdigit():
        return int(v.strip()), None
    return None, "user_id_invalid"


def _find(head, names):
    for i, c in enumerate(head or ()):
        if clean_name(str(c.value or "")).lower() in names:
            return i
    return None


def read(content: bytes) -> list[dict]:
    """→ [{"row", "user_id", "name", "pid", "padded", "code"}] — 🔐 მეხსიერებაში. ზომა / სტრიქონები შეზღუდულია."""
    from openpyxl import load_workbook
    if not content:
        raise ImportError_("file_empty")
    if len(content) > MAX_BYTES:
        raise ImportError_("file_too_large")
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except Exception:  # noqa: BLE001 — არა-XLSX / დაზიანებული
        raise ImportError_("file_invalid") from None
    try:
        if len(wb.worksheets) != 1:
            raise ImportError_("sheet_count")
        rows = wb.worksheets[0].iter_rows()
        head = next(rows, None)
        cu, cn, cp = _find(head, H_USER), _find(head, H_NAME), _find(head, H_PID)
        if cp is None or (cu is None and cn is None):
            raise ImportError_("headers")
        out = []
        for n, r in enumerate(rows, start=2):
            if n - 1 > MAX_ROWS:
                raise ImportError_("too_many_rows")
            get = (lambda i: r[i] if i is not None and len(r) > i else None)
            u, nm, p = get(cu), get(cn), get(cp)
            vals = [x.value for x in (u, nm, p) if x is not None]
            if all(v is None or (isinstance(v, str) and not v.strip()) for v in vals):
                out.append({"row": n, "user_id": None, "name": None, "pid": None, "padded": False, "code": "empty_row"})
                continue
            uid, ucode = _cell_uid(u) if u is not None else (None, None)
            name = clean_name(str(nm.value)) if nm is not None and nm.value is not None else None
            pid, padded, code = _cell_pid(p) if p is not None else (None, False, "pid_empty")
            code = code or ucode or (None if uid or name else "no_identity")
            out.append({"row": n, "user_id": uid, "name": name or None, "pid": pid, "padded": padded, "code": code})
        return out
    finally:
        wb.close()


# ── ამოცნობა / შემოწმება ─────────────────────────────────────────────────────────
def _soft(s) -> str:
    """რბილი გასაღები შეთავაზებისთვის: სიტყვის ბოლო „ი“ მოცილებულია (მარიამი → მარიამ, დავითი → დავით)."""
    return "".join(w[:-1] if len(w) > 2 and w.endswith("ი") else w for w in clean_name(s).split())


def _directory(db):
    users = {u.id: u for u in db.scalars(select(User))}
    exact, soft = defaultdict(set), defaultdict(set)
    for u in users.values():
        if u.active and u.full_name:
            exact[name_key(u.full_name)].add(u.id)
            soft[_soft(u.full_name)].add(u.id)
    return users, exact, soft


def _state(users: dict) -> str:
    parts = [f"{u.id}:{int(bool(u.active))}:"
             f"{hashlib.sha256((pid_store.normalize(u.personal_id) or '').encode()).hexdigest()[:16]}"
             for u in sorted(users.values(), key=lambda x: x.id)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _owners(users):
    own = defaultdict(set)
    for u in users.values():
        p = pid_store.normalize(u.personal_id)
        if p:
            own[p].add(u.id)
    return own


def _check(users, owners, uid, pid):
    """ერთი (მომხმარებელი, PID) წყვილის შემოწმება → კოდი: new | same | კონფლიქტი."""
    u = users.get(uid)
    if u is None:
        return "unknown_user"
    if owners.get(pid, set()) - {uid}:
        return "pid_taken"
    cur = pid_store.normalize(u.personal_id)
    if cur == pid:
        return "same"
    if cur:
        return "has_other_pid"
    return "new"


def plan(db, rows: list[dict]) -> dict:
    """თითო სტრიქონზე: ჯგუფი (ready / confirm / choose / same / blocked / empty), შეთავაზებული მომხმარებელი, კანდიდატები.
    ბაზაში არაფერი იწერება."""
    users, exact, soft = _directory(db)
    owners = _owners(users)
    pids = Counter(r["pid"] for r in rows if r["code"] is None)
    out = []
    for r in rows:
        x = dict(r, group=BLOCKED, suggested=None, candidates=[], notes=[])
        if r["code"] == "empty_row":
            x["group"] = EMPTY
        elif r["code"] is not None:
            x["notes"] = [r["code"]]
        elif pids[r["pid"]] > 1:
            x["notes"] = ["dup_pid"]
        else:
            if r["user_id"]:
                cand, how = ([r["user_id"]] if r["user_id"] in users else []), "user_id"
                if not cand:
                    x["notes"] = ["unknown_user"]
            else:
                ids = exact.get(name_key(r["name"]), set())
                how = "name_exact" if len(ids) == 1 else "name_ambiguous" if ids else None
                if not ids:
                    ids, how = soft.get(_soft(r["name"]), set()), "name_suggest"
                cand = sorted(ids)
                if not cand:
                    how = "name_unknown"
            x["candidates"] = cand
            if r.get("padded"):
                x["notes"].append("padded")
            if how in ("name_ambiguous", "name_unknown"):
                x["group"], x["notes"] = CHOOSE, x["notes"] + [how]
            elif cand:
                x["suggested"] = cand[0] if len(cand) == 1 else None
                code = _check(users, owners, cand[0], r["pid"]) if len(cand) == 1 else "name_ambiguous"
                if code == "same":
                    x["group"], x["notes"] = SAME, x["notes"] + ["same"]
                elif code == "new":
                    x["notes"].append(how if how != "user_id" else "new")
                    if not users[cand[0]].active:
                        x["notes"].append("inactive_user")
                    x["group"] = CONFIRM if (r.get("padded") or how == "name_suggest") else READY
                elif code == "name_ambiguous":
                    x["group"], x["notes"] = CHOOSE, x["notes"] + [code]
                else:
                    x["notes"].append(code)
        out.append(x)
    sugg = Counter(x["suggested"] for x in out if x["group"] in (READY, CONFIRM) and x["suggested"])
    for x in out:                                        # ორი სტრიქონი ერთ მომხმარებელზე — არცერთი ავტომატურად
        if x["group"] in (READY, CONFIRM) and sugg[x["suggested"]] > 1:
            x["group"], x["notes"] = CHOOSE, x["notes"] + ["dup_user"]
    cnt = Counter(x["group"] for x in out)
    return {"rows": out, "counts": dict(cnt), "state": _state(users)}


def public(p: dict, db) -> dict:
    """🔐 გამოსატანი ვერსია PID-ის გარეშე: სტრიქონი, ფაილის სახელი, ჯგუფი, შენიშვნები, შეთავაზება / კანდიდატები."""
    names = {u.id: (u.full_name or f"#{u.id}") + ("" if u.active else " (არააქტიური)") for u in db.scalars(select(User))}
    rows = []
    for x in p["rows"]:
        if x["group"] == EMPTY:
            continue
        rows.append({"row": x["row"], "name": x["name"], "user_id": x["user_id"], "group": x["group"],
                     "notes": [LABELS.get(n, n) for n in x["notes"]], "suggested": x["suggested"],
                     "candidates": [(c, names.get(c, f"#{c}")) for c in x["candidates"]]})
    return {"counts": p["counts"], "rows": rows,
            "users": sorted(names.items(), key=lambda kv: (kv[1] or "", kv[0]))}


# ── preview-ის მეხსიერება ────────────────────────────────────────────────────────
_PREVIEWS: dict[str, dict] = {}
_LOCK = threading.Lock()


def preview(db, actor, content: bytes) -> tuple[str, dict]:
    rows = read(content)
    p = plan(db, rows)
    token = secrets.token_urlsafe(24)
    now = time.time()
    with _LOCK:
        for t in [t for t, v in _PREVIEWS.items() if v["exp"] < now]:
            _PREVIEWS.pop(t, None)
        _PREVIEWS[token] = {"exp": now + PREVIEW_TTL, "actor": actor.id, "digest": hashlib.sha256(content).hexdigest(),
                            "rows": rows, "state": p["state"]}
    return token, p


def apply(db, actor, token: str, decisions: dict, request=None) -> dict:
    """decisions = {row: user_id} — მხოლოდ ადმინის მიერ მონიშნული სტრიქონები (გამოტოვებული აქ არ არის).
    ერთი ტრანზაქცია, საერთო საკეტის ქვეშ: მდგომარეობის hash → თითო არჩეული წყვილის ხელახალი შემოწმება (+ ფაილის PID-ის
    დუბლიკატი, ერთი მომხმარებელი ორჯერ) → ერთი შეცდომაც = არაფერი → ჩაწერა → D-7 → audit (რაოდენობები; PID არა)."""
    with _LOCK:
        pv = _PREVIEWS.get(token or "")
        if pv is not None and pv["actor"] == actor.id:
            _PREVIEWS.pop(token, None)
    if pv is None or pv["exp"] < time.time():
        raise ImportError_("preview_expired")
    if pv["actor"] != actor.id:
        raise ImportError_("preview_other_actor")
    by_row = {r["row"]: r for r in pv["rows"]}
    chosen = {}
    for row, uid in (decisions or {}).items():
        r = by_row.get(int(row))
        if r is None or r["code"] is not None or not str(uid).isdigit():
            raise ImportError_("bad_decision", [int(row)])
        chosen[int(row)] = int(uid)
    if not chosen:
        raise ImportError_("nothing_selected")
    try:
        G.begin_locked(db, "pid_import")
        users = {u.id: u for u in db.scalars(select(User))}
        if _state(users) != pv["state"]:
            raise ImportError_("stale")
        owners = _owners(users)
        file_pids = Counter(r["pid"] for r in pv["rows"] if r["code"] is None)
        per_user = Counter(chosen.values())
        bad, todo = [], []
        for row, uid in sorted(chosen.items()):
            pid = by_row[row]["pid"]
            code = ("dup_pid" if file_pids[pid] > 1 else "dup_user" if per_user[uid] > 1
                    else _check(users, owners, uid, pid))
            if code not in ("new", "same"):
                bad.append(row)
            elif code == "new":
                todo.append((uid, pid))
        if bad:
            raise ImportError_("conflicts", bad)
        for uid, pid in todo:
            users[uid].personal_id = pid
        db.flush()
        linked = sum(pid_store.link_by_pid(db, users[uid], actor=actor, request=request)["linked"] for uid, _ in todo)
        db.add(AuditLog(actor_id=actor.id, action="user_pid_import", entity="user", entity_id=None,
                        detail={"digest": pv["digest"], "selected": len(chosen), "set": len(todo),
                                "same": len(chosen) - len(todo), "file_rows": len(pv["rows"]), "linked_items": linked},
                        ip=request.client.host if request is not None and request.client else None))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"set": len(todo), "same": len(chosen) - len(todo), "linked": linked}
