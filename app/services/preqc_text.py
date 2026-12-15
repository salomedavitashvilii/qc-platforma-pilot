"""Pre-QC: the Validator's own finding text (2026-11-16) — received privacy-masked, shown instead of the catalogue.

The Desktop sends `finding.text` = {headline, message, recommendation, location}. This module is the second, independent
layer, applied on receipt **before** the payload is stored or digested (so a resend digests the same). Since 2026-12-15
(Salome) the text is kept as the Desktop wrote it; only the personal value itself is masked in place, never the whole text:

  • e-mail address → [ელფოსტა];
  • personal number (11 digits, spaces / dashes allowed) → [პ/ნ];
  • Georgian mobile (5 + 8 digits, optional +995) → [ტელ] when it reads as a phone (country code, phone grouping or
    a „ტელ / მობ“ label); a bare 9-digit 5… number of unclear type → [ნომერი] (safe default, the rest of the text stays);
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
# a number is never cut out of a dotted code / decimal (202.66.49.08.020.047, 1234.56): no digit or "." around it
_PID = re.compile(r"(?<![\d.])\d(?:[ \-]?\d){10}(?!\d|\.\d)")
_PHONE = re.compile(r"(?<![\d.])(\+?995[ \-]?)?5(?:[ \-]?\d){8}(?!\d|\.\d)")
_WORD = r"[\w./]*"
_GAP = r"[\s:#№N\-]*"
_WORK_LABEL = re.compile(r"(?:ს/კ|ს\.\s?კ\.?|საიდენტიფიკაციო|განცხადებ|განაცხად|ოქმ|საქმ|რეესტრ|საკადასტრო)"
                         + _WORD + r"(?:" + _GAP + r"[^\W\d]+){0,2}" + _GAP + r"$", re.IGNORECASE)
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
    if m.group(1) or " " in raw or "-" in raw or _PHONE_LABEL.search(_before(m)):
        return PHONE_MASK
    return NUMBER_MASK


def mask(s):
    """One field: e-mail, personal number and phone masked in place; everything else stays."""
    s = _EMAIL.sub(EMAIL_MASK, s)
    s = _PID.sub(_pid, s)
    return _PHONE.sub(_phone, s)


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
        v = mask(_clean(v))[:LIMITS[k]].strip()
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
