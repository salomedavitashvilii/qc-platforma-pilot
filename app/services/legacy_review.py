# -*- coding: utf-8 -*-
"""ისტორიული ხარვეზების (ძველი კონტროლის ცხრილის Excel) **წინასწარი შემოწმება** — Dry Run და გადაწყვეტილებები.

🔐 ეს მოდული ოქმებს არ წერს (ჩაწერა — `legacy_write`, `IMPORT_ENABLED=False`-ით ბლოკირებული).
   ბაზაში იწერება მხოლოდ ადმინის გადაწყვეტილებები — `settings["legacy_review"]` (პრობლემის გასაღები → არჩევანი).
   რეალური იმპორტი ცალკე ეტაპია და ცალკე ნებართვას საჭიროებს (`IMPORT_ENABLED = False`).
🔐 ფაილი ინახება მხოლოდ მეხსიერებაში (30 წთ); გადაწყვეტილებაში არ იწერება სახელი ან კომენტარი —
   მხოლოდ ფურცელი, სტრიქონი, ოქმი, საკადასტრო კოდი და კატეგორია (ანაბეჭდით).
⚠️ ძველი `legacy_import.import_control()` აქ არ გამოიყენება (ის legacy ჩანაწერებს შლის). ვიყენებთ მხოლოდ მის
   წმინდა ფუნქციებს: `row_to_rec`, `derive_state`, `parse_dt` — შეთანხმებული წესები (ARCHITECTURE.md).
"""
import os
import datetime as dt
import hashlib
import io
import re
import secrets
import time
import zipfile
from collections import Counter, defaultdict
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from .. import domain as D
from ..models import DefectCode, QcItem, Setting, User, UserRole
from . import legacy_import as L
from .codes import parse_codes
from .people import clean_name, name_key, split_names
from .seed import People

# 🔐 რეალური ჩაწერა ჩაირთვება მხოლოდ CLI-ის ერთჯერად გარემოში (QCP_LEGACY_IMPORT_ENABLED=1, სალომეს თანხმობით);
#    სერვერზე / Admin-ის გვერდზე ეს ცვლადი არ დგება → იქ ჩაწერა ისევ ბლოკირებულია.
IMPORT_ENABLED = os.environ.get("QCP_LEGACY_IMPORT_ENABLED") == "1"
SETTING_KEY = "legacy_review"
SPORADIC_TAB = L.SPORADIC_TAB
SIGNATURE = ("ოქმის N", "CADCODE", "QC სპეციალისტი", "დამატების თარიღი", "შემოწმების სტატუსი")
MAX_MB = 40
PREVIEW_TTL = 30 * 60
# „დაზუსტება“ არც ძველ Excel-შია, არც ახლა გამოიყენება (სალომე, 2026-11-16) — ახალი workflow არ იქმნება;
# თუ ახალ Excel-ში მაინც შეგვხვდა, უსტატუსოსავით ხელით წყდება.
KNOWN_STATUS = set(D.VERDICT_FROM_SHEET) - {"დაზუსტება"}
KNOWN_FIELD = set(D.RESPONSE_FROM_SHEET)
WHITE = {"FFFFFFFF", "00000000", None}
_PREVIEWS: dict[str, dict] = {}

# ── პრობლემის კატეგორიები და გადაწყვეტის ვარიანტები ────────────────────────
# blocks=True — ეს არჩევანი იმპორტს მაინც ბლოკავს (საჭიროა Excel-ის ან მომხმარებლის გასწორება / წესის შეთანხმება).
OPT = {
    "fix_in_excel": ("გასწორდეს Excel-ში და აიტვირთოს თავიდან", True),
    "register_user_first": ("ჯერ დარეგისტრირდეს მომხმარებელი, მერე — ხელახალი შემოწმება", True),
    "reassign_by_rule": ("გადანაწილდეს მოქმედ QC ოპერატორებზე (წესი შესათანხმებელია)", True),
    "exclude": ("არ გადმოვიდეს", False),
    "as_pending": ("გადმოვიდეს QC შეფასების გარეშე („გასავლელი“)", False),
    # უსტატუსო — საბოლოო სტატუსი ხელით (მხოლოდ ჩანაწერზე, გადასამოწმებელი Excel-იდან; legacy_book)
    "status_positive": ("საბოლოო სტატუსი: დადებითი", False),
    "status_negative": ("საბოლოო სტატუსი: უარყოფითი", False),
    "status_recommendation": ("საბოლოო სტატუსი: რეკომენდაცია", False),
    "ignore_field_status": ("საველე სტატუსი არ გადმოვიდეს (ნედლად შეინახოს)", False),
    "keep_unknown": ("შემოწმების თარიღი დარჩეს უცნობი (Q/S სინქრონის დრო თარიღად არ გამოიყენება)", False),
    "sent_at_import_time": ("ველზე გაგზავნის თარიღად ჩაიწეროს იმპორტის დრო, „მიახლოებით“ ნიშნით", False),
    "merge_identical": ("ერთი ოქმი; ყველა სტრიქონის კვალი წყაროს ინფორმაციაში", False),
    "merge_progression": ("ერთი ოქმი ბოლო მდგომარეობით; წინა სტრიქონები ისტორიაში (თარიღის გარეშე)", False),
    "current_row": ("ეს სტრიქონი — ოქმის მიმდინარე მდგომარეობა", False),
    "history_row": ("ეს სტრიქონი — ისტორიის ჩანაწერი", False),
    "keep_sporadic": ("დარჩეს სპორადულის ჩანაწერი", False),
    "keep_team_sheet": ("დარჩეს მენეჯერის ფურცლის ჩანაწერი", False),
    "skip_existing": ("არსებული ოქმი არ შეიცვალოს, Excel-ის ხაზი გამოტოვდეს", False),
    "add_history_note": ("არსებული ოქმი არ შეიცვალოს, Excel-ის ინფორმაცია დაემატოს ისტორიაში", False),
    "keep_name_only": ("შეინახოს მხოლოდ სახელი (მომხმარებელს არ მიება — მის სიაში არ გამოჩნდება)", False),
    "keep_without_surveyor": ("გადმოვიდეს ამზომველის გარეშე", False),
    "keep_name_in_history": ("ოპერატორის სახელი შეინახოს მხოლოდ ისტორიაში", False),
    "keep_original_operator": ("დარჩეს თავდაპირველ ოპერატორზე", False),
    "keep_as_text": ("კოდი შეინახოს ტექსტად (კოდების სიაში არ დაემატება)", False),
    "record_as_deleted": ("ისტორიაში ჩაიწეროს: „მენეჯერმა კომენტარი წაშალა“", False),
    "keep_mark": ("ფერი შეინახოს ოქმზე ორიგინალის ნაწილად; სამუშაოს მდგომარეობას არ ცვლის", False),
    "note_to_history": ("შენიშვნის სრული ტექსტი ჩაიწეროს ოქმის ისტორიაში", False),
    "ignore": ("არ გაითვალისწინოს", False),
}
CATS = {
    "bad_key": ("ოქმის ნომერი ან საკადასტრო კოდი არასწორია / ცარიელია", ("fix_in_excel", "exclude")),
    "status_unknown": ("შემოწმების სტატუსი ცარიელია ან უცნობია",
                       ("status_positive", "status_negative", "status_recommendation", "as_pending", "fix_in_excel",
                        "exclude")),
    "field_status_unknown": ("საველე სტატუსი უცნობია", ("ignore_field_status", "fix_in_excel", "exclude")),
    "date_missing": ("შემოწმების თარიღი ცარიელია ან ვერ წაიკითხა", ("keep_unknown", "fix_in_excel")),
    "open_without_date": ("დაუსრულებელი ოქმი უცნობი თარიღით — ველზე გაგზავნის თარიღის გარეშე ამზომველს არ გამოუჩნდება",
                          ("sent_at_import_time", "fix_in_excel", "exclude")),
    "dup_identical": ("ერთი ოქმი ფაილში რამდენჯერმე — სტრიქონები სრულიად იდენტურია", ("merge_identical",)),
    "dup_progression": ("ერთი ოქმი მეზობელ სტრიქონებში — განსხვავდება მხოლოდ საველე პასუხი და ეტაპი თანმიმდევრულია",
                        ("merge_progression",)),
    "dup_in_file": ("ერთი ოქმი ფაილში რამდენჯერმე — გაურკვეველი ან წინააღმდეგობრივი (ხელით)",
                    ("current_row", "history_row", "exclude")),
    "also_in_sporadic": ("ოქმი მენეჯერის ფურცელშიც და სპორადულშიც არის", ("keep_sporadic", "keep_team_sheet")),
    "exists_same": ("ოქმი პლატფორმაში უკვე არის; Excel ახალს არაფერს ამატებს", ("skip_existing", "add_history_note")),
    "exists_differs": ("ოქმი პლატფორმაში უკვე არის; Excel-ში განსხვავებული სტატუსი / კოდი / კომენტარია",
                       ("skip_existing", "add_history_note", "fix_in_excel")),
    "surveyor_unmatched": ("ამზომველი პლატფორმის მომხმარებლებში ვერ მოიძებნა",
                           ("register_user_first", "keep_name_only", "exclude")),
    "surveyor_ambiguous": ("ამზომველის სახელი რამდენიმე მომხმარებელს ემთხვევა", ("register_user_first", "keep_name_only")),
    "no_surveyor": ("ამზომველი მითითებული არ არის", ("keep_without_surveyor", "fix_in_excel", "exclude")),
    "manager_unmatched": ("საველე მენეჯერი ვერ მოიძებნა (ან არ აქვს საველე მენეჯერის აქტიური როლი)",
                          ("register_user_first", "exclude")),
    # ოქმი რჩება იმ ოპერატორთან, ვის ფურცელზეც იყო (სალომე, 2026-11-16: ყველა ძველი ოპერატორი მუშაობს;
    # გადანაწილება არ ხდება). ოპერატორი ჯერ უნდა იყოს რეგისტრირებული აქტიური QC ოპერატორი.
    "open_needs_operator": ("დაუსრულებელი ოქმი — ფურცლის ოპერატორი პლატფორმის აქტიური QC ოპერატორი ჯერ არ არის",
                            ("register_user_first", "exclude")),
    "open_operator_active": ("(აღარ გამოიყენება) დაუსრულებელი ოქმი — ოპერატორი აქტიურია",
                             ("keep_original_operator",)),
    "hist_operator_unmatched": ("დასრულებული ოქმი — ოპერატორი მომხმარებლებში ვერ მოიძებნა",
                                ("keep_name_in_history", "exclude")),
    "codes_unknown": ("ხარვეზის კოდი პლატფორმის კოდების სიაში არ არის", ("keep_as_text", "fix_in_excel", "exclude")),
    "codes_freetext": ("ხარვეზის კოდის სვეტში ტექსტია და არა კოდი", ("keep_as_text", "fix_in_excel")),
    "comment_deleted": ("უკუკავშირის თარიღის ნაცვლად წერია „წაიშალა“", ("record_as_deleted", "ignore")),
    # ფერები და შენიშვნები (ძველი Excel-ის შესწავლა, 2026-11-16). ფერი / შენიშვნა **ყოველთვის** ინახება ოქმზე
    # (legacy_extra.marks); კატეგორია მხოლოდ იმას წყვეტს, ცვლის თუ არა ის რამეს. წესი — სალომეს დადასტურებით.
    "mark_repeat": ("CADCODE წითლად — განმეორებული საკადასტრო კოდის / ოქმის ნიშანი (დუბლიკატს ცალკე ვამოწმებთ)",
                    ("keep_mark", "fix_in_excel")),
    "mark_surveyor": ("ამზომველის უჯრა ვარდისფრად — სავარაუდოდ, რომელი ამზომველის ხარვეზია (დასადასტურებელი)",
                      ("keep_mark", "fix_in_excel")),
    "mark_band": ("მთელი ხაზი ღია ნაცრისფრად (F6F8F9) — ვიზუალური მონიშვნა", ("keep_mark", "fix_in_excel")),
    "mark_green": ("მენეჯერის კომენტარი მწვანედ — დასრულებული / მიღებული პასუხის ნიშანი", ("keep_mark", "fix_in_excel")),
    "mark_other": ("სხვა ფერი — მნიშვნელობა გაურკვეველია (ხელით)", ("keep_mark", "fix_in_excel")),
    "excel_note": ("უჯრას Excel-ის შენიშვნა აქვს (ხშირად წინა ტექსტი)", ("note_to_history", "fix_in_excel")),
}
MARK_KINDS = ("mark_repeat", "mark_surveyor", "mark_band", "mark_green", "mark_other", "excel_note")
GREENS = {"FF00FF00", "FFB6D7A8", "FF00B050", "FFD9EAD3", "FF34A853"}


def mark_kinds(marks) -> dict:
    """{კატეგორია: [სვეტი, …]} — ფერის ტიპი რეალური Excel-ის შესწავლით (ფერი + სვეტი)."""
    out = {}
    for m in marks or ():
        h, rgb = m.get("header") or "", m.get("rgb")
        if m.get("note") is not None:
            out.setdefault("excel_note", []).append(m["col"])
        if not rgb:
            continue
        kind = ("mark_repeat" if rgb == "FFFF0000" and h == "CADCODE" else
                "mark_surveyor" if rgb == "FFF8D7DA" and h.startswith("ამგეგმავი") else
                "mark_band" if rgb == "FFF6F8F9" else
                "mark_green" if rgb in GREENS and h == "საველე მენეჯერის კომენტარი" else "mark_other")
        out.setdefault(kind, [])
        if m["col"] not in out[kind]:
            out[kind].append(m["col"])
    return out
# 🔐 მხოლოდ ჩანაწერ-ჩანაწერ (სალომე, 2026-11-16): უსტატუსო და ორაზროვანი დუბლიკატი საერთო წესით არ წყდება —
#    თითოეული ხელით, გადასამოწმებელ Excel-ში (legacy_book) ან ადმინის გვერდზე ცალკე.
MANUAL_ONLY = frozenset({"status_unknown", "dup_in_file"})
STATUS_FROM_OPT = {"status_positive": "დადებითი", "status_negative": "უარყოფითი",
                   "status_recommendation": "რეკომენდაცია"}


def _norm_val(v):
    """xlsx-ის მნიშვნელობა → ტექსტი, რომელსაც legacy წესები კითხულობენ (მიკროწამების გარეშე)."""
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    s = str(v).strip()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})\.\d+", s)
    return m.group(1) if m else s


def _sheet_notes(content: bytes) -> dict:
    """{ფურცლის სახელი: {უჯრა: ტექსტი}} — Excel-ის შენიშვნები (read_only რეჟიმი მათ ვერ კითხულობს)."""
    out = {}
    try:
        z = zipfile.ZipFile(io.BytesIO(content))
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
              "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
              "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        for s in wb.find("m:sheets", ns):
            target = rels.get(s.get(f"{{{ns['r']}}}id"), "")
            path = "xl/" + target.lstrip("/").removeprefix("xl/")
            rel_path = path.replace("worksheets/", "worksheets/_rels/") + ".rels"
            if rel_path not in z.namelist():
                continue
            for r in ET.fromstring(z.read(rel_path)):
                if r.get("Type", "").endswith("/comments"):
                    cpath = "xl/" + r.get("Target").replace("../", "")
                    out[s.get("name")] = {
                        c.get("ref"): "".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t")).strip()
                        for c in ET.fromstring(z.read(cpath)).iter(f"{{{ns['m']}}}comment")}
    except (KeyError, zipfile.BadZipFile, ET.ParseError):
        pass
    return out


def open_workbook(content: bytes):
    if not content:
        raise ValueError("ფაილი ცარიელია.")
    try:
        return openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — ნებისმიერი დაზიანებული ფაილი → გასაგები შეცდომა
        raise ValueError("ფაილი ვერ წაიკითხა — საჭიროა .xlsx (Google Sheets → ჩამოტვირთვა → Excel).") from e


def team_sheets(content: bytes) -> list[str]:
    """ფურცლები, რომლებსაც მენეჯერის ფურცლის სათაურები აქვს (სპორადულის გარდა)."""
    wb = open_workbook(content)
    try:
        out = []
        for ws in wb.worksheets:
            head = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
            if tuple(str(h or "").strip() for h in head[:len(SIGNATURE)]) == SIGNATURE and ws.title != SPORADIC_TAB:
                out.append(ws.title)
        return out
    finally:
        wb.close()


OPERATOR_SHEET_SHARE = 0.9          # ≥90% ხაზში „QC სპეციალისტი“ = ფურცლის სახელი → ფურცელი ოპერატორისაა


def sheet_layout(ws) -> str:
    """"operator" — ფურცლის სახელი QC ოპერატორია, გუნდი (საველე მენეჯერი) „მენეჯერი“ სვეტშია (ძველი
    `legacy_import`-ის წესი: ოპერატორი = qc ან ფურცელი, მენეჯერი = manager); "manager" — ფურცელი მენეჯერის გუნდია."""
    rows = ws.iter_rows(values_only=True)
    header = [str(h or "").strip() for h in next(rows, ())]
    if "QC სპეციალისტი" not in header:
        return "manager"
    qi, title, same = header.index("QC სპეციალისტი"), name_key(ws.title), 0
    filled = 0
    for vals in rows:
        v = name_key(clean_name(vals[qi])) if qi < len(vals) and vals[qi] not in (None, "") else ""
        if v:
            filled += 1
            same += v == title
    return "operator" if filled and same >= OPERATOR_SHEET_SHARE * filled else "manager"


def _read(content: bytes, teams: list[str]) -> list[dict]:
    wb = open_workbook(content)
    notes = _sheet_notes(content)
    recs = []
    try:
        selected = [n for n in teams if n in wb.sheetnames]
        layout = {n: sheet_layout(wb[n]) for n in selected}
        # სპორადულის ხაზი არჩეულ ფურცელს ეკუთვნის: მენეჯერის ფურცელს — „მენეჯერი“ სვეტით, ოპერატორისას — „QC სპეციალისტით“
        by_manager = {n for n in selected if layout[n] == "manager"}
        by_operator = {name_key(n) for n in selected if layout[n] == "operator"}
        names = selected + ([SPORADIC_TAB] if SPORADIC_TAB in wb.sheetnames else [])
        for name in names:
            ws = wb[name]
            rows = ws.iter_rows()
            head = next(rows, ())
            header = [str(c.value or "").strip() for c in head]
            if tuple(header[:len(SIGNATURE)]) != SIGNATURE:
                raise ValueError(f"ფურცელს „{name}“ ძველი ცხრილის სათაურები არ აქვს.")
            sheet_notes = notes.get(name, {})
            uniq, seen_h = [], Counter()                 # განმეორებული სათაური („სინქრონის დრო“ ×2) → „… (2)“
            for h in header:
                seen_h[h] += 1
                uniq.append(h if not h or seen_h[h] == 1 else f"{h} ({seen_h[h]})")
            for cells in rows:
                vals = [_norm_val(c.value) for c in cells]
                if not any(vals[:2]):
                    continue
                r = L.row_to_rec(header, vals)
                # სრული ორიგინალი ხაზი (სვეტი, სათაური, მნიშვნელობა) — ცარიელი უჯრების გარეშე; არაფერი იკარგება
                r["_raw"] = [[get_column_letter(i + 1), uniq[i] if i < len(uniq) else "", v]
                             for i, v in enumerate(vals) if v != ""]
                if "codes" not in r and r["extra"].get("col8"):          # H სვეტს სათაური არ აქვს
                    r["codes"] = r["extra"].pop("col8")
                row_no = next(c.row for c in cells if getattr(c, "row", None))
                r["_sheet"], r["_row"] = name, row_no
                if name == SPORADIC_TAB:
                    r["_team"] = clean_name(r.get("manager"))
                    if r["_team"] not in by_manager and name_key(clean_name(r.get("qc"))) not in by_operator:
                        continue
                else:
                    r["_team"] = clean_name(r.get("manager")) if layout[name] == "operator" else name
                # QC ოპერატორი — ვის ფურცელზეც იყო ოქმი (ოპერატორის ფურცელი); სპორადული / მენეჯერის ფურცელი — „QC სპეციალისტი“
                r["_op"] = name if name != SPORADIC_TAB and layout[name] == "operator" else clean_name(r.get("qc"))
                marks = []                                   # 🔐 ყველა ფერი და შენიშვნა ინახება ოქმზე (legacy_extra.marks)
                for i, c in enumerate(cells):
                    fill = getattr(c, "fill", None)
                    rgb = fill.fgColor.rgb if fill is not None and fill.fill_type == "solid" and fill.fgColor.type == "rgb" else None
                    note = sheet_notes.get(getattr(c, "coordinate", None))
                    if rgb not in WHITE or note is not None:
                        marks.append({"col": get_column_letter(i + 1), "header": uniq[i] if i < len(uniq) else "",
                                      "rgb": rgb if rgb not in WHITE else None, "note": note})
                r["_marks"] = marks
                recs.append(r)
    finally:
        wb.close()
    return recs


_RESP = ("jstatus", "fixed", "kcomment", "returned", "ldate")
_STAGE = {D.PENDING: 0, D.AWAITING_FIELD: 1, D.AWAITING_QC: 2, D.AWAITING_QCM: 2, D.AWAITING_MANAGER: 2,
          D.RETURNED_TO_MANAGER: 3, D.CLOSED: 4}


def _v(r, k):
    return str(r.get(k) or "").strip()


def dup_kind(group) -> str:
    """identical | progression | manual — შეთანხმებული წესი (2026-11-09). სინქრონის დრო თარიღად არ ითვლება."""
    fields = ("status", "codes", "comment", "qc", "p1", "p2", "added") + _RESP + ("qtime", "stime", "manager")
    if all(len({_v(r, f) for r in group}) == 1 for f in fields):
        return "identical"
    rows = sorted(group, key=lambda r: r["_row"])
    if any(len({_v(r, f) for r in rows}) > 1 for f in ("status", "codes", "comment", "qc", "p1", "p2", "added")):
        return "manual"
    if len({r["_sheet"] for r in rows}) > 1 or rows[-1]["_row"] - rows[0]["_row"] >= len(rows):
        return "manual"                                            # არამეზობელი — შეიძლება ახალი ციკლი იყოს
    if all(len({_v(r, f) for r in rows}) == 1 for f in _RESP):
        return "manual"                                            # მხოლოდ სინქრონის დრო ან მენეჯერი განსხვავდება — შეუთანხმებელია
    stages = [_STAGE.get(L.derive_state(r)[0], 0) for r in rows]
    if any(a > b for a, b in zip(stages, stages[1:])):
        return "manual"
    for a, b in zip(rows, rows[1:]):                               # შევსებული ველი შემდეგ სტრიქონში არ უნდა „დაიკარგოს“
        for f in _RESP:
            if _v(a, f) and _v(a, f) not in ("False",) and _v(b, f) != _v(a, f):
                return "manual"
    return "progression"


def _sig(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def analyze(db, content: bytes, teams: list[str]) -> dict:
    """Dry Run: ბაზაში არაფერი იწერება. აბრუნებს შეჯამებას და პრობლემების სიას."""
    if not teams:
        raise ValueError("აირჩიეთ მინიმუმ ერთი გუნდის ფურცელი.")
    recs = _read(content, teams)
    ppl = People(db)
    owners = defaultdict(set)
    for uid, key in db.execute(select(User.id, User.name_key)):
        owners[key].add(uid)
    ambiguous = {k for k, ids in owners.items() if k and len(ids) > 1}
    active_ops = {u for (u,) in db.execute(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                                                .where(UserRole.role == D.QC_OPERATOR, User.active.is_(True)))}
    active_mgrs = {u for (u,) in db.execute(select(UserRole.user_id).join(User, User.id == UserRole.user_id)
                                                 .where(UserRole.role == D.FIELD_MANAGER, User.active.is_(True)))}
    known_codes = set(db.scalars(select(DefectCode.code)))
    keys = {(r.get("proto", ""), (r.get("cad") or "").strip()) for r in recs}
    existing = {}
    klist = list(keys)
    for i in range(0, len(klist), 400):
        protos = {k[0] for k in klist[i:i + 400]}
        for it in db.scalars(select(QcItem).where(QcItem.protocol_number.in_(protos))):
            existing[(it.protocol_number, it.cadcode)] = it
    by_key = defaultdict(list)
    for r in recs:
        by_key[(r.get("proto", ""), (r.get("cad") or "").strip())].append(r)

    issues, rows_out = [], []
    teams_cnt, states_cnt = Counter(), Counter()
    for r in recs:
        proto, cad = r.get("proto", ""), (r.get("cad") or "").strip()
        state, _reason, verdict = L.derive_state(r)
        status = (r.get("status") or "").strip()
        jstatus = (r.get("jstatus") or "").strip()
        surveyors = split_names(r.get("p1")) + split_names(r.get("p2"))
        op_name = r.get("_op") or clean_name(r.get("qc"))
        found = []

        def add(cat, detail=""):
            found.append((cat, detail))

        if not re.fullmatch(r"\d{4,9}", proto) or not cad or len(cad) > 64:
            add("bad_key")
        if status not in KNOWN_STATUS:
            add("status_unknown", status or "ცარიელი")
        if jstatus and jstatus not in KNOWN_FIELD:
            add("field_status_unknown", jstatus)
        added = (r.get("added") or "").strip()
        if verdict and not L.parse_dt(added):
            add("date_missing", "ცარიელი" if not added else "ფორმატი ვერ წაიკითხა")
        if state != D.CLOSED and not L.parse_dt(added):
            add("open_without_date")
        group = by_key[(proto, cad)]
        if len(group) > 1:
            where = ", ".join(f"{g['_sheet']}:{g['_row']}" for g in group if g is not r)
            if {g["_sheet"] for g in group} >= {SPORADIC_TAB} and len({g["_sheet"] for g in group}) > 1:
                add("also_in_sporadic", where)
            else:
                add("dup_" + {"identical": "identical", "progression": "progression",
                              "manual": "in_file"}[dup_kind(group)], where)
        ex = existing.get((proto, cad))
        if ex is not None:
            ex_codes = sorted(c.code for c in ex.codes)
            same = (ex.verdict == verdict and ex_codes == sorted(parse_codes(r.get("codes")))
                    and (ex.qc_comment or "").strip() == (r.get("comment") or "").strip())
            add("exists_same" if same else "exists_differs",
                f"პლატფორმაში: {D.STATE_LABELS.get(ex.state, ex.state)}")
        if not surveyors:
            add("no_surveyor")
        for nm in surveyors:
            k = name_key(nm)
            if k in ambiguous:
                add("surveyor_ambiguous", nm)
            elif ppl.get(nm) is None:
                add("surveyor_unmatched", nm)
        mgr = ppl.get(r["_team"]) if r["_team"] else None
        if mgr is None or mgr.id not in active_mgrs:
            add("manager_unmatched", r["_team"] or "ცარიელი")
        op = ppl.get(op_name) if op_name else None
        if state != D.CLOSED:                         # აქტიური → თავისთავად მასთან რჩება (გადანაწილება არ არის)
            if op is None or op.id not in active_ops:
                add("open_needs_operator", op_name or "ცარიელი")
        elif op_name and op is None:
            add("hist_operator_unmatched", op_name)
        raw_codes = (r.get("codes") or "").strip()
        codes = parse_codes(raw_codes)
        if raw_codes and not codes:
            add("codes_freetext")
        unknown = [c for c in codes if c not in known_codes]
        if unknown:
            add("codes_unknown", ", ".join(unknown))
        if "წაიშალ" in (r.get("ldate") or ""):
            add("comment_deleted")
        for kind, cols in mark_kinds(r["_marks"]).items():
            add(kind, ", ".join(cols))

        teams_cnt[r["_team"]] += 1
        states_cnt[state] += 1
        r["_issues"] = found
        row = {"sheet": r["_sheet"], "row": r["_row"], "proto": proto, "cad": cad, "team": r["_team"],
               "surveyor": ", ".join(surveyors), "state": state, "verdict": verdict, "issues": []}
        for cat, detail in found:
            key = _sig(r["_sheet"], r["_row"], proto, cad, cat, detail)
            issues.append({"key": key, "cat": cat, "detail": detail, "sheet": r["_sheet"], "row": r["_row"],
                           "proto": proto, "cad": cad, "team": r["_team"], "surveyor": row["surveyor"]})
            row["issues"].append(cat)
        rows_out.append(row)

    return {"records": len(recs), "rows": rows_out, "issues": issues, "recs": recs, "groups": dict(by_key),
            "teams": dict(teams_cnt), "states": dict(states_cnt),
            "existing": sum(1 for row in rows_out if {"exists_same", "exists_differs"} & set(row["issues"])),
            "clean": sum(1 for row in rows_out if not row["issues"]),
            "closed": states_cnt.get(D.CLOSED, 0), "open": len(recs) - states_cnt.get(D.CLOSED, 0)}


# ── გადაწყვეტილებები (settings["legacy_review"]) ───────────────────────────
def load_decisions(db) -> dict:
    s = db.get(Setting, SETTING_KEY)
    v = s.value if s is not None and isinstance(s.value, dict) else {}
    return {"decisions": dict(v.get("decisions") or {}), "rules": dict(v.get("rules") or {})}


def _save(db, data):
    s = db.get(Setting, SETTING_KEY)
    if s is None:
        db.add(Setting(key=SETTING_KEY, value=data))
    else:
        s.value = data
    db.commit()


def decide(db, user, keys, option, issues_by_key) -> int:
    data = load_decisions(db)
    n = 0
    for k in keys:
        iss = issues_by_key.get(k)
        if iss is None or option not in CATS[iss["cat"]][1]:
            continue
        data["decisions"][k] = {"o": option, "by": user.id, "at": dt.datetime.now().isoformat(timespec="seconds")}
        n += 1
    _save(db, data)
    return n


def set_rule(db, user, cat, option) -> None:
    if cat not in CATS or option not in CATS[cat][1]:
        raise ValueError("უცნობი კატეგორია ან ვარიანტი.")
    if cat in MANUAL_ONLY:
        raise ValueError("ეს კატეგორია საერთო წესით არ წყდება — თითოეული ჩანაწერი ხელით.")
    data = load_decisions(db)
    data["rules"][cat] = {"o": option, "by": user.id, "at": dt.datetime.now().isoformat(timespec="seconds")}
    _save(db, data)


def clear(db, keys=(), cat=None) -> None:
    data = load_decisions(db)
    for k in keys:
        data["decisions"].pop(k, None)
    if cat:
        data["rules"].pop(cat, None)
    _save(db, data)


def resolve(issue, data):
    """(option | None, source) — ინდივიდუალური გადაწყვეტილება ჯობნის საერთო წესს."""
    d = data["decisions"].get(issue["key"])
    if d:
        return d["o"], "ჩანაწერზე"
    r = data["rules"].get(issue["cat"])
    if r and issue["cat"] not in MANUAL_ONLY:           # ადრე შენახული საერთო წესიც აქ არ მოქმედებს
        return r["o"], "საერთო წესით"
    return None, ""


def review(result, data) -> dict:
    """კატეგორიების შეჯამება და იმპორტის მზადყოფნა (ყოველი პრობლემა გადაწყვეტილი და არაბლოკირებადი)."""
    cats = {c: {"total": 0, "pending": 0, "decided": 0, "blocking": 0} for c in CATS}
    for iss in result["issues"]:
        opt, src = resolve(iss, data)
        iss["decision"], iss["source"] = opt, src
        c = cats[iss["cat"]]
        c["total"] += 1
        if opt is None:
            c["pending"] += 1
        else:
            c["decided"] += 1
            if OPT[opt][1]:
                c["blocking"] += 1
    pending = sum(c["pending"] for c in cats.values())
    blocking = sum(c["blocking"] for c in cats.values())
    return {"cats": {k: v for k, v in cats.items() if v["total"]}, "pending": pending, "blocking": blocking,
            "ready": pending == 0 and blocking == 0}


# ── მეხსიერებაში შენახული ფაილი (30 წთ) ─────────────────────────────────
def _prune():
    now = time.time()
    for t in [t for t, p in _PREVIEWS.items() if p["exp"] < now]:
        _PREVIEWS.pop(t, None)


def store(content: bytes, filename: str, user) -> str:
    _prune()
    token = secrets.token_urlsafe(16)
    _PREVIEWS[token] = {"content": content, "filename": filename, "user_id": user.id, "exp": time.time() + PREVIEW_TTL,
                        "sha": hashlib.sha256(content).hexdigest(), "teams": None, "result": None}
    return token


def get(token, user):
    _prune()
    pv = _PREVIEWS.get(token or "")
    if pv is None or pv["user_id"] != user.id:
        return None
    return pv


def export_xlsx(result, data) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "პრობლემები"
    ws.append(["ფურცელი", "სტრიქონი", "ოქმი", "საკადასტრო კოდი", "გუნდი", "ამზომველი", "კატეგორია", "დეტალი",
               "ვარიანტები", "გადაწყვეტილება", "მდგომარეობა"])
    for iss in result["issues"]:
        opt, src = resolve(iss, data)
        ws.append([iss["sheet"], iss["row"], iss["proto"], iss["cad"], iss["team"], iss["surveyor"],
                   CATS[iss["cat"]][0], iss["detail"], " | ".join(OPT[o][0] for o in CATS[iss["cat"]][1]),
                   OPT[opt][0] if opt else "", ("დადასტურებულია (" + src + ")") if opt else "გადასაწყვეტია"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def run_import(*a, **k):
    """🔐 ჩაწერა — `legacy_write.run_import` (IMPORT_ENABLED=False-ით ბლოკირებული)."""
    from .legacy_write import run_import as _run
    return _run(*a, **k)
