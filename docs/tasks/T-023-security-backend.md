# T-023 · უსაფრთხოების გასწორებები და საწარმოოს რეჟიმი — backend

| | |
|---|---|
| **შემსრულებელი** | backend |
| **სტატუსი** | 📝 ბრიფი |
| **ბრენჩი** | `backend/T-023-security` |
| **შექმნა** | 2026-10-27, lead |

სტატუსები: 📝 ბრიფი → ✍️ პრომპტი მზადაა → 👀 ჩასაბარებელი → ✅ ჩაბარდა · ↩ დაბრუნდა · ⛔ დაბლოკილი

## 1. ბრიფი — lead

**მიზანი:** T-010-ის უსაფრთხოების აღმოჩენები (`docs/reports/T-010-security-contract.md`, S-01 – S-13) და T-007 / T-008-ის მონათესავე რისკები.
ლუკას გადაწყვეტილება (T-008 Q-03): ტესტირებისთვის შესვლის სია რჩება; საწარმოოში — REDI ან Google, მხოლოდ რეგისტრირებული ელფოსტით, გარედან არანაირი სია და სახელი.

**შედის:**
1. **საწარმოოს რეჟიმი** — S-01: `QCP_DEMO_LOGIN`-ის ნაგულისხმევი `0`; `run.bat` / `run_local.py` / `agent.ps1` / `serve_lan.py` რთავს `1`-ს;
   გაშვებისას გაფრთხილება, თუ host ≠ 127.0.0.1 და დემო ჩართულია PIN-ის გარეშე. დემო გამორთულია → შესვლის გვერდზე სია **და** „არ არის რეგისტრირებული“-ში სახელები — არა
   (T-008 Q-03; `login.html`-ის ტექსტი — ui: „სხვა როლებისგან სჭირდება“). S-06: `secure` cookie — `QCP_BASE_URL` https-ით; `--proxy-headers`.
   S-08: `QCP_API_DOCS=0` → `/docs`, `/redoc`, `/openapi.json` გამორთული (საწარმოოში ნაგულისხმევი). `config.py`-ის ცვლილებები — lead-ს მიაწოდე (ის ცვლის).
2. **უსაფრთხო გადამისამართება** — S-02: ერთი `safe_path()` (`/`-ით იწყება; არა `//`, `/\`, სქემა) — `auth.py:47`, `:80`, `google_auth.py:82`, `items.py:94` / `:154` / `:187`, `reports` (T-013).
3. **API-ს ზღვრები** — S-04: `limit` 1–200, `offset` ≥ 0.
4. **PIN** — S-05: მცდელობების მთვლელი IP-ზე (10 → 5 წთ ბლოკი).
5. **`/role`** — S-10: სესია `read_session()`-ით; არ არის → `LoginRequired`.
6. **Excel** — S-11: `=`, `+`, `-`, `@`-ით დაწყებული ტექსტი — ფორმულად არა (ყველა ექსპორტი, T-013-ის ჩათვლით).
7. **ფაილები** — S-12: ზომა ნაწილ-ნაწილ წაკითხვისას; B-16: ტიპი შიგთავსით (JPEG / PNG / WEBP / GIF / PDF ხელმოწერა).
8. **CSRF** — S-13 / U-37: `Origin` ↔ `QCP_BASE_URL`, თუ მითითებულია; ორივე სათაურის არქონისას POST — უარი.
9. **ძველი იმპორტი** — B-17: `import_control` მხოლოდ ცარიელ ბაზაზე (სხვა შემთხვევაში — უარი). **სპორადული** — B-18: რაოდენობიანი და ურაოდენობო ოპერატორები ერთად → გაფრთხილება გადახედვაში.

**არ შედის:** CSP (S-07 — ეტაპი 3, inline სკრიპტების გატანის შემდეგ); `config.py` (lead); შაბლონები.

**ფაილები (ზონა):** `app/routes/*.py`, `app/security.py`, `app/main.py`, `app/workflow.py`, `app/services/legacy_import.py`, `app/services/sporadic.py`, `scripts/*.py`, `scripts/team/agent.ps1`,
`tests/test_security.py` (ახალი — ნებადართული გამონაკლისი).

**კონტრაქტი (backend ↔ ui):** `login.html`-ს — `show_people: bool` (დემო ჩართულია).

**დასრულების პირობა** (ტესტირებადი):
1. `QCP_DEMO_LOGIN` ცვლადის გარეშე → `/login`-ზე სია არ არის, `/login/demo` → უარი; `run.bat` / agent-ით → სია არის.
2. `/login?next=//evil.example` (შესული) და `/items/1?back=//evil.example` → POST → გადამისამართება მხოლოდ შიდა მისამართზე.
3. `/api/items?limit=-1` → ≤ 200; 11 არასწორი PIN → ბლოკი; `/role` cookie-ს გარეშე → `/login`.
4. Excel-ში `=1+1` ტექსტად; `.html` `image/png`-ად → უარი; 11 MB → უარი მეხსიერების გადავსების გარეშე.
5. POST `Origin` / `Referer`-ის გარეშე → 403. `import_control` არაცარიელ ბაზაზე → უარი.
6. `pytest -q` გადის; `smoke_pages.py` დემო ბაზაზე — 0 შეცდომა.

**ჩაბარებისას შევამოწმებ:** `docs/team/checklists/security.md` სრულად; T-010-ის ანგარიშში S-01 – S-13 (S-07-ის გარდა) → „დაიხურა“.

## 2. პრომპტი შემსრულებლისთვის — qa (Codex)

> ბრიფს არ ცვლის — მხოლოდ „როგორ“-ს ამატებს. დასრულების პირობა ნაწილი 1-იდან სიტყვასიტყვით.

…

## 3. ტესტის ოქმი — qa (Codex)

### Pilot Stage 4 integration QA (2026-10-30)

Scope: isolated `codex/S4-integration-qa`; synthetic data only, `QCP_AGENT=1`.
Sources: security `8b3e1ef9353e5854f63973d9dd439988021e6990`, CSRF
`438b50c469a8580cce97c27988251c1a71f88098`, safe redirects
`486483bda07125a87055f68c63e3692f473d51f6`; main remains
`63faa86b9468fc652c028c6368ecf2c1f1b42ff3`.

- Both merge conflicts resolved preserving `safe_path`, `UNSAFE_METHODS`, and demo-disabled user-list hiding.
- Independently reproduced a CSRF origin-scheme bypass before fixing it. Origin validation now compares scheme/host/port, respects configured `QCP_BASE_URL`, rejects malformed/duplicate source headers and cross-site/same-site Fetch Metadata. Empty Origin cannot fall back to Referer. Redirect validation additionally rejects DEL.
- Added 54 adversarial tests covering form/JSON, cookies, absent headers, malformed origins, port zero, duplicates, forwarded-header spoofing, canonical origin and redirect inputs.
- Full pytest: **652 PASS / 0 FAIL / 4 SKIP** (71.04s). PostgreSQL-only tests remain SKIP: no isolated PostgreSQL available; no production databases contacted.
- Real Edge synthetic browser checks: **20 PASS**, including cross-origin same-site POST denial, retained session, redirect containment, import upload/preview/confirmation, duplicate/error screens and responsive/theme checks; no JavaScript console errors.
- Import HTTP smoke: **26 PASS**. All-role page smoke: **0 errors**.
- Main/source branches unchanged. All 10 original uncommitted UI files match their recorded SHA-256 hashes.

Result: **PASS for this Pilot integration scope**, not full T-023 acceptance or deployment approval.
No token/session architecture change was made. Existing cookie-less, source-header-less CLI/demo compatibility remains; cookie-bearing unsafe requests without Origin/Referer are denied. Browser protection uses Fetch Metadata plus strict Origin/Referer validation. Production requires correct canonical HTTPS/proxy configuration and demo disabled. Other T-023 requirements (including PIN throttling and remaining upload/export/API hardening) are outside this integration and remain for the next stage. PostgreSQL concurrency behavior is unverified.

No push, main merge, deployment, real data, external integrations or Hosted Sync changes.

## 4. ჩაბარება — lead

…
