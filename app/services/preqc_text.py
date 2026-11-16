"""Pre-QC: the Validator's own finding text (2026-11-16) — received only privacy-filtered, shown instead of the catalogue.

The Desktop sends `finding.text` = {headline, message, recommendation, location} from its browser-safe copy
(`record_privacy.browser_finding`: owner dropped, person names removed deterministically). This module is the second,
independent layer, applied on receipt **before** the payload is stored or digested (so a resend digests the same):

  • personal number / phone / any run of ≥ 9 digits (spaces or dashes allowed) → the whole `text` is dropped;
  • e-mail address → dropped;
  • the protocol's own surveyor name(s) from the payload appear in the text → dropped;
  • cadastral / registry codes (≥ 4 dot-separated digit groups) → masked, the rest of the text stays;
  • control characters and pictographs removed, whitespace collapsed.

Dropped = the finding keeps code / severity / flags and is shown with the catalogue title, exactly as before.
🔒 Owner names are not known to the platform; they are the Desktop's responsibility (contract). Nothing here guesses names.
🔒 Visibility is unchanged: the text travels inside its finding, so REVIEW / TRUSTED / archive rules hide it together."""
import re

FIELDS = ("headline", "message", "recommendation", "location")
CAD_MASK = "[საკადასტრო კოდი]"
_CAD = re.compile(r"(?<![\d.])\d{1,4}(?:\.\d{1,4}){3,}(?![\d.]*\d)")
_DIGITS = re.compile(r"(?<!\d)(?:\d[ \-]?){8,}\d(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_PICTO = re.compile("[←-⇿⌀-➿⬀-⯿️‍]|[\U0001F000-\U0010FFFF]")


def _clean(s):
    s = _PICTO.sub("", _CTRL.sub(" ", str(s)))
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"\s*\n\s*", "\n", s)).strip()


def _names(protocol):
    out = []
    for n in [protocol.get("surveyor_name")] + list(protocol.get("surveyor_names") or []):
        n = " ".join(str(n or "").split())
        if len(n) >= 3:
            out.append(n.casefold())
    return out


def scrub(text, protocol=None):
    """{field: str} after both checks, or None (drop the whole text). Idempotent: scrub(scrub(x)) == scrub(x)."""
    if not isinstance(text, dict):
        return None
    out = {}
    for k in FIELDS:
        v = text.get(k)
        if not isinstance(v, str):
            continue
        v = _CAD.sub(CAD_MASK, _clean(v))
        if v:
            out[k] = v
    if not out:
        return None
    joined = "\n".join(out.values())
    flat = " ".join(joined.split()).casefold()
    if _DIGITS.search(joined) or _EMAIL.search(joined) or any(n in flat for n in _names(protocol or {})):
        return None
    return out


def scrub_payload(payload):
    """In place, before digest/storage: every finding's `text` is scrubbed or removed."""
    protocol = payload.get("protocol") or {}
    for f in payload.get("findings") or []:
        if "text" in f:
            t = scrub(f.get("text"), protocol)
            if t:
                f["text"] = t
            else:
                del f["text"]
    return payload
