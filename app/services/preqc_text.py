"""Pre-QC: the Validator's own finding text (2026-11-16) — received privacy-masked, shown instead of the catalogue.

The Desktop sends `finding.text` = {headline, message, recommendation, location}. This module is the second, independent
layer, applied on receipt **before** the payload is stored or digested (so a resend digests the same). Since 2026-12-15
(Salome) the text is kept as the Desktop wrote it; only the personal value itself is masked in place, never the whole text:

  • e-mail address → [ელფოსტა];
  • personal number (11 digits; one space, no-break space or dash between digits) → [პ/ნ]. Broken anywhere by wider
    gaps (several spaces, tab, „ - “, long dash) or over two lines — only right after a personal / identification label,
    so two separate numbers are never joined. What is evidently a number of its own next to another one — a date,
    a time, „2026 წელი“, a size with its unit — is not joined either (after a „პ/ნ / პირადი“ label all 11 are masked);
  • Georgian mobile (5 + 8 digits; +995 / 00995; spaces, dashes or dots) and city phone (0 / 995 + 3X / 4X + 7 digits)
    → [ტელ] when it reads as a phone (country code, grouping, brackets or a „ტელ / მობ“ label); a bare number of
    unclear type → [ნომერი] (safe default, the rest of the text stays);
  • a number labelled as a work identifier right before it — ს/კ, საიდენტიფიკაციო, განცხადება / განაცხადი, ოქმი,
    საქმე, რეესტრი, საკადასტრო — stays as written (a „პ/ნ / პირადი“ or „ტელ / მობ“ label always masks);
    ს/კ and საიდენტიფიკაციო do not protect an 11-digit number: a company code has 9 digits, 11 is a person's. A 9-digit
    code next to a date („ს/კ 505123456 12 მაისი“) stays; 9 + 2 digits without such evidence stay only after a company
    label (ს/კ, საიდენტიფიკაციო კოდი) and not when they start with 0, after „საიდენტიფიკაციო ნომერი“ they are masked
    („განცხადების / ოქმის საიდენტიფიკაციო ნომერი“ stays);
  • cadastral codes, dates, areas and other numbers stay as written; person names stay (access rules decide who sees them);
  • control characters and pictographs removed, whitespace collapsed, each field cut to the schema limit.

🔒 Visibility is unchanged: the text travels inside its finding, so REVIEW / TRUSTED / archive rules hide it together.
🔒 Idempotent: the masks contain no digits, so scrub(scrub(x)) == scrub(x)."""
import re

FIELDS = ("headline", "message", "recommendation", "location")
LIMITS = {"headline": 200, "message": 1500, "recommendation": 1000, "location": 200}   # = validation.v1 schema
EMAIL_MASK, PID_MASK, PHONE_MASK, NUMBER_MASK = "[ელფოსტა]", "[პ/ნ]", "[ტელ]", "[ნომერი]"

_EMAIL = re.compile(r"[^\s@<>()\[\]\"']+@[^\s@<>()\[\]\"']+\.[A-Za-z]{2,}")      # = Desktop receiver_payload.mask_f2
# a number is never cut out of a dotted code / decimal (202.66.49.08.020.047, 1234.56): no digit, and no "<digit>."
# right before it, no digit or ".<digit>" right after it. A "." after a letter is fine: „ტელ.599…“, „პ.ნ.0100…“ (Duet QA)
_SPACE = " \u00a0\u2007\u2009\u202f"                                            # a no-break / thin space reads as a space
_SEP = "[" + _SPACE + r"\-\u2010\u2011]?"                                         # also a true / non-breaking hyphen
_DASH = r"\-\u00ad\u2010-\u2015\u2212"                                          # also a soft hyphen, long dashes, minus
_GAPS = "[" + _SPACE + r"\t]*"
# any gap between two digits of one labelled number; every optional part starts with its own character → linear
_WIDE = _GAPS + "(?:[" + _DASH + "]" + _GAPS + r")?(?:\r?\n" + _GAPS + ")?"
_EDGE_L, _EDGE_R = r"(?<!\d)(?<!\d\.)", r"(?!\d|\.\d)"
_PID = re.compile(_EDGE_L + r"\d(?:" + _SEP + r"\d){10}" + _EDGE_R)
_PID_WIDE = re.compile(_EDGE_L + r"\d(?:" + _WIDE + r"\d){10}" + _EDGE_R)
_CC = r"((?:\+|00)?995[" + _SPACE + r"\-.]?)"                                # +995 / 00995 / 995
_PHONE = re.compile(_EDGE_L + _CC + r"?5(?:" + _SEP + r"\d){8}" + _EDGE_R)       # mobile 5XX XXX XXX
_PHONE_DOT = re.compile(_EDGE_L + _CC + r"?5\d{2}(?:(?:\.\d{2}){3}|(?:\.\d{3}){2})" + _EDGE_R)   # 599.12.34.56
_LANDLINE = re.compile(_EDGE_L + r"(?:" + _CC + r"\(?|\(?0)[34]\d\)?(?:" + _SEP + r"\d){7}" + _EDGE_R)  # (032) 2 12 34 56
_WORD = r"[\w./]*"
_GAP = r"[\s:#№N\-]*"
# 🔒 a work label exempts ONLY the number written right after it: the label, at most one „ნომერი / კოდი“ word and
#    punctuation / № / N — never a number further on („საქმე, მესაკუთრე 0100…“ is masked; Duet QA, 2026-12-15)
_WORK_LABEL = re.compile(r"(?:ს/კ|ს\.\s?კ\.?|საიდენტიფიკაციო|განცხადებ|განაცხად|ოქმ|საქმ|რეესტრ|საკადასტრო)"
                         + _WORD + r"(?:" + _GAP + r"(?:ნომ|კოდ)[^\W\d]*)?" + _GAP + r"$", re.IGNORECASE)
_WORK_WORD = r"(?:განცხადებ|განაცხად|ოქმ|საქმ|რეესტრ|საკადასტრო)"
_WORK_ONLY = re.compile(_WORK_WORD + _WORD + r"(?:" + _GAP + r"საიდენტიფიკაციო)?(?:" + _GAP + r"(?:ნომ|კოდ)[^\W\d]*)?"
                        + _GAP + r"$", re.IGNORECASE)                          # a work label without ს/კ, საიდენტიფიკაციო
_COMPANY_LABEL = re.compile(r"(?:ს/კ|ს\.\s?კ\.?|საიდენტიფიკაციო" + _WORD + _GAP + r"კოდ)" + _WORD
                            + r"(?:" + _GAP + r"(?:ნომ|კოდ)[^\W\d]*)?" + _GAP + r"$", re.IGNORECASE)
# a number of its own next to another one: what follows its last digit group (_separate)
_DAY = re.compile(r"[\s\-]{1,3}(?:(?:იანვ|თებერ|აგვისტ|სექტემბ|ოქტომბ|ნოემბ|დეკემბ)"
                  r"|(?:მარტ|აპრილ|მაის|ივნის|ივლის)(?:ი|ს|ის|ში|ით|იდან|ამდე|ისა|ისთვის)?(?!\w))"     # not „მაისურაძე“
                  r"|[/\-](?:0?[1-9]|1[0-2])[/\-.](?:19|20)\d\d(?!\d)")
_TIME = re.compile(r":[0-5]\d(?!\d)")
_YEAR = re.compile(r"[\s\-]{0,3}(?:წელ(?:ი|ს|ში|თან)?|წლ(?:ის|ისთვის|იდან|ამდე))(?!\w)")
_UNIT = re.compile(r"\s?(?:%|კვ\.?\s?მ(?!\w)|მ[²2]|(?:მეტრ|ჰექტარ)(?:ი|ის|ს|ით)?(?!\w)|ჰა(?!\w)|ლარ(?:ი|ის|ს)?(?!\w))")
_DMY, _YMD = r"(?:0?[1-9]|[12]\d|3[01])-(?:0?[1-9]|1[0-2])-(?:19|20)\d\d", r"(?:19|20)\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
_HAS_DATE = re.compile(rf"(?:{_DMY}|{_YMD})(?!\d)\D|\D(?:{_DMY}|{_YMD})$")       # „100 12-05-2026“: 3 + 8 digits
_PERSON_LABEL = re.compile(r"(?:პ/ნ|პ\.ნ\.?|პირად)" + _WORD + r"(?:" + _GAP + r"[^\W\d]+){0,2}" + _GAP + r"$",
                           re.IGNORECASE)
_PHONE_LABEL = re.compile(r"(?:ტელ|მობ|tel|phone|mob)" + _WORD + r"(?:" + _GAP + r"[^\W\d]+){0,2}" + _GAP + r"$",
                          re.IGNORECASE)
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_PICTO = re.compile("[←-⇿⌀-➿⬀-⯿️‍]|[\U0001F000-\U0010FFFF]")


def _clean(s):
    s = _PICTO.sub("", _CTRL.sub(" ", str(s)))
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"\s*\n\s*", "\n", s)).strip()


def _before(m):
    s = m.string[max(0, m.start() - 60):m.start()]
    return s.rsplit("\n", 1)[-1]                      # a label counts only on the same line


def _work_id(m):
    before = _before(m)
    return bool(_WORK_LABEL.search(before)) and not _PERSON_LABEL.search(before) and not _PHONE_LABEL.search(before)


def _separate(m):
    """The 11 digits are evidently two numbers: one of them is a date, a time, a year („2026 წელი“) or a size („45 კვ.მ“)."""
    raw, rest, tail = m.group(0), m.string[m.end():m.end() + 30], re.search(r"\D(\d{1,6})$", m.group(0))
    if _HAS_DATE.match(raw) or _HAS_DATE.search(raw[1:]):
        return True
    if not tail:
        return False
    n = tail.group(1)
    if _UNIT.match(rest):
        return True
    if len(n) == 4:
        return n[:2] in ("19", "20") and bool(_YEAR.match(rest))
    return len(n) <= 2 and bool(1 <= int(n) <= 31 and _DAY.match(rest) or int(n) <= 24 and _TIME.match(rest))


def _company(m, before):
    """After a company label: a whole 9-digit code and two separate digits. A code never starts with 0, a personal
    number may → then it is one broken personal number."""
    return bool(_COMPANY_LABEL.search(before) and re.fullmatch(r"[1-9](?:\d{8}\D+|[^\n]*\n\D*)\d\d", m.group(0)))


def _pid(m):
    """11 digits, at most one space / dash between two of them."""
    before = _before(m)
    person, phone = _PERSON_LABEL.search(before), _PHONE_LABEL.search(before)
    if _separate(m) and (phone or not person or _WORK_ONLY.search(before)):
        return m.group(0)
    if not person and not phone and (_WORK_ONLY.search(before) or _company(m, before)):
        return m.group(0)
    return PID_MASK


def _pid_wide(m):
    """Wider gaps or one line break: masked only right after a personal or identification label; anything else may be
    two different numbers → stays."""
    raw, before = m.group(0), re.sub("[" + _DASH + "]", "-", _before(m))            # „პ/ნ – 0100…“
    if raw.count("\n") > 1 or _WORK_ONLY.search(before) or _PHONE_LABEL.search(before):
        return raw
    if _PERSON_LABEL.search(before):
        return PID_MASK
    return PID_MASK if _WORK_LABEL.search(before) and not _separate(m) and not _company(m, before) else raw


def _phone(m):
    if _work_id(m):
        return m.group(0)
    raw = m.group(0)
    if m.group(1) or not raw.isdigit() or _PHONE_LABEL.search(_before(m)):
        return PHONE_MASK
    return NUMBER_MASK


def mask(s):
    """One field: e-mail, personal number and phone masked in place; everything else stays."""
    s = _EMAIL.sub(EMAIL_MASK, s)
    s = _PID_WIDE.sub(_pid_wide, _PID.sub(_pid, s))
    for rx in (_LANDLINE, _PHONE_DOT, _PHONE):
        s = rx.sub(_phone, s)
    return s


def _field(v, limit):
    """Mask, cut to the limit, repeat until stable: a cut can never leave a new personal-number shape open, and
    scrub(scrub(x)) == scrub(x) (Duet QA, 2026-12-15)."""
    for _ in range(5):
        nv = mask(v)[:limit].strip()
        if nv == v:
            break
        v = nv
    return v


def scrub(text, protocol=None):
    """{field: str} after masking, or None when no field is left. `protocol` is accepted for the caller's signature;
    names are no longer matched against it (2026-12-15)."""
    if not isinstance(text, dict):
        return None
    out = {}
    for k in FIELDS:
        v = text.get(k)
        if not isinstance(v, str):
            continue
        v = _field(_clean(v), LIMITS[k])
        if v:
            out[k] = v
    return out or None


def scrub_payload(payload):
    """In place, before digest/storage: every finding's `text` is masked, or removed when nothing is left."""
    protocol = payload.get("protocol") or {}
    for f in payload.get("findings") or []:
        if "text" in f:
            t = scrub(f.get("text"), protocol)
            if t:
                f["text"] = t
            else:
                del f["text"]
    return payload
