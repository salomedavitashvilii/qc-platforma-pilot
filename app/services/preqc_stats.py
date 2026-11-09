# -*- coding: utf-8 -*-
"""რეალური Pre-QC სტატისტიკა — წყარო `preqc_validations` (არა სადემონსტრაციო `preqc_checks`).

  შემოწმება       — ერთი მიღებული შედეგი (`validation_id`); ხელახალი სინქრონი ახალ ჩანაწერს არ ქმნის (idempotency),
                    ამიტომ ორჯერ ვერ დაითვლება.
  უნიკალური ოქმი  — განსხვავებული `protocol.protocol_number`.
  სტატუსი         — `result.status`: pass / warn / review / fail. UNKNOWN სტატუსი არ არის — ეს პუნქტების რიცხვია
                    (`result.counts.unknown`): ვითვლით შემოწმებებს ≥1 UNKNOWN-ით და UNKNOWN პუნქტების ჯამს.
🔐 წვდომა — `preqc_ingest.visible_validations(ctx)` (ამზომველი — საკუთარი, საველე მენეჯერი — გუნდის, Admin — ყველა).
🔐 ამზომველს / მენეჯერს შედეგი მიეწერება **მხოლოდ** D2-ის სახელით სანდოდ დაკავშირებისას (`preqc_surveyor_links`,
   status=matched); დანარჩენი — „დაუკავშირებელი“ და არავის ეწერება.
"""
import datetime as dt
from collections import Counter, defaultdict

from sqlalchemy import select

from .. import domain as D
from .. import scope
from ..models import PreqcSurveyorLink, PreqcValidation, Team, TeamMember, User
from .preqc_ingest import visible_validations

STATUSES = ("pass", "warn", "review", "fail")
LABELS = {"pass": "PASS — წესრიგშია", "warn": "WARN — გაფრთხილება", "review": "REVIEW — ხელით გადასამოწმებელი",
          "fail": "FAIL — საჭიროა გასწორება"}


def _date(s, end=False):
    try:
        d = dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return dt.datetime.combine(d, dt.time.max if end else dt.time.min)


def _manager_of(db) -> dict:
    """surveyor_id → field manager id (აქტიური გუნდის მიხედვით, დღევანდელი თარიღით)."""
    today = dt.date.today()
    rows = db.execute(select(TeamMember.user_id, TeamMember.valid_from, TeamMember.valid_to, Team.manager_id)
                      .join(Team, Team.id == TeamMember.team_id).where(Team.active.is_(True)))
    out = {}
    for uid, vf, vt, mid in rows:
        if mid and (vf is None or vf <= today) and (vt is None or vt >= today):
            out.setdefault(uid, mid)
    return out


def options(db, ctx) -> dict:
    """ფილტრების არჩევანი — მხოლოდ ის, რაც აქტიურ როლს ეკუთვნის."""
    if ctx.role == D.SURVEYOR:
        return {"surveyors": [], "managers": []}
    surv = select(User.id, User.full_name).join(PreqcSurveyorLink, PreqcSurveyorLink.surveyor_id == User.id) \
        .where(PreqcSurveyorLink.status == "matched").distinct().order_by(User.full_name)
    if ctx.role == D.FIELD_MANAGER:
        surv = surv.where(User.id.in_(scope._team_members(ctx.user.id)))
        return {"surveyors": db.execute(surv).all(), "managers": []}
    mgrs = db.execute(select(User.id, User.full_name).join(Team, Team.manager_id == User.id)
                      .where(Team.active.is_(True)).distinct().order_by(User.full_name)).all()
    return {"surveyors": db.execute(surv).all(), "managers": mgrs}


def compute(db, ctx, f: dict) -> dict:
    q = visible_validations(ctx).outerjoin(
        PreqcSurveyorLink, PreqcSurveyorLink.validation_id == PreqcValidation.validation_id
    ).with_only_columns(
        PreqcValidation.validation_id, PreqcValidation.checked_at,
        PreqcValidation.payload["protocol"]["protocol_number"].as_string(),
        PreqcValidation.payload["result"]["status"].as_string(),
        PreqcValidation.payload["result"]["counts"]["unknown"].as_integer(),
        PreqcSurveyorLink.status, PreqcSurveyorLink.surveyor_id)
    if _date(f.get("date_from")):
        q = q.where(PreqcValidation.checked_at >= _date(f["date_from"]))
    if _date(f.get("date_to"), True):
        q = q.where(PreqcValidation.checked_at <= _date(f["date_to"], True))
    opts = options(db, ctx)
    allowed_s = {s.id for s in opts["surveyors"]}
    allowed_m = {m.id for m in opts["managers"]}
    surveyor = int(f["surveyor"]) if str(f.get("surveyor", "")).isdigit() and int(f["surveyor"]) in allowed_s else None
    manager = int(f["manager"]) if str(f.get("manager", "")).isdigit() and int(f["manager"]) in allowed_m else None
    mgr_of = _manager_of(db)

    total, unk_checks, unk_items, protos = Counter(), 0, 0, set()
    per_s = defaultdict(lambda: {"checks": 0, "protocols": set(), **{s: 0 for s in STATUSES}, "unknown": 0})
    per_m = defaultdict(lambda: {"checks": 0, "protocols": set(), **{s: 0 for s in STATUSES}, "unknown": 0})
    unlinked = Counter()
    for _vid, _at, proto, status, unknown, link_status, sid in db.execute(q):
        matched = link_status == "matched" and sid is not None
        if surveyor is not None and not (matched and sid == surveyor):
            continue
        if manager is not None and not (matched and mgr_of.get(sid) == manager):
            continue
        unknown = unknown or 0
        total[status] += 1
        protos.add(proto)
        unk_checks += 1 if unknown else 0
        unk_items += unknown
        if not matched:
            unlinked[link_status or "no_name"] += 1
            continue
        for bucket in (per_s[sid], per_m[mgr_of[sid]] if sid in mgr_of else None):
            if bucket is None:
                continue
            bucket["checks"] += 1
            bucket["protocols"].add(proto)
            bucket[status] = bucket.get(status, 0) + 1
            bucket["unknown"] += 1 if unknown else 0

    names = dict(db.execute(select(User.id, User.full_name).where(User.id.in_(set(per_s) | set(per_m)))).all())

    def rows(d):
        out = [{"id": k, "name": names.get(k, "—"), **{x: v[x] for x in ("checks", "unknown", *STATUSES)},
                "protocols": len(v["protocols"])} for k, v in d.items()]
        return sorted(out, key=lambda r: -r["checks"])

    return {"checks": sum(total.values()), "protocols": len(protos), "by_status": {s: total.get(s, 0) for s in STATUSES},
            "unknown_checks": unk_checks, "unknown_items": unk_items, "surveyors": rows(per_s),
            "managers": rows(per_m) if ctx.role == D.ADMIN else [], "unlinked": dict(unlinked),
            "unlinked_total": sum(unlinked.values()), "filters": {"surveyor": surveyor, "manager": manager},
            "options": opts}
