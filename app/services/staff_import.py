# -*- coding: utf-8 -*-
"""თანამშრომლების მასობრივი რეგისტრაცია **ერთი** Excel-იდან (ბევრი ფურცელი) — `user_import`-ის გაგრძელება (2026-11-16).

ფაილის ფორმა (`Gmail თანამშრომლების.xlsx`):
  • გუნდის ფურცელი — სახელი = საველე მენეჯერი; სვეტები „სახელი/გვარი“ · „პოზიცია“ · „GMAIL“ (· „პირადი #“);
  • „QC ოპერატორები“ — იგივე სვეტები, პოზიცია „QC ოპერატორი“;
  • როსტერი (ელფოსტის გარეშე, „მენეჯერი“ სვეტით) — **მხოლოდ ჯვარედინი შემოწმება**, მისგან ანგარიში არ იქმნება.

როლი (არ გამოიცნობა):
  • „ამგეგმავი“ → ამზომველი;  • „მენეჯერი“ **და** სახელი = ფურცლის სახელი → საველე მენეჯერი;
  • „QC ოპერატორი“ QC ფურცელზე → QC ოპერატორი;  • სხვა ნებისმიერი (მაგ. „მენეჯერ/მძღოლი“), შეუსაბამობა
    ფურცელსა და როსტერს შორის, ან ერთი ადამიანი სხვადასხვა როლით/ელფოსტით → **ხელით**.
შედარება (`user_import`-ის წესით — ელფოსტით, მერე სახელით/ფსევდონიმით): create · exists · add_role · attach_email · manual.

🔐 პირადი ნომრის სვეტი **არ იკითხება** (არც მეხსიერებაში, არც ანგარიშში, არც ბაზაში).
🔐 ჩაწერა მხოლოდ `apply()`-ით, ერთ ტრანზაქციაში, თუ ხელით გადასაწყვეტი არაფერია და ახალი / როლის დამატების
   რიცხვები Dry Run-ს ემთხვევა. არსებულ მომხმარებელს სახელი, ელფოსტა, აქტიურობა არ ეცვლება — მხოლოდ როლი ემატება
   (ცალსახა `add_roles`) ან ელფოსტა ებმის (ცალსახა `attach_email`).
🔐 ეკრანზე — მხოლოდ რაოდენობები და შენიღბული მნიშვნელობები; სრული სია მხოლოდ ადამიანის Excel-ში (რეპოს გარეთ).
"""
import difflib
import io
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font, PatternFill
from sqlalchemy import func, select

from .. import domain as D
from ..models import AuditLog, PersonAlias, User, UserRole
from .people import clean_name, name_key
from .user_import import EMAIL_RE, SOURCE, mask_email, mask_name, normalize_email

NAME_H, POS_H, EMAIL_H, MGR_H, PID_H = ("სახელ",), ("პოზიც",), ("gmail", "მეილ", "ელფოსტ", "email"), ("მენეჯერ",), ("პირად",)
POS_SURVEYOR, POS_MANAGER, POS_QC = "ამგეგმავი", "მენეჯერი", "QC ოპერატორი"
ROLE_TEXT = {D.SURVEYOR: "ამზომველი", D.FIELD_MANAGER: "საველე მენეჯერი", D.QC_OPERATOR: "QC ოპერატორი"}
SIMILAR = 0.88
ACTION_TEXT = {"create": "ახალი ანგარიში", "exists": "უკვე არსებობს — უცვლელი", "add_role": "არსებულს დაემატება როლი",
               "attach_email": "არსებულს (ელფოსტის გარეშე) მიება ელფოსტა", "manual": "ხელით გადასაწყვეტი"}


@dataclass
class Person:
    sheet: str
    line: int
    name: str
    email: str
    position: str
    role: str | None = None
    issues: list = field(default_factory=list)
    action: str = ""
    user_id: int | None = None
    notes: list = field(default_factory=list)
    adds_role: bool = False                              # არსებულ მომხმარებელს ემატება როლი

    @property
    def ref(self):
        return f"{self.sheet}:{self.line}"


@dataclass
class StaffPlan:
    people: list = field(default_factory=list)          # ყველა ხაზი (გუნდის + QC ფურცლები)
    roster_only: list = field(default_factory=list)     # როსტერში არის, ფურცელზე — არა (ელფოსტა არ აქვს)
    errors: list = field(default_factory=list)          # ფაილის სტრუქტურა

    def by(self, action):
        return [p for p in self.people if p.action == action]

    @property
    def ready(self):
        return not self.errors and not self.by("manual")


def _col(header, words):
    for i, h in enumerate(header):
        t = str(h or "").strip().lower()
        if t and any(w in t for w in words):
            return i
    return None


def read_workbook(content: bytes):
    """→ (ფურცლების ხაზები, როსტერი {name_key: (პოზიცია, მენეჯერის name_key)}, სტრუქტურის შეცდომები)."""
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    people, roster, errors = [], {}, []
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            header = next(it, None) or ()
            ni, pi, ei, mi = (_col(header, w) for w in (NAME_H, POS_H, EMAIL_H, MGR_H))
            if ni is None or pi is None:
                errors.append(f"ფურცელი „{ws.title}“: „სახელი/გვარი“ ან „პოზიცია“ ვერ მოიძებნა")
                continue
            # 🔐 პირადი ნომრის სვეტს (PID_H) საერთოდ არ ვკითხულობთ — მხოლოდ ni / pi / ei / mi
            if ei is None and mi is not None:                              # როსტერი
                for vals in it:
                    g = lambda i: vals[i] if i is not None and i < len(vals) else None  # noqa: E731
                    k = name_key(clean_name(g(ni)))
                    if k:
                        roster[k] = (str(g(pi) or "").strip(), name_key(clean_name(g(mi))))
                continue
            if ei is None:
                errors.append(f"ფურცელი „{ws.title}“: ელფოსტის სვეტი ვერ მოიძებნა")
                continue
            for line, vals in enumerate(it, 2):
                g = lambda i: vals[i] if i is not None and i < len(vals) else None  # noqa: E731
                if not any(g(i) not in (None, "") for i in (ni, pi, ei)):
                    continue
                people.append(Person(ws.title, line, clean_name(g(ni)), normalize_email(g(ei)),
                                     str(g(pi) or "").strip()))
    finally:
        wb.close()
    return people, roster, errors


def _role(p: Person, qc_sheet: bool):
    title = name_key(p.sheet)
    if qc_sheet:
        return D.QC_OPERATOR if p.position == POS_QC else None
    if p.position == POS_SURVEYOR:
        return D.SURVEYOR if name_key(p.name) != title else None
    if p.position == POS_MANAGER:
        return D.FIELD_MANAGER if name_key(p.name) == title else None
    return None


def plan(db, content: bytes, add_roles=False, attach_email=False) -> StaffPlan:
    """Dry Run — ბაზაში არაფერი იწერება."""
    sp = StaffPlan()
    sp.people, roster, sp.errors = read_workbook(content)
    sheets = {p.sheet for p in sp.people}
    qc_sheets = {s for s in sheets if all(p.position == POS_QC for p in sp.people if p.sheet == s)}
    roster_mgrs = {m for _pos, m in roster.values() if m}
    for p in sp.people:
        qc = p.sheet in qc_sheets
        p.role = _role(p, qc)
        if not p.name:
            p.issues.append("სახელი ცარიელია")
        if not p.email:
            p.issues.append("ელფოსტა ცარიელია")
        elif not EMAIL_RE.fullmatch(p.email):
            p.issues.append("ელფოსტა არასწორია")
        elif not p.email.endswith("@gmail.com"):
            p.notes.append("არა-Gmail მისამართი (Google-ით შესვლა შეიძლება ვერ მოხერხდეს)")
        if p.role is None:
            p.issues.append(f"როლი ვერ დადგინდა (პოზიცია „{p.position or '—'}“, ფურცელი)")
        k = name_key(p.name)
        if not qc:
            r = roster.get(k)
            team = name_key(p.sheet)
            if team not in roster_mgrs:                                   # ფურცლის სახელი როსტერში სხვანაირადაა დაწერილი?
                near = difflib.get_close_matches(team, list(roster_mgrs), n=1, cutoff=SIMILAR)
                team = near[0] if near else team
            if r is None:
                p.notes.append("როსტერში ვერ მოიძებნა")
            else:
                pos, mgr = r
                if pos != p.position:
                    p.issues.append(f"პოზიცია როსტერში განსხვავდება („{pos}“)")
                if p.role == D.SURVEYOR and mgr and mgr != team:
                    p.issues.append("როსტერში სხვა მენეჯერის გუნდშია")
    # ერთი ადამიანი / ერთი ელფოსტა რამდენჯერმე
    by_email, by_name = defaultdict(list), defaultdict(list)
    for p in sp.people:
        if p.email:
            by_email[p.email].append(p)
        if p.name:
            by_name[name_key(p.name)].append(p)
    for group in by_email.values():
        if len({name_key(x.name) for x in group}) > 1:
            for x in group:
                x.issues.append("ელფოსტა სხვა სახელთანაც მეორდება")
    for group in by_name.values():
        if len(group) > 1 and (len({x.email for x in group}) > 1 or len({x.role for x in group}) > 1):
            for x in group:
                x.issues.append("ერთი სახელი — სხვადასხვა ელფოსტა ან როლი")
    # ბაზასთან შედარება
    alias = {a.alias_key: a.user_id for a in db.scalars(select(PersonAlias))}
    for p in sp.people:
        if p.issues:
            p.action = "manual"
            continue
        users = db.scalars(select(User).where(func.lower(User.email) == p.email)).all()
        if len(users) > 1:
            p.action, p.issues = "manual", p.issues + ["ბაზაში ეს ელფოსტა რამდენიმე მომხმარებელზეა"]
            continue
        if users:
            u = users[0]
            p.user_id = u.id
            if not u.active:
                p.action, p.issues = "manual", p.issues + ["მომხმარებელი არააქტიურია"]
                continue
            if name_key(u.full_name) != name_key(p.name):
                p.notes.append("ბაზაში სახელი სხვანაირადაა დაწერილი")
            p.action = "exists" if p.role in u.role_set else ("add_role" if add_roles else "manual")
            p.adds_role = p.action == "add_role"
            if p.action == "manual":
                p.issues.append("საჭიროა როლის დამატება (--add-roles)")
            continue
        named = db.scalars(select(User).where(User.name_key == name_key(p.name))).all()
        if not named and name_key(p.name) in alias:
            named = [db.get(User, alias[name_key(p.name)])]
        if not named:
            p.action = "create"
        elif len(named) == 1 and named[0].email is None:
            p.user_id = named[0].id
            p.action = "attach_email" if attach_email else "manual"
            if p.action == "manual":
                p.issues.append("იმავე სახელით არის მომხმარებელი ელფოსტის გარეშე (--attach-email)")
            elif p.role not in named[0].role_set:
                if add_roles:
                    p.adds_role = True
                    p.notes.append("მიბმისას როლიც დაემატება")
                else:
                    p.action, p.issues = "manual", p.issues + ["საჭიროა როლის დამატება (--add-roles)"]
        else:
            p.action, p.issues = "manual", p.issues + ["იმავე სახელით არის მომხმარებელი სხვა ელფოსტით ან რამდენიმე"]
    # ერთი ადამიანი ორ ხაზზე (იგივე ელფოსტა, იგივე როლი) — ერთხელ შეიქმნას
    seen = set()
    for p in sp.people:
        if p.action in ("create", "add_role", "attach_email"):
            key = (p.email, p.role)
            if key in seen:
                p.action, p.adds_role = "exists", False
                p.notes.append("იგივე ადამიანი სხვა ხაზზეც — ერთხელ")
            seen.add(key)
    on_sheets = {name_key(p.name) for p in sp.people}
    sp.roster_only = sorted(k for k in roster if k not in on_sheets)
    return sp


def counts(sp: StaffPlan) -> dict:
    uniq = {(p.email or name_key(p.name)) for p in sp.people}
    return {"rows": len(sp.people), "unique": len(uniq),
            "by_role": dict(Counter(ROLE_TEXT.get(p.role, "გაურკვეველი") for p in sp.people)),
            **{a: len(sp.by(a)) for a in ACTION_TEXT}, "roster_only": len(sp.roster_only),
            "roles_added": sum(1 for p in sp.people if p.adds_role),
            "issues": dict(Counter(i for p in sp.people for i in p.issues)), "errors": len(sp.errors)}


def summary_lines(sp: StaffPlan) -> list[str]:
    c = counts(sp)
    out = [f"ხაზები: {c['rows']} | უნიკალური: {c['unique']} | როლები: {c['by_role']}"]
    out += [f"{ACTION_TEXT[a]}: {c[a]}" for a in ACTION_TEXT]
    out.append(f"როსტერში არის, ფურცელზე — არა (ელფოსტის გარეშე): {c['roster_only']}")
    out += [f"  ! {k}: {v}" for k, v in c["issues"].items()]
    out += [f"  ✗ {e}" for e in sp.errors]
    out += [f"  ? {p.ref} {mask_name(p.name)} {mask_email(p.email)} — {'; '.join(p.issues)}" for p in sp.by("manual")]
    return out


def book(sp: StaffPlan) -> bytes:
    """ადამიანის Excel: გეგმა (ყველა) + გასარკვევი (ხელით). 🔐 პირადი ნომერი არ არის."""
    wb = openpyxl.Workbook()
    head = ["Sheet Name", "Row Number", "სახელი/გვარი", "GMAIL", "პოზიცია", "როლი პლატფორმაზე", "მოქმედება",
            "არსებული მომხმარებლის ID", "პრობლემა", "შენიშვნა"]
    manual_cols = ["გადაწყვეტა", "სწორი ელფოსტა", "სწორი როლი", "განმარტება"]
    for title, rows, extra in (("გეგმა", sp.people, []), ("გასარკვევი", sp.by("manual"), manual_cols)):
        ws = wb.active if title == "გეგმა" else wb.create_sheet(title)
        ws.title = title
        ws.append(head + extra)
        for i, h in enumerate(head + extra, 1):
            c = ws.cell(row=1, column=i)
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="FFFFF2CC" if h in manual_cols else "FFE7E6E6")
        for p in rows:
            ws.append([p.sheet, p.line, p.name, p.email, p.position, ROLE_TEXT.get(p.role, "გაურკვეველი"),
                       ACTION_TEXT[p.action], p.user_id, "; ".join(p.issues), "; ".join(p.notes)] + [""] * len(extra))
        ws.freeze_panes = "C2"
    ws = wb.create_sheet("როსტერი — ფურცლის გარეშე")
    ws.append(["სახელის გასაღები (როსტერი)", "შენიშვნა"])
    for k in sp.roster_only:
        ws.append([k, "როსტერშია, გუნდის ფურცელზე — არა; ელფოსტა არ აქვს"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class StaffImportAborted(RuntimeError):
    pass


def apply(db, sp: StaffPlan, expect_new: int, expect_roles: int = 0) -> dict:
    """ერთი ტრანზაქცია. ხელით გადასაწყვეტი ან რიცხვის შეუსაბამობა → არაფერი იწერება."""
    if not sp.ready:
        raise StaffImportAborted("ხელით გადასაწყვეტი ჩანაწერები ან ფაილის შეცდომებია — ჩაწერა არ მოხდა")
    create, add, attach = sp.by("create"), sp.by("add_role"), sp.by("attach_email")
    if len(create) != expect_new or sum(1 for p in add + attach if p.adds_role) != expect_roles:
        raise StaffImportAborted("რიცხვები Dry Run-ს არ ემთხვევა — ჩაწერა არ მოხდა")
    try:
        made = {}
        for p in create:
            u = made.get(p.email)
            if u is None:
                u = User(full_name=p.name, name_key=name_key(p.name), email=p.email, source=SOURCE, active=True)
                db.add(u)
                db.flush()
                made[p.email] = u
                db.add(AuditLog(actor_id=None, action="user_imported", entity="user", entity_id=u.id,
                                detail={"role": p.role, "source": SOURCE}))
            if p.role not in u.role_set:
                u.roles.append(UserRole(role=p.role))
        for p in add + attach:
            u = db.get(User, p.user_id)
            if u is None or (p.action == "attach_email" and u.email is not None):
                raise StaffImportAborted("მომხმარებელი გეგმის შემდეგ შეიცვალა — ჩაწერა არ მოხდა")
            if p.action == "attach_email":
                u.email = p.email
                db.add(AuditLog(actor_id=None, action="user_email_attached", entity="user", entity_id=u.id,
                                detail={"source": SOURCE}))
            if p.role not in u.role_set:
                u.roles.append(UserRole(role=p.role))
                db.add(AuditLog(actor_id=None, action="user_role_added", entity="user", entity_id=u.id,
                                detail={"role": p.role, "source": SOURCE}))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": len(made), "roles_added": len(add), "attached": len(attach)}
