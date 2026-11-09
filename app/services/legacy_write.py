# -*- coding: utf-8 -*-
"""ისტორიული Excel-ის **ჩაწერა** და **გაუქმება** — იმპორტის ნომრით იზოლირებული (ბაზის ახალი სვეტის გარეშე).

იზოლაცია (გადაწყვეტილება 2026-11-09):
  • იმპორტის ნომერი = `ImportRun.id` (kind=`legacy_xlsx`).
  • ოქმი: `is_legacy=True`, `legacy_source="xlsx:<ფურცელი>"`, `legacy_row`, `legacy_extra["import_run"]=N` +
    იმპორტის დროინდელი ანაბეჭდი (`legacy_extra["snapshot"]`).
  • იმპორტის ყოველი მოვლენა: `qc_events.data["import_run"]=N`; მონაწილე/კოდი: source=`legacy_xlsx`.
  • პლატფორმის არსებული ოქმი არასოდეს იცვლება; „ისტორიაში დამატება“ = ცალკე მოვლენა `import_run=N`-ით.

🔐 ჩაწერა იბლოკება, თუ: `IMPORT_ENABLED=False` · ერთი პრობლემაც გადაუწყვეტელია ან ბლოკავს · გეგმაში შეცდომაა ·
   ფაილის ანაბეჭდი არ ემთხვევა. ყველაფერი ერთ ტრანზაქციაშია.
🔐 გაუქმება ეხება მხოლოდ `import_run=N` ოქმებს; ოქმი, რომელზეც შემდეგ რაიმე სამუშაო შესრულდა, **არ იშლება**
   (იძულებითი წაშლა არ არსებობს). „ახლა ხსნის“ (ნახვა) სამუშაოდ არ ითვლება.
"""
import datetime as dt
import hashlib
import json

from sqlalchemy import select

from .. import domain as D
from ..models import (Attachment, DefectCode, EmailMessage, ImportRun, ItemPerson, PreqcCheck, PreqcValidation,
                      Presence, QcEvent, QcItem, QcItemCode, QcReview, VerdictRequest)
from ..security import audit
from . import legacy_import as L
from . import legacy_review as LR
from .codes import parse_codes
from .distribution.algo import block_key, sector_of, zone_of
from .people import clean_name, split_names
from .seed import People

KIND = "legacy_xlsx"
SRC = "legacy_xlsx"


class PlanError(ValueError):
    pass


def _issue_opts(r, data):
    """{კატეგორია: არჩევანი} ამ სტრიქონის პრობლემებზე."""
    out = {}
    for cat, detail in r.get("_issues", []):
        key = LR._sig(r["_sheet"], r["_row"], r.get("proto", ""), (r.get("cad") or "").strip(), cat, detail)
        opt, _src = LR.resolve({"key": key, "cat": cat}, data)
        out[cat] = opt
    return out


def plan(result, data) -> dict:
    """გადაწყვეტილებები → რა შეიქმნება. ბაზაში არაფერი იწერება. ნებისმიერი გაურკვევლობა → PlanError."""
    rv = LR.review(result, data)
    if rv["pending"] or rv["blocking"]:
        raise PlanError(f"იმპორტი დაბლოკილია: გადასაწყვეტია {rv['pending']}, ბლოკავს {rv['blocking']}.")
    creates, notes, excluded, errors = [], [], [], []
    for key, group in result["groups"].items():
        opts = {id(r): _issue_opts(r, data) for r in group}
        if any(o.get("exists_same") or o.get("exists_differs") for o in opts.values()):
            for r in group:                                         # არსებული ოქმი — არასოდეს იცვლება
                o = opts[id(r)].get("exists_same") or opts[id(r)].get("exists_differs")
                if o == "add_history_note":
                    notes.append(r)
            continue
        live = [r for r in group if "exclude" not in opts[id(r)].values()]
        if len(group) == 1:
            current, history = (live[0], []) if live else (None, [])
        else:
            cats = {c for o in opts.values() for c in o}
            if "dup_identical" in cats:
                current, history = (group[0], []) if live == group else (None, [])
            elif "dup_progression" in cats:
                rows = sorted(group, key=lambda r: r["_row"])
                current, history = (rows[-1], rows[:-1]) if live == group else (None, [])
            elif "also_in_sporadic" in cats:
                choice = {o.get("also_in_sporadic") for o in opts.values()} - {None}
                want = LR.SPORADIC_TAB if choice == {"keep_sporadic"} else None
                pick = [r for r in live if (r["_sheet"] == LR.SPORADIC_TAB) == (want is not None)]
                if len(choice) != 1 or len(pick) != 1:
                    errors.append(f"{key[0]}: სპორადულის არჩევანი ერთმნიშვნელოვანი არ არის")
                    continue
                current, history = pick[0], [r for r in live if r is not pick[0]]
            else:
                cur = [r for r in group if opts[id(r)].get("dup_in_file") == "current_row"]
                hist = [r for r in group if opts[id(r)].get("dup_in_file") == "history_row"]
                if not cur and all(opts[id(r)].get("dup_in_file") == "exclude" for r in group):
                    current, history = None, []
                elif len(cur) != 1:
                    errors.append(f"{key[0]}: ზუსტად ერთი სტრიქონი უნდა იყოს „მიმდინარე“ (ახლა {len(cur)})")
                    continue
                else:
                    current, history = cur[0], [r for r in hist if r in live]
            if current is not None and current not in live:
                current, history = None, []
        if current is None:
            excluded.extend(group)
            continue
        creates.append({"current": current, "history": history, "rows": group, "opts": opts[id(current)]})
    if errors:
        raise PlanError("გეგმაში შეცდომაა: " + "; ".join(errors[:10]))
    return {"creates": creates, "notes": notes, "excluded": excluded}


def _snapshot(item) -> dict:
    return {"version": item.version, "state": item.state, "verdict": item.verdict, "operator_id": item.operator_id,
            "field_manager_id": item.field_manager_id, "field_response": item.field_response,
            "codes": sorted(c.code for c in item.codes),
            "people": sorted([p.kind, p.user_id, p.name or ""] for p in item.people)}


def _build(db, c, run_id, ppl, now):
    r, o = c["current"], c["opts"]
    r = dict(r)
    if o.get("field_status_unknown") == "ignore_field_status":
        r["jstatus"] = ""
    state, reason, verdict = L.derive_state(r)
    added = L.parse_dt(r.get("added"))
    ldate = L.parse_dt(r.get("ldate")) if "წაიშალ" not in (r.get("ldate") or "") else None
    resp = D.RESPONSE_FROM_SHEET.get((r.get("jstatus") or "").strip())
    fixed = L.parse_bool(r.get("fixed"))
    returned = (r.get("returned") or "").strip() or None
    sent = added if verdict else None
    extra = {"import_run": run_id, "rows": [f"{x['_sheet']}:{x['_row']}" for x in c["rows"]],
             "sync": {"q": r.get("qtime") or None, "s": r.get("stime") or None}}
    if state != D.CLOSED and added is None and o.get("open_without_date") == "sent_at_import_time":
        sent, extra["sent_at_import_time"] = now, True
    op_name = clean_name(r.get("qc"))
    op = ppl.get(op_name) if op_name else None
    if state == D.CLOSED:
        operator_id = op.id if op else None
        if op is None and op_name:
            extra["operator_name"] = op_name
    else:
        operator_id = op.id if o.get("open_operator_active") == "keep_original_operator" and op else None
        if operator_id is None:
            raise PlanError(f"{r['proto']}: დაუსრულებელ ოქმს ოპერატორი არ აქვს (განაწილების წესი შეუთანხმებელია)")
    mgr = ppl.get(r["_team"])
    codes = parse_codes(r.get("codes"))
    item = QcItem(
        protocol_number=r["proto"], cadcode=(r.get("cad") or "").strip(),
        kind=D.SPORADIC if r["_sheet"] == LR.SPORADIC_TAB else D.SYSTEMATIC,
        block_key=block_key(r["cad"]), zone=zone_of(r["cad"]), sector=sector_of(r["cad"]),
        operator_id=operator_id, field_manager_id=mgr.id if mgr else None, assigned_at=added,
        verdict=verdict, original_verdict=verdict, qc_comment=(r.get("comment") or "").strip() or None,
        checked_at=added if verdict else None, first_sent_at=sent, sent_at=sent,
        state=state, close_reason=reason, closed_at=added if reason == D.CR_POSITIVE else None,
        field_response=resp, field_comment=(r.get("kcomment") or "").strip() or None, field_responded_at=ldate,
        corrected_confirmed=fixed and verdict in (D.NEGATIVE, D.RECOMMENDATION),
        returned_comment=returned, return_count=1 if returned else 0,
        dispute_count=1 if resp == D.R_DISAGREE else 0,
        manager_required=state == D.RETURNED_TO_MANAGER,
        is_legacy=True, legacy_source=f"xlsx:{r['_sheet']}"[:120], legacy_row=r["_row"], legacy_extra=extra)
    people = []
    for pos, nm in enumerate(split_names(r.get("p1")) + split_names(r.get("p2"))):
        u = ppl.get(nm)
        people.append(ItemPerson(kind=D.P_SURVEYOR, user_id=u.id if u else None, name=None if u else nm,
                                 position=pos, is_primary=pos == 0, source=SRC))
    if mgr is not None:
        people.append(ItemPerson(kind=D.P_MANAGER, user_id=mgr.id, position=0, is_primary=True, source=SRC))
    item.people = people
    return item, codes, added, r


def run_import(db, content: bytes, teams, user, *, expected_sha: str, filename: str = "", request=None) -> ImportRun:
    """🔐 ერთი ტრანზაქცია. IMPORT_ENABLED=False → PermissionError (ადმინისთვისაც)."""
    if not LR.IMPORT_ENABLED:
        raise PermissionError("ისტორიული ხარვეზების რეალური იმპორტი გამორთულია (საჭიროა ცალკე ნებართვა).")
    sha = hashlib.sha256(content).hexdigest()
    if sha != expected_sha:
        raise PlanError("ფაილი შეიცვალა — გაუშვით Dry Run თავიდან.")
    result = LR.analyze(db, content, teams)                         # ყოველთვის ახალი შემოწმება ჩაწერის წინ
    data = LR.load_decisions(db)
    pl = plan(result, data)
    known_codes = set(db.scalars(select(DefectCode.code)))
    now = dt.datetime.now()
    ppl = People(db)
    try:
        run = ImportRun(at=now, kind=KIND, item_count=0, report={},
                        source={"sha256": sha, "filename": filename, "teams": list(teams),
                                "decisions_sha": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()})
        db.add(run)
        db.flush()
        created = 0
        for c in pl["creates"]:
            item, codes, added, r = _build(db, c, run.id, ppl, now)
            text_codes = [x for x in codes if x not in known_codes]
            if text_codes or ((r.get("codes") or "").strip() and not codes):
                item.legacy_extra["codes_text"] = (r.get("codes") or "").strip()
            db.add(item)
            db.flush()
            for code in codes:
                if code in known_codes:
                    db.add(QcItemCode(item_id=item.id, code=code, source=SRC))
            db.add(QcEvent(item_id=item.id, at=added or now, approx=added is None, action="legacy_import",
                           to_state=item.state, comment=f"ისტორიული Excel — {r['_sheet']}, სტრიქონი {r['_row']}",
                           data={"import_run": run.id, "row": f"{r['_sheet']}:{r['_row']}",
                                 "date_unknown": added is None}))
            for h in c["history"]:
                db.add(QcEvent(item_id=item.id, at=now, approx=True, action="legacy_history",
                               comment=(h.get("kcomment") or "").strip() or None,
                               data={"import_run": run.id, "row": f"{h['_sheet']}:{h['_row']}", "date_unknown": True,
                                     "status": (h.get("status") or "").strip(), "jstatus": (h.get("jstatus") or "").strip(),
                                     "fixed": L.parse_bool(h.get("fixed")),
                                     "returned": bool((h.get("returned") or "").strip())}))
            if "წაიშალ" in (r.get("ldate") or "") and c["opts"].get("comment_deleted") == "record_as_deleted":
                db.add(QcEvent(item_id=item.id, at=now, approx=True, action="legacy_history",
                               comment="მენეჯერმა კომენტარი წაშალა (ძველი ცხრილი)",
                               data={"import_run": run.id, "row": f"{r['_sheet']}:{r['_row']}", "date_unknown": True}))
            db.flush()
            db.refresh(item)
            extra = dict(item.legacy_extra)
            extra["snapshot"] = _snapshot(item)
            item.legacy_extra = extra
            created += 1
        for r in pl["notes"]:                                       # არსებული ოქმი — მხოლოდ ცალკე მოვლენა
            ex = db.scalar(select(QcItem).where(QcItem.protocol_number == r["proto"],
                                                QcItem.cadcode == (r.get("cad") or "").strip()))
            db.add(QcEvent(item_id=ex.id, at=now, approx=True, action="legacy_note",
                           comment=f"ისტორიული Excel — {r['_sheet']}, სტრიქონი {r['_row']}",
                           data={"import_run": run.id, "row": f"{r['_sheet']}:{r['_row']}", "date_unknown": True,
                                 "status": (r.get("status") or "").strip()}))
        run.item_count = created
        run.report = {"created": created, "notes": len(pl["notes"]), "excluded": len(pl["excluded"]),
                      "records": result["records"]}
        audit(db, user, "legacy_xlsx_import", "import_run", run.id, run.report, request)
        db.commit()
        return run
    except Exception:
        db.rollback()
        raise


# ── გაუქმება ─────────────────────────────────────────────────────────────
def _batch_items(db, run_id):
    return [it for it in db.scalars(select(QcItem).where(QcItem.is_legacy.is_(True),
                                                         QcItem.legacy_source.like("xlsx:%")))
            if (it.legacy_extra or {}).get("import_run") == run_id]


def _touched(db, it, run_id) -> list[str]:
    """რა სამუშაო შესრულდა ოქმზე იმპორტის შემდეგ (ცარიელი = ხელუხლებელი). ნახვა (presence) არ ითვლება."""
    why = []
    db.refresh(it)                                   # 🔐 ყოველთვის ბაზიდან — სესიის ძველი ასლი არ ითვლება
    for rel in ("codes", "people", "events"):
        db.expire(it, [rel])
    snap = (it.legacy_extra or {}).get("snapshot") or {}
    if not snap:
        return ["იმპორტის ანაბეჭდი აკლია"]
    cur = _snapshot(it)
    for k in ("version", "state", "verdict", "operator_id", "field_manager_id", "field_response", "codes", "people"):
        if cur[k] != snap.get(k):
            why.append(f"შეიცვალა: {k}")
    if any((data or {}).get("import_run") != run_id
           for (data,) in db.execute(select(QcEvent.data).where(QcEvent.item_id == it.id))):
        why.append("ახალი მოვლენა ისტორიაში")
    for model, label in ((QcReview, "შეფასება"), (Attachment, "ფაილი"), (VerdictRequest, "სტატუსის მოთხოვნა"),
                         (EmailMessage, "წერილი"), (PreqcCheck, "Pre-QC შემოწმება"),
                         (PreqcValidation, "Pre-QC ვალიდაცია")):
        if db.scalar(select(model.item_id).where(model.item_id == it.id).limit(1)) is not None:
            why.append(label)
    return why


def rollback_plan(db, run_id: int) -> dict:
    run = db.get(ImportRun, run_id)
    if run is None or run.kind != KIND:
        raise PlanError("ისტორიული Excel-ის იმპორტი ამ ნომრით ვერ მოიძებნა.")
    if (run.report or {}).get("rolled_back"):
        raise PlanError("ეს იმპორტი უკვე გაუქმებულია.")
    delete, blocked = [], []
    for it in _batch_items(db, run_id):
        why = _touched(db, it, run_id)
        (blocked if why else delete).append({"id": it.id, "protocol": it.protocol_number, "cadcode": it.cadcode,
                                             "why": why})
    batch_ids = {x["id"] for x in delete + blocked}
    notes = [e.id for e in db.scalars(select(QcEvent).where(QcEvent.action == "legacy_note"))
             if (e.data or {}).get("import_run") == run_id and e.item_id not in batch_ids]
    body = json.dumps({"d": sorted(x["id"] for x in delete), "b": sorted(x["id"] for x in blocked),
                       "n": sorted(notes)}, sort_keys=True)
    return {"run_id": run_id, "delete": delete, "blocked": blocked, "notes": notes,
            "hash": hashlib.sha256(body.encode()).hexdigest()}


def rollback(db, run_id: int, user, *, expected_hash: str, request=None) -> dict:
    """იშლება მხოლოდ ხელუხლებელი ოქმები და იმპორტის შენიშვნები; დაბლოკილები რჩება. ერთი ტრანზაქცია."""
    pl = rollback_plan(db, run_id)
    if pl["hash"] != expected_hash:
        raise PlanError("მდგომარეობა შეიცვალა — გაუშვით გაუქმების Dry Run თავიდან.")
    try:
        ids = [x["id"] for x in pl["delete"]]
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            for model in (Presence, QcItemCode, ItemPerson, QcEvent):
                db.query(model).filter(model.item_id.in_(chunk)).delete(synchronize_session=False)
            db.query(QcItem).filter(QcItem.id.in_(chunk)).delete(synchronize_session=False)
        if pl["notes"]:
            db.query(QcEvent).filter(QcEvent.id.in_(pl["notes"])).delete(synchronize_session=False)
        run = db.get(ImportRun, run_id)
        report = dict(run.report or {})
        report["rolled_back"] = {"at": dt.datetime.now().isoformat(timespec="seconds"), "by": user.id,
                                 "deleted": len(ids), "notes": len(pl["notes"]),
                                 "blocked": [x["id"] for x in pl["blocked"]]}
        run.report = report
        audit(db, user, "legacy_xlsx_rollback", "import_run", run_id,
              {"deleted": len(ids), "blocked": len(pl["blocked"]), "notes": len(pl["notes"])}, request)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return report["rolled_back"]
