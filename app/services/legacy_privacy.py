"""🔐 ისტორიული მონაცემი ველისთვის (სალომე, 2026-11-17): QC ოპერატორის ვინაობა ამზომველს / საველე მენეჯერს არ გადაეცემა.

ისტორიულ Excel-ში ფურცლის სახელი = QC ოპერატორის სახელი. ის ზის მოვლენის ტექსტში („ისტორიული Excel — <ფურცელი>,
სტრიქონი N“), `data.row`-ში („<ფურცელი>:N“), `data.raw`-ში (ხაზი სრულად) და ოქმის `legacy_source`-ში („xlsx:<ფურცელი>“).
ველის როლს ეს ყველაფერი სერვერზევე ეჭრება — ბაზაში არაფერი იცვლება: ვაბრუნებთ **ასლს** (ORM ობიექტს არ ვეხებით,
რომ autoflush-მა ბაზაში არ ჩაწეროს). QC / ადმინს — უცვლელად."""
import re
from types import SimpleNamespace

from sqlalchemy import select

from .. import domain as D

NEUTRAL = "გადმოტანილია ისტორიული მონაცემებიდან"
LEGACY_ACTIONS = frozenset({"legacy_import", "legacy_note", "legacy_history"})
# ველს გადაეცემა მხოლოდ: ძველი Google იმპორტის ანაბეჭდი (ოპერატორის ველი მასში არ არის), თარიღის უცნობობა და ველის
# საკუთარი რეაგირება — ძველი ცხრილის საველე სტატუსი (J, `jstatus`), აღდგენილი მიმდინარე პასუხი (`response`) და მისი
# ნიშანი (`restored_field_response`; სალომე, 2026-12-09). QC-ის ვინაობა / ფურცელი (`row`, `raw`), QC სტატუსი (`status`),
# აღდგენის დეტალები (`restore`), Excel-ის შენიშვნის სვეტი და იმპორტის ნომერი — ისევ იჭრება.
SAFE_DATA = ("snapshot", "date_unknown", "jstatus", "response", "restored_field_response", "restore_rolled_back")
# 🔐 Codex QA P1 (2026-12-09): ძველ ცხრილში J სვეტი თავისუფალი ტექსტია და შეიძლება QC თანამშრომლის სახელს შეიცავდეს —
# ველს გადაეცემა მხოლოდ წინასწარ განსაზღვრული საველე სტატუსი (ცხრილის სტატუსები + „ნაწილობრივ შესწორდა“),
# სხვა ნებისმიერი ტექსტი იჭრება. QC / ადმინი ხედავს უცვლელად.
FIELD_STATUSES = frozenset(D.RESPONSE_FROM_SHEET) | {"ნაწილობრივ შესწორდა"}
_FLAGS = frozenset({"date_unknown", "restored_field_response", "restore_rolled_back"})


def field_status(v) -> str | None:
    """ძველი ცხრილის საველე სტატუსი ველისთვის: მხოლოდ ცნობილი მნიშვნელობა (ზედმეტი სივრცის გარეშე), სხვა — None."""
    s = " ".join(v.split()) if isinstance(v, str) else ""
    return s if s in FIELD_STATUSES else None


def _safe_data(d: dict) -> dict | None:
    out = {}
    for k in SAFE_DATA:
        if k not in d:
            continue
        v = d[k]
        if k == "jstatus":
            v = field_status(v)
        elif k == "response":
            v = v if isinstance(v, str) and v in D.RESPONSE_LABELS else None
        elif k in _FLAGS:
            v = v if isinstance(v, bool) else None
        elif k == "snapshot" and isinstance(v, dict) and "jstatus" in v:
            v = {**v, "jstatus": field_status(v["jstatus"])}
            if v["jstatus"] is None:
                del v["jstatus"]
        if v is not None:
            out[k] = v
    return out or None


def hides(role) -> bool:
    return role in D.FIELD_ROLES


def is_legacy_event(e) -> bool:
    return e.action in LEGACY_ACTIONS or (isinstance(e.data, dict) and "import_run" in e.data)


# ── ტექსტში ოპერატორის სახელის დაფარვა (სალომე, 2026-11-17: K-ს პასუხი რჩება, ოპერატორის ვინაობა — არა) ──────────
MASK = D.QC_ANON_LABEL                       # „ხარისხის კონტროლი“ — ველი QC-ის პირს ისედაც ასე ხედავს (T-031)
# 🔐 Codex QA (2026-12-24): manager_visa_comment — იგივე წესით, რაც დანარჩენ კომენტარებზე (ოქმის გვერდი = API / ისტორია)
TEXT_FIELDS = frozenset({"qc_comment", "field_comment", "returned_comment", "qcm_explanation", "manager_visa_comment"})
_SUFFIX = "(?:ს|მ|მა|ის|ით|ად|ზე|ში|თან|სთან|სთვის|ისთვის|სგან|ისგან|იდან|საც|მაც|ც|ო)?"


def operator_names(db, item=None) -> set[str]:
    """ისტორიული QC ოპერატორები: QC ოპერატორის როლის ყველა მომხმარებელი (აქტიურიც, გასულიც) + ამ ოქმის ფურცელი
    და Excel-ის სახელი, თუ ოპერატორი პლატფორმაში არ არის."""
    from ..models import User, UserRole
    names = set(db.scalars(select(User.full_name).join(UserRole, UserRole.user_id == User.id)
                           .where(UserRole.role == D.QC_OPERATOR)))
    if item is not None and item.is_legacy:
        names |= operator_names_extra(item)
    names = {n.strip() for n in names if n and n.strip()}
    return names - own_surveyors(item, names) if item is not None else names


def own_surveyors(item, names) -> set[str]:
    """🔐 P1 (2026-11-20): ამ ოქმის ლეგიტიმური ამზომველი (ანგარიშით მიბმული), რომელიც დღეს QC-შიც მუშაობს, ველს
    ამზომველად რჩება — მისი სახელი ტექსტში არ იფარება. გამონაკლისი: ის თავად არის ამ ოქმის QC ოპერატორი (operator_id,
    ფურცელი / legacy_extra.operator_name) — მაშინ იფარება, როგორც დღემდე."""
    extra = operator_names_extra(item) if item.is_legacy else set()
    out = set()
    for p in item.surveyors:
        u = p.user if p.user_id else None
        if u is None or p.user_id == item.operator_id:
            continue
        n = (u.full_name or "").strip()
        if n and n in names and n not in extra:
            out.add(n)
    return out


def masker(names):
    """სრული სახელი და მისი ნაწილები (≥3 ასო), ქართული ბრუნვის დაბოლოებით (თეკლამ, ხუნდაძის…) → MASK."""
    alts = set()
    for n in names:
        for t in {n, *n.split()}:
            t = t.strip(" .,;:()\"'„“")
            if len(t) < 3:
                continue
            alts.add(re.escape(t) + _SUFFIX)
            if t[-1] in "აე":                                # ხუნდაძე → ხუნდაძის / ხუნდაძით
                alts.add(re.escape(t[:-1]) + "(?:ის|ით|ისთვის|ისგან|იდან)")
            elif t[-1] == "ი":                               # ბერიშვილი → ბერიშვილმა / ბერიშვილს / ბერიშვილის
                alts.add(re.escape(t[:-1]) + "(?:ის|ით|მა|ს|სთან|ისთვის|ისგან|იდან)")
    if not alts:
        return lambda v: v
    rx = re.compile(r"(?<!\w)(?:" + "|".join(sorted(alts, key=len, reverse=True)) + r")(?!\w)")
    return lambda v: rx.sub(MASK, v) if isinstance(v, str) and v else v


class FieldItem:
    """ოქმის ხედი ველისთვის: თავისუფალ ტექსტში ოპერატორის სახელი დაფარულია; ყველა სხვა ატრიბუტი — ოქმიდან უცვლელად.
    ORM ობიექტი არ იცვლება."""
    __slots__ = ("_item", "_mask")

    def __init__(self, item, mask):
        object.__setattr__(self, "_item", item)
        object.__setattr__(self, "_mask", mask)

    def __getattr__(self, k):
        v = getattr(self._item, k)
        return self._mask(v) if k in TEXT_FIELDS else v

    def __setattr__(self, k, v):
        raise AttributeError("read-only view")


def item_for(role, db, item):
    """ველის როლი → FieldItem (ყველა ოქმი, ისტორიულიც და ახალიც — Codex QA P1, 2026-12-24: UI = API): თავისუფალ
    ტექსტში QC ოპერატორის / მენეჯრის / ადმინის სახელი დაფარულია (field_mask); სხვა როლს — იგივე ობიექტი."""
    if not hides(role):
        return item
    return FieldItem(item, field_mask(role, db, item))


def _lazy_mask(item, names, quick):
    """სიისთვის: ჯერ საერთო ნიღაბი (ერთი regex ყველა ოქმზე); ტექსტში სახელი თუ მოიძებნა — მაშინ ზუსტი, ამ ოქმის საკუთარი
    ორმაგი როლის ამზომველის გამონაკლისით (own_surveyors). ასე სიის ოქმებზე ზედმეტი მოთხოვნა არ ხდება."""
    exact = []

    def m(v):
        if not isinstance(v, str) or not v or quick(v) == v:
            return v
        if not exact:
            exact.append(masker(names - own_surveyors(item, names)))
        return exact[0](v)
    return m


def item_masks(role, db):
    """ბევრი ოქმისთვის (სია, შიდა ფოსტა): ოქმი → ამ ოქმის ნიღაბი (იგივე წესი, რაც field_mask); სხვა როლს — None.
    QC თანამშრომლების სახელები ერთხელ იკითხება."""
    if not hides(role) or db is None:
        return None
    base = qc_staff_names(db)
    quick = masker(base)
    cache = {}

    def mask_for(i):
        if i.id not in cache:
            extra = operator_names_extra(i) if i.is_legacy else set()
            n = base | extra
            cache[i.id] = _lazy_mask(i, n, masker(n) if extra - base else quick)
        return cache[i.id]
    return mask_for


def items_for(role, db, items):
    mask_for = item_masks(role, db) if items else None
    if mask_for is None:
        return items
    return [FieldItem(i, mask_for(i)) for i in items]


def operator_names_extra(item) -> set[str]:
    from .legacy_import import SPORADIC_TAB
    out = set()
    src = item.legacy_source or ""
    if src.startswith("xlsx:") and src[5:] != SPORADIC_TAB:
        out.add(src[5:])
    if (item.legacy_extra or {}).get("operator_name"):
        out.add(item.legacy_extra["operator_name"])
    return {n.strip() for n in out if n.strip()}


def _comment(e, mask):
    d = e.data if isinstance(e.data, dict) else {}
    # ისტორიის ხაზი: ტექსტი = ველის საკუთარი პასუხი (K) — რჩება, ოპერატორის სახელი დაფარული; სხვა — ნეიტრალური
    if e.action == "legacy_history" and "status" in d and "excel_note" not in d:
        return mask(e.comment)
    return NEUTRAL


def field_safe(e, mask=lambda v: v):
    """ერთი მოვლენის უსაფრთხო ასლი ველისთვის (ატრიბუტები, რასაც შაბლონი / API კითხულობს)."""
    d = e.data if isinstance(e.data, dict) else {}
    return SimpleNamespace(
        id=e.id, item_id=e.item_id, item=e.item, at=e.at, approx=e.approx, action=e.action,
        actor=e.actor, actor_id=e.actor_id, actor_role=e.actor_role,
        from_state=e.from_state, to_state=e.to_state,
        comment=_comment(e, mask), data=_safe_data(d))


# 🔐 PR #43 QA P1: მკაფიო allowlist — პირდაპირი დაბრუნების სრული მიზეზი ისტორიაში მხოლოდ ამ როლებს (სხვა როლი — უცვლელად)
QC_RETURN_REASON_ROLES = frozenset({D.ADMIN, D.QC_MANAGER, D.QC_OPERATOR})


def events_for(role, events, db=None, item=None):
    """ველის როლს — ისტორიული მოვლენები ასლით, ოპერატორის ვინაობის გარეშე; დანარჩენს — უცვლელად."""
    if not hides(role):
        events = list(events)
        if db is None or role not in QC_RETURN_REASON_ROLES:
            return events                   # კოორდინატორი და სხვა როლები — PR #43-მდე არსებული ქცევა, უცვლელად
        # HOTFIX 2026-12-10: პირდაპირი „დაბრუნების“ მიზეზი QC / ადმინის ისტორიაშიც — სრული ტექსტით (ნიღბის გარეშე)
        return [FieldEvent(e, lambda v: v, r) if (r := qc_direct_return_text(db, e)) else e for e in events]
    events = list(events)
    if db is None:
        return [field_safe(e, lambda v: v) if is_legacy_event(e) else e for e in events]
    mask = field_mask(role, db, item)       # 🔐 HOTFIX PR #41: QC ოპერატორი / მენეჯერი / ადმინი — ყველა ოქმზე
    # 🔐 Codex QA P1 (2026-12-24): ნიღაბი — ყველა მოვლენის ტექსტზე (არა მხოლოდ დაბრუნების შენიშვნაზე): UI = API
    return [field_safe(e, mask) if is_legacy_event(e)
            else FieldEvent(e, mask, direct_return_reason(db, e) if e.action in RETURN_TEXT_EVENTS else None)
            for e in events]


def source_label(role, item) -> str | None:
    """ოქმის „წყაროს“ წარწერა: ველს — მხოლოდ ნეიტრალური ტექსტი, QC / ადმინს — ფურცელი და სტრიქონი."""
    if not item.is_legacy:
        return None
    if hides(role):
        return NEUTRAL
    return f"ძველი ცხრილიდან · {item.legacy_source}, მწკრ. {item.legacy_row}"


# ── 🔐 HOTFIX PR #41 (2026-12-09, QA P1): QC თანამშრომლის სახელი ველს არცერთი გზით ──────────────────────────────────
# ერთიანი მექანიზმი (იგივე masker → „ხარისხის კონტროლი“): QC ოპერატორი (operator_names, ისტორიული ფურცლის ჩათვლით) +
# QC მენეჯერი + ადმინი; ამ ოქმის საკუთარი ამზომველი (ორმაგი როლი) — გამონაკლისი (own_surveyors). ველის ორივე როლს,
# ყველა ოქმზე (ისტორიულსა და ახალზე). იყენებს: ოქმის ბარათი (templating.return_note), რეაგირების ისტორია
# (response_history), ისტორია და API (events_for). QC / ადმინს — უცვლელად. ბაზაში არაფერი იცვლება (მხოლოდ ჩვენება).
QC_STAFF_ROLES = (D.QC_OPERATOR, D.QC_MANAGER, D.ADMIN)
# მოვლენები, რომელთა ტექსტი დაბრუნების შენიშვნაა (returned_comment-ს წერს / ცვლის — workflow: qc_return,
# operator_return_to_field, clarify_again, edit_return_note; decision_change: decision_changed). არაისტორიულ ოქმზე
# ნიღაბი მხოლოდ მათ ეხება — ველის საკუთარი და QC-ის სხვა ტექსტი უცვლელია (ისტორიულ ოქმზე — როგორც დღემდე, ყველა).
RETURN_TEXT_EVENTS = frozenset({"qc_returned", "operator_returned_to_field", "clarify_again", "return_note_edited",
                                "decision_changed"})


def qc_staff_names(db, item=None) -> set[str]:
    from ..models import User, UserRole
    names = operator_names(db, item)
    staff = {n.strip() for n in db.scalars(select(User.full_name).join(UserRole, UserRole.user_id == User.id)
                                           .where(UserRole.role.in_((D.QC_MANAGER, D.ADMIN)))) if n and n.strip()}
    if item is not None:
        staff -= own_surveyors(item, staff)
    return names | staff


def field_mask(role, db, item=None):
    """ველის როლს — QC თანამშრომლების სახელების ნიღაბი; სხვას (ან ბაზის გარეშე) — უცვლელი ტექსტი."""
    if not hides(role) or db is None:
        return lambda v: v
    return masker(qc_staff_names(db, item))


class FieldEvent:
    """მოვლენის ხედი ველისთვის: comment და დაბრუნების შენიშვნის რედაქტირების ძველი / ახალი ტექსტი (data.before /
    data.after .comment) — დაფარული; სხვა ყველაფერი — მოვლენიდან უცვლელად. ORM ობიექტი არ იცვლება."""
    __slots__ = ("_ev", "_mask", "_text")

    def __init__(self, ev, mask, text=None):
        object.__setattr__(self, "_ev", ev)
        object.__setattr__(self, "_mask", mask)
        object.__setattr__(self, "_text", text)          # ჩვენების ტექსტი (direct_return_reason) ან None — მოვლენისა

    def __getattr__(self, k):
        v = getattr(self._ev, k)
        if k == "comment":
            return self._mask(self._text if self._text else v)
        if k == "data" and isinstance(v, dict) and any(isinstance(v.get(x), dict) for x in ("before", "after")):
            v = dict(v)
            for x in ("before", "after"):
                if isinstance(v.get(x), dict) and "comment" in v[x]:
                    v[x] = {**v[x], "comment": self._mask(v[x]["comment"])}
        return v

    def __setattr__(self, k, v):
        raise AttributeError("read-only view")


def direct_return_reason(db, ev):
    """HOTFIX 2026-12-09 (ისტორია): QC მენეჯრის / ადმინის **პირდაპირი** შეცვლა → „დაბრუნება“, ამზომველის ცალკე
    განმარტების გარეშე: ფორმა წერს „მიზეზი ველს ჩაუვა, როგორც დაბრუნების შენიშვნა“, მოვლენაში კი (notes_v2) მხოლოდ
    ნეიტრალური წარწერაა → ისტორიაში ვაჩვენებთ ამ მიზეზს. ოპერატორის მოთხოვნის შიდა მიზეზი (direct = False) — არასოდეს.
    მხოლოდ ჩვენება — მოვლენა და მოთხოვნა ბაზაში უცვლელია. სხვა შემთხვევაში None."""
    req = _direct_return_request(db, ev)
    if req is None or (req.data or {}).get("surveyor_note"):
        return None
    return (req.reason or "").strip() or None


def _direct_return_request(db, ev):
    """პირდაპირი (direct), დამტკიცებული „დაბრუნების“ მოთხოვნა ამ მოვლენისთვის, ან None (ოპერატორის მოთხოვნა — None)."""
    d = ev.data if isinstance(ev.data, dict) else {}
    if ev.action != "decision_changed" or d.get("to") != "return" or not d.get("direct") or not d.get("request_id"):
        return None
    from ..models import DecisionChangeRequest
    req = db.get(DecisionChangeRequest, d["request_id"])
    if req is None or not req.direct or req.status != "approved" or req.to_decision != "return":
        return None
    return req


def qc_direct_return_text(db, ev):
    """HOTFIX 2026-12-10 (PR #43, QA P2): QC / ადმინის ისტორიაში — დაბრუნების სრული მიზეზი ყოველთვის; თუ ამზომველისთვის
    ცალკე განმარტებაც (surveyor_note) არის, ისიც მასთან ერთად. მხოლოდ ჩვენება; ოპერატორის მოთხოვნა — None."""
    req = _direct_return_request(db, ev)
    if req is None:
        return None
    reason = (req.reason or "").strip()
    note = str((req.data or {}).get("surveyor_note") or "").strip()
    if reason and note:
        return f"{reason} · ამზომველისთვის: {note}"
    return reason or None
