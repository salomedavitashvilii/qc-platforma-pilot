# -*- coding: utf-8 -*-
"""
T-065: მონაცემთა ლექსიკონის (docs/DB-DICTIONARY.md) გენერატორი — app/models.py-დან (SQLAlchemy metadata + კლასის
docstring + სვეტის კომენტარები) და app/domain.py-ის სიებიდან (სტატუსები, ვერდიქტები, როლები …). მონაცემს არ კითხულობს.

    python -I scripts\\db_dictionary.py              # docs/DB-DICTIONARY.md-ს თავიდან წერს
    python -I scripts\\db_dictionary.py --check      # მხოლოდ ამოწმებს, განახლებულია თუ არა (ტესტი / CI)

PII ნიშანი — სვეტის სახელით (წესები ქვემოთ: PII_RULES); ავტორიტეტული ტიპები / შეზღუდვები / ინდექსები —
Production-ის კატალოგი (information_schema / pg_catalog; IT — it_readonly მომხმარებლით).
"""
import ast
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
OUT = REPO / "docs" / "DB-DICTIONARY.md"

# (ნიშანი, სვეტის სახელის რეგულარული გამოსახულება) — პირველი დამთხვევა იმარჯვებს
PII_RULES = (
    ("🔐 PII — პირადი ნომერი", r"(^|_)(personal_id|pid|pid_hash|pids?)$"),
    ("🔐 PII — ელფოსტა", r"(^|_)(email|to_email|from_email)$"),
    ("🔐 PII — ტელეფონი", r"(^|_)phone"),
    ("🔐 PII — სახელი", r"(^|_)(full_name|name|first_name|last_name|surveyor_name|creator_name|file_surveyor|"
                        r"protocol_creator_name|raw_name|alias|display_name|signature)$"),
    ("🔑 საიდუმლო", r"(^|_)(token|secret|code_hash|token_hash|password|session_id|key_hash)$"),
    ("⚠ შესაძლო PII — თავისუფალი ტექსტი", r"(comment|note|text|body|html|explanation|reason|message|answer|"
                                           r"description|quote|subject)"),
    ("⚠ შესაძლო PII — JSON", r"^(data|detail|meta|prefs|payload|raw|sporadic_meta|result|extra|context)$"),
    ("ქონების იდენტიფიკატორი", r"(cadcode|cad_code|protocol_number|protocol)$"),
)


# ცხრილის აღწერა, სადაც მოდელს docstring არ აქვს
TABLE_NOTES = {
    "users": "მომხმარებლები (QC, ველი, ადმინი, კოორდინატორი); შესვლა, როლები — user_roles.",
    "user_roles": "მომხმარებლის როლები (ერთ მომხმარებელს შეიძლება რამდენიმე ჰქონდეს).",
    "qc_items": "**მთავარი ცხრილი** — ერთი ოქმის ხარისხის კონტროლის შემთხვევა: ვერდიქტი, მდგომარეობა, ველის პასუხი, "
                "QC მენეჯრის გადაწყვეტილება, დროები. ისტორია — qc_events.",
    "qc_item_codes": "ოქმზე მინიჭებული ხარვეზის კოდები (defect_codes).",
    "attachments": "ოქმზე მიმაგრებული ფაილები (ფაილი დისკზე, აქ — მეტამონაცემი).",
    "audit_log": "აუდიტის ჟურნალი — ადმინისტრაციული და მგრძნობიარე მოქმედებები (ვინ / რა / როდის).",
    "defect_codes": "ხარვეზის კოდების კატალოგი (ჯგუფი, სიმძიმე, დასახელება).",
    "missions": "მისიების (სამუშაო მიმართულებების) ცნობარი.",
    "settings": "სისტემის პარამეტრები (გასაღები → JSON მნიშვნელობა).",
    "distribution_runs": "ოქმების განაწილების გაშვებები (ვინ / როდის / რამდენი).",
    "dist_operator_state": "განაწილების აუზი: ოპერატორის მიმდინარე მდგომარეობა.",
    "dist_pool_missions": "განაწილების აუზი: მისიების შეზღუდვები.",
    "dist_pool_rules": "განაწილების აუზი: წესები.",
    "dist_pool_uploads": "განაწილების აუზი: ატვირთული ფაილები.",
    "import_runs": "იმპორტის გაშვებები (წყარო, შედეგი, რაოდენობები).",
    "preqc_checks": "Pre-QC შემოწმება (ავტომატური წინასწარი შემოწმება ოქმზე).",
    "preqc_findings": "Pre-QC შემოწმების ცალკეული მიგნებები.",
    "source_protocol_numbers": "წყაროს ოქმის ნომრები (T-058 — კოდის ყველა ოქმი).",
}
# სვეტის აღწერა, სადაც მოდელს კომენტარი არ აქვს: (ცხრილი, სვეტი) ან ("*", სვეტი)
COLUMN_NOTES = {
    ("*", "id"): "უნიკალური იდენტიფიკატორი",
    ("*", "created_at"): "შექმნის დრო (სერვერის საათი; Render — UTC)",
    ("*", "updated_at"): "ბოლო ცვლილების დრო",
    ("*", "at"): "მოვლენის დრო",
    ("*", "version"): "ოპტიმისტური ბლოკირება: ყოველ ცვლილებაზე +1 (UPDATE … WHERE version = …)",
    ("*", "active"): "აქტიურია (0 / 1)",
    ("*", "is_demo"): "დემო / სინთეტიკური ჩანაწერი (0 / 1)",
    ("users", "full_name"): "სახელი და გვარი",
    ("user_roles", "role"): "როლი — იხ. „როლი“ ქვემოთ",
    ("qc_items", "protocol_number"): "ოქმის ნომერი",
    ("qc_items", "cadcode"): "საკადასტრო კოდი",
    ("qc_items", "kind"): "სისტემური / სპორადული — იხ. „სახეობა“",
    ("qc_items", "state"): "მდგომარეობა — იხ. „ოქმის მდგომარეობა“",
    ("qc_items", "field_response"): "ველის პასუხი — იხ. „ველის პასუხი“",
    ("qc_items", "close_reason"): "დახურვის მიზეზი — იხ. ქვემოთ",
    ("qc_items", "qcm_decision"): "QC მენეჯრის გადაწყვეტილება დავაზე — იხ. ქვემოთ",
    ("qc_items", "operator_id"): "QC ოპერატორი, რომელზეც ოქმია",
    ("qc_items", "qc_comment"): "QC-ის კომენტარი (ველს უჩანს)",
    ("qc_items", "field_comment"): "ველის კომენტარი",
    ("qc_items", "returned_comment"): "ბოლო დაბრუნების შენიშვნა ველისთვის",
    ("qc_items", "is_legacy"): "ძველი (Excel) ცხრილიდან გადმოტანილი",
    ("qc_events", "action"): "მოვლენის სახე — იხ. „ისტორიის მოვლენა“",
    ("qc_events", "comment"): "მოვლენის ტექსტი (QC-ის შიდა მოვლენები ველს არ უჩანს)",
    ("qc_events", "data"): "მოვლენის დეტალები (JSON)",
    ("qc_events", "from_state"): "მდგომარეობა მოვლენამდე",
    ("qc_events", "to_state"): "მდგომარეობა მოვლენის შემდეგ",
    # ზოგადი სახელები (ყველა ცხრილში)
    ("*", "kind"): "სახე / ტიპი (ცხრილის კონტექსტში)",
    ("*", "source"): "წყარო (საიდან შეიქმნა: manual / import / …)",
    ("*", "name"): "დასახელება ან სახელი",
    ("*", "status"): "სტატუსი (ცხრილის კონტექსტში)",
    ("*", "reason"): "მიზეზი (თავისუფალი ტექსტი)",
    ("*", "item_count"): "ოქმების რაოდენობა",
    ("*", "cadcode"): "საკადასტრო კოდი",
    ("*", "protocol_number"): "ოქმის ნომერი",
    ("*", "zone"): "ზონა (კოდის სეგმენტი)",
    ("*", "sector"): "სექტორი (კოდის სეგმენტი)",
    ("*", "block_key"): "ბლოკი — საკადასტრო კოდი ბოლო სეგმენტის გარეშე",
    ("*", "cad_key"): "საკადასტრო კოდის ნორმალიზებული გასაღები",
    ("*", "params"): "პარამეტრები (JSON)",
    ("*", "note"): "შენიშვნა (თავისუფალი ტექსტი)",
    ("*", "comment"): "კომენტარი (თავისუფალი ტექსტი)",
    ("*", "text"): "ტექსტი",
    ("*", "code"): "კოდი",
    ("*", "value"): "მნიშვნელობა",
    ("*", "valid_from"): "მოქმედების დასაწყისი",
    ("*", "valid_to"): "მოქმედების დასასრული (NULL — მიმდინარე)",
    ("*", "summary"): "შეჯამება (JSON / ტექსტი)",
    ("*", "snapshot"): "მდგომარეობის ასლი (JSON)",
    ("*", "revoked"): "გაუქმებულია (0 / 1)",
    ("*", "position"): "რიგითობა",
    ("*", "personal_id"): "პირადი ნომერი",
    ("*", "name_key"): "სახელის შესადარებელი (ნორმალიზებული) გასაღები",
    ("*", "label"): "წარწერა",
    ("*", "ip"): "IP მისამართი",
    ("*", "user_agent"): "ბრაუზერის იდენტიფიკატორი",
    ("*", "idempotency_key"): "განმეორებითი მოთხოვნის დაცვის გასაღები",
    ("*", "filename"): "ფაილის სახელი",
    ("*", "stored_name"): "დისკზე შენახული ფაილის სახელი",
    ("*", "size"): "ზომა (ბაიტი)",
    ("*", "digest"): "შიგთავსის ჰეში",
    ("*", "decision_comment"): "გადაწყვეტილების კომენტარი",
    ("*", "title"): "სათაური",
    ("*", "subject"): "წერილის თემა",
    ("*", "to_email"): "ადრესატის ელფოსტა",
    ("*", "token"): "ტოკენი (საიდუმლო)",
    ("*", "state"): "მდგომარეობა",
    ("*", "sort"): "დალაგების რიგი",
    ("*", "score"): "ქულა",
    ("*", "section"): "განყოფილება",
}


def column_note(table, col, fk) -> str:
    v = COLUMN_NOTES.get((table, col)) or COLUMN_NOTES.get(("*", col))
    if v:
        return v
    if fk:
        return f"მიმართვა → `{fk}`"
    if col.endswith("_at"):
        return "დრო"
    return ""


def pii_flag(table, col, typ) -> str:
    for label, rx in PII_RULES:
        if re.search(rx, col):
            if "JSON" in label and "JSON" not in typ.upper():
                continue
            return label
    return ""


def model_comments(src: str) -> tuple[dict, dict]:
    """({ცხრილი: docstring}, {(ცხრილი, სვეტი): კომენტარი}) — კლასის docstring და სვეტის წინა / ბოლო `# …`."""
    tree, lines = ast.parse(src), src.splitlines()
    tdoc, cdoc = {}, {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        table = None
        for st in node.body:
            if isinstance(st, ast.Assign) and any(getattr(t, "id", "") == "__tablename__" for t in st.targets):
                table = getattr(st.value, "value", None)
        if not table:
            continue
        doc = ast.get_docstring(node)
        if doc:
            tdoc[table] = " ".join(doc.split())
        for st in node.body:
            if not (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name)):
                continue
            if "mapped_column" not in ast.get_source_segment(src, st.value or st):
                continue
            notes, k = [], st.lineno - 2
            while k >= 0 and lines[k].strip().startswith("#"):
                notes.insert(0, lines[k].strip().lstrip("#").strip())
                k -= 1
            tail = lines[st.end_lineno - 1]
            m = re.search(r"\)\s*#\s*(.+)$", tail)
            if m:
                notes.append(m.group(1).strip())
            if notes:
                cdoc[(table, st.target.id)] = " ".join(notes)
    return tdoc, cdoc


def enums_md() -> list[str]:
    from app import domain as D
    out = ["## მნიშვნელობების სიები (enum)", "",
           "ბაზაში ინახება **გასაღები** (მარცხნივ); ინტერფეისის წარწერა — მარჯვნივ.", ""]
    for title, col, labels in (
            ("როლი", "user_roles.role", D.ROLE_LABELS),
            ("ოქმის მდგომარეობა", "qc_items.state", D.STATE_LABELS),
            ("ვერდიქტი (QC სტატუსი)", "qc_items.verdict / original_verdict", D.VERDICT_LABELS),
            ("ველის პასუხი", "qc_items.field_response", D.RESPONSE_LABELS),
            ("დახურვის მიზეზი", "qc_items.close_reason", D.CLOSE_REASON_LABELS),
            ("QC მენეჯრის გადაწყვეტილება", "qc_items.qcm_decision", D.QCM_DECISION_LABELS),
            ("სახეობა", "qc_items.kind", D.KIND_LABELS),
            ("QC მენეჯრის შეფასება", "qc_reviews.marks (JSON სია)", D.MARK_LABELS),
            ("ისტორიის მოვლენა", "qc_events.action", D.EVENT_LABELS)):
        out += [f"### {title} — `{col}`", "", "| გასაღები | მნიშვნელობა |", "|---|---|"]
        out += [f"| `{k}` | {v} |" for k, v in labels.items()]
        out.append("")
    return out


def build() -> str:
    from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text
    from app.models import Base
    tdoc, cdoc = model_comments((REPO / "app" / "models.py").read_text(encoding="utf-8"))

    def typ(c):
        t = c.type
        if isinstance(t, Boolean):
            return "boolean"
        if isinstance(t, DateTime):
            return "timestamp"
        if isinstance(t, JSON):
            return "JSON"
        if isinstance(t, String) and not isinstance(t, Text) and t.length:
            return f"varchar({t.length})"
        if isinstance(t, (Text, String)):
            return "text"
        if isinstance(t, Integer):
            return "integer"
        return t.__class__.__name__.lower()

    md = ["# მონაცემთა ლექსიკონი — QC პლატფორმა", "",
          "> გენერირებულია `scripts/db_dictionary.py`-ით `app/models.py`-დან (ხელით არ რედაქტირდება — შეცვალეთ მოდელის",
          "> კომენტარი და გაუშვით სკრიპტი). ზუსტი ტიპები, შეზღუდვები და ინდექსები (perf ინდექსების ჩათვლით) — Production-ის",
          "> კატალოგში (`information_schema`, `pg_catalog`; IT — `it_readonly` მომხმარებლით). ბაზა: PostgreSQL 16, schema `public`.",
          "> დრო (`timestamp`) — ზონის გარეშე, აპლიკაცია წერს სერვერის საათით (Render — UTC). JSON სვეტები — PostgreSQL `json`.",
          "", "**ნიშნები:** 🔐 PII — პირადი მონაცემი (პირადი ნომერი, სახელი, ელფოსტა, ტელეფონი); ⚠ შესაძლო PII — "
          "თავისუფალი ტექსტი / JSON, სადაც პირადი მონაცემი შეიძლება ეწეროს; 🔑 საიდუმლო — ტოკენი / ჰეში (გადატანა არ "
          "სჭირდება ან ხელახლა გაიცემა); ქონების იდენტიფიკატორი — საკადასტრო კოდი / ოქმის ნომერი.",
          "", f"ცხრილები: **{len(Base.metadata.tables)}**.", "", "## სარჩევი", ""]
    names = sorted(Base.metadata.tables)
    md += [f"- [{n}](#{n.replace('_', '-')})" for n in names] + [""]
    for n in names:
        t = Base.metadata.tables[n]
        md += [f"## {n}", "", tdoc.get(n) or TABLE_NOTES.get(n, "—"), ""]
        pk = [c.name for c in t.primary_key.columns]
        fks = sorted(f"`{fk.parent.name}` → `{fk.column.table.name}.{fk.column.name}`" for fk in t.foreign_keys)
        md.append(f"**PK:** {', '.join(f'`{x}`' for x in pk) or '—'}" + (f" · **FK:** {'; '.join(fks)}" if fks else ""))
        md += ["", "| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |", "|---|---|---|---|---|"]
        for c in t.columns:
            ty = typ(c)
            fk = next((f"{x.column.table.name}.{x.column.name}" for x in c.foreign_keys), None)
            desc = (cdoc.get((n, c.name)) or column_note(n, c.name, fk)).replace("|", "\\|")
            md.append(f"| `{c.name}` | {ty} | {'კი' if c.nullable else 'არა'} | {desc} | {pii_flag(n, c.name, ty)} |")
        md.append("")
    md += enums_md()
    return "\n".join(md).rstrip() + "\n"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    text = build()
    if "--check" in sys.argv:
        cur = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        sys.exit(0 if cur == text else "docs/DB-DICTIONARY.md მოძველებულია — გაუშვით scripts/db_dictionary.py")
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{OUT.relative_to(REPO)}: {text.count(chr(10))} ხაზი")
