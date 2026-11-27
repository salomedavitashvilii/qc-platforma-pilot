"""T-055 (ვარიანტი ა): ისტორიული დროების ჩვენება HTML-ში. ბაზა, API, ექსპორტი და დღის საზღვრები არ იცვლება.

ბაზაში naive დრო სამი სახისაა:
- **PLATFORM** — გადამოწმებული პლატფორმის ჩაწერის გზა, `datetime.now()` სერვერზე (Render — UTC, ლოკალური Windows —
  თბილისი) → `local_dt`;
- **SOURCE** — წყაროს (ძველი ცხრილის / Excel-ის) თბილისის კედლის საათი → უცვლელი (`dt`);
- **UNKNOWN** — ჩაწერის გზა ზონას ცალსახად არ ადასტურებს → უცვლელი (`dt`), დამატებითი გადაწევის გარეშე.

ზონას ადასტურებს **მხოლოდ ჩაწერის გზა**. დროითი სიახლოვე, მიკროწამები, `approx`, `is_legacy` ან მომდევნო მოვლენის
სახელი მტკიცებულებად არ ითვლება (Codex NO-GO eaaec55: workflow ზოგ მოქმედებაში ძველ მნიშვნელობას ინარჩუნებს).
"""
from __future__ import annotations

import datetime as dt

from .. import domain as D

PLATFORM, SOURCE, UNKNOWN = "platform", "source", "unknown"

# ძველი მონაცემის მოვლენები (legacy_import.py — Google ცხრილი; legacy_write.py — ისტორიული Excel).
# `at` = წყაროს თარიღი (თბილისი) ან, თარიღის არქონისას, იმპორტის `datetime.now()` — იმ მანქანის ზონით, სადაც იმპორტი
# გაეშვა (`scripts/legacy_import_xlsx.py` / `build_db.py` შეიძლება ლოკალურად გაეშვას). სერვერის ზონა არ დასტურდება.
LEGACY_EVENT_ACTIONS = frozenset({"legacy_import", "legacy_history", "legacy_note"})
# ოპერატორის გაშვებული სკრიპტი (`scripts/migrate_returned_to_manager.py`): `datetime.now()` გამშვები მანქანის ზონით.
SCRIPT_EVENT_ACTIONS = frozenset({"state_migrated", "state_migration_reverted"})
# გადამოწმებული პლატფორმის მოვლენები: ცნობილი action (D.EVENT_LABELS), რომელსაც მხოლოდ სერვერის კოდი წერს
# `datetime.now()`-ით (workflow._event, archive, decision_change, pool, sporadic, distribution, distributor_import).
# უცნობი ან ცარიელი action → UNKNOWN.
PLATFORM_EVENT_ACTIONS = frozenset(D.EVENT_LABELS) - LEGACY_EVENT_ACTIONS - SCRIPT_EVENT_ACTIONS
ITEM_FIELDS = ("checked_at", "first_sent_at", "field_responded_at")


def event_zone(e) -> str:
    """QcEvent.at-ის წყარო: გადამოწმებული პლატფორმის action → PLATFORM; legacy_write-ის ცნობილი თარიღი → SOURCE;
    დანარჩენი (legacy თარიღის გარეშე, Excel-ის შენიშვნა, სკრიპტი, უცნობი / ცარიელი action) → UNKNOWN."""
    action = getattr(e, "action", None)
    if action in PLATFORM_EVENT_ACTIONS:
        return PLATFORM
    if action in LEGACY_EVENT_ACTIONS:
        d = getattr(e, "data", None) or {}
        # legacy_write: `date_unknown` = False → `at` წყაროს თარიღია. Excel-ის შენიშვნას (`excel_note`) ეს დროშა
        # ყოველთვის True აქვს, თარიღის მიუხედავად — ამიტომ ის არ ითვლება.
        if "import_run" in d and "excel_note" not in d and d.get("date_unknown") is False:
            return SOURCE
    return UNKNOWN


def _is_platform_item(item) -> bool:
    # ისტორიულ ოქმს ყოველთვის აქვს `is_legacy` და წყაროს მისამართი / დამატებითი ველები (legacy_source, legacy_row,
    # legacy_extra — მაგ. `sent_at_import_time`). პლატფორმის ოქმად ითვლება მხოლოდ ის, რომელსაც ოთხივე აკლია.
    return (not item.is_legacy and item.legacy_source is None and item.legacy_row is None
            and not getattr(item, "legacy_extra", None))


def item_zone(item, field: str, events=None) -> str:
    """QcItem.checked_at / first_sent_at / field_responded_at-ის წყარო.

    პლატფორმის ოქმი: ამ ველებს წერს მხოლოდ `workflow.apply` (`datetime.now()`) → PLATFORM.
    ისტორიული ოქმი: მნიშვნელობა შეიძლება იყოს წყაროს თბილისის დრო, იმპორტის მანქანის `now()` (`sent_at_import_time`)
    ან იმპორტის შემდეგ შენარჩუნებული / შევსებული — არსებულ მონაცემში ცალსახა მტკიცებულება არ არის → UNKNOWN.
    `events` — თავსებადობისთვის; წარმომავლობის მტკიცებულებად აღარ გამოიყენება."""
    if field not in ITEM_FIELDS:
        raise ValueError(field)
    v = getattr(item, field, None)
    if not isinstance(v, dt.datetime) or v.tzinfo is not None:
        return UNKNOWN
    return PLATFORM if _is_platform_item(item) else UNKNOWN
