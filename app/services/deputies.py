# -*- coding: utf-8 -*-
"""
მენეჯერის დროებითი მონაცვლე (2026-11-19, სალომე).

  • საველე მენეჯერის მონაცვლე — მხოლოდ ამზომველი; QC მენეჯერის მონაცვლე — მხოლოდ QC ოპერატორი. სხვა — არა.
  • დანიშნავს / გააუქმებს: მენეჯერი — საკუთარს; ადმინი — ორივე ტიპისას. მონაცვლის რეჟიმში დანიშვნა არ შეიძლება
    (ჯაჭვი არა); View As — ჩაწერა ისედაც დაბლოკილია (main.csrf_guard).
  • პერიოდი სავალდებულოა [starts_at, ends_at). უფლება მოწმდება **ყოველ მოთხოვნაზე** (security.current) — ვადის
    გასვლა / გაუქმება / შეცვლა მაშინვე მოქმედებს, უკვე გახსნილ სესიაშიც; scheduled job არ სჭირდება.
  • მონაცვლე ინარჩუნებს საკუთარ როლს; მენეჯერის როლი — დროებით, როლის გადამრთველში. მუდმივი როლი არ იცვლება.
  • scope: საველე მენეჯერის მონაცვლე — მხოლოდ ჩანაცვლებული მენეჯერის ოქმები (acting_for_id → scope / workflow);
    QC მენეჯერის — QC მენეჯერის (გლობალური) წვდომა. მოვლენები / audit — რეალური შემსრულებლის (მონაცვლის) სახელით.
  • ჯაჭვი არა: მონაცვლე არ შეიძლება იყოს თავად მენეჯერი (ამ ტიპის როლით) ან სხვისი მოქმედი/მომავალი მენეჯერი
    ამ პერიოდში; ერთ მენეჯერს ერთ პერიოდში — ერთი მონაცვლე; ერთ მონაცვლეს — ერთი მენეჯერი.
ცხრილი — მხოლოდ migration (scripts/migrate_deputies.py); მის გარეშე ფუნქცია უბრალოდ გამორთულია.
"""
import datetime as dt

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import selectinload

from .. import domain as D
from ..models import AuditLog, ManagerDeputy, Team, TeamMember, User

TABLES = ("manager_deputies",)
DEPUTY_ROLE = {D.FIELD_MANAGER: D.SURVEYOR, D.QC_MANAGER: D.QC_OPERATOR}     # მენეჯერის როლი → მონაცვლის როლი
KIND_LABELS = {D.FIELD_MANAGER: "საველე მენეჯერი", D.QC_MANAGER: "QC მენეჯერი"}
MAX_DAYS = 30                                    # მაქსიმალური ხანგრძლივობა (სალომე, 2026-11-19)
_PRESENT = {}


class DeputyError(Exception):
    """მომხმარებლისთვის გასაგები შეცდომა."""


def present(db) -> bool:
    """ცხრილი არსებობს? (migration-მდე — ფუნქცია გამორთულია, არცერთი მოთხოვნა არ ვარდება)."""
    key = str(db.get_bind().url)
    if key not in _PRESENT:
        from sqlalchemy import inspect
        _PRESENT[key] = inspect(db.connection()).has_table("manager_deputies")   # მოთხოვნის კავშირით (2026-11-24)
    return _PRESENT[key]


def _now():
    return dt.datetime.now()


def _active_q(now):
    return and_(ManagerDeputy.revoked_at.is_(None), ManagerDeputy.starts_at <= now, ManagerDeputy.ends_at > now)


def _overlap(starts, ends):
    return and_(ManagerDeputy.revoked_at.is_(None), ManagerDeputy.starts_at < ends, ManagerDeputy.ends_at > starts)


def acting(db, user, role, now=None):
    """მოქმედი მონაცვლეობა: user (მონაცვლე) role-ში (მენეჯერის როლი) → ManagerDeputy ან None. ყოველ მოთხოვნაზე."""
    if role not in DEPUTY_ROLE or role in user.role_set or DEPUTY_ROLE[role] not in user.role_set or not present(db):
        return None
    a = db.scalar(select(ManagerDeputy).where(ManagerDeputy.deputy_id == user.id, ManagerDeputy.kind == role,
                                              _active_q(now or _now())).limit(1))
    if a is None:
        return None
    p = db.get(User, a.principal_id)                      # მენეჯერი ჯერ კიდევ აქტიურია და ამ როლით?
    if p is None or not p.active or role not in p.role_set:
        return None
    # Codex NO-GO (2026-11-19): საველე მონაცვლე — მხოლოდ სანამ მენეჯრის აქტიური ველის გუნდის წევრია; გუნდიდან გასვლა /
    # გუნდის გამორთვა უფლებას მაშინვე წყვეტს (ყოველ მოთხოვნაზე, გახსნილ სესიაშიც)
    if role == D.FIELD_MANAGER and a.deputy_id not in team_surveyor_ids(db, a.principal_id):
        return None
    return a


def offered_roles(db, user, now=None) -> list:
    """როლის გადამრთველისთვის: მენეჯერის როლები, რომლებიც user-ს ახლა მონაცვლეობით აქვს."""
    return [r for r in DEPUTY_ROLE if acting(db, user, r, now) is not None]


def team_surveyor_ids(db, manager_id) -> set:
    """საველე მენეჯრის აქტიური (ველის) გუნდის წევრები — მონაცვლის დასაშვები წრე (სალომე, 2026-11-19)."""
    return set(db.scalars(select(TeamMember.user_id).join(Team, Team.id == TeamMember.team_id)
                          .where(Team.manager_id == manager_id, Team.kind == "field", Team.active.is_(True))))


def _check_people(db, kind, principal, deputy):
    if kind not in DEPUTY_ROLE:
        raise DeputyError("უცნობი მონაცვლეობის ტიპი.")
    if principal is None or not principal.active or kind not in principal.role_set:
        raise DeputyError(f"ჩასანაცვლებელი უნდა იყოს აქტიური {KIND_LABELS[kind]}.")
    need = DEPUTY_ROLE[kind]
    if deputy is None or not deputy.active or need not in deputy.role_set:
        raise DeputyError("მონაცვლე უნდა იყოს აქტიური " + ("ამზომველი." if need == D.SURVEYOR else "QC ოპერატორი."))
    if deputy.id == principal.id:
        raise DeputyError("საკუთარი თავის მონაცვლედ დანიშვნა შეუძლებელია.")
    if kind in deputy.role_set:
        raise DeputyError(f"მონაცვლეს უკვე აქვს {KIND_LABELS[kind]}ის როლი.")
    if kind == D.FIELD_MANAGER and deputy.id not in team_surveyor_ids(db, principal.id):
        raise DeputyError("საველე მენეჯრის მონაცვლე უნდა იყოს ამ მენეჯრის გუნდის ამზომველი.")


def create(db, actor, actor_role, kind, principal_id, deputy_id, starts, ends, deputy_for=None, replace=False):
    """დანიშვნა (replace=True — მენეჯერის გადამფარავი მონაცვლეობა უქმდება იმავე ტრანზაქციაში = „შეცვლა“)."""
    if not present(db):
        raise DeputyError("ფუნქცია ჯერ არ არის ჩართული.")
    if deputy_for is not None:
        raise DeputyError("მონაცვლის რეჟიმში მონაცვლის დანიშვნა შეუძლებელია.")
    if actor_role != D.ADMIN and not (actor_role == kind and actor.id == principal_id):
        raise DeputyError("მონაცვლეს ნიშნავს მხოლოდ თავად მენეჯერი (საკუთარს) ან ადმინი.")
    if not isinstance(starts, dt.datetime) or not isinstance(ends, dt.datetime):
        raise DeputyError("მიუთითეთ დაწყებისა და დასრულების თარიღი და დრო.")
    if ends <= starts:
        raise DeputyError("დასრულება დაწყებაზე გვიან უნდა იყოს.")
    if ends <= _now():
        raise DeputyError("დასრულების დრო უკვე გასულია.")
    if ends - starts > dt.timedelta(days=MAX_DAYS):
        raise DeputyError(f"მონაცვლეობის მაქსიმალური ხანგრძლივობა {MAX_DAYS} დღეა.")
    # Codex NO-GO (2026-11-19): პარალელური დანიშვნა — ორივე მონაწილის მწკრივი იკეტება (SELECT … FOR UPDATE, id-ის
    # რიგით — deadlock-ის გარეშე) ტრანზაქციის ბოლომდე. გადაფარვის ყველა წესი ეხება ამ ორიდან ერთს (მენეჯერი / მონაცვლე /
    # ჯაჭვი), ამიტომ მეორე ტრანზაქცია ელოდება პირველის commit-ს და შემდეგ მის ჩანაწერს ხედავს (READ COMMITTED).
    _lock_people(db, principal_id, deputy_id)
    principal, deputy = db.get(User, principal_id), db.get(User, deputy_id)
    _check_people(db, kind, principal, deputy)
    # ჯაჭვი / ორაზროვნება — ამ პერიოდში
    if db.scalar(select(ManagerDeputy.id).where(_overlap(starts, ends), or_(
            ManagerDeputy.principal_id == deputy.id, ManagerDeputy.deputy_id == principal.id)).limit(1)):
        raise DeputyError("მონაცვლეობის ჯაჭვი დაუშვებელია (მონაცვლე თავად ანაცვლებს / ანაცვლებენ ამ პერიოდში).")
    if db.scalar(select(ManagerDeputy.id).where(_overlap(starts, ends), ManagerDeputy.kind == kind,
                                                ManagerDeputy.deputy_id == deputy.id).limit(1)):
        raise DeputyError("ეს თანამშრომელი ამ პერიოდში უკვე სხვა მენეჯერის მონაცვლეა.")
    clash = db.scalars(select(ManagerDeputy).where(_overlap(starts, ends), ManagerDeputy.kind == kind,
                                                   ManagerDeputy.principal_id == principal.id)).all()
    if clash and not replace:
        raise DeputyError("ამ პერიოდში მონაცვლე უკვე დანიშნულია — ჯერ გააუქმეთ ან აირჩიეთ „შეცვლა“.")
    for c in clash:
        _revoke(db, c, actor, actor_role, "replaced")
    a = ManagerDeputy(kind=kind, principal_id=principal.id, deputy_id=deputy.id, starts_at=starts, ends_at=ends,
                      created_by_id=actor.id)
    db.add(a)
    db.flush()
    db.add(AuditLog(actor_id=actor.id, action="deputy_assigned", entity="manager_deputy", entity_id=a.id,
                    detail={"kind": kind, "principal_id": principal.id, "deputy_id": deputy.id,
                            "starts_at": starts.isoformat(), "ends_at": ends.isoformat(), "by_role": actor_role,
                            "replaced": [c.id for c in clash]}))
    return a


def _lock_people(db, *ids):
    ids = sorted({int(i) for i in ids if i is not None})
    if ids:
        db.execute(select(User.id).where(User.id.in_(ids)).order_by(User.id).with_for_update()).all()


def _revoke(db, a, actor, actor_role, why):
    a.revoked_at, a.revoked_by_id = _now(), actor.id
    db.add(AuditLog(actor_id=actor.id, action="deputy_revoked", entity="manager_deputy", entity_id=a.id,
                    detail={"kind": a.kind, "principal_id": a.principal_id, "deputy_id": a.deputy_id,
                            "by_role": actor_role, "why": why}))


def revoke(db, actor, actor_role, deputy_row_id, deputy_for=None):
    if not present(db):
        raise DeputyError("ფუნქცია ჯერ არ არის ჩართული.")
    if deputy_for is not None:
        raise DeputyError("მონაცვლის რეჟიმში გაუქმება შეუძლებელია.")
    a = db.get(ManagerDeputy, deputy_row_id)
    if a is None or a.revoked_at is not None or a.ends_at <= _now():
        raise DeputyError("მონაცვლეობა ვერ მოიძებნა ან უკვე დასრულებულია.")
    if actor_role != D.ADMIN and not (actor_role == a.kind and actor.id == a.principal_id):
        raise DeputyError("გაუქმება შეუძლია მხოლოდ მენეჯერს (საკუთარი) ან ადმინს.")
    _revoke(db, a, actor, actor_role, "revoked")
    return a


def listing(db, ctx) -> list:
    """მოქმედი და მომავალი (+ ბოლო 20 დასრულებული) — ადმინს ყველა, მენეჯერს — საკუთარი (მისი როლის ტიპით)."""
    if not present(db):
        return []
    q = select(ManagerDeputy).options(selectinload(ManagerDeputy.principal), selectinload(ManagerDeputy.deputy)).order_by(ManagerDeputy.starts_at.desc(), ManagerDeputy.id.desc()).limit(200)
    if ctx.role != D.ADMIN:
        q = q.where(ManagerDeputy.principal_id == ctx.user.id, ManagerDeputy.kind == ctx.role)
    return db.scalars(q).all()


def _active_users_q():
    """აქტიური მომხმარებლები როლებით ერთად (T-053-SLOW A): `u.role_set` თითო მომხმარებელზე ცალკე SQL-ს აღარ უშვებს
    (/deputies — 828 SQL → რამდენიმე)."""
    return select(User).where(User.active.is_(True)).options(selectinload(User.roles)).order_by(User.full_name)


def candidates(db, kind, principal_id=None) -> list:
    """არჩევის სია: აქტიური თანამშრომლები მონაცვლის როლით (მენეჯერის როლის გარეშე). საველე მენეჯერისთვის — მხოლოდ
    მისი გუნდის ამზომველები (principal_id); ადმინის ფორმაში (principal_id არ არის) — ყველა ველის გუნდის ამზომველი,
    საბოლოო შემოწმება — create()-ში, არჩეული მენეჯრის გუნდით."""
    need = DEPUTY_ROLE.get(kind)
    if need is None:
        return []
    team = None
    if kind == D.FIELD_MANAGER:
        team = team_surveyor_ids(db, principal_id) if principal_id else set(db.scalars(
            select(TeamMember.user_id).join(Team, Team.id == TeamMember.team_id)
            .where(Team.kind == "field", Team.active.is_(True))))
    return [u for u in db.scalars(_active_users_q())
            if need in u.role_set and kind not in u.role_set and (team is None or u.id in team)]


def candidates_principal(db, kind) -> list:
    """ადმინის ფორმისთვის: აქტიური მენეჯერები ამ როლით."""
    return [u for u in db.scalars(_active_users_q())
            if kind in u.role_set]
