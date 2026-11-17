"""🔐 ისტორიული მონაცემი ველისთვის (სალომე, 2026-11-17): QC ოპერატორის ვინაობა ამზომველს / საველე მენეჯერს არ გადაეცემა.

ისტორიულ Excel-ში ფურცლის სახელი = QC ოპერატორის სახელი. ის ზის მოვლენის ტექსტში („ისტორიული Excel — <ფურცელი>,
სტრიქონი N“), `data.row`-ში („<ფურცელი>:N“), `data.raw`-ში (ხაზი სრულად) და ოქმის `legacy_source`-ში („xlsx:<ფურცელი>“).
ველის როლს ეს ყველაფერი სერვერზევე ეჭრება — ბაზაში არაფერი იცვლება: ვაბრუნებთ **ასლს** (ORM ობიექტს არ ვეხებით,
რომ autoflush-მა ბაზაში არ ჩაწეროს). QC / ადმინს — უცვლელად."""
from types import SimpleNamespace

from .. import domain as D

NEUTRAL = "გადმოტანილია ისტორიული მონაცემებიდან"
LEGACY_ACTIONS = frozenset({"legacy_import", "legacy_note", "legacy_history"})
SAFE_DATA = ("snapshot", "date_unknown")      # ძველი Google იმპორტის ანაბეჭდი — ოპერატორის ველი მასში არ არის


def hides(role) -> bool:
    return role in D.FIELD_ROLES


def is_legacy_event(e) -> bool:
    return e.action in LEGACY_ACTIONS or (isinstance(e.data, dict) and "import_run" in e.data)


def _comment(e):
    d = e.data if isinstance(e.data, dict) else {}
    # ისტორიის ხაზი: ტექსტი = ველის საკუთარი პასუხი (K) — რჩება; Excel-ის შენიშვნა და სხვა ყველაფერი — ნეიტრალური
    if e.action == "legacy_history" and "status" in d and "excel_note" not in d:
        return e.comment
    return NEUTRAL


def field_safe(e):
    """ერთი მოვლენის უსაფრთხო ასლი ველისთვის (ატრიბუტები, რასაც შაბლონი / API კითხულობს)."""
    d = e.data if isinstance(e.data, dict) else {}
    return SimpleNamespace(
        id=e.id, item_id=e.item_id, item=e.item, at=e.at, approx=e.approx, action=e.action,
        actor=e.actor, actor_id=e.actor_id, actor_role=e.actor_role,
        from_state=e.from_state, to_state=e.to_state,
        comment=_comment(e), data={k: d[k] for k in SAFE_DATA if k in d} or None)


def events_for(role, events):
    """ველის როლს — ისტორიული მოვლენები ასლით, ოპერატორის ვინაობის გარეშე; დანარჩენს — უცვლელად."""
    if not hides(role):
        return list(events)
    return [field_safe(e) if is_legacy_event(e) else e for e in events]


def source_label(role, item) -> str | None:
    """ოქმის „წყაროს“ წარწერა: ველს — მხოლოდ ნეიტრალური ტექსტი, QC / ადმინს — ფურცელი და სტრიქონი."""
    if not item.is_legacy:
        return None
    if hides(role):
        return NEUTRAL
    return f"ძველი ცხრილიდან · {item.legacy_source}, მწკრ. {item.legacy_row}"
