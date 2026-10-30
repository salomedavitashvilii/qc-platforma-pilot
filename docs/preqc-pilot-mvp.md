# Pre-QC receiver ? local Pilot MVP

Branch: `codex/preqc-pilot-mvp`, based on security integration `5f8c554`.
The supplied handoff/schema/example originals were read only; the schema is vendored unchanged under `app/schemas/`.
No sender, Hosted Sync, production, external service or main-branch changes.

## Open the synthetic demo

From `qc-platforma-pilot-preqc` in PowerShell:

```powershell
$env:QCP_AGENT='1'
& .venv\Scripts\python.exe scripts\preqc_demo.py --serve --port 8235
```

Open http://127.0.0.1:8235/login, choose an admin account, then open
http://127.0.0.1:8235/items/1. The Pre-QC panel contains the synthetic failure,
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
- All snapshots remain stored. Latest uses `checked_at` normalized to UTC;
  equal-time snapshots use validation ID for deterministic display order.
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
