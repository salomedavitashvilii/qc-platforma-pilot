# -*- coding: utf-8 -*-
"""Admin · აუდიტის ჟურნალი: ფილტრი (მთელ ისტორიაზე, SQL-ში) და ქართული დასახელებები. მხოლოდ კითხვა — ჩანაწერი არ იცვლება.

ახალი მოქმედება ან ობიექტი აქ რომ არ იყოს, გვერდი მაინც მუშაობს: ჩანს ტექნიკური სახელი, ნეიტრალური ნიშნით."""
import datetime as dt
import json
import re
from dataclasses import dataclass

from sqlalchemy import and_, false, or_, select

from .. import domain as D
from ..models import AuditLog, User

INT_MAX = 2_147_483_647                       # PostgreSQL integer — უფრო დიდი ID ბაზაში ვერ იქნება
Q_MAX = 100
SYSTEM = "system"                             # user=system → ჩანაწერი მომხმარებლის გარეშე
INVALID = "invalid"                           # user=<არა ID> → 0 ჩანაწერი და შეტყობინება; სხვა ID-დ არასოდეს იქცევა
INVALID_LABEL = "არასწორი ID"
PRESETS = (("today", "დღეს", 1), ("7", "ბოლო 7 დღე", 7), ("30", "ბოლო 30 დღე", 30))

# ── დასახელებები: ჯგუფი → {მოქმედება: (წარწერა, ტონი)} ──────────────────────────────────────────
# ტონი: info — წვდომა / ნახვა, good — შეიქმნა / დადასტურდა, edit — შეიცვალა, warn — დაბრუნდა / გაუქმდა, bad — წაიშალა / უარი
GROUPS = {
    "შესვლა და როლები": {
        "login": ("შესვლა", "info"),
        "login_denied": ("შესვლა უარყოფილია", "bad"),
        "role_switch": ("როლის გადართვა", "info"),
        "view_as_start": ("მომხმარებლის ხედი ჩაირთო", "info"),
        "view_as_stop": ("მომხმარებლის ხედი გამოირთო", "info"),
    },
    "მომხმარებლები და გუნდები": {
        "user_created": ("მომხმარებელი დაემატა", "good"),
        "user_updated": ("მომხმარებელი შეიცვალა", "edit"),
        "user_imported": ("მომხმარებელი იმპორტით დაემატა", "good"),
        "user_email_attached": ("ელფოსტა მიება იმპორტით", "edit"),
        "user_personal_id_set": ("პირადი ნომერი შეიცვალა", "edit"),
        "user_pid_import": ("პირადი ნომრების იმპორტი", "edit"),
        "pid_linked": ("ოქმი მიება პირადი ნომრით", "good"),
        "pid_link_ambiguous": ("პირადი ნომერი რამდენიმე ანგარიშს აქვს", "warn"),
        "person_alias_added": ("სახელის ვარიანტი დაემატა", "good"),
        "bootstrap_admin": ("პირველი ადმინისტრატორი შეიქმნა", "good"),
        "team_created": ("გუნდი დაემატა", "good"),
        "deputy_assigned": ("მონაცვლე დაინიშნა", "good"),
        "deputy_revoked": ("მონაცვლეობა გაუქმდა", "warn"),
    },
    "პარამეტრები": {
        "settings_updated": ("პარამეტრები შეიცვალა", "edit"),
        "code_updated": ("ხარვეზის კოდი შეიცვალა", "edit"),
        "pilot_import_people_set": ("იმპორტის პილოტის წევრები შეიცვალა", "edit"),
        "mail_broadcast": ("შეტყობინება გაეგზავნა მომხმარებლებს", "info"),
        "demo_build": ("დემო ბაზა აეწყო", "info"),
    },
    "განაწილება": {
        "distribution_confirmed": ("განაწილება დადასტურდა", "good"),
        "sporadic_distributed": ("სპორადული განაწილდა", "good"),
        "manager_override": ("ამზომველის მენეჯერი მიეთითა ხელით", "edit"),
        "manager_override_removed": ("ხელით მითითებული მენეჯერი მოიხსნა", "warn"),
        "desktop_distribution_confirmed": ("განაწილება Desktop-იდან დადასტურდა", "good"),
        "desktop_distribution_rolled_back": ("Desktop-ის განაწილება გაუქმდა", "warn"),
    },
    "განაწილების აუზი": {
        "desktop_pool_uploaded": ("აუზი აიტვირთა Desktop-იდან", "good"),
        "desktop_pool_rolled_back": ("აუზის ატვირთვა გაუქმდა", "warn"),
        "pool_settings_set": ("აუზის პარამეტრები შეიცვალა", "edit"),
        "pool_mission_created": ("მივლინება დაემატა", "good"),
        "pool_mission_updated": ("მივლინება შეიცვალა", "edit"),
        "pool_mission_toggled": ("მივლინება ჩაირთო / გამოირთო", "edit"),
        "pool_rule_set": ("აუზის წესი შეინახა", "edit"),
        "pool_rule_deleted": ("აუზის წესი წაიშალა", "bad"),
        "pool_refill_all": ("რიგები შეივსო აუზიდან", "good"),
        "pool_item_removed": ("ოქმი ამოიშალა აუზიდან", "warn"),
        "pool_returned": ("ოქმები დაბრუნდა აუზში", "warn"),
        "pool_blocks_removed": ("ბლოკები წაიშალა აუზიდან", "bad"),
        "pool_restore_granted": ("აღდგენის კოდი გაიცა", "good"),
        "pool_restore_revoked": ("აღდგენის კოდი გაუქმდა", "warn"),
    },
    "იმპორტი და ექსპორტი": {
        "distributor_import_confirmed": ("განაწილების ფაილის იმპორტი დადასტურდა", "good"),
        "distributor_import_rolled_back": ("განაწილების ფაილის იმპორტი გაუქმდა", "warn"),
        "legacy_xlsx_import": ("ისტორიული ხარვეზები გადმოვიდა", "good"),
        "legacy_xlsx_rollback": ("ისტორიული იმპორტი გაუქმდა", "warn"),
        "legacy_review_dry_run": ("ისტორიული ფაილი შემოწმდა", "info"),
        "legacy_review_book_export": ("ისტორიული ფაილი ჩამოიტვირთა", "info"),
        "legacy_people_export": ("ისტორიული სახელები ჩამოიტვირთა", "info"),
    },
    "ოქმები": {
        "surveyors_changed": ("ამზომველები შეიცვალა", "edit"),
        "sporadic_surveyor_assigned": ("ამზომველი მიეთითა (სპორადული)", "edit"),
        "verdict_change_requested": (D.EVENT_LABELS["verdict_change_requested"], "edit"),
        "approve_verdict_change": (D.EVENT_LABELS["verdict_change_approved"], "good"),
        "reject_verdict_change": (D.EVENT_LABELS["verdict_change_rejected"], "bad"),
        "decision_change_requested": (D.EVENT_LABELS["decision_change_requested"], "edit"),
        "decision_change_applied": ("გადაწყვეტილების შეცვლის მოთხოვნა შესრულდა", "good"),
        "decision_changed": (D.EVENT_LABELS["decision_changed"], "edit"),
        "decision_change_rejected": (D.EVENT_LABELS["decision_change_rejected"], "bad"),
        "decision_change_void": (D.EVENT_LABELS["decision_change_void"], "warn"),
        "qc_closed_no_fix": (D.EVENT_LABELS["qc_closed_no_fix"], "edit"),
        "qcm_returned_to_operator": ("დაუბრუნდა QC ოპერატორს", "warn"),
        "operator_returned_to_field": (D.EVENT_LABELS["operator_returned_to_field"], "warn"),
        "return_note_edited": (D.EVENT_LABELS["return_note_edited"], "edit"),
        "operator_dispute_stand": (D.EVENT_LABELS["operator_dispute_stand"], "edit"),
        "operator_dispute_field_right": (D.EVENT_LABELS["operator_dispute_field_right"], "good"),
        "item_reverted": ("ოქმი დაბრუნდა წინა მდგომარეობაში", "warn"),
        "delete_requested": (D.EVENT_LABELS["delete_requested"], "warn"),
        "delete_rejected": (D.EVENT_LABELS["delete_rejected"], "bad"),
        "archived": (D.EVENT_LABELS["archived"], "bad"),
        "restored": (D.EVENT_LABELS["restored"], "good"),
    },
    "გეგმა და რეპორტი": {
        "plan_adjustment_added": ("გეგმის კორექტირება დაემატა", "good"),
        "plan_adjustment_edited": ("გეგმის კორექტირება შეიცვალა", "edit"),
        "plan_adjustment_revoked": ("გეგმის კორექტირება გაუქმდა", "warn"),
        "report_adjustment_added": ("რეპორტის კორექტირება დაემატა", "good"),
        "report_adjustment_revoked": ("რეპორტის კორექტირება გაუქმდა", "warn"),
    },
    "Pre-QC": {
        "preqc_token_issued": ("ტოკენი გაიცა", "good"),
        "preqc_token_owner": ("ტოკენის მფლობელი შეიცვალა", "edit"),
        "preqc_token_revoked": ("ტოკენი გაუქმდა", "warn"),
        "preqc_name_approved": ("სახელის კავშირი დადასტურდა", "good"),
        "preqc_name_revoked": ("სახელის კავშირი გაუქმდა", "warn"),
        "preqc_f2_view": ("F2 ტექსტი ნახეს", "info"),
        "preqc_finding_review": ("საეჭვო ხარვეზის გადაწყვეტილება", "edit"),
        "preqc_rule_tier": ("ხარვეზის წესის დონე შეიცვალა", "edit"),
        "preqc_review_cutoff": ("ძველი ხარვეზები დაარქივდა", "warn"),
        "preqc_results_deleted": ("Pre-QC შედეგები წაიშალა", "bad"),
    },
}
OTHER_GROUP = "სხვა"
ACTIONS = {code: (label, tone, group) for group, items in GROUPS.items() for code, (label, tone) in items.items()}
ENTITIES = {
    "user": "მომხმარებელი", "person": "ამზომველი (სახელით)", "team": "გუნდი", "manager_deputy": "მონაცვლეობა",
    "settings": "პარამეტრები", "setting": "პარამეტრი", "defect_code": "ხარვეზის კოდი", "database": "ბაზა", "mail": "შეტყობინება",
    "qc_item": "ოქმი", "distribution_run": "განაწილება", "sporadic_import": "სპორადულის იმპორტი", "import_run": "იმპორტი",
    "dist_pool": "აუზი", "dist_pool_item": "აუზის ოქმი", "dist_pool_upload": "აუზის ატვირთვა", "dist_pool_mission": "მივლინება",
    "dist_pool_rule": "აუზის წესი", "dist_pool_restore_grant": "აუზის აღდგენის კოდი", "report_adjustment": "გეგმის კორექტირება",
    "preqc_token": "Pre-QC ტოკენი", "preqc_name_mapping": "Pre-QC სახელის კავშირი", "preqc_rule": "Pre-QC წესი",
    "preqc_review": "Pre-QC განხილვა", "preqc_finding": "Pre-QC ხარვეზი", "preqc_f2": "Pre-QC F2 ტექსტი",
    "preqc_results": "Pre-QC შედეგები",
}


def action_label(code) -> str:
    return ACTIONS[code][0] if code in ACTIONS else D.EVENT_LABELS.get(code, code)


def action_tone(code) -> str:
    return ACTIONS[code][1] if code in ACTIONS else "none"


def split_entity(entity):
    """„preqc_f2:pqv1-…“ → (ტიპი, მითითება). ჩვეულებრივ ობიექტს მითითება არ აქვს — მისი ID `entity_id`-შია."""
    kind, _, ref = (entity or "").partition(":")
    return kind, ref


def entity_label(kind) -> str:
    return ENTITIES.get(kind, kind)


# ── დეტალები ─────────────────────────────────────────────────────────────────────────────────
def preview(detail, limit=160) -> str:
    """ერთი სტრიქონი ცხრილისთვის: „role: admin · email: …“."""
    if not detail:
        return ""
    if not isinstance(detail, dict):
        text = json.dumps(detail, ensure_ascii=False)
    else:
        text = " · ".join(f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}" for k, v in detail.items())
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def pretty(detail) -> str:
    return json.dumps(detail, ensure_ascii=False, indent=2)


def exact(at) -> str:
    """დრო წამებით, თბილისის დროით (ცხრილში წამი არ ჩანს)."""
    from .. import templating as T
    aware = at if at.tzinfo else (at.replace(tzinfo=T.LOCAL_TZ) if T.LOCAL_TZ is not None else at.astimezone())
    return aware.astimezone(T.TBILISI).strftime("%d.%m.%Y %H:%M:%S")


# ── ფილტრი ───────────────────────────────────────────────────────────────────────────────────
def today():
    from .. import templating as T
    return dt.datetime.now(T.TBILISI).date()


def _midnight(day):
    """თბილისის შუაღამე → ბაზის დრო (naive, სერვერის ზონა — იხ. templating.local_dt)."""
    from .. import templating as T
    return dt.datetime.combine(day, dt.time(), T.TBILISI).astimezone(T.LOCAL_TZ).replace(tzinfo=None)


def preset_days(key):
    """(დასაწყისი, დასასრული) ჩათვლით | None."""
    for k, _, n in PRESETS:
        if k == key:
            return today() - dt.timedelta(days=n - 1), today()
    return None


def _day(raw):
    """(თარიღი | None, შეცდომა)."""
    raw = (raw or "").strip()
    if not raw:
        return None, False
    try:
        day = dt.date.fromisoformat(raw)
    except ValueError:
        return None, True
    return (day, False) if 2000 <= day.year <= 2100 else (None, True)


def _clean(raw) -> str:
    """ზედმეტი ჰარების გარეშე. 🔒 არასოდეს იჭრება: მოჭრილი ID ან კოდი სხვა, ნამდვილ მნიშვნელობად იქცეოდა. მართვის
    სიმბოლო (NUL — PostgreSQL-ის შეცდომა) U+FFFD-ით იცვლება და არა ამოღებით — „\\x0012“ 12 არ არის."""
    return " ".join(re.sub(r"[\x00-\x08\x0e-\x1f\x7f]", "\ufffd", raw or "").split())


@dataclass
class Filter:
    q: str = ""
    day_from: dt.date | None = None
    day_to: dt.date | None = None
    user: str = ""
    action: str = ""
    entity: str = ""
    range: str = ""                           # სწრაფი პერიოდი; დღეები ყოველ მოთხოვნაზე თავიდან ითვლება
    bad_date: bool = False

    @property
    def params(self) -> dict:
        """ბმულებისთვის. სწრაფი პერიოდი სახელით რჩება და არა თარიღებით — შუაღამის შემდეგ ღია გვერდიც სწორია."""
        day = lambda d: d.isoformat() if d and not self.range else ""
        return {"q": self.q, "range": self.range, "from": day(self.day_from), "to": day(self.day_to), "user": self.user,
                "action": self.action, "entity": self.entity}

    @property
    def active(self) -> bool:
        return any(self.params.values())

    @property
    def preset(self):
        return next((k for k, _, _ in PRESETS if (self.day_from, self.day_to) == preset_days(k)), None)


def parse(params) -> Filter:
    """`range=today|7|30` — სწრაფი არჩევანი (from / to-ს ანაცვლებს; დღე გახსნისას ითვლება, ბმული არ ძველდება)."""
    f = Filter(q=_clean(params.get("q")), user=_user(params.get("user")), action=_clean(params.get("action")),
               entity=_clean(params.get("entity")))
    days = preset_days(params.get("range"))
    if days:
        f.range, (f.day_from, f.day_to) = params.get("range"), days
    else:
        f.day_from, bad1 = _day(params.get("from"))
        f.day_to, bad2 = _day(params.get("to"))
        f.bad_date = bad1 or bad2
        if f.day_from and f.day_to and f.day_from > f.day_to:
            f.day_from, f.day_to = f.day_to, f.day_from
    return f


def _int(raw):
    """ID | None (არა რიცხვი ან ძალიან დიდი — ბაზამდე არ მიდის). წინა ნულები, რამდენიც არ უნდა იყოს, მნიშვნელობას არ ცვლის."""
    if not re.fullmatch(r"[0-9]+", raw):
        return None
    digits = raw.lstrip("0") or "0"
    return int(digits) if len(digits) <= len(str(INT_MAX)) and int(digits) <= INT_MAX else None


def _user(raw) -> str:
    """"" | SYSTEM | ID ერთი სახით („007“ → „7“) | INVALID: ფილტრს, ფორმას, ნიშანსა და ბმულებს ერთი მნიშვნელობა აქვს."""
    raw = _clean(raw)
    if raw in ("", SYSTEM):
        return raw
    n = _int(raw)
    return INVALID if n is None else str(n)


def _search(q):
    """მომხმარებელი (სახელი ნებისმიერი რიგით, ელფოსტა), ობიექტის ID, IP. მხოლოდ რიცხვი — ზუსტი ID და არა IP-ის ნაწილი."""
    if re.fullmatch(r"#?\s*[0-9]+", q):
        n = _int(q.lstrip("# "))
        return AuditLog.entity_id == n if n is not None else false()
    if len(q) > Q_MAX:                                             # ფორმა ამაზე გრძელს არ იღებს; მოჭრა სხვა ძებნა იქნებოდა
        return false()
    people = select(User.id).where(or_(and_(*(User.full_name.icontains(w, autoescape=True) for w in q.split())),
                                       User.email.icontains(q, autoescape=True)))
    conds = [AuditLog.actor_id.in_(people),
             # უარყოფილ შესვლას მომხმარებელი არ აქვს — ელფოსტა დეტალშია
             and_(AuditLog.action == "login_denied", AuditLog.detail["email"].as_string().icontains(q, autoescape=True))]
    if re.fullmatch(r"[0-9a-fA-F.:]+", q) and ("." in q or ":" in q):
        conds.append(AuditLog.ip.contains(q, autoescape=True))
    if len(q) >= 4:                                                # ობიექტის ტექსტური ID: „preqc_f2:pqv1-…“
        conds.append(and_(AuditLog.entity.contains(":"), AuditLog.entity.contains(q, autoescape=True)))
    return or_(*conds)


def statement(f: Filter):
    stmt = select(AuditLog)
    if f.day_from:
        stmt = stmt.where(AuditLog.at >= _midnight(f.day_from))
    if f.day_to:
        stmt = stmt.where(AuditLog.at < _midnight(f.day_to + dt.timedelta(days=1)))
    if f.user == SYSTEM:
        stmt = stmt.where(AuditLog.actor_id.is_(None))
    elif f.user:
        n = _int(f.user)
        stmt = stmt.where(AuditLog.actor_id == n if n is not None else false())
    if f.action:
        stmt = stmt.where(AuditLog.action == f.action)
    if f.entity:
        stmt = stmt.where(or_(AuditLog.entity == f.entity, AuditLog.entity.startswith(f.entity + ":", autoescape=True)))
    if f.q:
        stmt = stmt.where(_search(f.q))
    return stmt.order_by(AuditLog.id.desc())


# ── არჩევანი და აქტიური ფილტრები ─────────────────────────────────────────────────────────────
def options(db, f: Filter) -> dict:
    """მხოლოდ ის, რაც ჟურნალში ნამდვილად არის (და ახლა არჩეული)."""
    users = db.execute(select(User.id, User.full_name, User.email)
                       .where(or_(User.id.in_(select(AuditLog.actor_id).where(AuditLog.actor_id.is_not(None)).distinct()),
                                  User.id == (_int(f.user) or 0)))
                       .order_by(User.full_name, User.id)).all()
    codes = set(db.scalars(select(AuditLog.action).distinct())) | ({f.action} if f.action else set())
    order = [*GROUPS, OTHER_GROUP]
    groups = {g: [] for g in order}
    for code in codes:
        groups[ACTIONS[code][2] if code in ACTIONS else OTHER_GROUP].append((code, action_label(code)))
    kinds = {split_entity(e)[0] for e in db.scalars(select(AuditLog.entity).where(AuditLog.entity.is_not(None)).distinct())}
    kinds |= {f.entity}
    unknown = f.user if f.user and f.user != SYSTEM and all(str(u.id) != f.user for u in users) else ""
    return {"users": users, "unknown_user": unknown, "unknown_label": INVALID_LABEL if unknown == INVALID else f"#{unknown}", "actions": [(g, sorted(groups[g], key=lambda x: x[1])) for g in order if groups[g]],
            "entities": sorted(((k, entity_label(k)) for k in kinds if k), key=lambda x: x[1])}


def chips(f: Filter, opts: dict) -> list:
    """[(წარწერა, მნიშვნელობა, მოსახსნელი პარამეტრები)]."""
    out = []
    if f.q:
        out.append(("ძებნა", f.q, ("q",)))
    if f.day_from or f.day_to:
        a, b = (d.strftime("%d.%m.%Y") if d else None for d in (f.day_from, f.day_to))
        name = next((label for k, label, _ in PRESETS if k == f.preset), None)
        out.append(("პერიოდი", name or (a if a == b else f"{a} – {b}" if a and b else f"{a}-დან" if a else f"{b}-მდე"), ("range", "from", "to")))
    if f.user:
        name = next((u.full_name for u in opts["users"] if str(u.id) == f.user), None)
        out.append(("მომხმარებელი", "სისტემა" if f.user == SYSTEM else name or opts["unknown_label"], ("user",)))
    if f.action:
        out.append(("მოქმედება", action_label(f.action), ("action",)))
    if f.entity:
        out.append(("ობიექტი", entity_label(f.entity), ("entity",)))
    return out
