"""ისტორია: „შეიცვალა გაგზავნის შემდეგ“ (`edited`) — რა შეიცვალა (სალომე, 2026-11-25).

მხოლოდ მოვლენის უკვე შენახული `data`-დან (ახალი ცხრილი / migration — არა; ძველი ჩანაწერი არ გადაკეთდება):
- `data["surveyors"]` — BEFORE / AFTER (2026-11-20-დან): დაემატა / მოიხსნა ამზომველი, შეიცვალა შემდგენი;
- `data["field_manager"]` — {"from", "to"} (2026-11-25-დან);
- `data["before"]["comment"]` + `data["after"]["comment"]` — QC კომენტარი (ახალი მნიშვნელობა მხოლოდ 2026-11-25-დან
  ინახება; ძველ ჩანაწერზე კომენტარის ხაზი არ ჩანს — შინაარსი არ გამოიგონება);
- `data["before"]["codes"]` + `data["codes"]` — კოდები (🔐 ველის როლს არ ეჩვენება: ის კოდებს ოქმზეც არ ხედავს).

ველის როლს ისტორიულ ოქმზე კომენტარის ტექსტი `legacy_privacy`-ის იმავე ნიღბით გადაეცემა, რითაც ოქმზე
(`item_for`: QC-ის პირი → „ხარისხის კონტროლი“); ამზომველების / მენეჯრის სახელები — როგორც ოქმის ბარათზე. დეტალი თუ არ არის — სია ცარიელია და ჩანაწერი არსებული ფორმით რჩება."""
from .. import domain as D
from ..models import User
from . import legacy_privacy


def _key(p):
    return ("u", p.get("user_id")) if p.get("user_id") else ("n", p.get("name"))


def _primary(snap):
    return next((p.get("name") for p in snap if p.get("is_primary")), None)


def _surveyor_lines(sv):
    before, after = sv.get("before") or [], sv.get("after") or []
    bk, ak = {_key(p) for p in before}, {_key(p) for p in after}
    out = [("დაემატა ამზომველი", p.get("name")) for p in after if _key(p) not in bk]
    out += [("მოიხსნა ამზომველი", p.get("name")) for p in before if _key(p) not in ak]
    lines = [f"{label}: {name or '—'}" for label, name in out]
    pb, pa = _primary(before), _primary(after)
    if before and after and pb != pa:
        lines.append(f"შეიცვალა შემდგენი ამზომველი: {pb or '—'} → {pa or '—'}")
    return lines


def lines_for(db, e, field_side, mask=lambda v: v) -> list[str]:
    d = e.data if isinstance(e.data, dict) else {}
    if e.action != "edited" or not d:
        return []
    lines = []
    if isinstance(d.get("surveyors"), dict):
        lines += _surveyor_lines(d["surveyors"])
    fm = d.get("field_manager")
    if isinstance(fm, dict) and fm.get("from") != fm.get("to"):
        def name(uid):
            u = db.get(User, uid) if uid else None
            return u.full_name if u else "—"
        lines.append(f"შეიცვალა საველე მენეჯერი: {name(fm.get('from'))} → {name(fm.get('to'))}")
    before = d.get("before") if isinstance(d.get("before"), dict) else {}
    after = d.get("after") if isinstance(d.get("after"), dict) else None
    if after is not None and "comment" in before and (before.get("comment") or None) != (after.get("comment") or None):
        lines.append(f"შეიცვალა QC კომენტარი: „{mask(before.get('comment')) or '—'}“ → „{mask(after.get('comment')) or '—'}“")
    if not field_side and "codes" in before and "codes" in d:
        old, new = list(before.get("codes") or []), list(d.get("codes") or [])
        if sorted(old) != sorted(new):
            lines.append(f"შეიცვალა კოდები: {', '.join(old) or '—'} → {', '.join(new) or '—'}")
    return lines


def for_events(db, role, item, events) -> dict:
    """{event_id: [ხაზი, …]} — მხოლოდ `edited` მოვლენებზე, რომელთაც დეტალი აქვთ."""
    edited = [e for e in events if e.action == "edited" and isinstance(e.data, dict)]
    if not edited:
        return {}
    field_side = role in (D.FIELD_MANAGER, D.SURVEYOR)
    # 🔐 Codex QA P1 (2026-12-24): ველს QC თანამშრომლის სახელი რედაქტირების ძველ / ახალ ტექსტშიც — ყველა ოქმზე
    mask = legacy_privacy.field_mask(role, db, getattr(item, "_item", item))
    out = {}
    for e in edited:
        lines = lines_for(db, e, field_side, mask)
        if lines:
            out[e.id] = lines
    return out
