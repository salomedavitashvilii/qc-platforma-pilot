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
import datetime as dt
import difflib
import io
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font, PatternFill
from sqlalchemy import event, func, select

from .. import domain as D
from ..models import AuditLog, PersonAlias, Team, TeamMember, User, UserRole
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
class TeamPlan:
    """ერთი გუნდის ფურცელი → გუნდი. action: create (ახალი გუნდი) · exists (არსებული, მხოლოდ ახალი წევრები) ·
    skip (ადამიანი ხელით ავსებს) · review (მენეჯერი / გუნდი ვერ დადგინდა — ხელით)."""
    sheet: str
    manager: object = None
    action: str = ""
    team_id: int | None = None
    issues: list = field(default_factory=list)
    add: list = field(default_factory=list)          # ახალი TeamMember კავშირი
    already: list = field(default_factory=list)      # უკვე ამ გუნდის წევრია — არაფერი
    other: list = field(default_factory=list)        # უკვე სხვა გუნდშია — არ გადაიწერება, ცალკე სიაში
    unresolved: list = field(default_factory=list)   # ამზომველი / გუნდი ვერ დადგინდა — კავშირი არ ემატება


@dataclass
class StaffPlan:
    people: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    teams: list = field(default_factory=list)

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


def plan(db, content: bytes, email_fixes=None, skip_teams=()) -> StaffPlan:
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
    sp.teams = team_plan(db, sp, skip_teams)
    return sp


TEAM_SOURCE = "staff_xlsx"
TEAM_ACTIVE = ("create", "exists")


def _active_memberships(db, today):
    """user_id → {team_id}: დღევანდელი წევრობა აქტიურ საველე გუნდში."""
    out = defaultdict(set)
    q = (select(TeamMember.user_id, TeamMember.team_id).join(Team, Team.id == TeamMember.team_id)
         .where(Team.active.is_(True), Team.kind == "field",
                (TeamMember.valid_from.is_(None)) | (TeamMember.valid_from <= today),
                (TeamMember.valid_to.is_(None)) | (TeamMember.valid_to >= today)))
    for uid, tid in db.execute(q):
        out[uid].add(tid)
    return out


def team_plan(db, sp: StaffPlan, skip_teams=()) -> list:
    """გუნდის ფურცლები → გუნდები და TeamMember კავშირები (Dry Run). 🔐 მხოლოდ დამატება: არსებული გუნდი / კავშირი
    არ იცვლება; სხვა გუნდში მყოფი ამზომველი არ გადაიყვანება (ცალკე სიაში). `skip_teams` — მენეჯერები, რომელთა გუნდს
    ადამიანი ხელით ავსებს (მათ გუნდს არაფერი ემატება)."""
    today = dt.date.today()
    skip = {name_key(n) for n in skip_teams if n}
    by_mgr = defaultdict(list)
    for t in db.scalars(select(Team).where(Team.active.is_(True), Team.kind == "field", Team.manager_id.is_not(None))):
        by_mgr[t.manager_id].append(t.id)
    current = _active_memberships(db, today)
    sheets = defaultdict(list)
    for p in sp.people:
        if not p.from_roster:
            sheets[p.sheet].append(p)
    out = []
    for sheet, ppl in sheets.items():
        if all(x.position == POS_QC for x in ppl):                 # QC ოპერატორების ფურცელი — გუნდი არ არის
            continue
        t = TeamPlan(sheet)
        t.manager = next((x for x in ppl if x.role == D.FIELD_MANAGER), None)
        if name_key(sheet) in skip or (t.manager is not None and name_key(t.manager.name) in skip):
            t.action = "skip"
            out.append(t)
            continue
        m = t.manager
        if m is None:
            t.action, t.issues = "review", ["ფურცლის მენეჯერი ვერ დადგინდა"]
        elif m.action in MANUAL or (m.action == "exists" and m.user_id is None):
            t.action, t.issues = "review", ["მენეჯერის ანგარიში გაურკვეველია"]
        elif m.action == "exists":
            teams = by_mgr.get(m.user_id, [])
            if len(teams) > 1:
                t.action, t.issues = "review", ["მენეჯერს რამდენიმე აქტიური გუნდი აქვს"]
            elif teams:
                t.action, t.team_id = "exists", teams[0]
            else:
                t.action = "create"
        else:
            t.action = "create"                                     # მენეჯერი ახალია — გუნდიც ახალი
        for x in ppl:
            if x.role != D.SURVEYOR:
                continue
            if x.action == "exists" and x.user_id is None:          # იგივე ადამიანი ფაილის სხვა ხაზზეც — ერთხელ
                continue
            if t.action == "review" or x.action in MANUAL:
                t.unresolved.append(x)
            elif x.action in NEW:
                t.add.append(x)
            elif t.team_id is not None and t.team_id in current.get(x.user_id, ()):
                t.already.append(x)
            elif current.get(x.user_id):
                t.other.append(x)
            else:
                t.add.append(x)
        out.append(t)
    return out


def team_counts(sp: StaffPlan) -> dict:
    c = Counter(t.action for t in sp.teams)
    act = [t for t in sp.teams if t.action in TEAM_ACTIVE]
    return {"create": c["create"], "exists": c["exists"], "skip": c["skip"], "review": c["review"],
            "add": sum(len(t.add) for t in act), "already": sum(len(t.already) for t in act),
            "other": sum(len(t.other) for t in act), "unresolved": sum(len(t.unresolved) for t in sp.teams)}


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
    tc = team_counts(sp)
    out.append(f"გუნდები: შეიქმნება {tc['create']} · არსებული {tc['exists']} · გამოტოვებული (ხელით) {tc['skip']} · "
               f"გაურკვეველი {tc['review']}")
    out.append(f"TeamMember: დაემატება {tc['add']} · უკვე წევრია {tc['already']} · სხვა გუნდშია (არ იცვლება) "
               f"{tc['other']} · ვერ დადგინდა {tc['unresolved']}")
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
    ws = wb.create_sheet("გუნდები")
    ws.append(["Sheet Name", "მენეჯერი", "გუნდი", "არსებული გუნდის ID", "ამზომველი", "კავშირი", "შენიშვნა"])
    for c in ws[1]:
        c.font = Font(bold=True)
    labels = {"add": "დაემატება", "already": "უკვე წევრია", "other": "სხვა გუნდშია — არ იცვლება",
              "unresolved": "ვერ დადგინდა — ხელით"}
    team_text = {"create": "შეიქმნება", "exists": "არსებული", "skip": "გამოტოვებული (ხელით)", "review": "გაურკვეველი"}
    for t in sp.teams:
        rows = [(k, x) for k in labels for x in getattr(t, k)] or [("", None)]
        for k, x in rows:
            ws.append([t.sheet, t.manager.name if t.manager else "", team_text.get(t.action, t.action), t.team_id,
                       x.name if x else "", labels.get(k, ""), "; ".join(t.issues)])
    ws.freeze_panes = "B2"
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


def apply(db, sp: StaffPlan, expect_new: int, expect_no_email: int, leave_unresolved: bool = False,
          expect_teams: int | None = None, expect_members: int | None = None) -> dict:
    """🔐 მხოლოდ INSERT, ერთ ტრანზაქციაში. ხელით გადასაწყვეტი (თუ `leave_unresolved` არ არის), ფაილის შეცდომა ან
    რიცხვის შეუსაბამობა → არაფერი იწერება. UPDATE / DELETE მომხმარებლებზე → შეჩერება და rollback."""
    if sp.errors:
        raise StaffImportAborted("ფაილის სტრუქტურაში შეცდომაა — ჩაწერა არ მოხდა")
    if sp.unresolved and not leave_unresolved:
        raise StaffImportAborted(f"ხელით გადასაწყვეტია {len(sp.unresolved)} — ჩაწერა არ მოხდა")
    create, no_email = sp.by("create"), sp.by("create_no_email")
    if len(create) != expect_new or len(no_email) != expect_no_email:
        raise StaffImportAborted("რიცხვები Dry Run-ს არ ემთხვევა — ჩაწერა არ მოხდა")
    tc = team_counts(sp)
    if sp.teams and (expect_teams != tc["create"] or expect_members != tc["add"]):
        raise StaffImportAborted("გუნდების / კავშირების რიცხვები Dry Run-ს არ ემთხვევა — ჩაწერა არ მოხდა")
    before, teams_before = _snapshot(db), _team_snapshot(db)
    blocked = []

    def guard(conn, cursor, statement, params, context, executemany):
        s = statement.lstrip().upper()
        if (s.startswith("UPDATE") or s.startswith("DELETE")) and any(t in s for t in ("USERS", "USER_ROLES", "TEAMS", "TEAM_MEMBERS")):
            blocked.append(s.split()[0])
            raise StaffImportAborted("არსებული მომხმარებლის შეცვლის / წაშლის მცდელობა — შეჩერდა")

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", guard)
    try:
        made, new_ids = [], {}
        for p in create + no_email:
            u = User(full_name=p.name, name_key=name_key(p.name), email=p.email or None, source=SOURCE, active=True)
            u.roles.append(UserRole(role=p.role))
            db.add(u)
            db.flush()
            db.add(AuditLog(actor_id=None, action="user_imported", entity="user", entity_id=u.id,
                            detail={"role": p.role, "source": SOURCE, "email": bool(p.email)}))
            made.append(u.id)
            new_ids[id(p)] = u.id
        teams_made, members_made = _apply_teams(db, sp, new_ids)
        after = _snapshot(db)
        if any(after.get(i) != v for i, v in before.items()):
            raise StaffImportAborted("არსებული მომხმარებლის მონაცემი შეიცვლებოდა — ჩაწერა არ მოხდა")
        ta = _team_snapshot(db)
        if any(ta.get(k) != v for k, v in teams_before.items()):
            raise StaffImportAborted("არსებული გუნდი / კავშირი შეიცვლებოდა — ჩაწერა არ მოხდა")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    return {"created": len(create), "created_no_email": len(no_email), "skipped_existing": len(sp.by("exists")),
            "teams_created": teams_made, "members_added": members_made,
            "left_unresolved": len(sp.unresolved)}


def _team_snapshot(db) -> dict:
    """არსებული გუნდები და წევრობები — ჩაწერამდე და შემდეგ ერთნაირი უნდა იყოს (მხოლოდ ახალი ემატება)."""
    out = {("t", t.id): (t.name, t.kind, t.manager_id, t.active)
           for t in db.scalars(select(Team).execution_options(populate_existing=True))}
    out.update({("m", m.id): (m.team_id, m.user_id, m.valid_from, m.valid_to, m.source)
                for m in db.scalars(select(TeamMember).execution_options(populate_existing=True))})
    return out


def _apply_teams(db, sp: StaffPlan, new_ids: dict) -> tuple:
    """ახალი გუნდები (create) და ახალი კავშირები (add). არსებული არაფერი იცვლება."""
    today, teams_made, members_made = dt.date.today(), 0, 0
    for t in sp.teams:
        if t.action not in TEAM_ACTIVE:
            continue
        tid = t.team_id
        if t.action == "create":
            mid = t.manager.user_id or new_ids.get(id(t.manager))
            if mid is None:
                raise StaffImportAborted("გუნდის მენეჯერის ანგარიში ვერ მოიძებნა — ჩაწერა არ მოხდა")
            team = Team(name=t.manager.name, kind="field", manager_id=mid, active=True)
            db.add(team)
            db.flush()
            tid, teams_made = team.id, teams_made + 1
            db.add(AuditLog(actor_id=None, action="team_created", entity="team", entity_id=tid,
                            detail={"manager_id": mid, "source": TEAM_SOURCE}))
        for x in t.add:
            uid = x.user_id or new_ids.get(id(x))
            if uid is None:
                raise StaffImportAborted("ამზომველის ანგარიში ვერ მოიძებნა — ჩაწერა არ მოხდა")
            db.add(TeamMember(team_id=tid, user_id=uid, valid_from=today, source=TEAM_SOURCE))
            members_made += 1
        db.flush()
    return teams_made, members_made
