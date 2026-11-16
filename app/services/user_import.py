"""მომხმარებლების ერთჯერადი იმპორტი Excel-იდან (საველე გუნდები: „სახელი გვარი" · „მეილი" · [„როლი"]).

🔐 პრინციპები
  • ნაგულისხმევად **dry-run** — ბაზაში არაფერი იწერება. ჩაწერა მხოლოდ `apply()`-ით, ერთ ტრანზაქციაში; ნებისმიერი
    შეცდომა → rollback. განმეორებით გაშვება უსაფრთხოა: უკვე არსებული ელფოსტა ახალს აღარ ქმნის.
  • შედარება — ელფოსტით, ზუსტად ისე, როგორც Google login (`strip().lower()`, მხოლოდ აქტიური მომხმარებელი შედის).
  • **არსებულ მომხმარებელს არაფერი ეცვლება** (როლი, სახელი, აქტიურობა, გუნდი). ერთადერთი გამონაკლისი — ცალსახად
    ჩართული `attach_email`: ელფოსტის მიბმა იმავე სახელის **ერთადერთ** მომხმარებელზე, რომელსაც ელფოსტა საერთოდ არ აქვს.
  • ელფოსტა და სახელი გამოტანაში მხოლოდ **შენიღბულია** (`mask_email`, `mask_name`); აუდიტში — მხოლოდ id და როლი.
  • შეტყობინება არავის ეგზავნება — მომხმარებელი მხოლოდ ბაზაში ჩნდება; პირველი შესვლა — მისი Google ანგარიშით.

როლი: ფაილის ის ხაზი, რომლის „როლი" = „მენეჯერი" **და** სახელი ფაილის სახელს ემთხვევა → საველე მენეჯერი;
დანარჩენი → ამზომველი. ორი ნიშნის შეუსაბამობა, ან ფაილში ≠ 1 მენეჯერი → შეცდომა (ჩაწერა არ ხდება)."""
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import func, select

from .. import config
from .. import domain as D
from ..models import AuditLog, User, UserRole
from .people import clean_name, name_key

SOURCE = "xlsx_import"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
MANAGER_WORDS = ("მენეჯერი", "საველე მენეჯერი")
NAME_HEADERS, EMAIL_HEADERS, ROLE_HEADERS = ("სახელ",), ("მეილ", "ელფოსტ", "ელ.ფოსტ", "email", "e-mail", "mail"), ("როლ",)


def normalize_email(value) -> str:
    """The same rule as the Google login (`strip().lower()`), plus Unicode NFKC and removal of inner whitespace."""
    s = unicodedata.normalize("NFKC", "" if value is None else str(value))
    return "".join(s.split()).lower()


def mask_email(email: str) -> str:
    local, _, domain = (email or "").partition("@")
    return (local[:1] + "•••" if local else "•••") + ("@" + domain if domain else "")


def mask_name(name: str) -> str:
    return " ".join(w[:1] + "." for w in (name or "").split()) or "—"


@dataclass
class Row:
    file: str              # file number in the run ("#1"), never the path
    line: int              # spreadsheet row
    name: str
    email: str
    role: str | None = None

    @property
    def ref(self):
        return f"{self.file}:{self.line}"


@dataclass
class Plan:
    rows: list[Row] = field(default_factory=list)
    create: list[Row] = field(default_factory=list)
    existing: list[tuple[Row, int, str]] = field(default_factory=list)       # (row, user id, note)
    attach: list[tuple[Row, int]] = field(default_factory=list)              # email → existing name-only user
    conflicts: list[tuple[Row, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors


def _header_index(header, words):
    for i, cell in enumerate(header):
        text = str(cell or "").strip().lower()
        if text and any(w in text for w in words):
            return i
    return None


def read_files(paths) -> tuple[list[Row], list[str]]:
    """Rows of all files + structural errors. Values are kept in memory only."""
    rows, errors = [], []
    for n, path in enumerate(paths, 1):
        tag = f"#{n}"
        try:
            ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
        except Exception as exc:                                             # noqa: BLE001 — reported, not raised
            errors.append(f"ფაილი {tag}: ვერ წავიკითხე ({type(exc).__name__})")
            continue
        it = ws.iter_rows(values_only=True)
        header = next(it, None) or ()
        ni, ei, ri = _header_index(header, NAME_HEADERS), _header_index(header, EMAIL_HEADERS), _header_index(header, ROLE_HEADERS)
        if ni is None or ei is None:
            errors.append(f"ფაილი {tag}: სათაურში „სახელი გვარი“ ან „მეილი“ ვერ მოიძებნა")
            continue
        ri = 2 if ri is None else ri          # an untitled third column = role (read-only rows may end before it)
        stem_key = name_key(Path(path).stem)
        file_rows, managers = [], []
        for line, values in enumerate(it, 2):
            if not any(v not in (None, "") for v in values):
                continue
            cell = lambda i: values[i] if i is not None and i < len(values) else None   # noqa: E731
            row = Row(tag, line, clean_name(cell(ni)), normalize_email(cell(ei)))
            role_cell = str(cell(ri) or "").strip()
            if not row.name:
                errors.append(f"{row.ref}: სახელი ცარიელია")
            if not EMAIL_RE.fullmatch(row.email):
                errors.append(f"{row.ref}: ელფოსტა არასწორია")
            is_manager_cell = role_cell in MANAGER_WORDS
            is_manager_name = name_key(row.name) == stem_key
            if is_manager_cell != is_manager_name:
                errors.append(f"{row.ref}: „მენეჯერის“ ნიშანი და ფაილის სახელი ერთმანეთს არ ემთხვევა")
            if is_manager_cell and is_manager_name:
                managers.append(row)
            row.role = D.FIELD_MANAGER if (is_manager_cell and is_manager_name) else D.SURVEYOR
            file_rows.append(row)
        if len(managers) != 1:
            errors.append(f"ფაილი {tag}: მოსალოდნელია ზუსტად 1 საველე მენეჯერი, ნაპოვნია {len(managers)}")
        rows += file_rows
    seen_e, seen_n = {}, {}
    for r in rows:
        if r.email in seen_e:
            errors.append(f"{r.ref}: ელფოსტა მეორდება ({seen_e[r.email]})")
        seen_e.setdefault(r.email, r.ref)
        k = name_key(r.name)
        if k in seen_n:
            errors.append(f"{r.ref}: სახელი მეორდება ({seen_n[k]})")
        seen_n.setdefault(k, r.ref)
    return rows, errors


def plan(db, paths, attach_email=False) -> Plan:
    """Compare the files with the database — read-only."""
    p = Plan()
    p.rows, p.errors = read_files(paths)
    if config.GOOGLE_ALLOWED_DOMAIN:
        outside = sum(1 for r in p.rows if not r.email.endswith("@" + config.GOOGLE_ALLOWED_DOMAIN))
        if outside:
            p.warnings.append(f"QCP_GOOGLE_ALLOWED_DOMAIN დაყენებულია — {outside} ელფოსტა სხვა დომენზეა და Google-ით ვერ შევა")
    for r in p.rows:
        by_email = db.scalars(select(User).where(func.lower(User.email) == r.email)).all()
        if len(by_email) > 1:
            p.conflicts.append((r, "ბაზაში ეს ელფოსტა რამდენიმე მომხმარებელზეა (რეგისტრის სხვაობით)"))
            continue
        if by_email:
            u = by_email[0]
            notes = []
            if name_key(u.full_name) != name_key(r.name):
                notes.append("სახელი განსხვავდება")
            if r.role not in u.role_set:
                notes.append("ბაზაში სხვა როლი აქვს")
            if not u.active:
                notes.append("არააქტიურია")
            p.existing.append((r, u.id, "; ".join(notes) or "ემთხვევა"))
            continue
        by_name = db.scalars(select(User).where(User.name_key == name_key(r.name))).all()
        if not by_name:
            p.create.append(r)
        elif len(by_name) == 1 and by_name[0].email is None and attach_email:
            p.attach.append((r, by_name[0].id))
        elif len(by_name) == 1 and by_name[0].email is None:
            p.conflicts.append((r, "იმავე სახელით არსებობს მომხმარებელი ელფოსტის გარეშე (--attach-email-ით მიება)"))
        elif len(by_name) == 1:
            p.conflicts.append((r, "იმავე სახელით არსებობს მომხმარებელი სხვა ელფოსტით"))
        else:
            p.conflicts.append((r, "იმავე სახელით რამდენიმე მომხმარებელია"))
    return p


class ImportAborted(RuntimeError):
    pass


def apply(db, p: Plan, expect_new: int) -> dict:
    """Write the plan in ONE transaction. Aborts (nothing written) on any error, or if the number of new users is
    not exactly `expect_new` — the operator confirms the dry-run figure."""
    if not p.ok:
        raise ImportAborted("ფაილებში შეცდომებია — ჩაწერა არ მოხდა")
    if len(p.create) != expect_new:
        raise ImportAborted(f"მოსალოდნელი იყო {expect_new} ახალი, გეგმაშია {len(p.create)} — ჩაწერა არ მოხდა")
    try:
        created = []
        for r in p.create:
            u = User(full_name=r.name, name_key=name_key(r.name), email=r.email, source=SOURCE, active=True)
            u.roles.append(UserRole(role=r.role))
            db.add(u)
            db.flush()
            db.add(AuditLog(actor_id=None, action="user_imported", entity="user", entity_id=u.id,
                            detail={"role": r.role, "source": SOURCE}))
            created.append(u.id)
        for r, uid in p.attach:
            u = db.get(User, uid)
            if u is None or u.email is not None:                             # changed since the plan
                raise ImportAborted("მომხმარებელი გეგმის შემდეგ შეიცვალა — ჩაწერა არ მოხდა")
            u.email = r.email
            db.add(AuditLog(actor_id=None, action="user_email_attached", entity="user", entity_id=u.id,
                            detail={"source": SOURCE}))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": len(created), "attached": len(p.attach)}


def summary_lines(p: Plan) -> list[str]:
    """Human-readable report — masked names and e-mails only."""
    roles = {D.FIELD_MANAGER: "საველე მენეჯერი", D.SURVEYOR: "ამზომველი"}
    count = lambda rows, role: sum(1 for r in rows if r.role == role)               # noqa: E731
    out = [f"ფაილების ხაზები: {len(p.rows)} (საველე მენეჯერი {count(p.rows, D.FIELD_MANAGER)}, ამზომველი {count(p.rows, D.SURVEYOR)})",
           f"ახალი: {len(p.create)} (საველე მენეჯერი {count(p.create, D.FIELD_MANAGER)}, ამზომველი {count(p.create, D.SURVEYOR)})",
           f"უკვე არსებული (არ იცვლება): {len(p.existing)}",
           f"ელფოსტის მიბმა არსებულზე: {len(p.attach)}",
           f"კონფლიქტი (გამოტოვებულია): {len(p.conflicts)}",
           f"შეცდომა: {len(p.errors)}"]
    out += [f"  ⚠ {w}" for w in p.warnings]
    out += [f"  ✗ {e}" for e in p.errors]
    out += [f"  + {r.ref} {mask_name(r.name)} {mask_email(r.email)} → {roles[r.role]}" for r in p.create]
    out += [f"  = {r.ref} {mask_name(r.name)} {mask_email(r.email)} → id {uid} ({note})" for r, uid, note in p.existing]
    out += [f"  ~ {r.ref} {mask_name(r.name)} {mask_email(r.email)} → id {uid} (ელფოსტა მიება)" for r, uid in p.attach]
    out += [f"  ! {r.ref} {mask_name(r.name)} {mask_email(r.email)} — {why}" for r, why in p.conflicts]
    return out
