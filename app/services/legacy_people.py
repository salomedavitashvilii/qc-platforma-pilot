# -*- coding: utf-8 -*-
"""ისტორიული QC Excel-ის ადამიანები ↔ პლატფორმის მომხმარებლები — **მხოლოდ შედარება** (Dry Run, 2026-11-16).

  plan(db, result)   → თითო უნიკალურ ადამიანზე (სახელის გასაღები `name_key` + როლი): Excel-ის ვარიანტები, ხაზები
                       (დასრულებული / დაუსრულებელი), ფურცლები და შედარების შედეგი:
      ok             — ერთი აქტიური მომხმარებელი, საჭირო როლით (სახელით ან ფსევდონიმით);
      missing_role   — მომხმარებელი არსებობს, ამ როლის გარეშე → როლის დამატება (ახალი მომხმარებელი არა);
      inactive       — მომხმარებელი არსებობს, მაგრამ არააქტიურია → გააქტიურება;
      ambiguous      — სახელი რამდენიმე მომხმარებელს ემთხვევა → ხელით არჩევა;
      similar        — ზუსტი დამთხვევა არ არის, მაგრამ მსგავსი სახელი არსებობს (შეცდომით დაწერილი?) → ფსევდონიმი
                       ან ახალი — ხელით; **ავტომატურად ახალი არ იქმნება**, რომ დუბლიკატი არ გაჩნდეს;
      new            — პლატფორმაში ვერ მოიძებნა → დასამატებელია (ელფოსტა — Google-ით შესვლისთვის).
  book(rows)         → .xlsx ხელით შესავსები ველებით (გადაწყვეტა, ელფოსტა, არსებული მომხმარებლის ID, შენიშვნა).

🔐 ბაზაში არაფერი იწერება და მომხმარებელი არ იქმნება. რეგისტრაცია — ცალკე ნაბიჯი, ადამიანის დადასტურებით.
🔐 გამოსატანი წიგნი რეალურ სახელებს შეიცავს — მხოლოდ ადამიანის კომპიუტერში, არა რეპოში ან ლოგში.
"""
import difflib
import io
from collections import Counter, defaultdict

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select

from .. import domain as D
from ..models import PersonAlias, User, UserRole
from .people import clean_name, name_key, split_names

SIMILAR = 0.88
ROLE_TEXT = {D.SURVEYOR: "ამზომველი", D.QC_OPERATOR: "QC ოპერატორი", D.FIELD_MANAGER: "საველე მენეჯერი"}
STATUS_TEXT = {"ok": "არსებობს, როლით", "missing_role": "არსებობს — აკლია როლი", "inactive": "არსებობს — არააქტიური",
               "ambiguous": "ორაზროვანი — რამდენიმე მომხმარებელი", "similar": "მსგავსი სახელი — შესამოწმებელი",
               "new": "ახალი — დასამატებელი"}
ACTIONS = ("დაემატოს ახალი მომხმარებელი", "მიება არსებულს (ID)", "დაემატოს როლი არსებულს (ID)",
           "გააქტიურდეს არსებული (ID)", "ფსევდონიმი არსებულზე (ID)", "არ არის საჭირო")


class AliasError(ValueError):
    pass


ALIAS_SOURCE = "legacy_confirmed"


def alias_plan(db, alias_name: str, target_name: str, role: str) -> dict:
    """ადამიანის მიერ დადასტურებული ფსევდონიმი: ისტორიული Excel-ის დაწერილობა → **არსებული** მომხმარებელი.
    🔐 მომხმარებელს არაფერი ეცვლება (სახელი, როლი, ელფოსტა); მხოლოდ `person_aliases`-ში ემატება ერთი ჩანაწერი.
    შემოწმება: სამიზნე — ზუსტად ერთი აქტიური მომხმარებელი ამ სახელით და როლით; ფსევდონიმის დაწერილობა არცერთი
    სხვა მომხმარებლის სახელი არ არის; არსებული ფსევდონიმი სხვაზე არ მიუთითებს. → {"action": add|exists, ...}"""
    ak, tk = name_key(clean_name(alias_name)), name_key(clean_name(target_name))
    if not ak or not tk or ak == tk:
        raise AliasError("ფსევდონიმი და სამიზნე სახელი ცარიელი ან იდენტურია.")
    targets = [u for u in db.scalars(select(User).where(User.name_key == tk)) if u.active and role in u.role_set]
    if len(targets) != 1:
        raise AliasError(f"სამიზნე უნდა იყოს ზუსტად ერთი აქტიური მომხმარებელი ამ როლით (ნაპოვნია {len(targets)}).")
    if db.scalar(select(User.id).where(User.name_key == ak)) is not None:
        raise AliasError("ფსევდონიმის დაწერილობით უკვე არის მომხმარებელი — გაერთიანება შეუძლებელია.")
    cur = db.scalar(select(PersonAlias).where(PersonAlias.alias_key == ak))
    if cur is not None and cur.user_id != targets[0].id:
        raise AliasError("ეს დაწერილობა უკვე სხვა მომხმარებელზეა მიბმული.")
    return {"action": "exists" if cur is not None else "add", "alias_key": ak, "user_id": targets[0].id}


def alias_apply(db, plan: dict, actor=None) -> bool:
    """მხოლოდ INSERT (ან არაფერი, თუ უკვე არის). ერთი ტრანზაქცია, აუდიტი."""
    from ..models import AuditLog
    if plan["action"] == "exists":
        return False
    db.add(PersonAlias(alias_key=plan["alias_key"], user_id=plan["user_id"], source=ALIAS_SOURCE))
    db.add(AuditLog(actor_id=getattr(actor, "id", None), action="person_alias_added", entity="user",
                    entity_id=plan["user_id"], detail={"source": ALIAS_SOURCE}))
    db.commit()
    return True


def people_in(result) -> dict:
    """{(name_key, role): {"names": Counter, "rows": n, "open": n, "sheets": set}} — Dry Run-ის ჩანაწერებიდან."""
    out = defaultdict(lambda: {"names": Counter(), "rows": 0, "open": 0, "sheets": set()})
    for r in result["recs"]:
        is_open = r.get("_state_open")
        found = [(nm, D.SURVEYOR) for nm in split_names(r.get("p1")) + split_names(r.get("p2"))]
        if r.get("_op"):
            found.append((r["_op"], D.QC_OPERATOR))
        if r.get("_team"):
            found.append((r["_team"], D.FIELD_MANAGER))
        for nm, role in found:
            k = name_key(clean_name(nm))
            if not k:
                continue
            p = out[(k, role)]
            p["names"][clean_name(nm)] += 1
            p["rows"] += 1
            p["open"] += 1 if is_open else 0
            p["sheets"].add(r["_sheet"])
    return out


def plan(db, result) -> list[dict]:
    from . import legacy_import as L
    for r in result["recs"]:
        r["_state_open"] = L.derive_state(r)[0] != D.CLOSED
    users = {u.id: u for u in db.scalars(select(User))}
    roles = defaultdict(set)
    for uid, role in db.execute(select(UserRole.user_id, UserRole.role)):
        roles[uid].add(role)
    by_key = defaultdict(set)
    for u in users.values():
        if u.name_key:
            by_key[u.name_key].add(u.id)
    for a in db.scalars(select(PersonAlias)):
        by_key[a.alias_key].add(a.user_id)
    keys = list(by_key)
    rows = []
    found = people_in(result)
    excel_keys = defaultdict(list)
    for (k, role) in found:
        excel_keys[role].append(k)
    for (k, role), p in sorted(found.items(), key=lambda kv: (kv[0][1], -kv[1]["rows"])):
        # იმავე Excel-ში მსგავსი სახელი (სავარაუდოდ ერთი ადამიანი, სხვანაირად დაწერილი) — ორჯერ რომ არ დარეგისტრირდეს
        twins = [found[(n, role)]["names"].most_common(1)[0][0]
                 for n in difflib.get_close_matches(k, [x for x in excel_keys[role] if x != k], n=3, cutoff=SIMILAR)]
        ids = sorted(by_key.get(k, ()))
        cands = ids
        if not ids:
            status = "new"
            near = difflib.get_close_matches(k, keys, n=3, cutoff=SIMILAR)
            if near:
                status, cands = "similar", sorted({i for n in near for i in by_key[n]})
        elif len(ids) > 1:
            status = "ambiguous"
        else:
            u = users[ids[0]]
            status = "inactive" if not u.active else "ok" if role in roles[u.id] else "missing_role"
        rows.append({"key": k, "role": role, "name": p["names"].most_common(1)[0][0],
                     "variants": [n for n, _ in p["names"].most_common()], "rows": p["rows"], "open": p["open"],
                     "sheets": len(p["sheets"]), "status": status, "excel_twins": twins,
                     "candidates": [{"id": i, "name": users[i].full_name, "roles": sorted(roles[i]),
                                     "active": users[i].active, "has_email": bool(users[i].email)} for i in cands]})
    return rows


def summary(rows) -> dict:
    out = defaultdict(Counter)
    for r in rows:
        out[r["role"]][r["status"]] += 1
    return {role: dict(c) for role, c in out.items()}


def book(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ადამიანები"
    head = ["როლი", "სახელი (Excel)", "სხვა ვარიანტები", "ხაზები", "მ.შ. დაუსრულებელი", "ფურცლები", "შედარება",
            "კანდიდატი მომხმარებლები (ID · სახელი · როლები · აქტიური · ელფოსტა)",
            "მსგავსი სახელი იმავე Excel-ში (ერთი ადამიანი?)",
            "გადაწყვეტა", "არსებული მომხმარებლის ID", "ელფოსტა", "შენიშვნა"]
    manual = set(head[-4:])
    ws.append(head)
    for i, h in enumerate(head, 1):
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="FFFFF2CC" if h in manual else "FFE7E6E6")
    for r in rows:
        cands = "; ".join(f"#{c['id']} · {c['name']} · {', '.join(ROLE_TEXT.get(x, x) for x in c['roles']) or '—'} · "
                          f"{'აქტიური' if c['active'] else 'არააქტიური'} · {'კი' if c['has_email'] else 'არა'}"
                          for c in r["candidates"])
        ws.append([ROLE_TEXT[r["role"]], r["name"], ", ".join(r["variants"][1:]), r["rows"], r["open"], r["sheets"],
                   STATUS_TEXT[r["status"]], cands, ", ".join(r.get("excel_twins") or []), "", "", "", ""])
    lists = wb.create_sheet("სიები")
    for i, a in enumerate(ACTIONS, 1):
        lists.cell(row=i, column=1).value = a
    lists.sheet_state = "hidden"
    if ws.max_row > 1:
        dv = DataValidation(type="list", formula1=f"='სიები'!$A$1:$A${len(ACTIONS)}", allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"J2:J{ws.max_row}")
    for i, w in enumerate((16, 30, 30, 9, 12, 9, 30, 60, 40, 30, 16, 30, 30), 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "C2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
