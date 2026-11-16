# -*- coding: utf-8 -*-
"""ისტორიული Excel-ის **გადასამოწმებელი წიგნი** — გაურკვეველი ჩანაწერები ხელით შესავსებად (2026-11-16).

  build(result, data)    → .xlsx: უსტატუსო · ორაზროვანი დუბლიკატები · სხვა საკითხები; თითო ხაზზე წყაროს
                           ზუსტი Sheet Name, Row Number, **ყველა** ორიგინალი სვეტი (უცვლელად) და ხელით შესავსები ველები.
  read(content, result)  → (პასუხები, შეცდომები): ყოველი პასუხი მოწმდება — გასაღები, წყაროს ხაზის ანაბეჭდი
                           (Excel შეიცვალა → შეცდომა), დაშვებული მნიშვნელობა და **პასუხისმგებელი როლი** (უნდა
                           ემთხვეოდეს ეტაპს, რომელიც საბოლოო სტატუსითა და ხაზის სხვა სვეტებით გამოდის — derive_state).
  with_answers(data, a)  → გადაწყვეტილებები + პასუხები (მეხსიერებაში; ტექსტი `settings`-ში არ იწერება).

🔐 ორიგინალი არ იცვლება, არ იშლება და არ ერთიანდება: წიგნი ცალკე ფაილია, პასუხი მხოლოდ გადაწყვეტილებაა.
   ცარიელი პასუხი = „გადასაწყვეტია“ (იმპორტს ბლოკავს). საერთო წესი ამ კატეგორიებზე არ მოქმედებს (MANUAL_ONLY).
🔐 ფაილი შეიცავს რეალურ მონაცემს — ინახება მხოლოდ ადამიანის კომპიუტერში; რეპოში / ლოგში არ იწერება.
"""
import io

import openpyxl
import openpyxl.utils
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .. import domain as D
from . import legacy_import as L
from . import legacy_review as LR

S_STATUS, S_DUP, S_OTHER, S_LISTS, S_HELP = "უსტატუსო", "დუბლიკატები", "სხვა საკითხები", "სიები", "ინსტრუქცია"
# ფერები/შენიშვნები აქ მხოლოდ ის ხვდება, რაც საერთო წესით ვერ წყდება (mark_other) — დანარჩენი წესით (დასადასტურებელი)
# exists_differs — Production-ში უკვე არსებული ოქმი, Excel-ში სხვა მონაცემით: არსებული **არასოდეს** იცვლება, აქ წყდება
# „გამოტოვება“ / „ცალკე ისტორიის შენიშვნა“ (კონფლიქტი ხელით გადასამოწმებელ სიაში).
OTHER_CATS = ("bad_key", "field_status_unknown", "date_missing", "open_without_date", "also_in_sporadic",
              "codes_freetext", "comment_deleted", "mark_other", "exists_differs")

STATUS_CHOICES = {"დადებითი": "status_positive", "უარყოფითი": "status_negative",
                  "რეკომენდაცია": "status_recommendation", "გასავლელი (QC შეფასების გარეშე)": "as_pending",
                  "გასწორდეს Excel-ში": "fix_in_excel", "არ გადმოვიდეს": "exclude"}
DUP_CHOICES = {"მიმდინარე მდგომარეობა": "current_row", "ისტორია": "history_row", "არ გადმოვიდეს": "exclude"}
NOBODY = "არავინ — დასრულებულია"
ROLE_CHOICES = {"QC ოპერატორი": D.QC_OPERATOR, "ამზომველი": D.SURVEYOR, "საველე მენეჯერი": D.FIELD_MANAGER,
                "QC მენეჯერი": D.QC_MANAGER, NOBODY: None}
ROLE_TEXT = {v: k for k, v in ROLE_CHOICES.items()}
# ეტაპი → ვისი სამუშაოა (სამუშაო რიგები, workflow.py)
STATE_ROLE = {D.PENDING: D.QC_OPERATOR, D.AWAITING_QC: D.QC_OPERATOR, D.AWAITING_FIELD: D.SURVEYOR,
              D.AWAITING_MANAGER: D.FIELD_MANAGER, D.RETURNED_TO_MANAGER: D.FIELD_MANAGER,
              D.AWAITING_QCM: D.QC_MANAGER, D.CLOSED: None}
NO_ROLE_OPTS = {"exclude", "fix_in_excel", "history_row"}

ID_COLS = ["გასაღები", "ანაბეჭდი", "Sheet Name", "Row Number"]
MANUAL = {S_STATUS: ["საბოლოო სტატუსი", "პასუხისმგებელი როლი", "საჭირო მოქმედება", "განმარტება"],
          S_DUP: ["ჩანაწერის როლი", "პასუხისმგებელი როლი", "საჭირო მოქმედება", "განმარტება"],
          S_OTHER: ["გადაწყვეტა", "საჭირო მოქმედება", "განმარტება"]}
INFO = {S_STATUS: ["ეტაპი Excel-ის მიხედვით"],
        S_DUP: ["ჯგუფი", "ჯგუფის სხვა ხაზები", "ეტაპი Excel-ის მიხედვით"],
        S_OTHER: ["კატეგორია", "დეტალი"]}
YELLOW = PatternFill("solid", fgColor="FFFFF2CC")
GREY = PatternFill("solid", fgColor="FFE7E6E6")


def fingerprint(r) -> str:
    """წყაროს ხაზის ანაბეჭდი — ყველა არაცარიელი უჯრა; ხაზი შეიცვალა → პასუხი აღარ ერგება."""
    return LR._sig(r["_sheet"], r["_row"], *("%s=%s" % (c, v) for c, _h, v in r.get("_raw", [])))


def _stage(r, status=None) -> str:
    rr = dict(r)
    if status is not None:
        rr["status"] = status
    return L.derive_state(rr)[0]


def _recs_by_row(result) -> dict:
    return {(r["_sheet"], r["_row"]): r for r in result["recs"]}


def _orig_columns(recs) -> list:
    """ორიგინალი სვეტები (სათაური + ასო) — პირველი გამოჩენის რიგით, ყველა ფურცლიდან."""
    seen, out = set(), []
    for r in recs:
        for col, head, _v in r.get("_raw", []):
            k = (head or col)
            if k not in seen:
                seen.add(k)
                out.append(k)
    return out


def build(result, data) -> bytes:
    by_row = _recs_by_row(result)
    per = {S_STATUS: [], S_DUP: [], S_OTHER: []}
    for iss in result["issues"]:
        sheet = S_STATUS if iss["cat"] == "status_unknown" else S_DUP if iss["cat"] == "dup_in_file" else \
            S_OTHER if iss["cat"] in OTHER_CATS else None
        if sheet:
            per[sheet].append((iss, by_row[(iss["sheet"], iss["row"])]))
    wb = openpyxl.Workbook()
    help_ = wb.active
    help_.title = S_HELP
    for line in (
            "ისტორიული QC Excel — გადასამოწმებელი ჩანაწერები. ორიგინალი ფაილი არ შეცვლილა.",
            "შეავსეთ მხოლოდ ყვითელი სვეტები. ნაცრისფერი და ორიგინალი სვეტები არ შეცვალოთ; ხაზები არ წაშალოთ, არ დაალაგოთ ხელახლა სხვა ფაილში.",
            "„საბოლოო სტატუსი“ / „ჩანაწერის როლი“ / „გადაწყვეტა“ — სიიდან. ცარიელი = ჯერ გადასაწყვეტია (იმპორტი დაიბლოკება).",
            "„პასუხისმგებელი როლი“ — ვისთან უნდა გაგრძელდეს მუშაობა. უნდა ემთხვეოდეს ეტაპს, რომელიც საბოლოო სტატუსითა და ხაზის სხვა სვეტებით გამოდის; თუ არ ემთხვევა, ჯერ გაასწორეთ ახალი Excel.",
            "„ისტორია“ — ხაზი ოქმის ისტორიაში ჩაიწერება სრულად (ყველა სვეტი); ზუსტად ერთი ხაზი უნდა იყოს „მიმდინარე მდგომარეობა“.",
            "„გასწორდეს Excel-ში“ — იმპორტს ბლოკავს, სანამ ახალ Excel-ში არ გასწორდება.",
            "ანაბეჭდი იცავს: თუ ახალ Excel-ში ეს ხაზი შეიცვალა, პასუხი აღარ ერგება და ხელახლა უნდა გადაწყდეს."):
        help_.append([line])
    help_.column_dimensions["A"].width = 160
    lists = wb.create_sheet(S_LISTS)
    other_opts = []
    for c in OTHER_CATS:
        for o in LR.CATS[c][1]:
            if LR.OPT[o][0] not in other_opts:
                other_opts.append(LR.OPT[o][0])
    cols = {"A": ("საბოლოო სტატუსი", list(STATUS_CHOICES)), "B": ("ჩანაწერის როლი", list(DUP_CHOICES)),
            "C": ("პასუხისმგებელი როლი", list(ROLE_CHOICES)), "D": ("გადაწყვეტა", other_opts)}
    for col, (title, values) in cols.items():
        lists[f"{col}1"] = title
        for i, v in enumerate(values, 2):
            lists[f"{col}{i}"] = v
    lists.sheet_state = "hidden"
    ref = {k: f"'{S_LISTS}'!${c}$2:${c}${len(v) + 1}" for c, (k, v) in cols.items()}

    groups = {}
    for name, rows in per.items():
        ws = wb.create_sheet(name)
        orig = _orig_columns([r for _i, r in rows])
        head = ID_COLS + MANUAL[name] + INFO[name] + orig
        ws.append(head)
        for i, h in enumerate(head, 1):
            cell = ws.cell(row=1, column=i)
            cell.font = Font(bold=True)
            cell.fill = YELLOW if h in MANUAL[name] else GREY if i <= len(ID_COLS) + len(MANUAL[name]) + len(INFO[name]) else PatternFill()
        ws.freeze_panes = openpyxl.utils.get_column_letter(len(ID_COLS) + 1) + "2"   # სტრიქონით — უჯრას არ ქმნის
        rows.sort(key=lambda x: (x[0]["proto"], x[0]["cad"], x[0]["sheet"], x[0]["row"]) if name == S_DUP
                  else (x[0]["sheet"], x[0]["row"], x[0]["cat"]))
        for iss, r in rows:
            opt, _src = LR.resolve(iss, data)
            values = {c: "" for c in head}
            values.update({"გასაღები": iss["key"], "ანაბეჭდი": fingerprint(r), "Sheet Name": iss["sheet"],
                           "Row Number": iss["row"]})
            if name == S_STATUS:
                values["საბოლოო სტატუსი"] = next((k for k, v in STATUS_CHOICES.items() if v == opt), "")
                values["ეტაპი Excel-ის მიხედვით"] = "სტატუსის გარეშე — გამოითვლება საბოლოო სტატუსით"
            elif name == S_DUP:
                g = groups.setdefault((iss["proto"], iss["cad"]), len(groups) + 1)
                values["ჯგუფი"] = g
                values["ჯგუფის სხვა ხაზები"] = iss["detail"]
                values["ჩანაწერის როლი"] = next((k for k, v in DUP_CHOICES.items() if v == opt), "")
                values["ეტაპი Excel-ის მიხედვით"] = D.STATE_LABELS.get(_stage(r), _stage(r))
            else:
                values["კატეგორია"] = LR.CATS[iss["cat"]][0]
                values["დეტალი"] = iss["detail"]
                values["გადაწყვეტა"] = LR.OPT[opt][0] if opt else ""
            for _col, h, v in r.get("_raw", []):
                values[h or _col] = v
            ws.append([values[c] for c in head])
        n = ws.max_row
        for h, key in (("საბოლოო სტატუსი", "საბოლოო სტატუსი"), ("ჩანაწერის როლი", "ჩანაწერის როლი"),
                       ("პასუხისმგებელი როლი", "პასუხისმგებელი როლი"), ("გადაწყვეტა", "გადაწყვეტა")):
            if h in head and n > 1:
                letter = openpyxl.utils.get_column_letter(head.index(h) + 1)
                dv = DataValidation(type="list", formula1="=" + ref[key], allow_blank=True)
                dv.error, dv.errorTitle = "აირჩიეთ სიიდან", "არასწორი მნიშვნელობა"
                ws.add_data_validation(dv)
                dv.add(f"{letter}2:{letter}{n}")
        for i in range(1, len(head) + 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 18 if i > 4 else 14
    wb.move_sheet(S_LISTS, offset=len(wb.sheetnames))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def read(content: bytes, result) -> tuple[dict, list]:
    """შევსებული წიგნი → ({issue_key: {o, role, action, note, sheet, row}}, [შეცდომა, …])."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise ValueError("გადასამოწმებელი ფაილი ვერ წაიკითხა (.xlsx).") from e
    issues = {i["key"]: i for i in result["issues"]}
    by_row = _recs_by_row(result)
    answers, errors, status_of = {}, [], {}
    allowed_other = {c: {LR.OPT[o][0]: o for o in LR.CATS[c][1]} for c in OTHER_CATS}
    try:
        for name in (S_STATUS, S_DUP, S_OTHER):                      # სტატუსი პირველია — დუბლიკატის ეტაპს სჭირდება
            if name not in wb.sheetnames:
                continue
            rows = wb[name].iter_rows(values_only=True)
            head = [_cell(h) for h in next(rows, ())]
            if not all(h in head for h in ID_COLS + MANUAL[name]):
                raise ValueError(f"ფურცელს „{name}“ სათაურები შეცვლილია.")
            ix = {h: head.index(h) for h in ID_COLS + MANUAL[name]}
            for vals in rows:
                g = lambda h: _cell(vals[ix[h]]) if ix[h] < len(vals) else ""
                key = g("გასაღები")
                if not key:
                    continue
                where = f"{name}: {g('Sheet Name')}:{g('Row Number')}"
                iss = issues.get(key)
                manual = [g(h) for h in MANUAL[name]]
                if not any(manual):
                    continue                                           # ჯერ გადასაწყვეტია
                if iss is None:
                    errors.append(f"{where} — ეს ჩანაწერი ახალ Dry Run-ში აღარ არის (ხაზი შეიცვალა ან წაიშალა).")
                    continue
                r = by_row[(iss["sheet"], iss["row"])]
                if (g("Sheet Name"), g("Row Number")) != (iss["sheet"], str(iss["row"])) or g("ანაბეჭდი") != fingerprint(r):
                    errors.append(f"{where} — წყაროს ხაზი შეიცვალა; გადაწყვიტეთ ახალი წიგნით.")
                    continue
                a = {"sheet": iss["sheet"], "row": iss["row"], "action": g("საჭირო მოქმედება"),
                     "note": g("განმარტება"), "role": None}
                if name == S_OTHER:
                    o = allowed_other.get(iss["cat"], {}).get(g("გადაწყვეტა"))
                    if o is None:
                        errors.append(f"{where} — „გადაწყვეტა“ ამ კატეგორიისთვის დაშვებული არ არის.")
                        continue
                    a["o"] = o
                    answers[key] = a
                    continue
                choice = g("საბოლოო სტატუსი") if name == S_STATUS else g("ჩანაწერის როლი")
                o = (STATUS_CHOICES if name == S_STATUS else DUP_CHOICES).get(choice)
                if o is None:
                    errors.append(f"{where} — „{MANUAL[name][0]}“ ცარიელია ან სიიდან არ არის.")
                    continue
                a["o"] = o
                if o not in NO_ROLE_OPTS:
                    role_txt = g("პასუხისმგებელი როლი")
                    if role_txt not in ROLE_CHOICES:
                        errors.append(f"{where} — „პასუხისმგებელი როლი“ ცარიელია ან სიიდან არ არის.")
                        continue
                    if name == S_STATUS:
                        status = LR.STATUS_FROM_OPT.get(o, "")          # as_pending → სტატუსის გარეშე
                        status_of[(iss["sheet"], iss["row"])] = status
                    else:
                        status = status_of.get((iss["sheet"], iss["row"]))
                    stage = _stage(r, status)
                    want = STATE_ROLE.get(stage)
                    if ROLE_CHOICES[role_txt] != want:
                        errors.append(f"{where} — როლი „{role_txt}“ არ ემთხვევა ეტაპს „{D.STATE_LABELS.get(stage, stage)}“"
                                      f" (ელოდება: {ROLE_TEXT.get(want, NOBODY)}).")
                        continue
                    a["role"] = ROLE_CHOICES[role_txt]
                answers[key] = a
    finally:
        wb.close()
    return answers, errors


def with_answers(data, answers) -> dict:
    """წიგნის პასუხები → ჩანაწერის გადაწყვეტილებები (მეხსიერებაში). შენახულ გადაწყვეტილებას ჩაანაცვლებს."""
    out = {"decisions": dict(data["decisions"]), "rules": dict(data["rules"])}
    for k, a in answers.items():
        out["decisions"][k] = {"o": a["o"], "by": "review_book"}
    return out


def notes_by_row(answers) -> dict:
    """(ფურცელი, სტრიქონი) → [{role, action, note}] — ოქმის ისტორიაში შესანახად (ტექსტი მხოლოდ ოქმზე)."""
    out = {}
    for a in answers.values():
        if a.get("action") or a.get("note") or a.get("role"):
            out.setdefault((a["sheet"], a["row"]), []).append(
                {"role": a.get("role"), "action": a.get("action") or None, "note": a.get("note") or None,
                 "decision": a["o"]})
    return out
