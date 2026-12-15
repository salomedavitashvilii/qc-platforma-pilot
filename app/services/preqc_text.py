"""Pre-QC: the Validator's own finding text (2026-11-16) — received privacy-masked, shown instead of the catalogue.

The Desktop sends `finding.text` = {headline, message, recommendation, location}. This module is the second, independent
layer, applied on receipt **before** the payload is stored or digested (so a resend digests the same). Since 2026-12-15
(Salome) the text is kept as the Desktop wrote it; only the personal value itself is masked in place, never the whole text:

  • e-mail address → [ელფოსტა];
  • personal number (11 digits, spaces / dashes allowed) → [პ/ნ];
  • Georgian mobile (5 + 8 digits; +995 / 00995; spaces, dashes or dots) and city phone (0 / 995 + 3X / 4X + 7 digits)
    → [ტელ] when it reads as a phone (country code, grouping, brackets or a „ტელ / მობ“ label); a bare number of
    unclear type → [ნომერი] (safe default, the rest of the text stays);
  • a number labelled as a work identifier right before it — ს/კ, საიდენტიფიკაციო, განცხადება / განაცხადი, ოქმი,
    საქმე, რეესტრი, საკადასტრო — stays as written (a „პ/ნ / პირადი“ or „ტელ / მობ“ label always masks);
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
_PID = re.compile(r"(?<!\d)(?<!\d\.)\d(?:[ \-]?\d){10}(?!\d|\.\d)")
_EDGE_L, _EDGE_R = r"(?<!\d)(?<!\d\.)", r"(?!\d|\.\d)"
_CC = r"((?:\+|00)?995[ \-.]?)"                                                # +995 / 00995 / 995
_PHONE = re.compile(_EDGE_L + _CC + r"?5(?:[ \-]?\d){8}" + _EDGE_R)            # mobile 5XX XXX XXX
_PHONE_DOT = re.compile(_EDGE_L + _CC + r"?5\d{2}(?:(?:\.\d{2}){3}|(?:\.\d{3}){2})" + _EDGE_R)   # 599.12.34.56
_LANDLINE = re.compile(_EDGE_L + r"(?:" + _CC + r"\(?|\(?0)[34]\d\)?(?:[ \-]?\d){7}" + _EDGE_R)  # (032) 2 12 34 56
_WORD = r"[\w./]*"
_GAP = r"[\s:#№N\-]*"
# 🔒 a work label exempts ONLY the number written right after it: the label, at most one „ნომერი / კოდი“ word and
#    punctuation / № / N — never a number further on („საქმე, მესაკუთრე 0100…“ is masked; Duet QA, 2026-12-15)
_WORK_LABEL = re.compile(r"(?:ს/კ|ს\.\s?კ\.?|საიდენტიფიკაციო|განცხადებ|განაცხად|ოქმ|საქმ|რეესტრ|საკადასტრო)"
                         + _WORD + r"(?:" + _GAP + r"(?:ნომ|კოდ)[^\W\d]*)?" + _GAP + r"$", re.IGNORECASE)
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


def _pid(m):
    return m.group(0) if _work_id(m) else PID_MASK


def _phone(m):
    if _work_id(m):
        return m.group(0)
    raw = m.group(0)
    if m.group(1) or any(c in raw for c in " -.()") or _PHONE_LABEL.search(_before(m)):
        return PHONE_MASK
    return NUMBER_MASK


def mask(s):
    """One field: e-mail, personal number and phone masked in place; everything else stays."""
    s = _EMAIL.sub(EMAIL_MASK, s)
    s = _PID.sub(_pid, s)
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
