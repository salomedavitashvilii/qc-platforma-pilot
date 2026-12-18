# Pre-QC receiver ? local Pilot MVP

> Current UI: /preqc (Admin and scoped field roles); earlier case-panel notes are historical.

> Current UI: /preqc (Admin and scoped field roles); see the final section below. Earlier case-panel notes are historical.

Branch: `codex/preqc-pilot-mvp`, based on security integration `5f8c554`.
The supplied handoff/schema/example originals were read only; the schema is vendored unchanged under `app/schemas/`.
No sender, Hosted Sync, production, external service or main-branch changes.

## Open the synthetic demo

From `qc-platforma-pilot-preqc` in PowerShell:

```powershell
$env:QCP_AGENT='1'
& .venv\Scripts\python.exe scripts\preqc_demo.py --serve --port 8235
```

Open http://127.0.0.1:8235/login, choose the field manager printed by the command,
then open http://127.0.0.1:8235/preqc and follow the Validator result link. The Pre-QC panel contains the synthetic failure,
40/100 score, blocking flag, findings, GIS partial status and F2 existence flag.
Ctrl+C stops the loopback server. Each invocation creates a fresh temporary demo;
it never overwrites an existing database. Its temporary machine token is revoked
before serving. Without `--serve` the command only performs the synthetic API smoke.

This checkout has its own `.venv`; existing Pilot dependencies are referenced read-only
through a local `.pth`, and jsonschema is installed locally. On another machine,
create a normal virtual environment and install `pip install -r requirements.txt`.

## Receiver and credentials

`POST /api/v1/preqc/validations`, `Content-Type: application/json`,
`Authorization: Bearer <machine-secret>`, `Idempotency-Key: <validation_id>`.
Use HTTPS outside the isolated loopback demo. No sender settings were changed.

Against an explicitly selected synthetic database (set `QCP_AGENT=1`, `QCP_DATA_DIR`
and `QCP_DATABASE_URL` before starting Python):

```powershell
& .venv\Scripts\python.exe scripts\preqc_token.py --issue synthetic-machine
& .venv\Scripts\python.exe scripts\preqc_token.py --revoke 1
```

Issue prints a newly generated secret once: transfer securely, never paste it into
logs/chat or commit it. Only its SHA-256 digest is stored. Tokens grant writes to
this endpoint only; there is no machine read API. Revocation applies immediately
to subsequent requests. No real token was used for QA.

- JSON Schema draft 2020-12 plus date-time format checks; unknown fields rejected.
- 201 new, 200 identical duplicate, 409 same ID with different payload, 401/403 auth,
  422 invalid payload/key/JSON, 415 media type, 413 body over 1 MiB.
- Canonical JSON object-key order does not affect duplicate detection.
- UNIQUE validation ID handles concurrent identical/conflicting submissions.
- Only one exact protocol-number match is linked. Zero/multiple matches stay
  unlinked; tag/municipality are never used to guess. No automatic later relinking.
- Since 2026-12-16 one result is kept per protocol: a newer check (`checked_at` in UTC; equal times — the larger
  validation ID) replaces the older one with its map, F2 note and surveyor links, in one transaction. An older check
  that arrives late is refused with 409 and is not stored. `checked_at` more than one day ahead is refused with 422.
- Protocols received before that change may still hold several results; they go away when a new result arrives.
- Admin → "Pre-QC შედეგების წაშლა" (`/admin/preqc-results`) deletes one protocol, a selected group, everything a filter
  finds, or everything. Only the protocol number with a time barrier (`preqc_deletions`) and the deleted validation
  IDs (`preqc_deleted_results`) stay: a deleted ID is refused with 409 for good, whatever its date; other results
  checked up to that moment are refused too; a new check is accepted. The confirmation covers the results and
  everything attached to them (map, F2, links): any change after the preview cancels it and nothing is deleted. The audit log keeps who, when, counts and up to 50
  protocol numbers. QC cases, defects, statuses, history and distribution are never changed.
- Existing `scope.can_view` protects the whole case page before history is loaded.
  This includes existing unsent-case restrictions on field users.
- Machine POSTs bypass Origin checks only on this exact endpoint after successful
  Bearer authentication, and requests carrying the session cookie are rejected.
  Other routes retain unchanged S4 CSRF protection, even with a Bearer header.
- No QC workflow changes: incoming `blocking` is displayed as received and does
  not automatically change QC state, evaluation or history. F2 text/GIS maps absent.
- No payload/token logging; errors do not echo rejected values. Titles are HTML escaped.
- Two new tables are created through existing `Base.metadata.create_all`; existing
  table columns and data are unchanged. No production migration was attempted.

## QA

Synthetic targeted suite: **47 PASS**. Complete suite: **699 PASS / 0 FAIL / 4 SKIP**.
The four inherited PostgreSQL tests remain skipped; isolated PostgreSQL unavailable.
No PostgreSQL production/concurrency compatibility claim is made.

Targeted checks cover schema, dates, credentials/revocation, duplicates/conflicts,
concurrent requests, missing/ambiguous matching, scoped HTML, XSS escaping,
chronological history, lowercase RFC3339 and timestamp overflow, unchanged QC review/events and other-route CSRF protection.
Initial UI fixture failures were traced to its unsent case: the fixture now explicitly
marks the case sent for positive field-role tests; separate tests retain unsent denial.

Fresh-demo API smoke: **2 PASS** (create and duplicate); real HTTP case panel PASS;
Edge panel checks: **4 PASS** (1366/390 px, light/dark), no panel overflow and
**0 JavaScript errors**. Existing all-role HTTP page smoke: **0 errors**.

Remaining scope: no real sender end-to-end connection, HTTPS deployment, PostgreSQL
verification, linked-case reconciliation, GIS map or F2 text integration. Database
storage/retention monitoring and machine credential deployment remain operational
work before exposing the endpoint externally. No push/merge/deploy was performed.


## UI follow-up: UTF-8 and case-panel layout

The initial template contained literal question marks where Georgian source text
had been lost in a Windows shell pipeline. The template was rewritten as UTF-8
using ASCII-safe escaped Unicode transfer; a regression asserts actual Georgian
source/rendered labels and rejects question-mark runs and replacement characters.
Only the panel templates, scoped CSS and tests changed; API, models and auth unchanged.
The panel now follows the case information card, before QC assessment, and reuses
existing card, tag, metadata and findings styles. Previous snapshots remain in
native keyboard-operable details controls. Status is conveyed by text and color.
Validation: 48 targeted tests PASS; fresh synthetic Edge checks 4 PASS (1366/390 px,
light/dark, no panel overflow), JavaScript errors 0, all-role HTTP smoke errors 0.
The full-suite result above belongs to the previous backend integration; it was
not repeated for this localized template/CSS change.

## Shared QC component integration

Pre-QC no longer has a separate card/design: automatic snapshots appear inside the
existing QC assessment card, using the same shared `items/_defect.html` macro as
official QC findings (`defect`, `code`, `d-name`, `d-sev`). Every automatic
finding states “Pre-QC · ავტომატური შემოწმება”. FAIL/UNKNOWN/WARN/PASS remain
distinct; UNKNOWN explicitly means unverified, not a confirmed defect.
Critical/advisory are shown only as received, with null shown as unknown. No mapping
from FAIL or critical=true to the official Critical/Major catalogue classification
is invented. No official code, decision or workflow record is created.

Read-only source comparison: local Validator UI files
`C:\Users\SDAVITASHVILI\Desktop\PreQC\PreQCValidator\_internal\static\issue-cards.js`
and `index.html`; Pilot `items/_codes_field.html`, `items/detail.html`,
`static/css/app.css`. No Validator runtime data/logs were opened or changed.

Fields available now: internal code, outcome, critical/advisory, official code/title,
overall status/score/blocking, timestamp, GIS status/code lists and F2 existence.
Validator has richer detail, which is NOT present in the Sync contract:

| Missing information | Potential safe source, requiring separate approval |
|---|---|
| Finding-specific explanation/message and remediation/recommendation | Sender-side explicitly reviewed privacy-safe allowlist, or authorized local Validator view; no raw text forwarding |
| Evidence and affected objects/measurements | Authorized Validator view; object/owner/ID/geometry data must not be copied automatically |
| Confidence and explanation of why a check was inconclusive | Validator rule output via a separately approved minimal contract |
| Official Critical/Major severity and static description | Pilot's versioned DefectCode catalogue matched by verified official_code, or a versioned static catalogue; not inferred from FAIL/critical |
| F2 text and GIS geometry/map | Intentionally excluded; separate authorized access/integration, not this MVP |

No Sync expansion, Hosted Sync access, sender changes or invented detail.

Verification for shared-component change: 114 targeted tests PASS (50 Pre-QC plus workflow/field-label regressions); synthetic Edge 4 PASS at 1366/390 px in light/dark themes, all four outcomes and existing-QC-card containment verified; JavaScript errors 0; all-role page smoke errors 0. Synthetic mobile screenshot inspected locally. Initial official-catalog regression fixture omitted its required group field; fixture corrected without changing product behavior or loosening assertions.

## Current entry point: /preqc

The Validator UI now lives on `/preqc`, not `/items`. Earlier UI notes in this
document describe previous commits. The API, Sync schema, models, credentials and
CSRF policy are unchanged.

- Existing `PreqcCheck/PreqcFinding` demo data, schedule, status/code/surveyor/day
  filters, counters and `/preqc/{check_id}` details remain independent.
- A clearly labeled Validator/API section is added above that existing source.
  Its counters/average/blocking summarize only the latest snapshot per authorized
  linked case; reruns do not inflate the case count. Status/score are received values,
  not recalculated using legacy demo scoring thresholds.
- New detail: `/preqc/validator/{item_id}`, including all previous snapshots and
  the shared QC findings component. Refresh reads newly committed API data.
- Validator filters: `v_protocol`, `v_status`, `v_code` (internal or official),
  `v_day` (checked UTC date, NOT protocol date), independent `v_page` (30 rows).
  Existing-source statistics remain unchanged and do not absorb these rows.
- Existing field-only `can_see_preqc` guard remains; QC/admin/coordinator/head roles
  still receive 403. Linked-case access is additionally scoped through existing
  `items_query`. No guessing of surveyor identity from protocol/tag/source labels.
- Unlinked, ambiguous, other-user, unsent or otherwise hidden cases are not exposed.
  This is an intentional preservation of current case permissions. Viewing automatic
  results before a case becomes visible would require a separately approved ownership
  contract; the sender currently provides no participant identity.
- Removed only the added case-page Pre-QC include and history load. Official case
  assessment/forms/history and the shared official defect renderer remain intact.

Run the same `scripts/preqc_demo.py --serve --port 8235` command. It creates a fresh
synthetic dataset, chooses a field-visible case, prints the appropriate synthetic
field-manager name and the detail URL, then revokes its temporary write token.
Open http://127.0.0.1:8235/preqc after selecting that field manager at /login.
The admin account intentionally cannot open /preqc. The demo command now explicitly
writes UTF-8 output so the Georgian account name also works with redirected stdout.

Verification: **71 Pre-QC tests PASS; full suite 723 PASS / 0 FAIL / 4 SKIP**.
The inherited four PostgreSQL-only skips remain unverified. New checks cover refresh,
latest-per-case totals, retained snapshots, source preservation, separate filters,
30-row pagination and unchanged role/ownership restrictions.
Real Edge: **8 layout checks PASS** (list/detail at 1366/390 px, light/dark), API HTTP
ingest then refresh PASS, history via native Enter PASS, JavaScript errors 0.
All-role HTTP smoke: **0 errors**. A test-harness native Enter sequence needed its
character data and a completed-document wait; no product keyboard workaround added.
No push, main merge, deploy, real data or other worktree changes.


## Pre-QC access hardening (supersedes earlier broad case-read helpers)

Backend enforcement is centralized in scope.preqc_items_query and
preqc_ingest.visible_validations/history; history now requires a viewer context.
The route guard is retained; no new result-read API is created.

| Active role/credential | Result read access |
|---|---|
| Surveyor | Own participant/creator cases, existing field visibility, unique verified protocol link |
| Field manager | Assigned/authorized manager cases (including existing case-manager membership), same visibility/link checks |
| QC operator / QC manager | Denied, even for their assigned QC cases |
| Admin / coordinator / head | Denied |
| Anonymous | Denied |
| Machine Bearer only | No reads; valid token can POST ingestion only |

Existing authorized role switching remains: a user holding multiple roles must
explicitly switch to an authorized field role and still own the case; the active
QC role never reads the results. Session role cannot be overridden by query params.

Unsafe identity now fails closed at READ time as well as initial linking: no link,
later protocol duplication/ambiguity, changed protocol number, removed ownership,
name-only association, unsent/positive-hidden case -> no result. No inference from
names, tag, municipality, token label or a shared team is used. Snapshots remain in
the database unchanged; hiding is not deletion or relinking.

No new Pre-QC block remains on /items. QC item HTML, JSON events/history, dashboard
and stats do not query the Pre-QC result tables. A legacy aggregate was still visible
to QC roles on /about: that count is now omitted at the backend and template; field
roles receive only their own legacy count. This does not expose Validator results
outside /preqc or combine their statistics with the legacy source.

Adversarial role-switch testing found /preqc lacked no-store response policy;
/preqc and all nested result/history pages now send Cache-Control: no-store,
including denied responses. No CSRF exemption or Sync contract changes were made.

Verification: 36 new adversarial access tests; complete suite **759 PASS / 0 FAIL /
4 SKIP** (78.66s). Existing PostgreSQL-only skips remain unverified; no live database
or sender connection was used. Matrix tests cover all roles, direct URLs/API probes,
private internal helpers, menu visibility, payload/history/statistics isolation,
write-only token, revocation of case access, ambiguous/missing links, active role
switch and disabled user sessions. SQL tracing proves QC/other forbidden-role
item/API/dashboard/stats/about requests do not read any Pre-QC result tables.
Real Edge: 8 layout checks PASS; live synthetic HTTP ingest+refresh PASS; native
history Enter PASS; JavaScript errors 0; all-role page smoke errors 0.

Only this branch changed; no push, main merge, deploy, real data or Hosted Sync.


## FINAL corrected access policy: Admin unrestricted

This user-approved correction supersedes every earlier Admin-denied statement.
Actual project roles are D.ADMIN, D.SURVEYOR, D.FIELD_MANAGER, D.QC_OPERATOR,
D.QC_MANAGER; coordinator/head retain their prior denials.

| Active role | Pre-QC access |
|---|---|
| Admin | Every Validator and legacy result, every protocol and history; no ownership, case visibility or unique-link restriction |
| Surveyor | Own creator/participant cases under existing safe field visibility/link checks |
| Field Manager | Existing authorized/assigned case-manager scope, including current case-manager membership; no guessed team-wide ownership |
| QC Operator / QC Manager | Denied |
| Coordinator / Head / anonymous | Denied |
| Machine Bearer | Ingest writes only; never a viewer/session credential |

Admin is included in backend role guards, service queries, navigation, legacy data
scope and summary statistics. Admin can inspect unlinked, ambiguous, renumbered,
unsent and positive-hidden received records without changing any QC-case link.
/preqc lists Admin's latest snapshot per supplied protocol number and a separate
count of ALL received snapshots. This prevents null/unlinked case IDs from collapsing
unrelated protocols into a single history or hiding them from Admin.

Admin detail URL: /preqc/received/{validation_id}; history groups the supplied
protocol number, not an invented case match. Existing /preqc/validator/{item_id}
also allows Admin to inspect all stored snapshots linked to that explicit case.
The new administrative URL rejects every non-Admin, including otherwise authorized
field users; field users retain their own scoped detail/history route.

The Sync POST contract and write-only Bearer are unchanged. No result-read API was
introduced; GET on the ingestion endpoint remains 405 for everyone, and existing
QC item/statistics APIs are unchanged. A Bearer alone cannot enter the Admin HTML
view; session-current authorization is required. Private Pre-QC responses remain
no-store. Active role spoofing through ?role=admin fails.

UI source labels now include Admin. Existing role/matrix/page/smoke expectations
were updated to assert Admin success explicitly, retaining QC-denied assertions.
14 Admin cases cover unrestricted/other-owner/unlinked/ambiguous/hidden access,
complete protocol history and total statistics, all legacy owners and denial of
non-Admins on the all-record view. Two obsolete Admin-forbidden parameter cases
were removed, not hidden as skips. An additional old page test expecting 403 was
corrected to assert 200 after the first full run correctly exposed that stale policy.

Final QA: **126 targeted PASS; full suite 771 PASS / 0 FAIL / 4 SKIP** (79.70s).
Extra Bearer-read and URL Admin-spoof checks PASS. PostgreSQL remains unverified
(the four inherited skips); no real sender/production database was contacted.
Edge layout checks 8 PASS; real HTTP ingest/refresh and history keyboard PASS;
Admin browser viewing of an unlinked snapshot PASS; QC Manager denial PASS;
all-role page smoke errors 0; JavaScript errors 0.

Same branch, local commit only; no push, main merge, deploy or other worktree changes.
