"""T-055 (ვარიანტი ა): ისტორიული დროების ჩვენება HTML-ში. ბაზა, API, ექსპორტი და დღის საზღვრები არ იცვლება.

ბაზაში naive დრო სამი სახისაა:
- **PLATFORM** — პლატფორმის ჩაწერის გზა, `datetime.now()` სერვერზე (Render — UTC, ლოკალური Windows — თბილისი) → `local_dt`;
- **SOURCE** — წყაროს (ძველი ცხრილის / Excel-ის) თბილისის კედლის საათი → უცვლელი (`dt`);
- **UNKNOWN** — ჩაწერის გზა ზონას არ ადასტურებს → უცვლელი (`dt`), დამატებითი გადაწევის გარეშე.

ზონას ადასტურებს **მხოლოდ ჩაწერის გზა** (მოვლენის action / დაკავშირებული პლატფორმის მოვლენა). `approx` და `is_legacy`
ცალ-ცალკე მტკიცებულებად არ ითვლება (`approx=True` legacy მოვლენაზე შეიძლება იყოს როგორც წყაროს თარიღი, ისე `now`).
"""
from __future__ import annotations

import datetime as dt

PLATFORM, SOURCE, UNKNOWN = "platform", "source", "unknown"

# ძველი მონაცემის მოვლენები (legacy_import.py — Google ცხრილი; legacy_write.py — ისტორიული Excel).
# `at` = წყაროს თარიღი (თბილისი) ან, თარიღის არქონისას, იმპორტის `datetime.now()` — იმ მანქანის ზონით, სადაც იმპორტი
# გაეშვა (`scripts/legacy_import_xlsx.py` / `build_db.py` შეიძლება ლოკალურად გაეშვას). სერვერის ზონა არ დასტურდება.
LEGACY_EVENT_ACTIONS = frozenset({"legacy_import", "legacy_history", "legacy_note"})
# ოპერატორის გაშვებული სკრიპტი (`scripts/migrate_returned_to_manager.py`): `datetime.now()` გამშვები მანქანის ზონით.
SCRIPT_EVENT_ACTIONS = frozenset({"state_migrated", "state_migration_reverted"})
# ისტორიულ ოქმზე ველი პლატფორმამ ჩაწერა, თუ იმავე ოქმზე არის პლატფორმის მოვლენა (`workflow.apply`: ჯერ `now`,
# ბოლოს `_event` → `datetime.now()`), რომელიც ამ მნიშვნელობიდან 0…60 წამშია. წყაროს დროს მიკროწამი არ აქვს.
MATCH_WINDOW = dt.timedelta(seconds=60)
ITEM_FIELDS = ("checked_at", "first_sent_at", "field_responded_at")


def event_zone(e) -> str:
    """QcEvent.at-ის წყარო. legacy / სკრიპტის მოვლენა → წყაროს თარიღი ან უცნობი; დანარჩენი — პლატფორმის ჩაწერა."""
    action = getattr(e, "action", None)
    if action in SCRIPT_EVENT_ACTIONS:
        return UNKNOWN
    if action in LEGACY_EVENT_ACTIONS:
        d = getattr(e, "data", None) or {}
        # legacy_write: `date_unknown` = False → `at` წყაროს თარიღია. Excel-ის შენიშვნას (`excel_note`) ეს დროშა
        # ყოველთვის True აქვს, თარიღის მიუხედავად — ამიტომ ის არ ითვლება.
        if "import_run" in d and "excel_note" not in d and d.get("date_unknown") is False:
            return SOURCE
        return UNKNOWN
    return PLATFORM


def _is_platform_item(item) -> bool:
    # ისტორიულ ოქმს ყოველთვის აქვს `is_legacy` და წყაროს მისამართი (legacy_source / legacy_row) — სამივე უნდა აკლდეს.
    return not item.is_legacy and item.legacy_source is None and item.legacy_row is None


def item_zone(item, field: str, events=None) -> str:
    """QcItem.checked_at / first_sent_at / field_responded_at-ის წყარო.

    პლატფორმის ოქმი: ამ ველებს წერს მხოლოდ `workflow.apply` (`datetime.now()`) → PLATFORM.
    ისტორიული ოქმი: წყაროს მნიშვნელობა (უცვლელი) ან, თუ ველი იმპორტის შემდეგ პლატფორმამ შეავსო, PLATFORM — მხოლოდ
    დაკავშირებული პლატფორმის მოვლენით დადასტურებისას. სხვა შემთხვევა → UNKNOWN."""
    if field not in ITEM_FIELDS:
        raise ValueError(field)
    v = getattr(item, field, None)
    if not isinstance(v, dt.datetime) or v.tzinfo is not None:
        return UNKNOWN
    if _is_platform_item(item):
        return PLATFORM
    if v.microsecond == 0:                     # წყაროს / ცხრილის დრო — წამის სიზუსტით
        return UNKNOWN
    for e in (item.events if events is None else events):
        at = getattr(e, "at", None)
        if (isinstance(at, dt.datetime) and at.tzinfo is None and getattr(e, "actor_id", None) is not None
                and event_zone(e) == PLATFORM and dt.timedelta(0) <= at - v <= MATCH_WINDOW):
            return PLATFORM
    return UNKNOWN
