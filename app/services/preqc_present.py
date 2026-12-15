"""Pre-QC criteria as the local Validator shows them (read-only presentation of a stored v1 payload).

The payload carries each finding's code / severity / critical / advisory / official code — never its text. The names,
categories and hide rules are the Validator's own static catalogue (`preqc_catalog.json`, Validator 1.4.2: `/api/meta`,
`static/pq-present.js`, `static/ui-kit.js`), so the same finding gets the same title and category as in the Validator.

🔒 Presentation only: severity, status, score and blocking are read as stored and never recomputed.
🔒 No finding is merged or dropped: every finding keeps its own position (`uid` = validation_id#index). The ones the
   Validator does not list (a PASS of GIS_CORNER, the TRANSACTION_SCOPE context) go to `hidden`, with the reason.
🔒 Nothing is invented: no catalogue label → the Validator's own fallback (`<category> — შემოწმება`), title_source says so.
   Since 2026-11-16 a finding may carry the Validator's own privacy-filtered text (`text`, see preqc_text): its headline
   becomes the title (title_source = "validator") and message / recommendation / location are shown as detail.
🔒 A title never contradicts its status. Where the Validator has no wording for that status and its fallback would claim
   the opposite (UNKNOWN → „TAG აკლია“, PASS → „სერვიტუტი შენიშვნაში არ არის“), a neutral platform text from
   `preqc_wording.json` is used instead; title_source = "platform_pending" until Lead approves those texts.
🔒 The official QC code keeps its exact name, but that name is a defect type: it is secondary detail (`official`), never
   the title, and its label says whether the defect was found (FAIL/WARN) or not (PASS/UNKNOWN)."""
import json
import re
from functools import lru_cache
from pathlib import Path

SEV_ORDER = ("fail", "warn", "unknown", "pass")

# ოქმის საჩვენებელი მდგომარეობა — Pre-QC Desktop-ის იგივე წესი და წარწერები (`store.presentation_state`, `pq-present.js` STATES).
# გასაღებები შენახული სტატუსისაა (CSS, `v_status`): Desktop-ის manual = review, ready = pass.
STATE_LABELS = {"fail": "გასასწორებელი", "warn": "შენიშვნა", "review": "ხელით შესამოწმებელი", "pass": "მზადაა"}


def display_state(payload):
    """fail / warn / review / pass — მხოლოდ საჩვენებლად; `result.status`, ქულა და blocking არ იცვლება და არ იწერება.

    Validator-ის სტატუსი არაკრიტიკულ GIS / ანგარიშის ხარვეზს არ ასახავს (PASS/100 შენიშვნითაც), ამიტომ ხარვეზებიც ითვლება.
    როგორც Desktop-ის `store.summary_counts`-ში, წყარო თვითონ `findings`-ია; `result.counts` — მხოლოდ თუ ჩამონათვალი არ არსებობს.
    🔐 None რჩება None: საველე როლის „სტატუსი დაზუსტდება“ დამალულ ხარვეზს არ ამხელს (preqc_review.field_payload)."""
    result = payload.get("result") or {}
    status, findings = result.get("status"), payload.get("findings")
    if status is None:
        return None
    if isinstance(findings, list):
        found = {f.get("severity") for f in findings}
        manual = any(f.get("severity") == "unknown" and f.get("advisory") is False for f in findings)
    else:
        found, manual = {s for s, n in (result.get("counts") or {}).items() if n}, False
    if status == "fail" or "fail" in found:
        return "fail"
    if status == "warn" or "warn" in found:
        return "warn"
    if status == "review" or manual:
        return "review"
    return "pass"
_CODE_LIKE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_PICTO = re.compile("[←-⇿⌀-➿⬀-⯿️‍]|[\U0001F000-\U0010FFFF]")


@lru_cache(maxsize=1)
def catalog():
    doc = json.loads((Path(__file__).with_name("preqc_catalog.json")).read_text(encoding="utf-8"))
    doc["category_of"] = {code: c for c in doc["categories"] for code in c["codes"]}
    return doc


@lru_cache(maxsize=1)
def wording():
    return json.loads((Path(__file__).with_name("preqc_wording.json")).read_text(encoding="utf-8"))


def _clean(s):
    return re.sub(r"\s{2,}", " ", _PICTO.sub("", str(s or ""))).strip()       # = ui-kit.js clean()


def _label(code, severity):
    """= issue-cards.js labelOf() without the headline (not in the payload)."""
    c = catalog()
    if severity == "pass" and c["code_label_ok"].get(code):
        return c["code_label_ok"][code]
    by_sev = c["code_label_by_sev"].get(code) or {}
    return by_sev.get(severity) or c["code_label"].get(code) or code


def _own_label(code, severity):
    """The Validator's wording written for exactly this status, or None."""
    c = catalog()
    if severity == "pass" and c["code_label_ok"].get(code):
        return c["code_label_ok"][code]
    return (c["code_label_by_sev"].get(code) or {}).get(severity)


def title(code, severity):
    """(title, source) — = index.html humanLabel(); source: catalog | platform_pending | category_fallback."""
    neutral = (wording().get(severity) or {}).get(code)
    if neutral and not _own_label(code, severity):
        return neutral, "platform_pending"
    t = _clean(_label(code, severity))
    if t and not _CODE_LIKE.match(t):
        return t, "catalog"
    return category(code)["label"] + " — შემოწმება", "category_fallback"


def category(code):
    c = catalog()
    found = c["category_of"].get(code) or c["other"]
    return {"key": found["key"], "label": found["label"]}


def official(code, name, severity):
    """Secondary detail: the exact official code and name, with a label that says what the status means for it.
    defect_found = the name describes what was found (FAIL/WARN); otherwise it only names the criterion checked."""
    if not code:
        return None
    return {"code": code, "name": name, "label": wording()["official_label"][severity],
            "defect_found": severity in ("fail", "warn")}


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
    for pos, f in enumerate(payload.get("findings") or []):
        i = f.get("_index", pos)                  # საველე ხედი (preqc_review): თავდაპირველი ინდექსი რჩება
        sev = f.get("severity") if f.get("severity") in SEV_ORDER else "unknown"
        t, source = title(f.get("code") or "", sev)
        txt = f.get("text") if isinstance(f.get("text"), dict) else {}
        if txt.get("headline"):                   # Validator-ის საკუთარი (ფილტრირებული) სათაური — იმავე სტატუსისთვისაა დაწერილი
            t, source = txt["headline"], "validator"
        items.append({"uid": f"{validation_id}#{i}", "index": i, "code": f.get("code") or "", "severity": sev,
                      "critical": f.get("critical"), "advisory": f.get("advisory"),
                      "official_code": f.get("official_code"), "official_title": f.get("official_title"),
                      "official": official(f.get("official_code"), f.get("official_title"), sev),
                      "title": t, "title_source": source, "category": category(f.get("code") or ""),
                      "location": txt.get("location") or catalog()["code_location"].get(f.get("code") or ""),
                      "message": txt.get("message"), "recommendation": txt.get("recommendation"),
                      "blocking": sev == "fail" and bool(f.get("critical")) and not f.get("advisory"),
                      # Admin-ის დადასტურებული ტექსტი (preqc_review; მხოლოდ თუ ორიგინალისგან განსხვავდება), სხვაგან None
                      "review_text": f.get("_text"),
                      "hidden": None})
        items[-1]["hidden"] = _hidden_reason(items[-1])
    visible = [x for x in items if not x["hidden"]]
    shown = {s: [x for x in visible if x["severity"] == s] for s in SEV_ORDER}
    shown["fail"].sort(key=lambda x: not x["blocking"])                            # stable: stored order kept
    counts = {s: len(shown[s]) for s in SEV_ORDER}
    counts["blocking"] = sum(x["blocking"] for x in shown["fail"])
    # Accepted presentation tally: count only critical, non-advisory UNKNOWNs.
    # Missing critical flags do not establish criticality. This does not
    # recompute result.blocking, change UNKNOWN, or stop the official QC workflow.
    counts["manual_blocking"] = sum(bool(x["critical"]) and not x["advisory"]
                                    for x in shown["unknown"])
    return {"validation_id": validation_id, "items": items, "shown": shown,
            "hidden": [x for x in items if x["hidden"]], "counts": counts, "total": len(items),
            "catalog_version": catalog()["source"]["validator_version"]}


def present_all(snapshots):
    """{validation_id: present(...)} for every snapshot on a page — each from its own payload, never mixed."""
    return {v.validation_id: present(v.validation_id, v.payload) for v in snapshots}
