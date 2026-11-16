# -*- coding: utf-8 -*-
"""Pre-QC: რატომ ვერ ხედავს ამზომველი / მენეჯერი მიღებულ შედეგებს — **READ-ONLY** დიაგნოსტიკა.

    python scripts/preqc_visibility_check.py --user-id N [--role surveyor|field_manager]

ამოწმებს `visible_validations`-ის ყველა პირობას იმავე კოდით, რასაც Hosted იყენებს, და ბეჭდავს მხოლოდ
სტატუსებს / რაოდენობებს (სახელი, ოქმის ნომერი, ელფოსტა — არა).

⚠️ ENV-ის პირობები (`QCP_PREQC_*`) ამ პროცესის გარემოდან იკითხება — ჩაწერეთ იგივე მნიშვნელობები, რაც Render-შია
   (საიდუმლო არ არის: FIELD_VISIBLE / REQUIRE_SURVEYOR / NAME_ACCESS / PILOT_MANAGER_IDS).
🔐 ტრანზაქცია read-only (PostgreSQL `SET TRANSACTION READ ONLY`); ბაზაში არაფერი იწერება.
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app import domain as D  # noqa: E402
from app import scope  # noqa: E402
from app.db import SessionLocal, verify_database  # noqa: E402
from app.models import PreqcNameMapping, PreqcSurveyorName, PreqcValidation, Team, TeamMember, User  # noqa: E402
from app.security import Ctx  # noqa: E402
from app.services import preqc_identity as ID  # noqa: E402
from app.services import preqc_ingest as I  # noqa: E402
from app.services import preqc_review as R  # noqa: E402
from app.services.people import name_key  # noqa: E402


def ok(b):
    return "✅" if b else "❌"


def run(db, user_id: int, role: str) -> dict:
    out = {}
    current = select(PreqcValidation).where(I.current_only())
    rows = db.scalars(current).all()
    out["validations_total"] = db.scalar(select(func.count()).select_from(PreqcValidation))
    out["validations_current"] = len(rows)
    out["with_names_indexed"] = db.scalar(select(func.count(func.distinct(PreqcSurveyorName.validation_id))))
    out["with_refs"] = sum(1 for r in rows if I.preqc_identity.payload_refs(r.payload["protocol"]))
    # ხარვეზები წესის დონით და მდგომარეობით (Admin-ის თვალით, იგივე `_state`)
    table, cut = R.rules(db), R.cutoff(db)
    hist = R.decisions(db, [r.validation_id for r in rows])
    tiers, states = Counter(), Counter()
    for r in rows:
        old = R.legacy(cut, r.payload, r.checked_at)
        for i, f in enumerate(r.payload.get("findings") or []):
            rule = R.rule_of(table, f.get("code"))
            tiers[rule["tier"]] += 1
            states[R._state(rule, f, r.checked_at, hist.get((r.validation_id, i)), old)[0]] += 1
    out["findings_by_tier"], out["findings_by_state"] = dict(tiers), dict(states)
    out["review_cutoff_set"] = cut is not None
    # ENV პირობები (ამ პროცესის გარემოდან)
    out["ENV_FIELD_VISIBLE"] = I.PREQC_FIELD_VISIBLE                 # ზუსტად ის მნიშვნელობა, რასაც ჩამკეტი კითხულობს
    out["ENV_REQUIRE_SURVEYOR"] = I.PREQC_REQUIRE_SURVEYOR
    out["ENV_NAME_ACCESS"] = config.PREQC_NAME_ACCESS
    out["ENV_PILOT_MANAGER_IDS_valid"] = ID.pilot_ids_ok()
    out["ENV_ALL_SURVEYORS"] = config.PREQC_ALL_SURVEYORS        # 1 → ამზომველს პილოტის გუნდი არ სჭირდება
    out["ENV_SURVEYOR_KEY_set"] = bool(ID.keys())
    # მომხმარებელი
    u = db.get(User, user_id)
    if u is None:
        out["user"] = "ვერ მოიძებნა"
        return out
    out["user_active"], out["user_roles"] = u.active, sorted(u.role_set)
    out["user_has_role"] = role in u.role_set
    pilot = ID._pilot_managers(db)
    out["pilot_managers_active"] = len(pilot)
    ctx = Ctx(u, role)
    if role == D.SURVEYOR:
        teams = db.execute(select(Team.manager_id, Team.active, TeamMember.valid_from, TeamMember.valid_to)
                           .join(Team, Team.id == TeamMember.team_id).where(TeamMember.user_id == u.id)).all()
        out["team_memberships"] = len(teams)
        out["member_of_pilot_team_today"] = any(u.id in db.scalars(scope._team_members(m)).all() for m in pilot)
    else:
        out["is_pilot_manager"] = u.id in pilot
        out["team_members_today"] = len(db.scalars(scope._team_members(u.id)).all())
    out["visible_user_ids"] = len(ID._visible_user_ids(db, ctx))
    k = name_key(u.full_name)
    maps = db.scalars(select(PreqcNameMapping).where(PreqcNameMapping.user_id == u.id,
                                                     PreqcNameMapping.revoked_at.is_(None))).all()
    out["approved_name_mappings_for_user"] = len(maps)
    trusted = ID.trusted_name_keys(db)
    out["approved_mappings_still_valid"] = sum(1 for m in maps if trusted.get(m.name_key) == u.id)
    out["mapping_matches_own_name"] = any(m.name_key == k for m in maps)
    names_for = [m.name_key for m in maps] or [k]
    out["validations_with_his_name"] = db.scalar(select(func.count(func.distinct(PreqcSurveyorName.validation_id)))
                                                 .where(PreqcSurveyorName.name_key.in_(names_for)))
    owners = ID.name_owners(db)
    out["validations_owned_by_name"] = sum(1 for o in owners.values() if u.id in o)
    out["name_visible_ids"] = len(ID.name_visible_ids(ctx))
    out["visible_validations_now"] = db.scalar(select(func.count()).select_from(I.visible_validations(ctx).subquery()))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pre-QC visibility diagnosis (read-only)")
    ap.add_argument("--user-id", type=int, required=True)
    ap.add_argument("--role", default=D.SURVEYOR, choices=[D.SURVEYOR, D.FIELD_MANAGER])
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        verify_database()
        with SessionLocal() as db:
            pg = db.get_bind().dialect.name == "postgresql"
            db.execute(text("SET TRANSACTION READ ONLY" if pg else "PRAGMA query_only = ON"))
            try:
                out = run(db, a.user_id, a.role)
            finally:
                if not pg:                                      # იმავე კავშირზე, rollback-მდე (pool-ში დაბრუნებამდე)
                    db.execute(text("PRAGMA query_only = OFF"))
                db.rollback()
    except Exception as exc:                                                 # noqa: BLE001
        print(f"შეცდომა ({type(exc).__name__}) — არაფერი შეცვლილა.")
        return 3
    for k, v in out.items():
        mark = ok(v) if isinstance(v, bool) else " "
        print(f"{mark} {k}: {v}")
    gates = [("ENV_FIELD_VISIBLE", True), ("ENV_REQUIRE_SURVEYOR", True), ("ENV_NAME_ACCESS", True),
             ("ENV_PILOT_MANAGER_IDS_valid", True), ("user_active", True), ("user_has_role", True)]
    failed = [g for g, want in gates if out.get(g) is not want]
    if a.role == D.SURVEYOR and out.get("member_of_pilot_team_today") is False and not out.get("ENV_ALL_SURVEYORS"):
        failed.append("member_of_pilot_team_today")
    if out.get("approved_mappings_still_valid") == 0:
        failed.append("approved_mappings_still_valid")
    print("\nპირველი დაბლოკილი პირობა:", failed[0] if failed else "— არცერთი (თუ 0 მაინც ჩანს, იხ. validations_owned_by_name)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
