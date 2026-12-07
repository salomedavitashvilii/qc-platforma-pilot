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
from ..models import (Attachment, DefectCode, EmailMessage, ImportRun, ItemPerson, PreqcCheck, PreqcValidation, User,
                      UserRole,
                      Presence, QcEvent, QcItem, QcItemCode, QcReview, VerdictRequest)
from ..security import audit
from . import cad_guard as G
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


# ── სცენარი C (სალომე, 2026-11-16) — გადაწყვეტილებები მხოლოდ მეხსიერებაში (Production-ის settings-ში არ იწერება) ──
#   • შენახვის წესები: ფერი ოქმზე, Excel-ის შენიშვნა და „წაიშალა“ ისტორიაში (არაფერი იკარგება, სამუშაოს არ ცვლის);
#   • **მხოლოდ დახურულ** ოქმზე: ვერმოძებნილი / ყოფილი ამზომველი — ისტორიული სახელით; ამზომველის გარეშე — ასევე;
#     ვერმოძებნილი ოპერატორი — სახელით ისტორიაში;
#   • აქტიურ ოქმზე პიროვნების / სტატუსის გაურკვევლობა **არ წყდება** → ოქმი გადაიდება (review); უსტატუსო — review.
SCENARIO_C_RULES = {"mark_repeat": "keep_mark", "mark_surveyor": "keep_mark", "mark_band": "keep_mark",
                    "mark_green": "keep_mark", "excel_note": "note_to_history", "comment_deleted": "record_as_deleted"}
SCENARIO_C_CLOSED = {"surveyor_unmatched": "keep_name_only", "no_surveyor": "keep_without_surveyor",
                     "hist_operator_unmatched": "keep_name_in_history"}


def scenario_c(result, data) -> dict:
    """შენახული გადაწყვეტილებები + სცენარი C. ადამიანის ცალკე გადაწყვეტილება (ჩანაწერზე / წესით) უპირატესია."""
    out = {"decisions": dict(data["decisions"]), "rules": dict(data["rules"])}
    for c, o in SCENARIO_C_RULES.items():
        out["rules"].setdefault(c, {"o": o, "by": "scenario_c"})
    closed = {(r["_sheet"], r["_row"]) for r in result["recs"] if L.derive_state(r)[0] == D.CLOSED}
    for i in result["issues"]:
        o = SCENARIO_C_CLOSED.get(i["cat"])
        if o and (i["sheet"], i["row"]) in closed and i["key"] not in out["decisions"]:
            out["decisions"][i["key"]] = {"o": o, "by": "scenario_c"}
    return out


def _unresolved(r, data) -> list:
    """ამ ხაზის გადაუწყვეტელი ან ბლოკირებადი პრობლემები (კატეგორიები)."""
    out = []
    for cat, detail in r.get("_issues", []):
        key = LR._sig(r["_sheet"], r["_row"], r.get("proto", ""), (r.get("cad") or "").strip(), cat, detail)
        opt, _src = LR.resolve({"key": key, "cat": cat}, data)
        if opt is None or LR.OPT[opt][1]:
            out.append(cat)
    return out


def plan(result, data, defer_unresolved=False) -> dict:
    """გადაწყვეტილებები → რა შეიქმნება. ბაზაში არაფერი იწერება.
    ნაგულისხმევად ნებისმიერი გაურკვევლობა → PlanError.
    `defer_unresolved` (პირველი ეტაპი): ოქმი, რომლის **რომელიმე** ხაზს გადაუწყვეტელი / ბლოკირებადი პრობლემა აქვს,
    ან რომლის გეგმაც წინააღმდეგობრივია, **მთლიანად** გადაიდება (`deferred`) — ბაზაში არ შედის, რჩება review-სთვის.
    დანარჩენი — ერთმნიშვნელოვანი — შედის. ერთი ოქმის ნაწილი არასოდეს შედის."""
    rv = LR.review(result, data)
    if (rv["pending"] or rv["blocking"]) and not defer_unresolved:
        raise PlanError(f"იმპორტი დაბლოკილია: გადასაწყვეტია {rv['pending']}, ბლოკავს {rv['blocking']}.")
    creates, notes, excluded, errors, deferred = [], [], [], [], []
    for key, group in result["groups"].items():
        if defer_unresolved:
            why = sorted({c for r in group for c in _unresolved(r, data)})
            if why:
                deferred.append({"key": key, "rows": group, "why": why})
                continue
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
                    if defer_unresolved:
                        deferred.append({"key": key, "rows": group, "why": ["also_in_sporadic"]})
                    else:
                        errors.append(f"{key[0]}: სპორადულის არჩევანი ერთმნიშვნელოვანი არ არის")
                    continue
                current, history = pick[0], [r for r in live if r is not pick[0]]
            else:
                cur = [r for r in group if opts[id(r)].get("dup_in_file") == "current_row"]
                hist = [r for r in group if opts[id(r)].get("dup_in_file") == "history_row"]
                if not cur and all(opts[id(r)].get("dup_in_file") == "exclude" for r in group):
                    current, history = None, []
                elif len(cur) != 1:
                    if defer_unresolved:
                        deferred.append({"key": key, "rows": group, "why": ["dup_in_file"]})
                    else:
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
    return {"creates": creates, "notes": notes, "excluded": excluded, "deferred": deferred}


def _snapshot(item) -> dict:
    return {"version": item.version, "state": item.state, "verdict": item.verdict, "operator_id": item.operator_id,
            "field_manager_id": item.field_manager_id, "field_response": item.field_response,
            "codes": sorted(c.code for c in item.codes),
            "people": sorted([p.kind, p.user_id, p.name or ""] for p in item.people)}


def _active_operators(db) -> set:
    """აქტიური QC ოპერატორები (ერთი იმპორტის განმავლობაში ერთხელ ითვლება; run_import თავიდან ასუფთავებს)."""
    cache = db.info.get("legacy_active_ops")
    if cache is None:
        cache = {u for (u,) in db.execute(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                                          .where(UserRole.role == D.QC_OPERATOR, User.active.is_(True)))}
        db.info["legacy_active_ops"] = cache
    return cache


def _effective(r, o) -> dict:
    """ხაზი + ხელით მიღებული გადაწყვეტილება (ორიგინალი `_raw` უცვლელია და ცალკე ინახება)."""
    r = dict(r)
    if o.get("field_status_unknown") == "ignore_field_status":
        r["jstatus"] = ""
    st = o.get("status_unknown")
    if st in LR.STATUS_FROM_OPT:                                   # უსტატუსო → ხელით არჩეული საბოლოო სტატუსი
        r["status"] = LR.STATUS_FROM_OPT[st]
    elif st == "as_pending":
        r["status"] = ""
    return r


def _build(db, c, run_id, ppl, now, review_notes=None):
    r, o = c["current"], c["opts"]
    r = _effective(r, o)
    state, reason, verdict = L.derive_state(r)
    # Manager Review Workflow (2026-11-19): ძველი „მენეჯერთან დაბრუნებული“ → ველზე, მენეჯრის დადასტურებით (ახალი ციკლი;
    # ფურცლის პასუხი — legacy_extra-ის სრულ ორიგინალში რჩება, მიმდინარე პასუხად აღარ)
    mgr_cycle = state == D.RETURNED_TO_MANAGER
    if mgr_cycle:
        state = D.AWAITING_FIELD
    added = L.parse_dt(r.get("added"))
    ldate = L.parse_dt(r.get("ldate")) if "წაიშალ" not in (r.get("ldate") or "") else None
    stime = L.parse_dt(r.get("stime"))
    drawing = L.parse_dt(r.get("drawing"))
    resp = D.RESPONSE_FROM_SHEET.get((r.get("jstatus") or "").strip())
    fixed = L.parse_bool(r.get("fixed"))
    returned = (r.get("returned") or "").strip() or None
    answered = L.qc_answered_last(r)
    sent = added if verdict else None
    extra = {"import_run": run_id, "rows": [f"{x['_sheet']}:{x['_row']}" for x in c["rows"]],
             "sync": {"q": r.get("qtime") or None, "s": r.get("stime") or None},
             # 🔐 სრული ორიგინალი ხაზი — Excel-ის ყოველი არაცარიელი უჯრა უცვლელად (მათ შორის, რისთვისაც ველი არ არის)
             "raw": r.get("_raw") or []}
    if (r.get("status") or "").strip() != (c["current"].get("status") or "").strip():
        extra["status_set_by_review"] = r.get("status") or "გასავლელი"
    notes = [n for x in c["rows"] for n in (review_notes or {}).get((x["_sheet"], x["_row"]), [])]
    if notes:
        extra["review"] = notes
    if state != D.CLOSED and added is None and o.get("open_without_date") == "sent_at_import_time":
        sent, extra["sent_at_import_time"] = now, True
    if r.get("_marks"):
        extra["marks"] = r["_marks"]                     # 🔐 ფერი + Excel-ის შენიშვნის ტექსტი — ყველა, უცვლელად
    op_name = r.get("_op") or clean_name(r.get("qc"))   # ვის ფურცელზეც იყო (გადანაწილება არ ხდება)
    op = ppl.get(op_name) if op_name else None
    if state == D.CLOSED:
        operator_id = op.id if op else None
        if op is None and op_name:
            extra["operator_name"] = op_name
    else:
        operator_id = op.id if op and op.id in _active_operators(db) else None
        if operator_id is None:
            raise PlanError(f"{r['proto']}: ფურცლის QC ოპერატორი პლატფორმაში აქტიური ოპერატორი არ არის")
    mgr = ppl.get(r["_team"])
    codes = parse_codes(r.get("codes"))
    item = QcItem(
        protocol_number=r["proto"], cadcode=(r.get("cad") or "").strip(),
        kind=D.SPORADIC if r["_sheet"] == LR.SPORADIC_TAB else D.SYSTEMATIC,
        block_key=block_key(r["cad"]), zone=zone_of(r["cad"]), sector=sector_of(r["cad"]),
        operator_id=operator_id, field_manager_id=mgr.id if mgr else None, assigned_at=drawing or added,
        drawing_date=drawing,
        verdict=verdict, original_verdict=verdict, qc_comment=(r.get("comment") or "").strip() or None,
        checked_at=added if verdict else None, first_sent_at=sent, sent_at=sent,
        # დახურვის დრო — ძველი იმპორტის შეთანხმებული წესით (D / უკუკავშირი / ველის სინქრონი — უგვიანესი)
        state=state, close_reason=reason,
        closed_at=(max(x for x in (added, ldate, stime) if x) if state == D.CLOSED and any((added, ldate, stime))
                   else None),
        field_response=None if mgr_cycle else resp, field_comment=(r.get("kcomment") or "").strip() or None,
        field_responded_at=None if mgr_cycle else (ldate or (stime if resp else None)),
        corrected_confirmed=fixed and verdict in (D.NEGATIVE, D.RECOMMENDATION),
        returned_comment=returned, return_count=1 if returned else 0,
        false_fix_count=1 if returned and resp == D.R_CORRECTED else 0,
        dispute_count=1 if resp == D.R_DISAGREE else 0,
        # არ დათანხმებული: QC-ის პასუხი (O) — QC მენეჯერის ახსნა; უკვე უპასუხა → „ხარვეზი რჩება“ (ძველი წესი)
        qcm_explanation=returned if resp == D.R_DISAGREE else None,
        qcm_decision=D.QCM_STAND if resp == D.R_DISAGREE and answered else None,
        manager_required=mgr_cycle,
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


def run_import(db, content: bytes, teams, user, *, expected_sha: str, filename: str = "", request=None,
               review_content: bytes | None = None, expected_review_sha: str | None = None,
               defer_unresolved: bool = False, scenario: str | None = None) -> ImportRun:
    """🔐 ერთი ტრანზაქცია. IMPORT_ENABLED=False → PermissionError (ადმინისთვისაც).
    `review_content` — შევსებული გადასამოწმებელი წიგნი (legacy_book); ერთი შეცდომაც → PlanError, არაფერი იწერება."""
    from . import legacy_book as LB
    if not LR.IMPORT_ENABLED:
        raise PermissionError("ისტორიული ხარვეზების რეალური იმპორტი გამორთულია (საჭიროა ცალკე ნებართვა).")
    sha = hashlib.sha256(content).hexdigest()
    if sha != expected_sha:
        raise PlanError("ფაილი შეიცვალა — გაუშვით Dry Run თავიდან.")
    db.info.pop("legacy_active_ops", None)
    result = LR.analyze(db, content, teams)                         # ყოველთვის ახალი შემოწმება ჩაწერის წინ
    data = LR.load_decisions(db)
    answers, review_sha = {}, None
    if review_content is not None:
        review_sha = hashlib.sha256(review_content).hexdigest()
        if review_sha != expected_review_sha:
            raise PlanError("გადასამოწმებელი ფაილი შეიცვალა — ატვირთეთ თავიდან.")
        answers, errors = LB.read(review_content, result)
        if errors:
            raise PlanError(f"გადასამოწმებელ ფაილში {len(errors)} შეცდომაა: " + "; ".join(errors[:5]))
        data = LB.with_answers(data, answers)
    if scenario == "C":
        data = scenario_c(result, data)
    elif scenario is not None:
        raise PlanError("უცნობი სცენარი.")
    review_notes = LB.notes_by_row(answers)
    pl = plan(result, data, defer_unresolved=defer_unresolved)
    known_codes = set(db.scalars(select(DefectCode.code)))
    now = dt.datetime.now()
    ppl = People(db)
    # 🔐 T-043 (QA P1): საერთო საკეტი (cad_guard, key 420042 / BEGIN IMMEDIATE) — კოდით საბოლოო შემოწმებამდე, commit-მდე.
    #    კოდი, რომელიც პლატფორმაში უკვე არის (ნებისმიერი kind / state, სხვა ოქმითაც), ან ამ ფაილში უკვე შემოვიდა —
    #    ისტორიულიდან აღარ იქმნება; გამოტოვებული ჩანდება ანგარიშში. არსებული ჩანაწერი არ იცვლება.
    G.begin_locked(db, "legacy_write")
    by_code = G.existing_by_code(db, [(c["current"].get("cad") or "") for c in pl["creates"]])
    batch_codes, skipped_cad = set(), []
    try:
        run = ImportRun(at=now, kind=KIND, item_count=0, report={},
                        source={"sha256": sha, "filename": filename, "teams": list(teams), "review_sha256": review_sha,
                                "scenario": scenario, "phase1": defer_unresolved,
                                "decisions_sha": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()})
        db.add(run)
        db.flush()
        created = 0
        for c in pl["creates"]:
            cur = c["current"]
            cad = (cur.get("cad") or "").strip()
            nc = G.norm_code(cad)
            if nc in by_code or nc in batch_codes:
                protos = {x.protocol_number for x in by_code.get(nc, [])}
                why = ("ამ ფაილში ეს კოდი სხვა ოქმით უკვე შემოვიდა" if nc not in by_code else
                       "საკადასტრო კოდი პლატფორმაში უკვე არსებობს (იგივე ოქმი, სხვა ჩაწერით)" if cur["proto"] in protos
                       else "საკადასტრო კოდი პლატფორმაში უკვე არსებობს სხვა ოქმით")
                skipped_cad.append({"cadcode": cad, "protocol": cur["proto"], "reason": why,
                                    "rows": [f"{x['_sheet']}:{x['_row']}" for x in c["rows"]]})
                continue
            batch_codes.add(nc)
            item, codes, added, r = _build(db, c, run.id, ppl, now, review_notes)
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
            mark = D.LEGACY_TYPE_TO_MARK.get((r.get("type") or "").strip().lower())
            if mark:                                   # V/W (TYPE/anot) → QC მენეჯერის შეფასება (ძველი წესი; შეზღუდული)
                db.add(QcReview(item_id=item.id, marks=[mark], comment=(r.get("anot") or "").strip() or None,
                                source=SRC, at=added or now))
            for h in c["history"]:
                hd = L.parse_dt(h.get("added"))
                db.add(QcEvent(item_id=item.id, at=hd or now, approx=True, action="legacy_history",
                               comment=(h.get("kcomment") or "").strip() or None,
                               data={"import_run": run.id, "row": f"{h['_sheet']}:{h['_row']}", "date_unknown": hd is None,
                                     "status": (h.get("status") or "").strip(), "jstatus": (h.get("jstatus") or "").strip(),
                                     "fixed": L.parse_bool(h.get("fixed")),
                                     "returned": bool((h.get("returned") or "").strip()),
                                     # 🔐 ისტორიის ხაზი სრულად — QC კომენტარი, კოდები, თარიღები, ყველა სვეტი
                                     "raw": h.get("_raw") or [],
                                     "review": review_notes.get((h["_sheet"], h["_row"])) or None}))
            if c["opts"].get("excel_note") == "note_to_history":
                for m in r.get("_marks") or []:                     # Excel-ის შენიშვნა — სრული ტექსტი ისტორიაში
                    if m.get("note"):
                        db.add(QcEvent(item_id=item.id, at=added or now, approx=True, action="legacy_history",
                                       comment=m["note"],
                                       data={"import_run": run.id, "row": f"{r['_sheet']}:{r['_row']}",
                                             "date_unknown": True, "excel_note": m["col"], "header": m["header"]}))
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
                      "deferred": len(pl["deferred"]), "phase1": defer_unresolved, "records": result["records"],
                      "skipped_cadcode": len(skipped_cad), "skipped_cadcode_rows": skipped_cad}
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
           for (data,) in db.execute(select(QcEvent.data).where(QcEvent.item_id == it.id)
                                     .execution_options(include_hidden=True))):      # T-072: დამალულიც „შეხებაა“
        why.append("ახალი მოვლენა ისტორიაში")
    rv = db.get(QcReview, it.id)
    if rv is not None and (rv.source != SRC or rv.reviewer_id is not None):   # იმპორტისას შექმნილი შეფასება სამუშაო არ არის
        why.append("შეფასება")
    for model, label in ((Attachment, "ფაილი"), (VerdictRequest, "სტატუსის მოთხოვნა"),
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
            for model in (Presence, QcItemCode, ItemPerson, QcEvent, QcReview):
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
