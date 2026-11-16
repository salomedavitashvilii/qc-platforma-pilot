# -*- coding: utf-8 -*-
"""თანამშრომლების მასობრივი რეგისტრაცია **ერთი** Excel-იდან (ბევრი ფურცელი) — `user_import`-ის გაგრძელება.

🔐 **მხოლოდ დამატება** (სალომე, 2026-11-16): არსებულ მომხმარებელს **არაფერი** ეცვლება — არც სახელი, ელფოსტა,
   როლი, აქტიურობა, გუნდი; არაფერი იშლება და არ ჩანაცვლდება. Excel სრული სია არ არის: ვინც მასში არ ჩანს, უცვლელია.
   `apply()` მხოლოდ ახალ ჩანაწერს (INSERT) ქმნის და ჩაწერამდე ამოწმებს, რომ არსებული მომხმარებლების ანაბეჭდი
   არ შეცვლილა; სხვაობა → rollback.

ფაილის ფორმა (`Gmail თანამშრომლების.xlsx`):
  • გუნდის ფურცელი — სახელი = საველე მენეჯერი; „სახელი/გვარი“ · „პოზიცია“ · „GMAIL“ (· „პირადი #“);
  • „QC ოპერატორები“ — პოზიცია „QC ოპერატორი“;
  • როსტერი (ელფოსტის გარეშე, „მენეჯერი“ სვეტით) — ჯვარედინი შემოწმება; ვინც მხოლოდ როსტერშია, Production-ზე
    უკვე რეგისტრირებულია და ახალი ანგარიში არ ექმნება (ქვემოთ 🔐).

როლი (არ გამოიცნობა): „ამგეგმავი“ → ამზომველი; „მენეჯერი“ / „მენეჯერ/მძღოლი“ (მძღოლის როლი არ გვჭირდება) →
საველე მენეჯერი (გუნდის ფურცელზე — მხოლოდ ფურცლის მფლობელი); „QC ოპერატორი“ → QC ოპერატორი; სხვა → განსახილველი.

შედეგი თითო ხაზზე:
  create            — ახალი, ელფოსტით (Google-ით შესვლა შეეძლება);
  create_no_email   — ახალი, **ელფოსტის გარეშე**: აღირიცხება (ისტორია, სტატისტიკა), შესვლა შეუძლებელია, სანამ
                      ადმინი იმავე ჩანაწერს რეალურ ელფოსტას არ დაუმატებს. გამოგონილი ელფოსტა არ იქმნება;
  exists            — უკვე არსებობს (ელფოსტით, ან იმავე სახელით და როლით) → გამოტოვებულია, არაფერი იცვლება;
                      `review` ნიშანი — თუ რამე განსხვავდება (როლი, სახელი, აქტიურობა, ელფოსტა), მხოლოდ ანგარიშში;
  ambiguous         — სავარაუდოდ იგივე ადამიანი (მსგავსი სახელი / იგივე სახელი სხვა ელფოსტით / რამდენიმე) → ხელით;
  review            — მონაცემის პრობლემა (არასწორი ელფოსტა, როლი ვერ დადგინდა, ფაილში წინააღმდეგობა) → ხელით.
🔐 პირადი ნომრის სვეტი არ იკითხება.  🔐 ეკრანზე — რაოდენობები; სრული სია მხოლოდ ადამიანის Excel-ში.
🔐 მხოლოდ როსტერში მყოფი (ფურცელზე ელფოსტით არ არის) — ახალი არ იქმნება: ბაზაში არსებობს → exists, არა → review.
"""
import difflib
import io
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font, PatternFill
from sqlalchemy import event, func, select

from .. import domain as D
from ..models import AuditLog, PersonAlias, User, UserRole
from .people import clean_name, name_key
from .user_import import EMAIL_RE, SOURCE, normalize_email

NAME_H, POS_H, EMAIL_H, MGR_H = ("სახელ",), ("პოზიც",), ("gmail", "მეილ", "ელფოსტ", "email"), ("მენეჯერ",)
POS_SURVEYOR, POS_QC = "ამგეგმავი", "QC ოპერატორი"
POS_MANAGER = ("მენეჯერი", "მენეჯერ/მძღოლი")                 # მძღოლი — პლატფორმისთვის მენეჯერია
ROLE_TEXT = {D.SURVEYOR: "ამზომველი", D.FIELD_MANAGER: "საველე მენეჯერი", D.QC_OPERATOR: "QC ოპერატორი"}
SIMILAR = 0.88
NEW = ("create", "create_no_email")
MANUAL = ("ambiguous", "review")
ACTION_TEXT = {"create": "დაემატება (ელფოსტით)", "create_no_email": "დაემატება ელფოსტის გარეშე (შესვლის გარეშე)",
               "exists": "უკვე არსებობს — გამოტოვებულია", "ambiguous": "ორაზროვანი — ხელით",
               "review": "განსახილველი — ხელით"}


@dataclass
class Person:
    sheet: str
    line: int
    name: str
    email: str
    position: str
    role: str | None = None
    from_roster: bool = False
    issues: list = field(default_factory=list)
    action: str = ""
    user_id: int | None = None
    review: list = field(default_factory=list)       # „უკვე არსებობს“, მაგრამ რაღაც განსხვავდება — მხოლოდ ანგარიში

    @property
    def ref(self):
        return f"{self.sheet}:{self.line}"


@dataclass
class StaffPlan:
    people: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    def by(self, *actions):
        return [p for p in self.people if p.action in actions]

    @property
    def unresolved(self):
        return self.by(*MANUAL)


def _col(header, words):
    for i, h in enumerate(header):
        t = str(h or "").strip().lower()
        if t and any(w in t for w in words):
            return i
    return None


def _pos_role(position):
    p = (position or "").strip()
    return (D.SURVEYOR if p == POS_SURVEYOR else D.FIELD_MANAGER if p in POS_MANAGER else
            D.QC_OPERATOR if p == POS_QC else None)


def read_workbook(content: bytes):
    """→ (ფურცლების ხაზები, როსტერის ხაზები, სტრუქტურის შეცდომები). 🔐 პირადი ნომრის სვეტი არ იკითხება."""
    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    people, roster, errors = [], [], []
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            header = next(it, None) or ()
            ni, pi, ei, mi = (_col(header, w) for w in (NAME_H, POS_H, EMAIL_H, MGR_H))
            if ni is None or pi is None:
                errors.append(f"ფურცელი „{ws.title}“: „სახელი/გვარი“ ან „პოზიცია“ ვერ მოიძებნა")
                continue
            if ei is None and mi is None:
                errors.append(f"ფურცელი „{ws.title}“: არც ელფოსტის, არც მენეჯერის სვეტია")
                continue
            for line, vals in enumerate(it, 2):
                g = lambda i: vals[i] if i is not None and i < len(vals) else None  # noqa: E731
                if not any(g(i) not in (None, "") for i in (ni, pi, ei)):
                    continue
                p = Person(ws.title, line, clean_name(g(ni)), normalize_email(g(ei)) if ei is not None else "",
                           str(g(pi) or "").strip())
                if ei is None:                                              # როსტერი
                    p.from_roster = True
                    p.team = name_key(clean_name(g(mi)))
                    roster.append(p)
                else:
                    people.append(p)
    finally:
        wb.close()
    return people, roster, errors


def _sheet_role(p: Person, qc_sheet: bool):
    r = _pos_role(p.position)
    if qc_sheet:
        return r if r == D.QC_OPERATOR else None
    if r == D.FIELD_MANAGER:
        return r if name_key(p.name) == name_key(p.sheet) else None       # გუნდის ფურცელზე — მხოლოდ მფლობელი
    if r == D.SURVEYOR:
        return r if name_key(p.name) != name_key(p.sheet) else None
    return None


def _fix_emails(sheet_people, fixes, errors):
    """ადამიანის მიერ დადასტურებული ელფოსტის შესწორება (OLD → NEW). მოქმედებს მხოლოდ მაშინ, როცა OLD ფაილში ზუსტად
    ერთ უჯრაშია; სხვა ელფოსტა არ იცვლება. რეალური მისამართი კოდში / git-ში არ ინახება — მხოლოდ გაშვებისას."""
    for old, new in (fixes or {}).items():
        o, n = normalize_email(old), normalize_email(new)
        hit = [p for p in sheet_people if p.email == o]
        if len(hit) != 1 or not EMAIL_RE.fullmatch(n):
            errors.append(f"ელფოსტის შესწორება ვერ გამოიყენება (ნაპოვნია {len(hit)} უჯრა ან ახალი მისამართი არასწორია)")
            continue
        hit[0].email = n
        hit[0].review.append("ელფოსტა შესწორდა ადამიანის დადასტურებით")


def plan(db, content: bytes, email_fixes=None) -> StaffPlan:
    """Dry Run — მხოლოდ კითხვა. `email_fixes` — {ფაილში არსებული: სწორი}, მხოლოდ ადამიანის დადასტურებით."""
    sp = StaffPlan()
    sheet_people, roster, sp.errors = read_workbook(content)
    _fix_emails(sheet_people, email_fixes, sp.errors)
    qc_sheets = {s for s in {p.sheet for p in sheet_people}
                 if all(p.position == POS_QC for p in sheet_people if p.sheet == s)}
    roster_by = {name_key(r.name): r for r in roster if r.name}
    roster_mgrs = {r.team for r in roster if r.team}
    on_sheets = {name_key(p.name) for p in sheet_people}
    for p in sheet_people:
        qc = p.sheet in qc_sheets
        p.role = _sheet_role(p, qc)
        if p.role is None:
            p.issues.append(f"როლი ვერ დადგინდა (პოზიცია „{p.position or '—'}“)")
        if not qc:
            team = name_key(p.sheet)
            if roster_mgrs and team not in roster_mgrs:
                near = difflib.get_close_matches(team, list(roster_mgrs), n=1, cutoff=SIMILAR)
                team = near[0] if near else team
            r = roster_by.get(name_key(p.name))
            if r is not None:
                if _pos_role(r.position) != _pos_role(p.position):
                    p.issues.append(f"როსტერში სხვა პოზიციაა („{r.position}“)")
                if p.role == D.SURVEYOR and r.team and r.team != team:
                    p.issues.append("როსტერში სხვა მენეჯერის გუნდშია")
    # როსტერის ის თანამშრომლები, რომლებიც ფურცელზე არ არიან — აღირიცხებიან ელფოსტის გარეშე
    extra = []
    for r in roster:
        if r.name and name_key(r.name) not in on_sheets:
            r.role = _pos_role(r.position)
            if r.role is None:
                r.issues.append(f"როლი ვერ დადგინდა (პოზიცია „{r.position or '—'}“)")
            extra.append(r)
    sp.people = sheet_people + extra
    for p in sp.people:
        if not p.name:
            p.issues.append("სახელი ცარიელია")
        if p.email and not EMAIL_RE.fullmatch(p.email):
            p.issues.append("ელფოსტა არასწორია (გამოგონილს არ ვქმნით — გადაამოწმეთ)")
    # ფაილის შიგნით: ერთი ელფოსტა — სხვადასხვა სახელი; ერთი სახელი — სხვადასხვა ელფოსტა/როლი
    by_email, by_name = defaultdict(list), defaultdict(list)
    for p in sp.people:
        if p.email:
            by_email[p.email].append(p)
        if p.name:
            by_name[name_key(p.name)].append(p)
    for g in by_email.values():
        if len({name_key(x.name) for x in g}) > 1:
            for x in g:
                x.issues.append("იგივე ელფოსტა სხვა სახელთანაც")
    for g in by_name.values():
        if len({x.email for x in g if x.email}) > 1 or len({x.role for x in g}) > 1:
            for x in g:
                x.issues.append("ერთი სახელი — სხვადასხვა ელფოსტა ან როლი")
    _compare(db, sp)
    seen = set()                                          # ზუსტად იგივე ადამიანი ორ ხაზზე — ერთხელ
    for p in sp.people:
        if p.action in NEW:
            key = (p.email or name_key(p.name), p.role)
            if key in seen:
                p.action = "exists"
                p.review.append("იგივე ადამიანი ამ ფაილის სხვა ხაზზეც")
            seen.add(key)
    return sp


def _compare(db, sp):
    users = {u.id: u for u in db.scalars(select(User))}
    by_key = defaultdict(set)
    for u in users.values():
        if u.name_key:
            by_key[u.name_key].add(u.id)
    for a in db.scalars(select(PersonAlias)):
        by_key[a.alias_key].add(a.user_id)
    all_keys = list(by_key)
    for p in sp.people:
        if p.issues:
            p.action = "review"
            continue
        k = name_key(p.name)
        if p.email:
            hit = [u for u in users.values() if (u.email or "").strip().lower() == p.email]
            if len(hit) > 1:
                p.action, p.issues = "ambiguous", ["ბაზაში ეს ელფოსტა რამდენიმე მომხმარებელზეა"]
                continue
            if hit:
                u = hit[0]
                p.action, p.user_id = "exists", u.id
                if p.role not in u.role_set:
                    p.review.append(f"ბაზაში სხვა როლი აქვს ({', '.join(sorted(u.role_set)) or '—'}) — არ იცვლება")
                if not u.active:
                    p.review.append("ბაზაში არააქტიურია — არ იცვლება")
                if name_key(u.full_name) != k:
                    p.review.append("ბაზაში სახელი სხვანაირადაა დაწერილი — არ იცვლება")
                continue
        same = sorted(by_key.get(k, ()))
        if len(same) > 1:
            p.action, p.issues = "ambiguous", ["იმავე სახელით რამდენიმე მომხმარებელია"]
        elif len(same) == 1:
            u = users[same[0]]
            p.user_id = u.id
            if u.email and p.email and u.email.lower() != p.email:
                p.action, p.issues = "ambiguous", ["იმავე სახელით არის მომხმარებელი სხვა ელფოსტით"]
            elif p.role not in u.role_set:
                p.action, p.issues = "ambiguous", ["იმავე სახელით არის მომხმარებელი სხვა როლით"]
            else:
                p.action = "exists"                         # სავარაუდოდ იგივე — დუბლიკატი არ იქმნება
                if p.email and not u.email:
                    p.review.append("ბაზაში ელფოსტა არ აქვს — ადმინს შეუძლია იმავე ჩანაწერს დაუმატოს")
                if not u.active:
                    p.review.append("ბაზაში არააქტიურია — არ იცვლება")
        else:
            near = difflib.get_close_matches(k, all_keys, n=3, cutoff=SIMILAR) if k else []
            if near:
                p.action, p.issues = "ambiguous", ["მსგავსი სახელით არის მომხმარებელი (შეიძლება იგივე ადამიანია)"]
                p.user_id = min(i for n in near for i in by_key[n])
            elif p.from_roster:
                # 🔐 სალომე, 2026-11-16: ვინც მხოლოდ როსტერშია (ფურცელზე ელფოსტით არ არის), Production-ზე უკვე
                #    დარეგისტრირებულია — ახალი ანგარიში არ იქმნება; ბაზაში თუ ვერ მოიძებნა → ხელით
                p.action, p.issues = "review", ["მხოლოდ როსტერშია და ბაზაში ვერ მოიძებნა — ახალი არ იქმნება, ხელით"]
            else:
                p.action = "create" if p.email else "create_no_email"


def counts(sp: StaffPlan) -> dict:
    return {"rows": len(sp.people), "unique": len({(p.email or name_key(p.name)) for p in sp.people}),
            "by_role": dict(Counter(ROLE_TEXT.get(p.role, "გაურკვეველი") for p in sp.people)),
            **{a: len(sp.by(a)) for a in ACTION_TEXT},
            "exists_with_differences": sum(1 for p in sp.by("exists") if p.review),
            "issues": dict(Counter(i for p in sp.people for i in p.issues)), "errors": len(sp.errors)}


def summary_lines(sp: StaffPlan) -> list[str]:
    c = counts(sp)
    out = [f"ხაზები: {c['rows']} | უნიკალური: {c['unique']} | როლები: {c['by_role']}"]
    out += [f"{ACTION_TEXT[a]}: {c[a]}" for a in ACTION_TEXT]
    out.append(f"  მ.შ. უკვე არსებული, რომლებშიც რამე განსხვავდება (არ იცვლება): {c['exists_with_differences']}")
    out += [f"  ! {k}: {v}" for k, v in c["issues"].items()]
    out += [f"  ✗ {e}" for e in sp.errors]
    return out


def book(sp: StaffPlan) -> bytes:
    """ადამიანის Excel. 🔐 პირადი ნომერი არ არის. ფურცლები — ანგარიშის კატეგორიების მიხედვით."""
    wb = openpyxl.Workbook()
    head = ["Sheet Name", "Row Number", "სახელი/გვარი", "GMAIL", "პოზიცია", "როლი პლატფორმაზე", "შედეგი",
            "არსებული მომხმარებლის ID", "პრობლემა", "შენიშვნა (არაფერი იცვლება)"]
    manual_cols = ["გადაწყვეტა", "სწორი ელფოსტა", "სწორი როლი", "განმარტება"]
    sheets = (("დაემატება", sp.by("create"), []), ("ელფოსტის გარეშე", sp.by("create_no_email"), []),
              ("უკვე არსებობს", sp.by("exists"), []), ("ორაზროვანი", sp.by("ambiguous"), manual_cols),
              ("განსახილველი", sp.by("review") + [p for p in sp.by("exists") if p.review], manual_cols),
              ("ყველა", sp.people, []))
    first = True
    for title, rows, extra in sheets:
        ws = wb.active if first else wb.create_sheet(title)
        first = False
        ws.title = title
        ws.append(head + extra)
        for i, h in enumerate(head + extra, 1):
            c = ws.cell(row=1, column=i)
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="FFFFF2CC" if h in manual_cols else "FFE7E6E6")
        for p in rows:
            ws.append([p.sheet, p.line, p.name, p.email or "", p.position, ROLE_TEXT.get(p.role, "გაურკვეველი"),
                       ACTION_TEXT[p.action], p.user_id, "; ".join(p.issues), "; ".join(p.review)] + [""] * len(extra))
        ws.freeze_panes = "C2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class StaffImportAborted(RuntimeError):
    pass


def _snapshot(db) -> dict:
    """არსებული მომხმარებლების ანაბეჭდი: id → (სახელი, ელფოსტა, აქტიური, როლები)."""
    roles = defaultdict(set)
    for uid, r in db.execute(select(UserRole.user_id, UserRole.role)):
        roles[uid].add(r)
    return {u.id: (u.full_name, u.email, u.active, u.name_key, tuple(sorted(roles[u.id])))
            for u in db.scalars(select(User).execution_options(populate_existing=True))}


def apply(db, sp: StaffPlan, expect_new: int, expect_no_email: int, leave_unresolved: bool = False) -> dict:
    """🔐 მხოლოდ INSERT, ერთ ტრანზაქციაში. ხელით გადასაწყვეტი (თუ `leave_unresolved` არ არის), ფაილის შეცდომა ან
    რიცხვის შეუსაბამობა → არაფერი იწერება. UPDATE / DELETE მომხმარებლებზე → შეჩერება და rollback."""
    if sp.errors:
        raise StaffImportAborted("ფაილის სტრუქტურაში შეცდომაა — ჩაწერა არ მოხდა")
    if sp.unresolved and not leave_unresolved:
        raise StaffImportAborted(f"ხელით გადასაწყვეტია {len(sp.unresolved)} — ჩაწერა არ მოხდა")
    create, no_email = sp.by("create"), sp.by("create_no_email")
    if len(create) != expect_new or len(no_email) != expect_no_email:
        raise StaffImportAborted("რიცხვები Dry Run-ს არ ემთხვევა — ჩაწერა არ მოხდა")
    before = _snapshot(db)
    blocked = []

    def guard(conn, cursor, statement, params, context, executemany):
        s = statement.lstrip().upper()
        if (s.startswith("UPDATE") or s.startswith("DELETE")) and any(t in s for t in ("USERS", "USER_ROLES")):
            blocked.append(s.split()[0])
            raise StaffImportAborted("არსებული მომხმარებლის შეცვლის / წაშლის მცდელობა — შეჩერდა")

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", guard)
    try:
        made = []
        for p in create + no_email:
            u = User(full_name=p.name, name_key=name_key(p.name), email=p.email or None, source=SOURCE, active=True)
            u.roles.append(UserRole(role=p.role))
            db.add(u)
            db.flush()
            db.add(AuditLog(actor_id=None, action="user_imported", entity="user", entity_id=u.id,
                            detail={"role": p.role, "source": SOURCE, "email": bool(p.email)}))
            made.append(u.id)
        after = _snapshot(db)
        if any(after.get(i) != v for i, v in before.items()):
            raise StaffImportAborted("არსებული მომხმარებლის მონაცემი შეიცვლებოდა — ჩაწერა არ მოხდა")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    return {"created": len(create), "created_no_email": len(no_email), "skipped_existing": len(sp.by("exists")),
            "left_unresolved": len(sp.unresolved)}
