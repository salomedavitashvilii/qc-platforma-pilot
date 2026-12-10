# -*- coding: utf-8 -*-
"""
ხილვადობა — **ვინ რომელ ჩანაწერს ხედავს**. ყველა სია, დეტალი, სტატისტიკა და
API ამ ფუნქციებს გადის; სხვისი ჩანაწერი 404-ს იძლევა (და არა 403-ს — რომ
ჩანაწერის არსებობაც არ გამჟღავნდეს).

  QC ოპერატორი      — მხოლოდ მასზე დანიშნული ოქმები
  QC მენეჯერი/ადმინი — ყველაფერი
  საველე მენეჯერი   — მისთვის მიკუთვნებული ოქმები (მოქმედებს მხოლოდ პასუხისმგებელი)
  ამზომველი         — სადაც ის ოქმის ამზომველია ან შემდგენია
  კოორდინატორი      — კონტროლის გავლილი ოქმები, მხოლოდ ნახვით + სტატისტიკა
  სამსახურის უფროსი — მხოლოდ ხარვეზების სტატისტიკა (ოქმის ბარათი — არა)
  Pre-QC            - Admin all; surveyor own; field manager own + team; QC roles denied. F2 text — Admin only.
"""
import datetime as dt

from sqlalchemy import and_, exists, false, or_, select, true, union
from sqlalchemy.orm import aliased

from . import domain as D
from .models import ItemPerson, QcEvent, QcItem, Team, TeamMember


def items_of(column, kind, user_id, *, item=QcItem, people=ItemPerson):
    """`QcItem.id IN (ოქმები, სადაც <column> = user ∪ ოქმის ადამიანებში user / kind)` — იგივე შედეგი, რაც
    `column == user OR EXISTS(item_people …)`, ოღონდ ორივე ნაწილი ინდექსით იძებნება (ix_*_id, ix_people_user_kind) და
    მთელი qc_items ყოველ მოთხოვნაზე აღარ გადაიკითხება (წარმადობა, 2026-11-17 — 52 ათასი ოქმი). ალიასებით —
    გარე მოთხოვნის QcItem / ItemPerson არ „შეიწოვება"."""
    qi, ip = aliased(item), aliased(people)
    return item.id.in_(union(select(qi.id).where(getattr(qi, column) == user_id).correlate(None),
                             select(ip.item_id).where(ip.kind == kind, ip.user_id == user_id).correlate(None)))


def manager_id(user):
    """საველე მენეჯრის იდენტობა scope-სა და უფლებებში: მონაცვლე → ჩანაცვლებული მენეჯერი (security.current,
    services/deputies); სხვა — საკუთარი id. ავტორი (actor_id) ყოველთვის რეალური მომხმარებელია."""
    return getattr(user, "acting_for_id", None) or user.id


def item_filter(ctx, *, item=QcItem, people=ItemPerson):
    """WHERE პირობა აქტიური როლისთვის (სტატისტიკისთვისაც)."""
    u, r = ctx.user, ctx.role
    if r in (D.ADMIN, D.QC_MANAGER, D.COORDINATOR, D.HEAD_OF_SERVICE):
        return true()
    if r == D.QC_OPERATOR:
        return item.operator_id == u.id
    if r == D.FIELD_MANAGER:
        return items_of("field_manager_id", D.P_MANAGER, manager_id(u), item=item, people=people)
    if r == D.SURVEYOR:
        return items_of("protocol_creator_id", D.P_SURVEYOR, u.id, item=item, people=people)
    return false()


def field_visible():
    """ველზე გაგზავნილი შემთხვევები: დადებითი ველზე არ მიდის (მომხმარებლის წესი)."""
    return and_(QcItem.first_sent_at.is_not(None),
                or_(QcItem.close_reason.is_(None), QcItem.close_reason != D.CR_POSITIVE))


# QC-ს შიდა ჩანაწერები — ველს არ უჩანს (დანიშვნა, სამუშაო ვერსია, გადანაწილება,
# სტატუსის შეცვლის მოთხოვნა, QC მენეჯერის შეფასება)
QC_INTERNAL_EVENTS = ("assigned", "review_saved", "reassigned", "verdict_change_requested",
                      "verdict_change_rejected", "qc_reviewed", "operator_note_to_qcm", "surveyor_assigned",
                      "delete_requested", "delete_rejected", "archived", "restored",
                      "decision_change_requested", "decision_change_rejected", "decision_change_void",
                      "qcm_returned_to_operator", "operator_resubmitted",   # services/operator_return (2026-11-20)
                      "state_migrated", "state_migration_reverted",
                      # T-063: „არ ვეთანხმები“ ოპერატორთან, ოპერატორის „ხარვეზი რჩება“, მენეჯრის შენიშვნა ოპერატორს
                      "dispute_to_operator", "operator_dispute_stand", "dispute_operator_reverted",
                      "operator_dispute_note",                       # „ველი მართალია“-ს განმარტება (6af16b1 P1)
                      "qcm_note_to_operator")


def event_filter(ctx):
    """ისტორიის ჩანაწერები, რომლებიც აქტიურ როლს უჩანს (item_filter-თან ერთად)."""
    if ctx.role in D.FIELD_ROLES:
        return and_(field_visible(), QcEvent.action.not_in(QC_INTERNAL_EVENTS))
    return true()


def items_query(ctx):
    from sqlalchemy import select
    q = select(QcItem).where(item_filter(ctx), QcItem.state != D.ARCHIVED)     # არქივი — სიებსა და API-ში არა
    if ctx.role in D.FIELD_ROLES:
        q = q.where(field_visible())
    elif ctx.role == D.COORDINATOR:
        q = q.where(QcItem.first_sent_at.is_not(None))
    elif ctx.role == D.HEAD_OF_SERVICE:
        q = q.where(false())
    return q


def can_view(ctx, item) -> bool:
    r, u = ctx.role, ctx.user
    if r == D.HEAD_OF_SERVICE:
        return False
    if item.state == D.ARCHIVED:                         # არქივი — მხოლოდ QC მენეჯერი / ადმინი, ნახვით
        return r in (D.ADMIN, D.QC_MANAGER)
    if r == D.COORDINATOR:
        return item.first_sent_at is not None          # გავლილი — მხოლოდ ნახვით
    if r in (D.ADMIN, D.QC_MANAGER):
        return True
    if r == D.QC_OPERATOR:
        return item.operator_id == u.id
    if r in D.FIELD_ROLES:
        if item.first_sent_at is None or item.close_reason == D.CR_POSITIVE:
            return False
        if r == D.FIELD_MANAGER:
            return item.field_manager_id == manager_id(u) or any(p.user_id == manager_id(u) for p in item.managers)
        return item.protocol_creator_id == u.id or any(p.user_id == u.id for p in item.surveyors)
    return False


def can_open_items(ctx) -> bool:
    """ოქმის ბარათები/სიები საერთოდ უჩანს თუ არა როლს."""
    return ctx.role != D.HEAD_OF_SERVICE


def can_see_preqc(ctx) -> bool:
    """Admin has full access; active field roles have scoped access; QC is denied."""
    return ctx.role == D.ADMIN or ctx.role in D.FIELD_ROLES


def _team_members(manager_id):
    """საველე მენეჯერის აქტიური გუნდის მოქმედი წევრები (დღევანდელი თარიღით)."""
    today = dt.date.today()
    return select(TeamMember.user_id).join(Team, Team.id == TeamMember.team_id).where(
        Team.manager_id == manager_id, Team.active.is_(True),
        or_(TeamMember.valid_from.is_(None), TeamMember.valid_from <= today),
        or_(TeamMember.valid_to.is_(None), TeamMember.valid_to >= today))


def preqc_owner_filter(ctx, owner_id):
    """ვისი ტოკენით მიღებულ Pre-QC-ს ხედავს როლი QC-მდეც: ამზომველი — საკუთარს; საველე მენეჯერი — საკუთარს და
    გუნდის წევრებისას. სხვა როლი — არავისას (Admin ყველაფერს ისედაც ხედავს)."""
    if ctx.role == D.SURVEYOR:
        return owner_id == ctx.user.id
    if ctx.role == D.FIELD_MANAGER:
        return or_(owner_id == ctx.user.id, owner_id.in_(_team_members(ctx.user.id)))
    return false()


def _team_cases(manager_id):
    """საველე მენეჯერის გუნდი: ოქმის შემდგენი ან ამზომველი მისი აქტიური გუნდის მოქმედი წევრია (დღევანდელი თარიღით)."""
    members = _team_members(manager_id)
    ip = aliased(ItemPerson)
    return or_(QcItem.protocol_creator_id.in_(members),
               exists().where(ip.item_id == QcItem.id, ip.kind == D.P_SURVEYOR,
                              ip.user_id.in_(members)).correlate(QcItem))


def preqc_items_query(ctx):
    """Admin — ყველა; ამზომველი — საკუთარი (შემდგენი/ამზომველი); საველე მენეჯერი — მისი ოქმები და მისი გუნდის.
    ველის წესი (field_visible: გაგზავნილი, არა დადებითი) და ორაზროვანი ნომრის აკრძალვა უცვლელია."""
    if ctx.role == D.ADMIN:
        return select(QcItem).where(QcItem.state != D.ARCHIVED)
    if not can_see_preqc(ctx):
        return select(QcItem).where(false())
    other = aliased(QcItem)
    ambiguous = exists().where(other.protocol_number == QcItem.protocol_number,
                               other.id != QcItem.id).correlate(QcItem)
    own = item_filter(ctx)
    if ctx.role == D.FIELD_MANAGER:
        own = or_(own, _team_cases(ctx.user.id))
    return select(QcItem).where(own, field_visible(), ~ambiguous)


def can_see_restricted_stats(ctx) -> bool:
    """ოპერატორის შეცდომები და QC მენეჯერის შეფასებები — მხოლოდ QC მენეჯერი და ადმინი."""
    return ctx.role in (D.QC_MANAGER, D.ADMIN)


def can_see_false_fix(ctx) -> bool:
    """„ცრუ გასწორების" აღრიცხვა — მენეჯერები და ადმინი (არა საერთო სტატისტიკაში)."""
    return ctx.role in (D.QC_MANAGER, D.FIELD_MANAGER, D.ADMIN)


def can_see_operator_stats(ctx) -> bool:
    """
    „კონტროლის სტატისტიკა" (ოპერატორების ჭრილი, ფილტრი, არჩევანი) — QC მხარე, კოორდინატორი და სამსახურის უფროსი
    (2026-11-11; უფროსი — 2026-11-18, სალომე). ველს არ უჩანს. მხოლოდ სტატისტიკაში / რეპორტში გამოიყენება.
    """
    return ctx.role in (*D.QC_ROLES, D.COORDINATOR, D.HEAD_OF_SERVICE)


def can_see_qc_error_stats(ctx) -> bool:
    """/stats „შეზღუდული სტატისტიკა“ და რეპორტის „ხარვეზი %“ — ოპერატორის შეცდომები და შეფასებები: QC მენეჯერი, ადმინი,
    კოორდინატორი, სამსახურის უფროსი (2026-11-18). ოქმის გვერდის ნიშნები (can_see_restricted_stats) უცვლელია."""
    return ctx.role in (D.QC_MANAGER, D.ADMIN, D.COORDINATOR, D.HEAD_OF_SERVICE)


def can_see_false_fix_stats(ctx) -> bool:
    """/stats „ცრუ გასწორება“ მენეჯერებზე: QC მენეჯერი, საველე მენეჯერი (საკუთარი scope), ადმინი, კოორდინატორი.
    მხოლოდ სტატისტიკის გვერდი; ოქმის გვერდის ნიშანი (can_see_false_fix) უცვლელია."""
    return ctx.role in (D.QC_MANAGER, D.FIELD_MANAGER, D.ADMIN, D.COORDINATOR)


def can_see_pending(ctx) -> bool:
    """
    „გასავლელი" (გაუგზავნელი ოქმების რაოდენობა) KPI-ში და Excel-ში: QC ოპერატორი (მხოლოდ
    საკუთარი — item_filter), QC მენეჯერი, ადმინი, კოორდინატორი. ველს და სამსახურის უფროსს — არა.
    """
    return ctx.role in (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN, D.COORDINATOR)
