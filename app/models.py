# -*- coding: utf-8 -*-
"""
მონაცემთა მოდელი.

ცენტრალური ერთეული — `QcItem`: **ერთი ოქმი + ერთი საკადასტრო კოდი**
(ერთ კოდზე ერთი პასუხი იგზავნება). მასზე ინახება მიმდინარე მდგომარეობა,
ხოლო ყოველი ცვლილება `QcEvent`-ში იწერება — ის არასოდეს იცვლება და
არასოდეს იშლება. ასე სრული ისტორია (ვინ, რა როლით, როდის, რა→რა) რჩება.

ტიპები განზრახ პორტატულია (JSON, String) — იგივე სქემა SQLite-ზეც და
PostgreSQL-ზეც მუშაობს.
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index,
                        Integer, String, Text, UniqueConstraint, func)
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from . import domain as D
from .db import Base


def _now():
    return dt.datetime.now()


def _in(col, values):
    return f"{col} IN (" + ",".join(f"'{v}'" for v in values) + ")"


# ══════════════════════════════════════════════════════════════════════
#  ვინაობა და სტრუქტურა
# ══════════════════════════════════════════════════════════════════════
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_name: Mapped[str] = mapped_column(String(200))
    # შესადარებელი გასაღები — ჰარეებისა და პირადი ნომრის გარეშე
    name_key: Mapped[str] = mapped_column(String(200), index=True)
    # პირადი Gmail, რომლითაც შევა (მენეჯერები აგროვებენ)
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    # 🔐 მხოლოდ ვინაობის შესადარებლად; ინტერფეისში არასოდეს ჩანს სრულად
    personal_id: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(32), default="manual")
    note: Mapped[str | None] = mapped_column(String(300))
    # პირადი პარამეტრები, მაგ. QC მენეჯერის ნაგულისხმევი მიმართულება {"kind": "sporadic"}
    prefs: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    roles: Mapped[list["UserRole"]] = relationship(back_populates="user",
                                                   cascade="all, delete-orphan")

    @property
    def role_set(self) -> set[str]:
        return {r.role for r in self.roles}

    def has_role(self, *roles) -> bool:
        return bool(self.role_set & set(roles))

    def __repr__(self):  # 🔐 personal_id არ იბეჭდება
        return f"<User {self.id} {self.full_name}>"


class UserRole(Base):
    __tablename__ = "user_roles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"),
                                         primary_key=True)
    role: Mapped[str] = mapped_column(String(32), primary_key=True)
    user: Mapped[User] = relationship(back_populates="roles")

    __table_args__ = (CheckConstraint(_in("role", D.ROLES), name="ck_user_role"),)


class Team(Base):
    """საველე გუნდი = მენეჯერი + მისი ამზომველები (Field Group-იდან)."""
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16), default="field")
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    manager: Mapped[User | None] = relationship(foreign_keys=[manager_id])
    members: Mapped[list["TeamMember"]] = relationship(back_populates="team",
                                                       cascade="all, delete-orphan")


class TeamMember(Base):
    """წევრობა თარიღებით — ისტორიული მიკუთვნებისთვის."""
    __tablename__ = "team_members"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    valid_from: Mapped[dt.date | None] = mapped_column(Date)
    valid_to: Mapped[dt.date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32), default="field_group")

    team: Mapped[Team] = relationship(back_populates="members")
    user: Mapped[User] = relationship()


class PersonAlias(Base):
    """სახელის ვარიანტი → მომხმარებელი (ძველი ცხრილის ნედლი ჩანაწერებისთვის)."""
    __tablename__ = "person_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias_key: Mapped[str] = mapped_column(String(200), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32), default="auto")


# ══════════════════════════════════════════════════════════════════════
#  ცნობარები
# ══════════════════════════════════════════════════════════════════════
class DefectCode(Base):
    __tablename__ = "defect_codes"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(400))
    group: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str] = mapped_column(String(16))         # Critical | Major | pending
    page: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Mission(Base):
    __tablename__ = "missions"

    n: Mapped[int] = mapped_column(Integer, primary_key=True)
    start: Mapped[dt.date] = mapped_column(Date)
    end: Mapped[dt.date] = mapped_column(Date)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSON)


# ══════════════════════════════════════════════════════════════════════
#  განაწილება
# ══════════════════════════════════════════════════════════════════════
class DistributionRun(Base):
    __tablename__ = "distribution_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    params: Mapped[dict] = mapped_column(JSON)
    seed: Mapped[int] = mapped_column(Integer)
    source_info: Mapped[dict | None] = mapped_column(JSON)
    summary: Mapped[dict | None] = mapped_column(JSON)
    item_count: Mapped[int] = mapped_column(Integer, default=0)

    created_by: Mapped[User | None] = relationship()


class DistributionPreset(Base):
    """შენახული წესი: „შემდეგ დღეებში ეს დიაპაზონი ამ ოპერატორებზე, ამ რაოდენობით"."""
    __tablename__ = "distribution_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    params: Mapped[dict] = mapped_column(JSON)
    valid_from: Mapped[dt.date | None] = mapped_column(Date)
    valid_to: Mapped[dt.date | None] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


# ══════════════════════════════════════════════════════════════════════
#  QC — ერთი ოქმი + საკადასტრო კოდი
# ══════════════════════════════════════════════════════════════════════
class QcItem(Base):
    __tablename__ = "qc_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    protocol_number: Mapped[str] = mapped_column(String(32))
    cadcode: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default=D.SYSTEMATIC)
    block_key: Mapped[str | None] = mapped_column(String(64))
    zone: Mapped[str | None] = mapped_column(String(8), index=True)
    sector: Mapped[str | None] = mapped_column(String(16))
    drawing_date: Mapped[dt.datetime | None] = mapped_column(DateTime)   # U — ნახაზის შეტანა
    field_status: Mapped[str | None] = mapped_column(String(120))       # საველე წარმოების სტატუსი

    # ოქმის შემდგენი (OQMI_CREATOR) — მისი მენეჯერია პასუხისმგებელი
    protocol_creator_name: Mapped[str | None] = mapped_column(String(200))
    protocol_creator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)

    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    assigned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # პასუხისმგებელი მენეჯერი (შემდგენის მენეჯერი). ყველა მიკუთვნებული მენეჯერი — people-ში
    field_manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    distribution_run_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_runs.id"))

    # QC ვერდიქტი
    verdict: Mapped[str | None] = mapped_column(String(16))
    original_verdict: Mapped[str | None] = mapped_column(String(16))   # პირველი გაგზავნილი სტატუსი
    clarified: Mapped[bool] = mapped_column(Boolean, default=False)    # დაზუსტების გავლით
    qc_comment: Mapped[str | None] = mapped_column(Text)
    draft_saved_at: Mapped[dt.datetime | None] = mapped_column(DateTime)  # შენახული, არ გაგზავნილა
    # D — სტატუსის პირველი გაგზავნის დრო; რეპორტები მისით ითვლება და აღარ იცვლება
    checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    # პირველი გაგზავნა ნებისმიერი ვერდიქტით (დაზუსტების კითხვაც) — დღის რაოდენობა
    first_sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    state: Mapped[str] = mapped_column(String(24), default=D.PENDING, index=True)
    close_reason: Mapped[str | None] = mapped_column(String(16))
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    # ველის პასუხი (J, K, L)
    field_response: Mapped[str | None] = mapped_column(String(16))
    field_comment: Mapped[str | None] = mapped_column(Text)
    field_responded_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    field_responder_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    # QC-ის საბოლოო დადასტურება (M) — მხოლოდ უარყოფითზე/რეკომენდაციაზე
    corrected_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    returned_comment: Mapped[str | None] = mapped_column(Text)     # O — ბოლო დაბრუნება
    # „გასწორდა" მოინიშნა, QC-მ კი გაუსწორებელი ნახა — ცალკე აღრიცხვა (არა საერთო სტატისტიკაში)
    false_fix_count: Mapped[int] = mapped_column(Integer, default=0)
    return_count: Mapped[int] = mapped_column(Integer, default=0)
    dispute_count: Mapped[int] = mapped_column(Integer, default=0)
    manager_visa_comment: Mapped[str | None] = mapped_column(Text)
    qcm_explanation: Mapped[str | None] = mapped_column(Text)
    qcm_decision: Mapped[str | None] = mapped_column(String(16))   # stand | field_right | both_right
    # QC მენეჯერი: ველი მართალია → ოპერატორის შეცდომა (შეზღუდული სტატისტიკა)
    qc_error: Mapped[bool] = mapped_column(Boolean, default=False)
    both_right: Mapped[bool] = mapped_column(Boolean, default=False)
    # მიმდინარე დაბრუნებაზე სავალდებულოა საველე მენეჯერის ჩართვა (CC პრინციპი)
    manager_required: Mapped[bool] = mapped_column(Boolean, default=False)
    sporadic_meta: Mapped[dict | None] = mapped_column(JSON)

    # ძველი ცხრილიდან გადმოტანა
    is_legacy: Mapped[bool] = mapped_column(Boolean, default=False)
    legacy_source: Mapped[str | None] = mapped_column(String(120))
    legacy_row: Mapped[int | None] = mapped_column(Integer)
    legacy_extra: Mapped[dict | None] = mapped_column(JSON)

    version: Mapped[int] = mapped_column(Integer, default=1)       # ერთდროული ცვლილებისგან დაცვა
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    operator: Mapped[User | None] = relationship(foreign_keys=[operator_id])
    field_manager: Mapped[User | None] = relationship(foreign_keys=[field_manager_id])
    protocol_creator: Mapped[User | None] = relationship(foreign_keys=[protocol_creator_id])
    people: Mapped[list["ItemPerson"]] = relationship(back_populates="item",
                                                      cascade="all, delete-orphan",
                                                      order_by="ItemPerson.position")
    codes: Mapped[list["QcItemCode"]] = relationship(back_populates="item",
                                                     cascade="all, delete-orphan",
                                                     order_by="QcItemCode.code")
    events: Mapped[list["QcEvent"]] = relationship(back_populates="item",
                                                   order_by="QcEvent.id")
    attachments: Mapped[list["Attachment"]] = relationship(back_populates="item",
                                                           order_by="Attachment.id")

    __table_args__ = (
        UniqueConstraint("protocol_number", "cadcode", name="uq_item_protocol_cad"),
        CheckConstraint(_in("state", D.ALL_STATES), name="ck_item_state"),     # + archived (migrate_archive.py)
        CheckConstraint("verdict IS NULL OR " + _in("verdict", D.VERDICTS), name="ck_item_verdict"),
        CheckConstraint(_in("kind", (D.SYSTEMATIC, D.SPORADIC)), name="ck_item_kind"),
        Index("ix_item_operator_state", "operator_id", "state"),
        Index("ix_item_manager_state", "field_manager_id", "state"),
        Index("ix_item_protocol", "protocol_number"),
        Index("ix_item_cadcode", "cadcode"),
        # წარმადობა (2026-11-17, ისტორიული იმპორტის შემდეგ ~52 ათასი ოქმი). არსებულ ბაზაზე create_all ამათ არ ქმნის —
        # scripts/perf_indexes.py (CREATE INDEX CONCURRENTLY, მხოლოდ მფლობელის თანხმობით).
        # ახალი ოქმები (სტატისტიკის / მთავარი გვერდის ნაგულისხმევი „ახალი“): მხოლოდ ისინი — ისტორიული არ იკითხება
        Index("ix_item_new_checked", "checked_at", postgresql_where=sql_text("is_legacy IS NOT TRUE"),
              sqlite_where=sql_text("is_legacy IS NOT 1")),
        Index("ix_item_state_updated", "state", "updated_at"),              # „გაგზავნილი“ / „დასრულებული“ რიგი
        Index("ix_item_state_kind_draft", "state", "kind", "draft_saved_at"),   # მთავარი გვერდის ფერები
        Index("ix_item_operator_sent", "operator_id", "first_sent_at"),     # ოპერატორის დღის რაოდენობა
        # ოქმის / კოდის ძებნა `LIKE 'X%'` — PostgreSQL-ში (არა-C collation) ჩვეულებრივი ინდექსი ამას ვერ იყენებს
        Index("ix_item_protocol_like", "protocol_number",
              postgresql_ops={"protocol_number": "varchar_pattern_ops"}).ddl_if(dialect="postgresql"),
        Index("ix_item_cadcode_like", "cadcode",
              postgresql_ops={"cadcode": "varchar_pattern_ops"}).ddl_if(dialect="postgresql"),
    )

    @property
    def code_list(self) -> list[str]:
        return [c.code for c in self.codes]

    @property
    def surveyors(self) -> list["ItemPerson"]:
        return [p for p in self.people if p.kind == D.P_SURVEYOR]

    @property
    def managers(self) -> list["ItemPerson"]:
        """ყველა მიკუთვნებული მენეჯერი — პასუხისმგებელი პირველია."""
        ms = [p for p in self.people if p.kind == D.P_MANAGER]
        return sorted(ms, key=lambda p: (not p.is_primary, p.position))

    @property
    def surveyor_names(self) -> list[str]:
        return [p.display_name for p in self.surveyors]

    @property
    def is_draft(self) -> bool:
        return self.state == D.PENDING and self.draft_saved_at is not None


class ItemPerson(Base):
    """ოქმზე მიბმული ადამიანი: ამზომველი (ოქმის შემსრულებელი) ან მიკუთვნებული მენეჯერი."""
    __tablename__ = "item_people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str | None] = mapped_column(String(200))     # ნედლი სახელი (თუ ვერ დაუკავშირდა)
    kind: Mapped[str] = mapped_column(String(16))             # surveyor | manager
    position: Mapped[int] = mapped_column(Integer, default=0)
    # ამზომველზე — ოქმის შემდგენი; მენეჯერზე — პასუხისმგებელი (მოქმედებს მხოლოდ ის)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(16), default="auto")

    item: Mapped[QcItem] = relationship(back_populates="people")
    user: Mapped[User | None] = relationship()

    __table_args__ = (
        CheckConstraint(_in("kind", (D.P_SURVEYOR, D.P_MANAGER)), name="ck_person_kind"),
        Index("ix_people_user_kind", "user_id", "kind"),
    )

    @property
    def display_name(self) -> str:
        return self.user.full_name if self.user else (self.name or "—")


class QcItemCode(Base):
    __tablename__ = "qc_item_codes"

    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"),
                                         primary_key=True)
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), default="auto")   # auto | manual | legacy
    item: Mapped[QcItem] = relationship(back_populates="codes")


class QcEvent(Base):
    """ისტორიის ერთი ჩანაწერი. **არასოდეს იცვლება და არასოდეს იშლება.**"""
    __tablename__ = "qc_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id"), index=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    actor_role: Mapped[str | None] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))
    from_state: Mapped[str | None] = mapped_column(String(24))
    to_state: Mapped[str | None] = mapped_column(String(24))
    comment: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON)
    approx: Mapped[bool] = mapped_column(Boolean, default=False)   # ძველი მონაცემიდან გამოყვანილი დრო

    item: Mapped[QcItem] = relationship(back_populates="events")
    actor: Mapped[User | None] = relationship()

    # წარმადობა (2026-11-17): მოვლენის ტიპით ძებნა (QC მენეჯერის გადაწყვეტილებები, „შენახული“, გადამოწმებები) —
    # ისტორიული იმპორტის ათიათასობით მოვლენის სრული წაკითხვის გარეშე. არსებულ ბაზაზე — scripts/perf_indexes.py
    __table_args__ = (Index("ix_event_action_item", "action", "item_id"),)


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id"), index=True)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("qc_events.id"))
    uploaded_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    filename: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)

    item: Mapped[QcItem] = relationship(back_populates="attachments")
    uploaded_by: Mapped[User | None] = relationship()


class ItemDeleteRequest(Base):
    """QC ოპერატორის მოთხოვნა: გასავლელი ოქმის წაშლა (არქივირება) — QC მენეჯერის გადაწყვეტილებით (services/archive)."""
    __tablename__ = "item_delete_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id"), index=True)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")   # pending | approved | rejected
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    decision_reason: Mapped[str | None] = mapped_column(Text)

    item: Mapped[QcItem] = relationship()
    requested_by: Mapped[User] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_delete_request_status"),
        # ერთ ოქმზე ერთი აქტიური მოთხოვნა — ერთდროული / განმეორებითი submit-ისგან დაცვა ბაზის დონეზე
        Index("uq_delete_request_pending", "item_id", unique=True,
              postgresql_where=sql_text("status = 'pending'"), sqlite_where=sql_text("status = 'pending'")),
    )


class ItemArchive(Base):
    """არქივირების ჩანაწერი (ერთხელ იწერება): ვინ, როდის, რატომ; მოთხოვნა — თუ იყო. ოქმი თავად qc_items-შია (archived)."""
    __tablename__ = "item_archive"

    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id"), primary_key=True)
    archived_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)
    archived_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    archived_by_role: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    previous_state: Mapped[str] = mapped_column(String(24))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("item_delete_requests.id"))

    item: Mapped[QcItem] = relationship()
    archived_by: Mapped[User] = relationship(foreign_keys=[archived_by_id])
    request: Mapped[ItemDeleteRequest | None] = relationship()


class QcEventUndo(Base):
    """T-072: ეტაპის „წინა მნიშვნელობები“ (undo-log) — services/item_undo-ს ცენტრალური hook-ი წერს ერთ ჩანაწერს ოქმის ერთ
    ტრანზაქციაზე, ამ ტრანზაქციის ბოლო მოვლენაზე. data: {"f": პირველი მოვლენის id, "c": {სვეტის კოდი: წინა მნიშვნელობა},
    "k": წინა კოდები, "p": წინა ადამიანები} — მხოლოდ შეცვლილი. qc_events არ იცვლება. scripts/migrate_item_revert.py."""
    __tablename__ = "qc_event_undo"
    # ondelete=CASCADE (ყველა FK): მოვლენის / ოქმის წაშლა (მხოლოდ ხელუხლებელი ოქმის rollback-ი) ამ ცხრილს არ ეჯახება

    event_id: Mapped[int] = mapped_column(ForeignKey("qc_events.id", ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"), index=True)
    data: Mapped[dict] = mapped_column(JSON)


class ItemRevert(Base):
    """T-072: ადმინის „დაბრუნება ეტაპზე“ — ოქმის ისტორიაში არ ჩანს (მხოლოდ აქ + audit_log). tip = ოქმის სრული მდგომარეობა
    დაბრუნებამდე (ბაცი ნაბიჯით დაბრუნების საწყისი წერტილი); visible_before / visible_after — ხილული მოვლენების id-ები."""
    __tablename__ = "item_reverts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"), index=True)
    target_event_id: Mapped[int] = mapped_column(ForeignKey("qc_events.id", ondelete="CASCADE"))
    last_event_id: Mapped[int] = mapped_column(Integer)
    by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    visible_before: Mapped[list] = mapped_column(JSON)
    visible_after: Mapped[list] = mapped_column(JSON)
    tip: Mapped[dict] = mapped_column(JSON)


class QcEventHidden(Base):
    """T-072: დამალული მოვლენა (ადმინის დაბრუნების შემდეგ) — ისტორიაში, სიებში, სტატისტიკაში, ექსპორტში არ ჩანს;
    qc_events-ში რჩება უცვლელად. ბაცი ნაბიჯით დაბრუნებისას ეს სია თავიდან იწერება."""
    __tablename__ = "qc_event_hidden"

    event_id: Mapped[int] = mapped_column(ForeignKey("qc_events.id", ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"), index=True)
    revert_id: Mapped[int] = mapped_column(ForeignKey("item_reverts.id", ondelete="CASCADE"))


class ManagerDeputy(Base):
    """მენეჯერის დროებითი მონაცვლე (2026-11-19) — scripts/migrate_deputies.py (main.create_all არ ქმნის).
    kind: field_manager (მონაცვლე — ამზომველი) | qc_manager (მონაცვლე — QC ოპერატორი). მოქმედებს მხოლოდ
    [starts_at, ends_at) პერიოდში და revoked_at-მდე; ყოველ მოთხოვნაზე მოწმდება (services/deputies). არ იშლება."""
    __tablename__ = "manager_deputies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    principal_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)     # ვის ანაცვლებს
    deputy_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)        # მონაცვლე
    starts_at: Mapped[dt.datetime] = mapped_column(DateTime)
    ends_at: Mapped[dt.datetime] = mapped_column(DateTime)
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    principal: Mapped[User] = relationship(foreign_keys=[principal_id])
    deputy: Mapped[User] = relationship(foreign_keys=[deputy_id])

    __table_args__ = (
        CheckConstraint("kind IN ('field_manager', 'qc_manager')", name="ck_deputy_kind"),
        CheckConstraint("ends_at > starts_at", name="ck_deputy_period"),
        CheckConstraint("principal_id <> deputy_id", name="ck_deputy_not_self"),
    )


class DecisionChangeRequest(Base):
    """QC გადაწყვეტილების („გასწორდა — დადასტურება“ / „არ არის გასწორებული — დაბრუნება“) შეცვლა (2026-11-17, სალომე):
    QC ოპერატორის მოთხოვნა → QC მენეჯერის / ადმინის განხილვა, ან QC მენეჯრის პირდაპირი შეცვლა საკუთარ გადაწყვეტილებაზე
    (direct). მოთხოვნის განხილვამდე ძველი გადაწყვეტილება ძალაშია. ჩანაწერი არ იშლება (სრული ისტორია) — services/decision_change."""
    __tablename__ = "decision_change_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id"), index=True)
    decision_event_id: Mapped[int] = mapped_column(ForeignKey("qc_events.id"))     # შესაცვლელი (ბოლო) გადაწყვეტილება
    from_decision: Mapped[str] = mapped_column(String(16))                       # confirm | return
    to_decision: Mapped[str] = mapped_column(String(16))
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    requested_by_role: Mapped[str] = mapped_column(String(32))
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    reason: Mapped[str] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON)                             # manager_required და სხვ.
    direct: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="pending")           # pending | approved | rejected | void
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_by_role: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    decision_comment: Mapped[str | None] = mapped_column(Text)

    item: Mapped[QcItem] = relationship()
    requested_by: Mapped[User] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'void')", name="ck_decision_change_status"),
        # close_no_fix — 2026-11-19 (scripts/migrate_decision_change_nofix.py)
        CheckConstraint("from_decision IN ('confirm', 'return', 'close_no_fix') AND "
                        "to_decision IN ('confirm', 'return', 'close_no_fix') "
                        "AND from_decision <> to_decision", name="ck_decision_change_values"),
        # ერთ ოქმზე ერთი ღია მოთხოვნა — ბაზის დონეზე
        Index("uq_decision_change_pending", "item_id", unique=True,
              postgresql_where=sql_text("status = 'pending'"), sqlite_where=sql_text("status = 'pending'")),
    )


class VerdictRequest(Base):
    """ოპერატორის მოთხოვნა: გაგზავნილი სტატუსის შეცვლა — QC მენეჯერის დადასტურებით."""
    __tablename__ = "verdict_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"), index=True)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    from_verdict: Mapped[str | None] = mapped_column(String(16))
    to_verdict: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")   # pending | approved | rejected
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    decision_comment: Mapped[str | None] = mapped_column(Text)

    item: Mapped[QcItem] = relationship()
    requested_by: Mapped[User | None] = relationship(foreign_keys=[requested_by_id])
    decided_by: Mapped[User | None] = relationship(foreign_keys=[decided_by_id])


class QcReview(Base):
    """QC მენეჯერის შეფასება ოპერატორის გავლილ ოქმზე (ერთი მიმდინარე; ისტორია — QcEvent-ში)."""
    __tablename__ = "qc_reviews"

    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"),
                                         primary_key=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    marks: Mapped[list] = mapped_column(JSON)                  # REVIEW_MARKS-ის ქვესიმრავლე
    comment: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="manual")    # manual | legacy

    item: Mapped[QcItem] = relationship()
    reviewer: Mapped[User | None] = relationship()


class Presence(Base):
    """ვინ ხსნის ოქმს ახლა (ყვითელი მოციმციმე ნიშანი). ძველი ჩანაწერები ავტომატურად იშლება."""
    __tablename__ = "presence"

    item_id: Mapped[int] = mapped_column(ForeignKey("qc_items.id", ondelete="CASCADE"),
                                         primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"),
                                         primary_key=True)
    role: Mapped[str | None] = mapped_column(String(32))
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)

    user: Mapped[User] = relationship()


class EmailMessage(Base):
    """გასაგზავნი/გაგზავნილი მეილი. SMTP-ის გარეშე რჩება „preview" სტატუსით (ნახვა ადმინში)."""
    __tablename__ = "emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    to_email: Mapped[str | None] = mapped_column(String(320))
    cc: Mapped[list | None] = mapped_column(JSON)
    subject: Mapped[str] = mapped_column(String(300))
    html: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("qc_items.id"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="preview")  # preview | sent | failed | no_address
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(String(500))

    to_user: Mapped[User | None] = relationship(foreign_keys=[to_user_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])


class ManagerOverride(Base):
    """QC მენეჯერმა ხელით მიუწერა მენეჯერი ამზომველს, რომელიც FIELD_GROUP_272-ში აღარ არის."""
    __tablename__ = "manager_overrides"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_key: Mapped[str] = mapped_column(String(200), unique=True)
    person_name: Mapped[str] = mapped_column(String(200))
    manager_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    set_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    set_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    note: Mapped[str | None] = mapped_column(String(300))

    manager: Mapped[User] = relationship(foreign_keys=[manager_id])
    set_by: Mapped[User | None] = relationship(foreign_keys=[set_by_id])


class OperatorBlockOrder(Base):
    """QC ოპერატორის „გასავლელის“ ბლოკების გაყინული რიგი (2026-11-20) — services/block_order;
    scripts/migrate_operator_block_order.py (main.create_all არ ქმნის). ბლოკი ერთხელ ემატება, rank აღარ იცვლება, არ იშლება."""
    __tablename__ = "operator_block_order"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    block_key: Mapped[str] = mapped_column(String(64))                   # საკადასტრო კოდი ბოლო სეგმენტის გარეშე
    rank: Mapped[int] = mapped_column(Integer)                           # 1 — პირველი
    initial_count: Mapped[int] = mapped_column(Integer, default=0)       # გასავლელი რაოდენობა დამატებისას (ცნობა)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (UniqueConstraint("operator_id", "block_key", name="uq_operator_block"),
                      UniqueConstraint("operator_id", "rank", name="uq_operator_block_rank"))   # ერთი rank — ერთი ბლოკი


class DistributionBacklog(Base):
    """შერჩეული, მაგრამ ოპერატორების რაოდენობაში ვერ ჩატეული — შემდეგ განაწილებაზე პირველი შედის."""
    __tablename__ = "distribution_backlog"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    protocol_number: Mapped[str] = mapped_column(String(32))
    cadcode: Mapped[str] = mapped_column(String(64))
    block_key: Mapped[str | None] = mapped_column(String(64))
    record: Mapped[dict] = mapped_column(JSON)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_runs.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    status: Mapped[str] = mapped_column(String(16), default="open")   # open | assigned | excluded (T-033)

    __table_args__ = (UniqueConstraint("protocol_number", "cadcode", name="uq_backlog_item"),)


class SporadicImport(Base):
    """სპორადულის სიის ატვირთვა და განაწილება (IT-ის ყოველდღიური ფაილი)."""
    __tablename__ = "sporadic_imports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str | None] = mapped_column(String(255))
    params: Mapped[dict | None] = mapped_column(JSON)
    summary: Mapped[dict | None] = mapped_column(JSON)
    item_count: Mapped[int] = mapped_column(Integer, default=0)

    created_by: Mapped[User | None] = relationship()


# ══════════════════════════════════════════════════════════════════════
#  Pre-QC (ამ ეტაპზე ფიქსირებული სადემონსტრაციო მონაცემი)
# ══════════════════════════════════════════════════════════════════════
class PreqcCheck(Base):
    __tablename__ = "preqc_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    protocol_number: Mapped[str] = mapped_column(String(32), index=True)
    cadcode: Mapped[str | None] = mapped_column(String(64))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("qc_items.id"))
    surveyor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    field_manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    zone: Mapped[str | None] = mapped_column(String(8))
    mission_n: Mapped[int | None] = mapped_column(Integer)
    protocol_date: Mapped[dt.date | None] = mapped_column(Date)
    checked_on: Mapped[dt.date | None] = mapped_column(Date)
    score: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))     # pass | warn | review | fail
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)

    findings: Mapped[list["PreqcFinding"]] = relationship(back_populates="check",
                                                          cascade="all, delete-orphan")
    surveyor: Mapped[User | None] = relationship(foreign_keys=[surveyor_id])


class PreqcFinding(Base):
    __tablename__ = "preqc_findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("preqc_checks.id", ondelete="CASCADE"),
                                          index=True)
    code: Mapped[str] = mapped_column(String(32))
    official_code: Mapped[str | None] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16))   # fail | warn | unknown
    title: Mapped[str] = mapped_column(String(300))
    message: Mapped[str | None] = mapped_column(Text)
    recommendation: Mapped[str | None] = mapped_column(Text)

    check: Mapped[PreqcCheck] = relationship(back_populates="findings")


# ══════════════════════════════════════════════════════════════════════
#  სისტემური
# ══════════════════════════════════════════════════════════════════════
class ImportRun(Base):
    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    kind: Mapped[str] = mapped_column(String(32))
    source: Mapped[dict | None] = mapped_column(JSON)
    report: Mapped[dict | None] = mapped_column(JSON)
    item_count: Mapped[int] = mapped_column(Integer, default=0)


class Session(Base):
    """სერვერის მხარის სესია — cookie-ში მხოლოდ ხელმოწერილი sid."""
    __tablename__ = "sessions"

    sid: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    active_role: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))

    user: Mapped[User] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))

    actor: Mapped[User | None] = relationship()


# ══════════════════════════════════════════════════════════════════════
#  საკადასტრო კოდის ოქმები და ოპერატორების რეპორტი (2026-10-26)
# ══════════════════════════════════════════════════════════════════════
class CadProtocolCount(Base):
    """რამდენი ოქმია შედგენილი საკადასტრო კოდზე — განაწილებისას, წყაროდან (ბარათზე „ოქმების რაოდენობა“)."""
    __tablename__ = "cad_protocol_counts"

    cadcode: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class ReportAdjustment(Base):
    """
    ოპერატორის დღის რეპორტის ხელით კორექცია. **არ იშლება** — გაუქმება `revoked_*`-ით,
    რომ ჩანდეს, ვინ რა შეცვალა. სტატუსი (შვებულება და სხვ.) — თითო დღეზე თითო ჩანაწერი.
    `kind` ∈ `D.REPORT_ADJ_KINDS` — მოწმდება კოდში და არა CHECK-ით, რომ ახალი სახე ბაზის შეცვლას არ ითხოვდეს.
    """
    __tablename__ = "report_adjustments"
    __table_args__ = (
        Index("ix_report_adj_day_operator", "day", "operator_id"),
        Index("uq_report_adj_active_day", "operator_id", "day", unique=True,
              postgresql_where=sql_text("revoked_at IS NULL AND kind <> 'count'"),
              sqlite_where=sql_text("revoked_at IS NULL AND kind <> 'count'")),
        CheckConstraint("obligation_pct BETWEEN 0 AND 100", name="ck_report_adj_obligation_pct"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    day: Mapped[dt.date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(16))
    delta: Mapped[int] = mapped_column(Integer, default=0)          # მხოლოდ D.ADJ_COUNT-ზე: +N / −N
    obligation_pct: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(300))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    revoked_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    operator: Mapped[User] = relationship(foreign_keys=[operator_id])
    created_by: Mapped[User | None] = relationship(foreign_keys=[created_by_id])
    revoked_by: Mapped[User | None] = relationship(foreign_keys=[revoked_by_id])


class PlanShortfall(Base):
    """
    დღიური გეგმის ვერშესრულება (2026-12-11): ოპერატორმა იმუშავა (≥ 2 შემოწმებული ოქმი), მაგრამ სტანდარტულ ნორმას
    ვერ მიაღწია (services/plan_shortfall). ერთი ოპერატორი × ერთი დღე = ერთი ჩანაწერი (unique). განხილვა აქ არ ინახება:
    შემთხვევა „განხილულია“, თუ იმავე ოპერატორს / დღეს report_adjustments-ში აქტიური კორექტირება აქვს (აუდიტი იქ).
    მხოლოდ migration-ით იქმნება (scripts/migrate_plan_shortfall.py).
    """
    __tablename__ = "plan_shortfalls"
    __table_args__ = (UniqueConstraint("operator_id", "day", name="uq_plan_shortfall_operator_day"),
                      Index("ix_plan_shortfall_day", "day"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # FK users-ზე განზრახ არ არის (Codex P1-02): ისტორიულ ოქმში შეიძლება იყოს ოპერატორი, რომელიც users-ში აღარ / ჯერ არ არის.
    # ასეთი შემთხვევა ინახება (არაფერი იკარგება, ლიმიტის გარეშე), სიასა და მრიცხველში არ ჩანს (JOIN users) და ავტომატურად
    # გამოჩნდება, როცა თანამშრომელი გაჩნდება. თანამშრომელი არ იქმნება.
    operator_id: Mapped[int] = mapped_column(Integer)
    day: Mapped[dt.date] = mapped_column(Date)
    checked: Mapped[int] = mapped_column(Integer)                     # შემოწმებული ოქმი (გამოვლენის / გადამოწმების დროს)
    norm: Mapped[int] = mapped_column(Integer)                        # სტანდარტული დღიური ნორმა (25 / 35)
    detected_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


# ══════════════════════════════════════════════════════════════════════
#  ერთჯერადი ფორმის token — კომენტარის დუბლიკატისგან დაცვა (T-019, B-11)
# ══════════════════════════════════════════════════════════════════════
class FormToken(Base):
    """
    გამოყენებული `once` token. ჩაიწერება იმავე ტრანზაქციაში, რაც კომენტარი; მეორედ იგივე token →
    PRIMARY KEY-ის დარღვევა → კომენტარი და მეილი აღარ იქმნება (ორჯერ დაჭერა, განმეორებითი POST).
    ახალი ცხრილია — `create_all` არსებულ ბაზაშიც ქმნის. ძველი ჩანაწერები (> 1 დღე) შეიძლება წაიშალოს.
    """
    __tablename__ = "form_tokens"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    used_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)


class PreqcApiToken(Base):
    """Write-only machine credentials; raw bearer secrets are never stored."""
    __tablename__ = "preqc_api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    revoked: Mapped[bool] = mapped_column(default=False)


class FeedbackNoteContext(Base):
    """შენიშვნის კონტექსტი (ახალი ცხრილი; `feedback_notes`-ს არ ცვლის): განზრახვა, Pre-QC ვალიდაცია და მონიშნული
    წესები (finding `code`-ები). ვალიდაცია/წესები შენახვისას მოწმდება — მხოლოდ ავტორს ხელმისაწვდომი შედეგიდან."""
    __tablename__ = "feedback_note_context"

    note_id: Mapped[int] = mapped_column(ForeignKey("feedback_notes.id", ondelete="CASCADE"), primary_key=True)
    intent: Mapped[str | None] = mapped_column(String(16))
    validation_id: Mapped[str | None] = mapped_column(ForeignKey("preqc_validations.validation_id",
                                                                 ondelete="SET NULL"), index=True)
    rules: Mapped[list | None] = mapped_column(JSON)

    __table_args__ = (
        CheckConstraint("intent IS NULL OR " + _in("intent", ("disagree", "idea", "clarify")), name="ck_note_ctx_intent"),
    )


class PreqcSurveyorLink(Base):
    """Pre-QC შედეგი ↔ რეგისტრირებული ამზომველი — D2-ის სახელიდან (`protocol.surveyor_name`), შემოსვლისას ერთხელ.
    matched — ზუსტად ერთი აქტიური ამზომველი (და QC შემთხვევის ამზომველიც, თუ შემთხვევა არსებობს);
    unresolved / ambiguous / conflict — მხოლოდ Admin. ახალი ცხრილი, არსებულს არ ცვლის."""
    __tablename__ = "preqc_surveyor_links"

    validation_id: Mapped[str] = mapped_column(ForeignKey("preqc_validations.validation_id", ondelete="CASCADE"),
                                               primary_key=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    surveyor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    resolved_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (
        CheckConstraint(_in("status", ("matched", "unresolved", "ambiguous", "conflict")), name="ck_preqc_link_status"),
    )


class PreqcSurveyorRef(Base):
    """Pre-QC შედეგი ↔ ამზომველის ანაბეჭდი (`hs1-…`, HMAC პირადი ნომრიდან). ერთ შედეგს რამდენიმე ამზომველი შეიძლება ჰქონდეს.
    ვინ არის ანაბეჭდის მფლობელი, ყოველ წაკითხვაზე დგინდება `users.personal_id`-იდან (preqc_identity), ამიტომ აქ user_id არ ინახება.
    ახალი ცხრილი, არსებულს არ ცვლის."""
    __tablename__ = "preqc_surveyor_refs"

    validation_id: Mapped[str] = mapped_column(ForeignKey("preqc_validations.validation_id", ondelete="CASCADE"),
                                               primary_key=True)
    surveyor_ref: Mapped[str] = mapped_column(String(68), primary_key=True, index=True)


class PreqcSurveyorName(Base):
    """Pre-QC შედეგი ↔ D2-ის სახელი (`protocol.surveyor_names` / `surveyor_name`, ველის შემსრულებლის როლით), `name_key`-ით.
    თავისთავად წვდომას არ იძლევა: ვინ არის სახელის მფლობელი, მხოლოდ Admin-ის დადასტურებული `PreqcNameMapping` ადგენს,
    წაკითხვისას. 🔐 სახელს მხოლოდ Admin ხედავს. ახალი ცხრილი, არსებულს არ ცვლის."""
    __tablename__ = "preqc_surveyor_names"

    validation_id: Mapped[str] = mapped_column(ForeignKey("preqc_validations.validation_id", ondelete="CASCADE"),
                                               primary_key=True)
    name_key: Mapped[str] = mapped_column(String(200), primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(200))


class PreqcNameMapping(Base):
    """D2-ის სახელი (`name_key`) → Hosted-ის ამზომველი, **Admin-ის დადასტურებით**. ისტორია არ იშლება: გაუქმება = `revoked_at`.
    ერთ სახელს ერთდროულად მხოლოდ ერთი აქტიური ჩანაწერი აქვს (Admin-ის მარშრუტი ამოწმებს). ახალი ცხრილი."""
    __tablename__ = "preqc_name_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name_key: Mapped[str] = mapped_column(String(200), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class PreqcTokenOwner(Base):
    """ტოკენის (კომპიუტერის) მფლობელი ამზომველი — Admin ანიჭებს. ამ ტოკენით მიღებულ შედეგებს QC-ში გადაგზავნამდეც
    ხედავს ეს ამზომველი და მისი გუნდის მენეჯერი. ახალი ცხრილია — `create_all` არსებულ ბაზაშიც ქმნის."""
    __tablename__ = "preqc_token_owners"
    token_id: Mapped[int] = mapped_column(ForeignKey("preqc_api_tokens.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)


class PreqcValidation(Base):
    """Received snapshots, with a conservative optional case link. A row is never edited; a newer check of the same
    protocol replaces it and an Admin can delete it for good (services/preqc_delete.py)."""
    __tablename__ = "preqc_validations"
    validation_id: Mapped[str] = mapped_column(String(45), primary_key=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("qc_items.id"), index=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("preqc_api_tokens.id"))
    checked_at: Mapped[dt.datetime] = mapped_column(DateTime, index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    payload_digest: Mapped[str] = mapped_column(String(64))


class PreqcDeletion(Base):
    """Admin-ის წაშლილი Pre-QC ოქმი: მხოლოდ ნომერი და ზღვარი (UTC). ამ დრომდე შემოწმებული შედეგი აღარ მიიღება, ახალი
    შემოწმება — კი. შედეგის შინაარსი აქ არ ინახება. ახალი ცხრილია — `create_all` არსებულ ბაზაშიც ქმნის."""
    __tablename__ = "preqc_deletions"
    protocol_number: Mapped[str] = mapped_column(String(10), primary_key=True)
    checked_until: Mapped[dt.datetime] = mapped_column(DateTime)


class PreqcDeletedResult(Base):
    """Admin-ის წაშლილი შედეგის ID — იგივე ID აღარასოდეს მიიღება, რა თარიღიც არ უნდა ეწეროს (მომავლის თარიღი ზღვარს
    სცდება). მხოლოდ ID, შინაარსის გარეშე. ახალი ცხრილია — `create_all` ქმნის."""
    __tablename__ = "preqc_deleted_results"
    validation_id: Mapped[str] = mapped_column(String(45), primary_key=True)


PREQC_MAP_STATUSES = ("complete", "core", "unavailable")


class PreqcMap(Base):
    """Pre-QC რუკის snapshot (`preqc.pilot.map.v1`) — ერთი ვალიდაციისთვის ერთი, append-only.
    პირველი ჩანაწერი არასოდეს იცვლება (სხვა შიგთავსი → 409). ახალი ცხრილია — `create_all` ქმნის."""
    __tablename__ = "preqc_maps"
    __table_args__ = (CheckConstraint(_in("status", PREQC_MAP_STATUSES), name="ck_preqc_map_status"),)
    validation_id: Mapped[str] = mapped_column(ForeignKey("preqc_validations.validation_id"), primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("preqc_api_tokens.id"))
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(32))
    captured_at: Mapped[dt.datetime | None] = mapped_column(DateTime)       # UTC; Sender-ის აღების დრო
    received_at: Mapped[dt.datetime] = mapped_column(DateTime)                # UTC
    feature_count: Mapped[int] = mapped_column(Integer)
    byte_size: Mapped[int] = mapped_column(Integer)
    body: Mapped[dict] = mapped_column(JSON)
    body_digest: Mapped[str] = mapped_column(String(64))


PREQC_F2_STATES = ("present", "empty", "absent")


class PreqcF2Note(Base):
    """🔐 F2 შენიშვნის სრული ტექსტი (`preqc.pilot.f2.v1`) — ერთი ვალიდაციისთვის ერთი, append-only.

    `text_json` — ტექსტის JSON-სტრიქონი ASCII-ით (`json.dumps(text, ensure_ascii=True)`): ყოველთვის უდანაკარგოდ
    ბრუნდება `json.loads`-ით, NUL-ისა და წყვილის გარეშე surrogate-ის ჩათვლით (PostgreSQL-ის `text` მათ პირდაპირ ვერ
    ინახავს). ტექსტი პირად მონაცემს შეიცავს: მხოლოდ Admin ხედავს, ყოველი ნახვა აუდიტში იწერება."""
    __tablename__ = "preqc_f2_notes"
    __table_args__ = (CheckConstraint(_in("state", PREQC_F2_STATES), name="ck_preqc_f2_state"),)
    validation_id: Mapped[str] = mapped_column(ForeignKey("preqc_validations.validation_id"), primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("preqc_api_tokens.id"))
    state: Mapped[str] = mapped_column(String(16))
    text_json: Mapped[str | None] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer)
    nul_count: Mapped[int] = mapped_column(Integer)
    surrogate_count: Mapped[int] = mapped_column(Integer)
    text_sha256: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[dt.datetime] = mapped_column(DateTime)                # UTC


# ══════════════════════════════════════════════════════════════════════
#  შენიშვნები და იდეები (უკუკავშირი პლატფორმაზე) — ახალი ცხრილი, არსებულს არ ცვლის
# ══════════════════════════════════════════════════════════════════════
class FeedbackNote(Base):
    """მომხმარებლის შენიშვნა პლატფორმაზე. ოქმთან კავშირი სურვილისამებრაა (`item_id`) და ოქმს არ ცვლის.
    ავტორის ტექსტი არ იცვლება — მენეჯერი მხოლოდ სტატუსს ცვლის."""
    __tablename__ = "feedback_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    author_role: Mapped[str] = mapped_column(String(32))
    section: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("qc_items.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    status_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    status_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    author: Mapped[User] = relationship(foreign_keys=[author_id])
    status_by: Mapped[User | None] = relationship(foreign_keys=[status_by_id])
    item: Mapped["QcItem | None"] = relationship()

    __table_args__ = (     # მნიშვნელობები = services.feedback (SECTIONS / KINDS / STATUSES)
        CheckConstraint(_in("section", ("preqc", "qc", "stats", "workflow", "other")), name="ck_feedback_section"),
        CheckConstraint(_in("kind", ("bug", "wrong_check", "idea", "other")), name="ck_feedback_kind"),
        CheckConstraint(_in("status", ("new", "in_review", "done", "declined")), name="ck_feedback_status"),
    )


# ══════════════════════════════════════════════════════════════════════
#  T-042 — Desktop-იდან განაწილების API (docs/api/distribution-v1.md). 🔐 migration-only (scripts/migrate_dist_api.py)
# ══════════════════════════════════════════════════════════════════════
class DistApiToken(Base):
    """მანქანური ტოკენი, მიბმული ერთ მომხმარებელზე (admin / qc_manager). ნედლი secret არ ინახება — მხოლოდ SHA-256."""
    __tablename__ = "dist_api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class DistApiRun(Base):
    """Desktop-ის ერთი run (Idempotency). 🔐 მოთხოვნის სხეული არ ინახება — მხოლოდ მისი SHA-256 და 201-ის პასუხი (PID-ის გარეშე)."""
    __tablename__ = "dist_api_runs"

    run_key: Mapped[str] = mapped_column(String(36), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    distribution_run_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_runs.id"), index=True)
    token_id: Mapped[int | None] = mapped_column(ForeignKey("dist_api_tokens.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    response: Mapped[dict | None] = mapped_column(JSON)
    rolled_back_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class ItemPersonPid(Base):
    """🔐 შემსრულებლის პირადი ნომერი (მხოლოდ QCP_DIST_STORE_PID=1) — T-045 (საბოლოო): ღია ტექსტი, ნორმალიზებული
    (services/pid_store). მხოლოდ შიდა მიბმისთვის (D-7); არსად ჩანს: HTML, JSON, ექსპორტი, ლოგი, audit, events."""
    __tablename__ = "item_person_pids"

    item_person_id: Mapped[int] = mapped_column(ForeignKey("item_people.id", ondelete="CASCADE"), primary_key=True)
    personal_id: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    def __repr__(self):  # 🔐 PID / ანაბეჭდი არ იბეჭდება
        return f"<ItemPersonPid {self.item_person_id}>"


# ══════════════════════════════════════════════════════════════════════
#  T-044 — განაწილების აუზი (docs/api/distribution-pool-v1.3.md). 🔐 migration-only (scripts/migrate_dist_pool.py)
# ══════════════════════════════════════════════════════════════════════
class DistPoolUpload(Base):
    __tablename__ = "dist_pool_uploads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_key: Mapped[str] = mapped_column(String(36), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(64))
    token_id: Mapped[int | None] = mapped_column(ForeignKey("dist_api_tokens.id"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    distribution_run_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_runs.id"))
    ranges: Mapped[list | None] = mapped_column(JSON)
    snapshot: Mapped[str | None] = mapped_column(String(200))
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    response: Mapped[dict | None] = mapped_column(JSON)               # 🔐 PID-ის გარეშე
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    rolled_back_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    created_by: Mapped[User | None] = relationship()


class DistPoolItem(Base):
    """აუზის ჩანაწერი. status: open / assigned / removed. `cad_key` — partial UNIQUE (status != 'removed')."""
    __tablename__ = "dist_pool_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    upload_id: Mapped[int] = mapped_column(ForeignKey("dist_pool_uploads.id"), index=True)
    cadcode: Mapped[str] = mapped_column(String(64))
    cad_key: Mapped[str] = mapped_column(String(64))
    protocol_number: Mapped[str] = mapped_column(String(32))
    block_key: Mapped[str] = mapped_column(String(64))
    zone: Mapped[str | None] = mapped_column(String(8))
    sector: Mapped[str | None] = mapped_column(String(16))
    drawing_date: Mapped[dt.datetime | None] = mapped_column(DateTime)
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    record: Mapped[dict | None] = mapped_column(JSON)                 # 🔐 PID-ის გარეშე
    status: Mapped[str] = mapped_column(String(16), default="open")
    removed_reason: Mapped[str | None] = mapped_column(String(32))
    qc_item_id: Mapped[int | None] = mapped_column(ForeignKey("qc_items.id"), unique=True)
    assigned_to_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    assigned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    returned_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (
        CheckConstraint(_in("status", ("open", "assigned", "removed")), name="ck_pool_status"),
        Index("uq_pool_cad_key_active", "cad_key", unique=True,
              postgresql_where=sql_text("status <> 'removed'"), sqlite_where=sql_text("status <> 'removed'")),
        Index("ix_pool_status_block", "status", "block_key"),
        Index("ix_pool_block_status", "block_key", "status"),
        Index("ix_pool_status_zone", "status", "zone"),
        Index("ix_pool_status_manager", "status", "manager_id"),
        Index("ix_pool_status_drawing", "status", "drawing_date"),
        Index("ix_pool_assigned_status", "assigned_to_id", "status"),
    )


class DistPoolRestoreGrant(Base):
    """T-053 P2 — ადმინის ერთჯერადი აღდგენის ავტორიზაცია: ზუსტი ამოღებული ჩანაწერები (item_ids), უფლებამოსილი Desktop
    ტოკენი (გამგზავნი), ვადა. ტექსტური კოდი არ ინახება — მხოლოდ sha256; გამოიყენება ერთხელ, მხოლოდ წარმატებულ ტრანზაქციაში
    (used_at + used_upload_key). განმეორებითი ამოღება / გაუქმება → revoked_at. 🔐 PID / სახელები აქ არ ინახება.
    migration: scripts/migrate_t053_restore_grants.py (additive)."""
    __tablename__ = "dist_pool_restore_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("dist_api_tokens.id"), index=True)
    item_ids: Mapped[list] = mapped_column(JSON)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime)
    used_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    used_upload_key: Mapped[str | None] = mapped_column(String(36))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class SourceProtocolSet(Base):
    """T-058 §3–4 — წყაროს მეტამონაცემი: canonical საკადასტრო კოდის ყველა სტაბილური ოქმის ID (FLD_PAPER_ID) წყაროს snapshot-ში.
    QC ოქმს არ ქმნის და lookup / conflict / D3 / T-053-ის აკრძალვას / უფლებებს არ ცვლის. 🔐 PID / სახელი აქ არ ინახება.
    migration: scripts/migrate_t058_protocol_meta.py (additive)."""
    __tablename__ = "source_protocol_sets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_system: Mapped[str] = mapped_column(String(32))
    cad_key: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[str | None] = mapped_column(String(200))
    snapshot_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    version: Mapped[int] = mapped_column(Integer, default=1)
    checksum: Mapped[str] = mapped_column(String(64))
    protocol_count: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (UniqueConstraint("source_system", "cad_key", name="uq_source_protocol_set"),)


class SourceProtocolNumber(Base):
    __tablename__ = "source_protocol_numbers"

    set_id: Mapped[int] = mapped_column(ForeignKey("source_protocol_sets.id", ondelete="CASCADE"), primary_key=True)
    protocol_id: Mapped[str] = mapped_column(String(32), primary_key=True)

    __table_args__ = (Index("ix_source_protocol_numbers_pid", "protocol_id"),)


class DistPoolPid(Base):
    """🔐 T-045 (საბოლოო) — აუზის შემსრულებლის PID, ღია ტექსტი; position = record.performers[].position."""
    __tablename__ = "dist_pool_pids"

    pool_item_id: Mapped[int] = mapped_column(ForeignKey("dist_pool_items.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    personal_id: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    def __repr__(self):  # 🔐
        return f"<DistPoolPid {self.pool_item_id}:{self.position}>"


class DistPoolMission(Base):
    __tablename__ = "dist_pool_missions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    date_from: Mapped[dt.date] = mapped_column(Date)
    date_to: Mapped[dt.date] = mapped_column(Date)
    coverage_pct: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    __table_args__ = (CheckConstraint("coverage_pct >= 0 AND coverage_pct <= 100", name="ck_mission_pct"),)


class DistPoolRule(Base):
    __tablename__ = "dist_pool_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(32))
    level: Mapped[str] = mapped_column(String(16))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (
        CheckConstraint(_in("kind", ("zone", "sector", "manager")), name="ck_rule_kind"),
        CheckConstraint(_in("level", ("priority", "paused")), name="ck_rule_level"),
        UniqueConstraint("kind", "value", name="uq_rule_kind_value"),
    )


class DistOperatorState(Base):
    __tablename__ = "dist_operator_state"

    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    singles_credit: Mapped[int] = mapped_column(Integer, default=0)
    last_refill_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_refill_try_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


# ══════════════════════════════════════════════════════════════════════
#  T-073 „შეტყობინებები“ (D-017) — ერთადერთი ახალი ცხრილი (ლუკა, Q1). 🔐 migration-only (scripts/migrate_mail.py)
# ══════════════════════════════════════════════════════════════════════
class MailLetter(Base):
    """შენახული წერილი, თითო ადრესატზე: ადმინის შეტყობინება (`broadcast`) და სტატისტიკის წერილი (`fm_stats`, `qcm_stats`).
    დანარჩენი წერილები არ ინახება — გამოითვლება qc_events / dist_pool_uploads / feedback_notes-იდან (services/mail).
    `role` — რომელ როლში ჩანს (NULL = ნებისმიერში, broadcast). `slot` — სტატისტიკის დრო „kind:role:YYYY-MM-DDTHH“
    (თბილისი): (user_id, slot) უნიკალურია → თითო დროზე ზუსტად ერთი წერილი, რამდენი პროცესიც არ უნდა იყოს."""
    __tablename__ = "mail_letters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str | None] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    important: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    stats: Mapped[list | None] = mapped_column(JSON)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    batch: Mapped[str | None] = mapped_column(String(36))
    slot: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    __table_args__ = (
        CheckConstraint(_in("kind", ("broadcast", "fm_stats", "qcm_stats")), name="ck_mail_kind"),
        UniqueConstraint("user_id", "slot", name="uq_mail_user_slot"),
        Index("ix_mail_user_created", "user_id", "created_at"),
    )
