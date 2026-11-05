"""Pre-QC criteria as the local Validator shows them (read-only presentation of a stored v1 payload).

The payload carries each finding's code / severity / critical / advisory / official code — never its text. The names,
categories and hide rules are the Validator's own static catalogue (`preqc_catalog.json`, Validator 1.4.2: `/api/meta`,
`static/pq-present.js`, `static/ui-kit.js`), so the same finding gets the same title and category as in the Validator.

🔒 Presentation only: severity, status, score and blocking are read as stored and never recomputed.
🔒 No finding is merged or dropped: every finding keeps its own position (`uid` = validation_id#index). The ones the
   Validator does not list (a PASS of GIS_CORNER, the TRANSACTION_SCOPE context) go to `hidden`, with the reason.
🔒 Nothing is invented: no catalogue label → the Validator's own fallback (`<category> — შემოწმება`), title_source says so.
   The finding's dynamic headline / message never reach the platform (contract), so they are never shown."""
import json
import re
from functools import lru_cache
from pathlib import Path

SEV_ORDER = ("fail", "warn", "unknown", "pass")
_CODE_LIKE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_PICTO = re.compile("[←-⇿⌀-➿⬀-⯿️‍]|[\U0001F000-\U0010FFFF]")


@lru_cache(maxsize=1)
def catalog():
    doc = json.loads((Path(__file__).with_name("preqc_catalog.json")).read_text(encoding="utf-8"))
    doc["category_of"] = {code: c for c in doc["categories"] for code in c["codes"]}
    return doc


def _clean(s):
    return re.sub(r"\s{2,}", " ", _PICTO.sub("", str(s or ""))).strip()       # = ui-kit.js clean()


def _label(code, severity):
    """= issue-cards.js labelOf() without the headline (not in the payload)."""
    c = catalog()
    if severity == "pass" and c["code_label_ok"].get(code):
        return c["code_label_ok"][code]
    by_sev = c["code_label_by_sev"].get(code) or {}
    return by_sev.get(severity) or c["code_label"].get(code) or code


def title(code, severity):
    """(title, source) — = index.html humanLabel(); source: catalog | category_fallback."""
    t = _clean(_label(code, severity))
    if t and not _CODE_LIKE.match(t):
        return t, "catalog"
    return category(code)["label"] + " — შემოწმება", "category_fallback"


def category(code):
    c = catalog()
    found = c["category_of"].get(code) or c["other"]
    return {"key": found["key"], "label": found["label"]}


def _hidden_reason(f):
    c = catalog()
    if f["code"] in c["context_codes"]:
        return "context"
    if f["severity"] == "pass" and f["code"] in c["hide_when_pass"]:
        return "hidden_when_pass"
    return None


def present(validation_id, payload):
    """One snapshot → {items, shown{fail,warn,unknown,pass}, hidden, counts, total}. Order = the Validator's:
    FAIL with the blocking ones first, then WARN, UNKNOWN, PASS; inside each, the stored order."""
    items = []
    for i, f in enumerate(payload.get("findings") or []):
        sev = f.get("severity") if f.get("severity") in SEV_ORDER else "unknown"
        t, source = title(f.get("code") or "", sev)
        items.append({"uid": f"{validation_id}#{i}", "index": i, "code": f.get("code") or "", "severity": sev,
                      "critical": f.get("critical"), "advisory": f.get("advisory"),
                      "official_code": f.get("official_code"), "official_title": f.get("official_title"),
                      "title": t, "title_source": source, "category": category(f.get("code") or ""),
                      "location": catalog()["code_location"].get(f.get("code") or ""),
                      "blocking": sev == "fail" and bool(f.get("critical")) and not f.get("advisory"),
                      "hidden": None})
        items[-1]["hidden"] = _hidden_reason(items[-1])
    visible = [x for x in items if not x["hidden"]]
    shown = {s: [x for x in visible if x["severity"] == s] for s in SEV_ORDER}
    shown["fail"].sort(key=lambda x: not x["blocking"])                            # stable: stored order kept
    counts = {s: len(shown[s]) for s in SEV_ORDER}
    counts["blocking"] = sum(x["blocking"] for x in shown["fail"])
    counts["manual_blocking"] = sum(x["advisory"] is False for x in shown["unknown"])
    return {"validation_id": validation_id, "items": items, "shown": shown,
            "hidden": [x for x in items if x["hidden"]], "counts": counts, "total": len(items),
            "catalog_version": catalog()["source"]["validator_version"]}


def present_all(snapshots):
    """{validation_id: present(...)} for every snapshot on a page — each from its own payload, never mixed."""
    return {v.validation_id: present(v.validation_id, v.payload) for v in snapshots}
