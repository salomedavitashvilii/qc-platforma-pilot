# -*- coding: utf-8 -*-
"""
სიების ერთიანი ფილტრი (T-011): `/qc`, `/field`, `/qc/disagreements`, `/checked`.

ლუკას გადაწყვეტილება (`docs/OPEN_QUESTIONS.md`, „სიების ფილტრები“, 2026-10-26) — ერთი წესი ყველა სიაში:

  • თარიღი — ნახაზის შეტანა (`drawing_date`); „დან“ ჩათვლით, „მდე“ — არა (01.01–02.01 → მხოლოდ 01.01).
    from ≥ to → შედეგი ცარიელია (`empty_range`).
  • ზონა — რამდენიმე, მძიმით ან ჰარით (`50, 73`); სექტორი — მხოლოდ ზონასთან ერთად (`39` ან `43.39`).
  • მენეჯერი / ამზომველი — id ან სახელის ნაწილი; მენეჯერის არჩევისას ამზომველები — მისი გუნდი.
  • ოპერატორი — id; ველის როლებზე იგნორდება და სია ცარიელია (კონტროლი ანონიმურია, T-015).
  • გვერდზე `D.PAGE_SIZE_OPTIONS`-იდან ერთი (5 / 10 / 15 / 20 / 25); სხვა მნიშვნელობა → `D.PAGE_SIZE_DEFAULT` (T-068a).

ფილტრი ყოველთვის უკვე scope-ით შეზღუდულ მოთხოვნას ემატება — სხვისი ოქმი ფილტრით არ ჩანს.
"""
import datetime as dt
import re

from sqlalchemy import exists, false, or_, select, true
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import True_

from .. import domain as D
from .. import scope
from . import list_cache
from ..models import ItemPerson, QcItem, Team, TeamMember, User

KEYS = ("protocol", "cad", "date_from", "date_to", "zone", "sector", "manager", "surveyor",
        "operator", "verdict", "response", "kind")
LIMITED_KEYS = ("protocol", "cad", "kind")      # ოპერატორის „გასავლელი“ (kind — ჩანართის ჩიპი)
SEARCH_KEYS = ("protocol", "cad", "verdict", "date_from", "date_to")
_SPLIT = re.compile(r"[,\s]+")


def page_size(raw) -> int:
    """T-068a: მხოლოდ D.PAGE_SIZE_OPTIONS; არასწორი / სიაში არარსებული (მაგ. 12, 30, 100) → ნაგულისხმევი 10."""
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return D.PAGE_SIZE_DEFAULT
    return n if n in D.PAGE_SIZE_OPTIONS else D.PAGE_SIZE_DEFAULT


def _date(s):
    try:
        return dt.date.fromisoformat((s or "").strip())
    except ValueError:
        return None


def _tokens(s):
    return [t for t in _SPLIT.split((s or "").strip()) if t]


def _sector(token, zones):
    """`43.39` → [`43.39`]; `39` → ყოველ მითითებულ ზონაზე (`50.39`, `73.39`)."""
    if "." in token:
        z, s = token.split(".", 1)
        return [f"{z.zfill(2)}.{s.zfill(2)}"]
    return [f"{z}.{token.zfill(2)}" for z in zones]


def _person(kind, cond):
    """EXISTS ოქმის ადამიანებში — ერთი ოქმი რამდენჯერმე არ ბრუნდება (ალიასი — scope-ის მსგავსად)."""
    ip = aliased(ItemPerson)
    return exists().where(ip.item_id == QcItem.id, ip.kind == kind, cond(ip)).correlate(QcItem)


def _users_like(like):
    return select(User.id).where(User.full_name.like(like))


class ListFilter:
    """
    `ListFilter(ctx, request.query_params, limited=…, show_status=…, per=…)`:
    `apply(stmt)` — WHERE პირობები; `context(db, base)` — შაბლონის `flt` (კონტრაქტი — T-011, ბრიფი).
    `per` (T-068a) — გვერდის ზომა უკვე არჩეული (routes/common.per_page: query → cookie → 10); None → `params["per"]`.
    """

    def __init__(self, ctx, params, limited=False, show_status=True, per=None):
        self.field = ctx.role in D.FIELD_ROLES
        self._viewer = list_cache.viewer_key(ctx)        # 🔐 ქეშის გასაღები (T-036): როლი / მომხმარებელი / View As / მონაცვლე
        self._cacheable = list_cache.cacheable(ctx)       # 🔐 Codex Q3 P1: მხოლოდ „ყველა ოქმის“ როლები
        self.limited = limited
        self.show_status = show_status and not limited
        self.per = page_size(params.get("per") if per is None else per)
        v = {k: (params.get(k) or "").strip() for k in KEYS}

        d_from, d_to = _date(v["date_from"]), _date(v["date_to"])
        v["date_from"] = d_from.isoformat() if d_from else ""
        v["date_to"] = d_to.isoformat() if d_to else ""
        self.zones = [t.zfill(2) for t in _tokens(v["zone"])]
        v["zone"] = ", ".join(self.zones)
        self.sectors = sorted({s for t in _tokens(v["sector"]) for s in _sector(t, self.zones)}) \
            if self.zones else []
        v["sector"] = ", ".join(_tokens(v["sector"])) if self.zones else ""
        if not v["operator"].isdigit() or self.field:
            v["operator"] = ""
        if v["verdict"] not in D.VERDICTS or not self.show_status:
            v["verdict"] = ""
        if v["response"] not in D.RESPONSE_LABELS:
            v["response"] = ""
        if v["kind"] not in (D.SYSTEMATIC, D.SPORADIC):
            v["kind"] = ""
        if limited:
            v = {k: (v[k] if k in LIMITED_KEYS else "") for k in KEYS}
            d_from = d_to = None
            self.zones = self.sectors = []
        self.values = v
        self.d_from, self.d_to = d_from, d_to
        self.empty_range = bool(d_from and d_to and d_from >= d_to)

    @property
    def searching(self) -> bool:
        """ძებნა ან სტატუსის / თარიღის ფილტრი — ველის სიაში დახურულიც ჩანს (T-007 Q-02)."""
        return self.empty_range or any(self.values[k] for k in SEARCH_KEYS)

    def apply(self, stmt):
        v = self.values
        if self.empty_range:
            return stmt.where(false())
        if v["protocol"]:
            stmt = stmt.where(QcItem.protocol_number.like(v["protocol"] + "%"))
        if v["cad"]:
            stmt = stmt.where(QcItem.cadcode.like(v["cad"] + "%"))
        if v["kind"]:
            stmt = stmt.where(QcItem.kind == v["kind"])
        if self.zones:
            stmt = stmt.where(QcItem.zone.in_(self.zones))
        if self.sectors:
            stmt = stmt.where(QcItem.sector.in_(self.sectors))
        if v["manager"].isdigit():
            mid = int(v["manager"])
            stmt = stmt.where(scope.items_of("field_manager_id", D.P_MANAGER, mid))
        elif v["manager"]:
            like = f"%{v['manager']}%"
            stmt = stmt.where(or_(QcItem.field_manager_id.in_(_users_like(like)), _person(
                D.P_MANAGER, lambda ip: or_(ip.name.like(like), ip.user_id.in_(_users_like(like))))))
        if v["surveyor"].isdigit():
            sid = int(v["surveyor"])
            stmt = stmt.where(scope.items_of("protocol_creator_id", D.P_SURVEYOR, sid))
        elif v["surveyor"]:
            like = f"%{v['surveyor']}%"
            stmt = stmt.where(or_(
                QcItem.protocol_creator_name.like(like), QcItem.protocol_creator_id.in_(_users_like(like)),
                _person(D.P_SURVEYOR, lambda ip: or_(ip.name.like(like), ip.user_id.in_(_users_like(like))))))
        if v["operator"]:
            stmt = stmt.where(QcItem.operator_id == int(v["operator"]))
        if v["verdict"]:
            stmt = stmt.where(QcItem.verdict == v["verdict"])
        if v["response"]:
            stmt = stmt.where(QcItem.field_response == v["response"])
        if self.d_from:
            stmt = stmt.where(QcItem.drawing_date >= dt.datetime.combine(self.d_from, dt.time.min))
        if self.d_to:
            stmt = stmt.where(QcItem.drawing_date < dt.datetime.combine(self.d_to, dt.time.min))
        return stmt

    def context(self, db, base, names=True):
        """
        `flt` შაბლონისთვის. `base` — სიის საწყისი `select(QcItem)` (scope + სიის პირობა, მომხმარებლის
        ფილტრის გარეშე): არჩევანის სიებში მხოლოდ ის ხალხია, ვისი ოქმებიც ამ სიაში ჩანს.
        `names=False` (T-036, HTMX — მხოლოდ ცხრილი) — იგივე კონტრაქტი, არჩევანის სიები ცარიელია (SQL არა).
        """
        managers, surveyors, operators = [], [], []
        if names and not self.limited:
            where = base.whereclause if base.whereclause is not None else true()
            managers = self._names(db, item_users(QcItem.field_manager_id, where), label="managers")
            surveyors = self._names(db, person_users(D.P_SURVEYOR, where), self._team(db), label="surveyors")
            if not self.field:
                operators = self._names(db, item_users(QcItem.operator_id, where), label="operators")
        return {"values": dict(self.values), "managers": managers, "surveyors": surveyors,
                "operators": operators, "show_operator": not self.field,
                "show_status": self.show_status, "limited": self.limited, "per": self.per,
                "empty_range": self.empty_range}

    def _team(self, db):
        """
        არჩეული მენეჯერის გუნდები: id — ერთი მენეჯერი; ტექსტი — ყველა, ვისი სახელიც ემთხვევა (`LIKE`,
        როგორც ოქმების ფილტრში). მენეჯერი არ არის მითითებული → None (შევიწროება არა).
        """
        m = self.values["manager"]
        if not m:
            return None
        return team_members([int(m)] if m.isdigit() else _users_like(f"%{m}%"))

    def _names(self, db, cond, only=None, label=""):
        """არჩევანის სია — 60 წმ ქეშით (`services/list_cache`): გასაღები = მნახველი + სია + საბოლოო SQL და მისი
        პარამეტრები (scope, ჩანართი, kind, გუნდი, ფილტრი)."""
        q = select(User.id, User.full_name).where(cond)
        if only is not None:
            q = q.where(User.id.in_(only))
        q = q.order_by(User.full_name)
        if not self._cacheable:                          # scope-ით შეზღუდული როლი — ყოველთვის ბაზიდან, ახლა
            return [tuple(r) for r in db.execute(q).all()]
        key = ("flt", label, self._viewer, self.field, self.limited, list_cache.sql_key(db, q))
        return list_cache.get_or_compute(key, lambda: db.execute(q).all())


def _all_items(where) -> bool:
    """`where` = `true()` (მაგ. `select(QcItem).where(true())` → AsBoolean(True_))."""
    return isinstance(where, True_) or isinstance(getattr(where, "element", None), True_)


def item_users(column, where):
    """მომხმარებელი, ვისაც `where`-ის ოქმებში `column` (მენეჯერი / ოპერატორი) უჭირავს — `User.id IN (…)`."""
    return User.id.in_(select(column).where(where))


def person_users(kind, where):
    """მომხმარებელი, ვინც `where`-ის რომელიმე ოქმის ადამიანებშია `kind`-ით. `where` = ყველა ოქმი (QC მენეჯერი,
    ადმინი) → qc_items-თან JOIN საჭირო არ არის (item_people.item_id ყოველთვის არსებულ ოქმზეა, FK) — იგივე სია,
    ~100 ათასი სტრიქონის JOIN-ის გარეშე (წარმადობა, 2026-11-17)."""
    q = select(ItemPerson.user_id).where(ItemPerson.kind == kind, ItemPerson.user_id.is_not(None))
    if not _all_items(where):
        q = q.join(QcItem, QcItem.id == ItemPerson.item_id).where(where)
    return User.id.in_(q)


def team_members(manager_ids):
    """
    მენეჯერ(ებ)ის **ყველა** მოქმედი საველე გუნდის (`kind="field"`, `active`) მოქმედი წევრი (`valid_to is None`).
    `stats.team_surveyors` მხოლოდ პირველ გუნდს იღებს — აქ ყველა; IN-ით, დუბლიკატი არა.
    """
    return (select(TeamMember.user_id).join(Team, Team.id == TeamMember.team_id)
            .where(Team.manager_id.in_(manager_ids), Team.kind == "field", Team.active.is_(True),
                   TeamMember.valid_to.is_(None)))


def api_surveyors(db, ctx, manager):
    """
    `GET /api/filters/surveyors?manager=<id>` — მენეჯერის გუნდის ამზომველები.
    QC როლები, ადმინი, კოორდინატორი — ნებისმიერი მენეჯერი; საველე მენეჯერი — მხოლოდ საკუთარი; სხვა — [].
    """
    if not (manager or "").isdigit():
        return []
    mid = int(manager)
    if ctx.role == D.FIELD_MANAGER:
        allowed = mid == ctx.user.id
    else:
        allowed = ctx.role in (*D.QC_ROLES, D.COORDINATOR)
    if not allowed:
        return []
    rows = db.execute(select(User.id, User.full_name).where(User.id.in_(team_members([mid])))
                      .order_by(User.full_name, User.id)).all()
    return [{"id": i, "name": n} for i, n in rows]
