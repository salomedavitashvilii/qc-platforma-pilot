# Desktop-იდან განაწილების API — v1.2 (კონტრაქტი, T-042)

**სტატუსი:** v1.2 — P1-02-ის გადაწყვეტილება (ვარიანტი A + 24 MiB, 2026-11-25); Desktop-ის მხარის საბოლოო თანხმობის პირობით.
v1.1 — `068e23f` (კოორდინატორის შესწორებები).
**ავტორი:** Backend Claude (salome-2), 2026-11-25. base `ce60d3e` (`pilot/integration`). v1 — `0d15a77`.
ცვლილებები v1 → v1.1 → v1.2 — დოკუმენტის ბოლოს.
**ფაილები:** ეს დოკუმენტი, JSON Schema და სინთეტიკური მაგალითები — `docs/api/distribution-v1/`.

> **v1.3 (T-044, 2026-11-25, კონტრაქტი იმპლემენტაციამდე):** განაწილების აუზი — `PUT /pool`, lookup-ის `state = "pool"`,
> ძრავა, ადმინის ინტერფეისი — **`docs/api/distribution-pool-v1.3.md`**. PID-ის დაცული შენახვა — **`docs/api/pid-vault-v1.md`**
> (T-045). ამ დოკუმენტის v1.2 ნაწილი (`/runs`, `context`, Idempotency-Key, ლიმიტები) **უცვლელია**.

> ყველა მაგალითი გამოგონილია: `example.com`, ყალბი ნომრები (`00000000001`), არარსებული კოდები.

---

## 0. გადაწყვეტილებები (ლუკა, 2026-11-25)

| # | საკითხი | გადაწყვეტილება |
|---|---|---|
| **D1** | პირადი ნომრის შენახვა (§10) | §10-ის წესი მიღებულია. შენახვა — დროშით `QCP_DIST_STORE_PID` (ნაგულისხმევად `0`); Production-ზე `1` — მხოლოდ სალომეს დადასტურებით |
| **D2** | ტოკენი მომხმარებელზე (§3.3) | მიღებულია. თითო ადამიანს საკუთარი ტოკენი; ერთ მომხმარებელს შეიძლება რამდენიმე ჰქონდეს (ორი კომპიუტერი) |
| **D3** | ცხრილების შექმნა (§11) | ვარიანტი **A**: migration-only + `scripts/migrate_dist_api.py` |
| **D4** | Desktop და Hosted ერთად (§12.4) | ეს სამუშაო `/distribution`-ს და T-035-ს **არ** ცვლის; „ერთი გზის“ დაცვა — T-043 (go-live-ის წინაპირობა) |
| **D5** | Render-ის TZ (§5) | კოდი არ იცვლება; Render-ის `TZ`-ს სალომე go-live-მდე ამოწმებს |

---

## 1. ზოგადი

| | |
|---|---|
| base path | `/api/v1/distribution` |
| დროშა | `QCP_DIST_API` (`config.py`): ნაგულისხმევად `0` → სამივე endpoint **404** (არსებობაც არ ჩანს). `1` + ცხრილები არ არის → **503** `{"error": "unavailable"}`, საიტი მუშაობს |
| დროშა | `QCP_DIST_STORE_PID` (`config.py`): ნაგულისხმევად `0` — პირადი ნომერი არ ინახება (§10) |
| ფორმატი | სხეულიანი მოთხოვნა (POST / PUT): `Content-Type: application/json` (სხვა → 415), UTF-8, დუბლირებული JSON გასაღები → 422, `NaN`/`Infinity` → 422. `GET /context` — Content-Type-ის გარეშე |
| cookie / CSRF | არა. სესიის cookie მოთხოვნაში → **403** (როგორც `preqc_ingest`) |
| Cache | ყველა პასუხი `Cache-Control: no-store` |
| დრო | ISO 8601 **ზონით** (`+04:00` ან `Z`); ზონის გარეშე → 422 |
| მთელი რიცხვები | მხოლოდ integer; float სადმე სხეულში → 422 (Idempotency-Key-ის იდენტურობისთვის, §7) |

## 2. Endpoint-ები

| მეთოდი | გზა | აღწერა | ზღვარი |
|---|---|---|---|
| `GET` | `/context` | ოპერატორები, მენეჯერები, შემოწმებულების რაოდენობა | — |
| `POST` | `/lookup` | რომელი კოდი / ოქმი არის საიტზე უკვე | ≤ 5000 + 5000, ≤ 1 MB |
| `PUT` | `/runs/{run_key}` | დადასტურებული განაწილების ჩაწერა (ერთი ტრანზაქცია) | ≤ 5000 ოქმი **და** ≤ 24 MiB (§7.7) |

ადმინის გაუქმება — საიტის UI-ში (§9), API-ში არა.

## 3. ავტორიზაცია

### 3.1 ტოკენი

- `Authorization: Bearer <secret>` — ზუსტად ერთი header, secret ≤ 512 სიმბოლო.
- ახალი ცხრილი `dist_api_tokens`: `id`, `label` (String 64), `digest` (SHA-256 hex, unique), `user_id` (FK users, **D2**),
  `revoked` (bool), `created_at`. ერთ მომხმარებელს შეიძლება რამდენიმე ტოკენი ჰქონდეს (თითო კომპიუტერზე).
  ნედლი secret არსად ინახება; `scripts/dist_token.py`:
  - `--issue <label> --user <email>` — ბეჭდავს **ერთხელ** (`preqc_token.py`-ის ნიმუში); მომხმარებელი — აქტიური `admin` / `qc_manager`;
  - `--revoke <id>`;
  - `--list` — `id`, `label`, მომხმარებლის ელფოსტა, `revoked` (secret და digest არ იბეჭდება).
- ცალკე სკოუპი: `preqc_api_tokens` და `dist_api_tokens` ერთმანეთს არ ცნობენ.

### 3.2 სტატუსები

| შემთხვევა | კოდი |
|---|---|
| `QCP_DIST_API=0` | 404 |
| header არ არის / ფორმატი არასწორია | 401 |
| უცნობი ან გაუქმებული განაწილების ტოკენი | 401 |
| **Pre-QC-ის ტოკენი** განაწილების endpoint-ზე | 403 (`reason: wrong_token_scope`) |
| **განაწილების ტოკენი** Pre-QC-ის endpoint-ზე | 401 (Pre-QC უცვლელია — ის განაწილების ტოკენს არ ცნობს) |
| ტოკენის მფლობელი აღარ არის აქტიური `admin` / `qc_manager` | 403 |
| სესიის cookie | 403 |

`preqc_ingest.authenticate` **არ** იცვლება (v1.1). განაწილების მხარე Pre-QC-ის digest-ს ცნობს → 403 `wrong_token_scope`.

### 3.3 `decided_by` — სხვის სახელით მოქმედების გამორიცხვა (D2)

- ტოკენი გაიცემა **კონკრეტულ მომხმარებელზე** (`user_id`): ლუკას კომპიუტერი → ლუკას ანგარიში, სალომესი → სალომესი.
- `decided_by` (ელფოსტა) **უნდა ემთხვეოდეს** ტოკენის მფლობელის ელფოსტას (case-insensitive). სხვა → **403**
  `{"error": "forbidden", "reason": "decided_by_mismatch"}`.
- მფლობელი ყოველ მოთხოვნაზე მოწმდება: აქტიური + როლი `admin` ან `qc_manager`. სხვა → 403.
- `created_by`, `audit_log.actor_id`, `qc_events.actor_id` = **ტოკენის მფლობელი** (სერვერი იღებს ბაზიდან და არა სხეულიდან).
- ერთ კომპიუტერზე მეორე ადამიანი → საკუთარი ტოკენი.

## 4. `GET /context`

პასუხი 200 — `context.response.schema.json`, მაგალითი `context.response.json`.

- `operators` = აქტიური `qc_operator` ∩ `distributor_import.participants(db)["operators"]`.
- `managers` = აქტიური `field_manager` ∩ `participants(db)["managers"]`.
- `name` = `users.full_name`; `name_key` = `people.name_key(name)` — **ყველა ჰარე მოცილებული, რეგისტრი უცვლელი**,
  პირადი ნომერი და ბრჭყალები წინასწარ მოცილებული (`clean_name`). Desktop იმავე წესს იყენებს.
- `checked` — `checked_at IS NOT NULL`, `kind = systematic`, ისტორიულების ჩათვლით, `archived`-ის გარდა, **DISTINCT cadcode**:
  - `by_manager` — `qc_items.field_manager_id` (NULL — გამოტოვებული);
  - `by_surveyor` — მთავარი (`is_primary`) ამზომველის `name_key` (მიბმულზე `users.full_name`, სხვაზე `item_people.name`).
- `server_time` — `Asia/Tbilisi`, `+04:00`.
- 🔐 პასუხში `personal_id`, ელფოსტა და ტელეფონი არ არის.

## 5. დრო (TZ-ისგან დამოუკიდებლად)

ბაზაში დრო ზონის გარეშე ინახება (`DateTime` naive). არსებული წესი:

| ველი | რას ნიშნავს ბაზაში | API |
|---|---|---|
| `drawing_date` | REGFIELDALL-ის **თბილისის** დრო (როგორც T-035 / Excel / `services/distribution`) | `drawing_created_at` (ზონით) → `Asia/Tbilisi`-ში გადაყვანა → `tzinfo` მოცილება |
| `assigned_at`, `qc_events.at`, `distribution_runs.created_at` | სერვერის `datetime.now()` (`models._now`) — ყველა სხვა ოქმის მსგავსად | სერვერი ავსებს; სხეულიდან არ მოდის |
| `decided_at`, `protocol_created_at`, `snapshot_at` | — | ინახება ტექსტად (ISO, ზონით) `source_info` / `qc_events.data`-ში, უცვლელად |

- გადაყვანა — არსებული `app.services.qc_notes.TBILISI` (`timezone(timedelta(hours=4))`; საქართველოში საათი არ გადადის),
  **არა** სერვერის ლოკალური ზონით და არა `zoneinfo` (`tzdata` `requirements.txt`-ში არ არის; Windows-ზე მის გარეშე
  არ მუშაობს). ამიტომ `drawing_date` Render-ის TZ-ზე არ არის დამოკიდებული. `server_time` — იგივე `TBILISI`.
- `assigned_at` შეგნებულად იგივე `_now()`-ით იწერება, რითაც დანარჩენი ოქმების `assigned_at` / მოვლენები — სიებში
  დალაგება და „დღე“ სხვა ოქმებთან ერთნაირად იმუშავებს.
- ⚠ **D5:** თუ Render-ის `TZ` ≠ `Asia/Tbilisi`, `_now()` თბილისის დრო არ არის და ეს **დღეს უკვე** ეხება ყველა ოქმს
  (არა მხოლოდ ამ API-ს). კოდი არ იცვლება; Render-ის `TZ`-ს სალომე go-live-მდე ამოწმებს.

## 6. `POST /lookup`

მოთხოვნა `lookup.request.schema.json`: `{"cadcodes": [...], "protocol_numbers": [...]}` — ორივე სავალდებულო (შეიძლება
ცარიელი), თითოეულში ≤ 5000 (მეტი → **413**), სტრიქონი ≤ 64.

პასუხი 200 `lookup.response.schema.json`: `existing[]` — `qc_items`-ის **ყველა** ჩანაწერი (ნებისმიერი `kind`/`state`,
`archived`-ის ჩათვლით), რომლის `cadcode` ∈ `cadcodes` **ან** `protocol_number` ∈ `protocol_numbers`.

**კოდის შედარება — whitespace-ის გარეშე (v1.1):** ორივე მხარე იშლის **ერთსა და იმავე** სიმბოლოებს — ზუსტად იმას,
რასაც Python-ის `str.split()` ჭრის (`str.isspace()`, 29 სიმბოლო: ჰარე, ტაბი, CR/LF, VT/FF, U+001C–U+001F, U+0085,
NBSP U+00A0, U+1680, U+2000–U+200A, U+2028/U+2029, U+202F, U+205F, U+3000). Python — `str.translate` ამ სიმრავლით
(= `"".join(s.split())`); SQL — `REPLACE(…)` თითოეულ სიმბოლოზე (`services/distribution_api.WS` / `norm_code_sql`).
ტესტი ამოწმებს, რომ სიმრავლე = ყველა `isspace()` სიმბოლო და რომ ჰარით / NBSP-ით / ტაბით შენახული კოდი მოიძებნება
(ისტორიული კოდი ხელით შევსებული ცხრილიდანაა და შეიძლება ასეთი სიმბოლო ჰქონდეს). პასუხში ბრუნდება **შენახული** კოდი, როგორც
ბაზაშია. ოქმის ნომერი — ზუსტი შედარებით. (გამონაკლისი: თუ სალომესთან შეთანხმებით, read-only, დადასტურდება, რომ
Production-ზე `qc_items.cadcode`-ში ჰარე არ არის — ზუსტი შედარებაც საკმარისია; ქცევა არ იცვლება.)
`match` = `cadcode` | `protocol` | `both`. დალაგება: `cadcode`, `protocol_number`.

Desktop: `match ∈ {cadcode, both}` → გამორიცხავს; `protocol` → მხოლოდ ნიშნავს. პასუხში ოპერატორი / ვერდიქტი არ არის.

## 7. `PUT /runs/{run_key}`

### 7.1 გზა და header-ები

- `run_key` — UUID (`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`, lowercase); სხეულის `run_key`
  უნდა ემთხვეოდეს → სხვა 422.
- `Idempotency-Key` — ზუსტად ერთი header, 64 hex lowercase.

### 7.2 Idempotency-Key — ერთი წესი ორივე მხარეს

```
canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
Idempotency-Key = sha256(canonical.encode("ascii")).hexdigest()
```

- `body` — ზუსტად ის JSON ობიექტი, რაც იგზავნება (გასაღებების რიგი არ აქვს მნიშვნელობა — `sort_keys`).
- სერვერი იმავე ფორმულას ითვლის **გაპარსული** სხეულიდან, ნებისმიერ ნორმალიზაციამდე (`clean_name`, ზონის გადაყვანა).
  Header ≠ გამოთვლილი → **422** `{"error": "idempotency_key_mismatch"}`.
- იდენტურობის პირობები (ორივე მხარე Python `json`): float არ გამოიყენება (§1); სტრიქონები გაიგზავნება ისე, როგორც
  ჰეშირდა (Unicode ნორმალიზაცია არცერთ მხარეს — არა); schema-ში **ყველა ველი სავალდებულოა** — ცარიელი მნიშვნელობა
  იგზავნება `null`-ით და არა გამოტოვებით, ამიტომ „null თუ გამოტოვებული“ ორაზროვნება არ ჩნდება.
- ჰეში ითვლება **ობიექტიდან** და არა ფაილის / HTTP სხეულის ბაიტებიდან (ჰარეები და გასაღებების რიგი მნიშვნელობას
  არ ცვლის).
- მაგალითი და მისი ჰეში: `run.request.json` → `run.request.idempotency-key.txt`
  (`18b47c68…7c2b`). ტესტი ორივე მხარეს ზუსტად ამ მნიშვნელობას უნდა ითვლიდეს.

### 7.3 სხეული

`run.request.schema.json`, მაგალითი `run.request.json`. ველები — T-042 §2.4-ის მიხედვით, დაზუსტებებით:

| ველი | წესი |
|---|---|
| `schema` | `"qc.distribution.run.v1"` |
| `decided_by` | ტოკენის მფლობელის ელფოსტა (§3.3) |
| `decided_at` | ზონით |
| `source.system` | `"REGFIELDALL"`; `snapshot` ≤ 200; `snapshot_at` ზონით; `rule` ≤ 64 (`first_protocol.v2`) |
| `params.ranges` | 1–31 წყვილი `["YYYY-MM-DD","YYYY-MM-DD"]`, from ≤ to |
| `params.principle` | ≤ 32 (ინფორმაციისთვის; სერვერი არ ამოწმებს მნიშვნელობას) |
| `params.seed` | integer `0 … 2147483647` (`distribution_runs.seed` = INTEGER); Desktop — ყოველთვის 1 … 2 000 000 000 |
| `params.operators` | `{"<operator_id>": N}` — Desktop-ში ოპერატორზე მითითებული N, **ინფორმაციისთვის**. id — `context`-ის ოპერატორი; სერვერი N-ს ოქმების რაოდენობას **არ** ადარებს |
| `items` | 1–5000 |
| `items[].cadcode` | არაცარიელი, ≤ 64, run-ში უნიკალური |
| `items[].protocol_number` | `^\d{4,9}$` |
| `items[].block_key` | ≤ 64 ან `null` → `algo.block_key(cadcode)` |
| `items[].drawing_created_at` | ზონით (§5) |
| `items[].protocol_created_at` | ზონით; მხოლოდ `qc_events.data` |
| `items[].field_status` | ≤ 120 ან `null` |
| `items[].protocol_count` | integer 1–999 |
| `items[].drawing_author` | 1–200; `clean_name` შემდეგაც არაცარიელი |
| `items[].protocol_author` | 1–200; მხოლოდ `qc_events.data` |
| `items[].operator_id` | `context.operators[].id` |
| `items[].manager_id` | `context.managers[].id` |
| `items[].performers` | 0–10; `name` 1–200, `role` = `"field_executor"` (§7.3.1), `personal_id` `^\d{9,11}$` ან `null` |

ზონა / სექტორი — `algo.zone_of` / `algo.sector_of` (როგორც ახლა).

### 7.4 ვალიდაციის შეცდომა — 422

```json
{"error": "validation", "errors": [{"index": 3, "cadcode": "202.99.01.01.001.004",
  "field": "items[3].performers[1].personal_id", "reason": "pattern"}]}
```

- `reason` — მხოლოდ კოდი: `required`, `type`, `pattern`, `too_long`, `duplicate`, `unknown_operator`, `unknown_manager`,
  `range`, `timezone_required`, `empty_after_clean`.
- 🔐 **მნიშვნელობა პასუხში არასოდეს ბრუნდება** (არც სახელი, არც პირადი ნომერი, არც ელფოსტა). `cadcode` ბრუნდება —
  ის საჯარო რეესტრის კოდია და Desktop-ს ჩანაწერის საპოვნელად სჭირდება. სხეულის დონის შეცდომაზე `index` = `null`.
- ≤ 200 შეცდომა; მეტი → `"truncated": true`.
- FastAPI-ის/pydantic-ის ავტომატური ვალიდაცია **არ** გამოიყენება (ის `input`-ს აბრუნებს) — ხელით, `json_body` +
  `jsonschema`, როგორც `preqc_ingest`.

### 7.5 ჩაწერა — ერთი ტრანზაქცია

თანმიმდევრობა (ნებისმიერი შეცდომა → rollback, არაფერი იწერება):

1. ტოკენი → მფლობელი → `decided_by` (§3); JSON → schema → ბიზნეს-ვალიდაცია (§7.3). PID და სახელი ლოგში არ იწერება.
2. **საკეტი:** PostgreSQL — `pg_advisory_xact_lock(<const>)` (ერთი გლობალური გასაღები ამ API-სთვის); SQLite (ტესტი /
   ლოკალური) — პროცესის `threading.Lock` + SQLite-ის ჩაწერის საკეტი.
3. **run_key:** `dist_api_runs`-ში არსებობს →
   - იგივე Idempotency-Key → **200** და შენახული პასუხი (ახალი ჩაწერა არა);
   - სხვა → **409** `{"error": "conflict", "reason": "run_key_reused"}`;
   - run გაუქმებულია (§9) → **409** `{"error": "conflict", "reason": "run_key_rolled_back"}`.
4. **კოდით არსებობა:** `REPLACE(qc_items.cadcode, ' ', '') IN (<ჰარეების გარეშე>)` (§6) — ნებისმიერი `kind`/`state` → **409**
   `{"error": "conflict", "conflicts": [{"cadcode", "protocol_number", "reason": "exists"}]}`, ≤ 5000.
   (ოქმის ნომრით დამთხვევა ჩაწერას **არ** აჩერებს. ბოლო ზღუდე — `UNIQUE(protocol_number, cadcode)` → 409.)
5. `distribution_runs` (არსებული ცხრილი, ახალი სვეტის გარეშე):
   `created_by_id` = ტოკენის მფლობელი, `params`, `seed`, `item_count`,
   `source_info` = `{"source": "desktop", "token_id", "token_label", "run_key", "idempotency_key", "system", "snapshot",
   "snapshot_at", "rule", "decided_at"}`, `summary` = `{"performers": {...}}`.
6. `dist_api_runs` (ახალი): `run_key` (PK), `idempotency_key`, `distribution_run_id`, `token_id`, `created_at`,
   `response` (JSON — 201-ის პასუხი, **PID-ის გარეშე**), `rolled_back_at`. 🔐 მოთხოვნის სხეული **არ ინახება**.
7. თითო ოქმი → `qc_items`: `kind=systematic`, `state=pending`, `protocol_number`, `cadcode`, `block_key`, `zone`,
   `sector`, `drawing_date` (§5), `field_status`, `protocol_creator_name`, `protocol_creator_id` (§8),
   `operator_id`, `assigned_at=_now()`, `field_manager_id=manager_id`, `distribution_run_id`.
8. `item_people` (§8).
9. `item_person_pids` (ახალი, §10) — **მხოლოდ** `QCP_DIST_STORE_PID=1`-ზე.
10. `cad_protocol_counts`: upsert `count = protocol_count`.
11. `qc_events` — თითო ოქმზე ერთი `assigned`: `actor` = ტოკენის მფლობელი, `actor_role` = მისი როლი,
    `data` = `{"source": "desktop", "run_key", "distribution_run": <id>, "protocol_author", "protocol_created_at",
    "protocol_count"}`. 🔐 PID არა.
12. `audit_log` — ერთი `desktop_distribution_confirmed`: `entity="distribution_run"`, `detail` = `{"run_key",
    "token_label", "items": N, "operators": {"<id>": <ჩაწერილი ოქმები>}, "performers": {"by_personal_id", "by_name",
    "unlinked"}}`. `operators` სერვერი თავად ითვლის ჩაწერილი ოქმებიდან (არა `params.operators`). 🔐 PID არა.

#### 7.3.1 `role` — შემსრულებლის როლის კოდი (v1.2)

- **დასაშვები მნიშვნელობა — მხოლოდ `field_executor`** (Desktop-თან შეთანხმებული, 2026-11-25) = REDI-ის D2: „საველე
  სამუშაოების შესრულებაზე უფლებამოსილი პირი“. schema: `enum: ["field_executor"]`; სხვა ნებისმიერი კოდი → 422
  (`reason: type`, ველი `items[i].performers[j].role`). ახალი როლი = კონტრაქტის ცვლილება.
- სრული ქართული წარწერა აღარ იგზავნება — ის ყოველ შემსრულებელზე მეორდებოდა და payload-ს ზრდიდა (P1-02).
- სერვერი `role`-ს **არ** ინახავს და არ განმარტავს — მხოლოდ მნიშვნელობას ამოწმებს.

### 7.6 პასუხები

| კოდი | როდის | სხეული |
|---|---|---|
| 201 | ახალი ჩაწერა | `run.response.schema.json` (`run.response.201.json`) |
| 200 | იგივე `run_key` + იგივე Idempotency-Key | იგივე, რაც 201-ზე (შენახული) |
| 401 / 403 / 404 | §3 | `{"error": ...}` |
| 409 | §7.5 ნაბიჯები 3–4 | `error.409-*.json` |
| 413 | > 5000 ოქმი ან სხეული > 24 MiB (§7.7) | `{"error": "too_large"}` |
| 415 | Content-Type | `{"error": "unsupported_media_type"}` |
| 422 | §7.4 / Idempotency-Key | `error.422.json` |
| 503 | სხვა run-ის მოთხოვნა მუშავდება (§7.7) / ცხრილები არ არის (§11) | `{"error": "unavailable", "reason": "busy"}` + `Retry-After` |

### 7.7 ზომა, ერთდროულობა და გამეორება (v1.2)

**ორი დამოუკიდებელი ლიმიტი** — ორივე უნდა სრულდებოდეს:
- `items` ≤ **5000**;
- HTTP სხეული ≤ **24 MiB = 25 165 824 ბაიტი** (UTF-8 JSON, ზუსტად ის ბაიტები, რაც იგზავნება).

ამიტომ **schema-ით ვალიდურ მოთხოვნასაც შეუძლია მიიღოს 413** ზომის გამო (მაგ. 5000 ოქმი, თითოზე 10 შემსრულებელი
200-სიმბოლოიანი სახელებით ≈ 43 MiB). რეალისტური run (2–4 შემსრულებელი) ≈ 4–8 MiB.

**Desktop:**
1. აგზავნის **UTF-8 JSON-ს `ensure_ascii=False`-ით** (ქართული ასო — 3 ბაიტი, არა `\uXXXX` — 6).
2. გაგზავნამდე ითვლის **რეალური სხეულის ბაიტებს** (`len(json.dumps(body, ensure_ascii=False).encode("utf-8"))`);
   > 25 165 824 → არ აგზავნის, ადამიანს აჩვენებს მიზეზს.
3. ზედმეტად დიდი run **ავტომატურად არ იყოფა** — ერთი დადასტურება = ერთი run. დაყოფა = ახალი დადასტურება(ები) ახალი
   `run_key`-ით, ადამიანის გადაწყვეტილებით.
4. **413** → იგივე მოთხოვნა ავტომატურად **არ** მეორდება (შედეგი იგივე იქნება).
5. **503** (`reason: busy`) → ელოდება `Retry-After` წამს და იმეორებს **იგივე** `run_key`-ით, **იგივე** სხეულითა და
   **იგივე** `Idempotency-Key`-ით (უსაფრთხოა: ჯერ არაფერი ჩაწერილა, ან — თუ პირველი უკვე ჩაიწერა — 200 იგივე პასუხით).
6. Idempotency-Key-ის ალგორითმი **უცვლელია** (§7.2): `json.dumps(body, sort_keys=True, ensure_ascii=True,
   separators=(",", ":"))`-ის SHA-256 — **ობიექტიდან**, გაგზავნის ფორმატისგან (`ensure_ascii=False`) დამოუკიდებლად.

**სერვერი** (სხეულის წაკითხვამდე და parsing-მდე):
1. დროშა / ცხრილები → ავტორიზაცია (§3) — სხეული ჯერ არ იკითხება.
2. `Content-Length` > 25 165 824 → **413 მაშინვე**, სხეულის წაკითხვის გარეშე. არასწორი / რამდენიმე `Content-Length` →
   ისე, თითქოს არ არის (ქვემოთ ნაკადის ლიმიტი მაინც მოქმედებს).
3. `Content-Type` ≠ `application/json` → 415.
4. **ერთი აქტიური run თითო სერვისზე:** non-blocking semaphore; დაკავებულია → **503** + `Retry-After` — სხეულის
   წაკითხვამდე. თავისუფლდება ნებისმიერ შედეგზე (წარმატება, შეცდომა, კავშირის გაწყვეტა, გაუქმებული მოთხოვნა).
   სხვა endpoint-ები (`context`, `lookup`, საიტი, QC) ამ guard-ს არ ეხება.
5. სხეული იკითხება ნაკადად; 25 165 824 ბაიტის გადაცილება → 413 (`Content-Length`-ის გარეშეც / ტყუილ მნიშვნელობაზეც).
6. მერე — JSON, Idempotency-Key, schema, ჩაწერა (§7.2–§7.5).

**🔐 Deployment: მხოლოდ ერთი worker.** semaphore პროცესის შიგნით მოქმედებს; N worker → N ერთდროული run და N-ჯერ მეტი
მეხსიერება. მოთხოვნა: start command `uvicorn app.main:app …` **`--workers`-ის გარეშე** და `WEB_CONCURRENCY` არ არის
ან = 1 (uvicorn-ი `WEB_CONCURRENCY`-ს worker-ების რაოდენობად კითხულობს). `QCP_DIST_API=1`-ზე სერვერი გაშვებისას
**ყოველთვის** წერს ლოგში worker-ების კონფიგურაციის მდგომარეობას (`T-042 workers: …`, WARNING დონე): `WEB_CONCURRENCY`
და `--workers` (თუ ჩანს). ფაქტობრივ რაოდენობას აპლიკაცია საიმედოდ ვერ ადგენს, ამიტომ რიცხვს არ ბეჭდავს — ლოგი
მიუთითებს, რომ გადამოწმება Render-ის გაშვების ლოგით საჭიროა (uvicorn: ერთ worker-ზე „Started server process“,
რამდენიმეზე — „Started parent process“). მრავალი worker-ის პარამეტრი → იგივე ხაზი `RISK`-ით. Render-ის start command
რეპოში არ არის — go-live-მდე ადამიანი ამოწმებს Render-ის Settings-სა და გაშვების ლოგში (მხოლოდ ნახვა). მრავალ-worker-იან გარემოში (მაგ. მომავალი VM, `--workers 3`) ეს API ცალკე
ერთ-worker-იან პროცესად უნდა გავიდეს, ან guard — ბაზის საკეტზე (ცალკე ამოცანა).

## 8. ადამიანები ოქმზე

### 8.1 `protocol_creator_name` = ნახაზის ავტორი (ცალსახად)

- `qc_items.protocol_creator_name` = `clean_name(drawing_author)` — **ნახაზის ავტორი** (`MOXAZ_CREATOR`), **არა** ოქმის
  შემდგენი (`OQMI_CREATOR`). ეს იგივეა, რაც T-035-ში.
- `protocol_creator_id` = **მთავარი ამზომველის** (§8.3) უკვე დადგენილი `user_id`, §8.4-ის იმავე წესით: პირადი ნომერი →
  ერთადერთი იგივე სახელით → `NULL`. თუ მთავარი თავად `drawing_author`-ია (§8.3 (3)/(4), პირადი ნომრის გარეშე) — სახელის
  წესი. ცალკე სახელით ძებნა **არ** ხდება (v1.1) — ასე `item_people`-ის მთავარი და `protocol_creator_id` ყოველთვის ერთი
  ადამიანია, სეხნიაზეც.
- ოქმის შემდგენი (`protocol_author`) ბაზის სვეტში არ იწერება, მხოლოდ `assigned` მოვლენის `data.protocol_author`-ში.
- ⚠ სვეტის სახელი („protocol_creator“) და მოდელის კომენტარი („OQMI_CREATOR“) ამ შინაარსს არ შეესაბამება. დოკუმენტაციაში
  ეს აღინიშნება; სქემა არ იცვლება (T-042 §3).

### 8.2 მენეჯერი

ზუსტად ერთი `item_people` `kind=manager`, `user_id=manager_id`, `position=0`, `is_primary=true`, `source="desktop"`.

### 8.3 ამზომველები

1. ამზომველების სია = `performers` გადაცემული რიგით.
2. მთავარი (`is_primary`, `position=0`) = პირველი შემსრულებელი, რომლის `name_key` = `name_key(drawing_author)`;
   ის თავში გადაიტანება, დანარჩენი რიგი უცვლელია.
3. ასეთი არ არის → `drawing_author` ემატება მთავარად (PID-ის გარეშე), შემსრულებლები — მის შემდეგ.
4. `performers` ცარიელია → ერთადერთი ამზომველი = `drawing_author`.
5. ერთი ადამიანი ორჯერ არ ჩაიწერება (იგივე `user_id`, ან დაუკავშირებელზე იგივე `name_key`).
6. `MAX_SURVEYORS` (3) აქ **არ** მოქმედებს — ინახება ყველა (≤ 10 + ავტორი). ხელით ახლის დამატებისას ზღვარი
   უცვლელია (`workflow._apply_surveyors`).

### 8.4 მიბმა მომხმარებელთან (თითო შემსრულებელზე)

1. `personal_id` ≠ null და `users.personal_id` ზუსტად ემთხვევა, მომხმარებელი აქტიურია და აქვს `surveyor` ან
   `field_manager` როლი → `by_personal_id`;
2. სხვაგვარად — ზუსტად ერთი აქტიური `surveyor` / `field_manager` იმავე `name_key`-ით → `by_name`;
3. სხვაგვარად — `item_people.name` = `clean_name(name)`, `user_id = NULL` → `unlinked`.

`users.personal_id` **არასოდეს** ივსება ავტომატურად. ორი მომხმარებელი ერთი PID-ით → (1) არ მოქმედებს, გადადის (2)-ზე.
ხილვადობა — არსებული წესით (`scope`: ამზომველი ხედავს ოქმს, სადაც ის `item_people`-შია).

## 9. გაუქმება (ადმინი, საიტის UI)

- გვერდი: ადმინის „განაწილების run-ები“ → Desktop run → „წაშლა“; აკრეფილი დასტური `წაშლა #<id>` (T-035-ის ნიმუში).
- **შეუხებელია**, თუ run-ის ყველა ოქმზე: `state=pending`, `verdict IS NULL`, `draft_saved_at IS NULL`, `operator_id`
  უცვლელია, და `qc_events`-ში ამ run-ის `assigned`-ის გარდა მოვლენა არ არის (კომენტარი, `review_saved`, გადანაწილება,
  ფაილი, მეილი).
- შეუხებელი → ერთ ტრანზაქციაში იშლება: `qc_items` (CASCADE → `item_people`, `item_person_pids`), მათი `qc_events`;
  `distribution_runs` რჩება `summary.rolled_back_at`-ით, `dist_api_runs.rolled_back_at` ივსება; `audit_log`
  `desktop_distribution_rolled_back`. `cad_protocol_counts` რჩება (სხვა ოქმსაც შეიძლება ეკუთვნოდეს).
- შეხებული → უარი + ჩამონათვალი (`item_id`, `cadcode`, მიზეზი); ნაწილობრივი წაშლა **არა**.
- გაუქმების შემდეგ იგივე `run_key` → 409 `run_key_rolled_back`; Desktop ახალ `run_key`-ს ქმნის.

## 10. 🔐 პირადი ნომერი — ახალი წესი (D1, ცალკე შეთანხმებისთვის)

> **T-045 საბოლოო (2026-11-25, ლუკა + სალომე) — `pid-storage-v1.md`:** `item_person_pids.personal_id` — String(11) NOT NULL, index, **ღია ტექსტი** (ნორმალიზებული, 9–11 ციფრი); `QCP_DIST_STORE_PID=1` → ინახება, `0` → ახალი არ ინახება, არსებული რჩება. vault (HMAC / AES-GCM / 503 `pid_vault`) გაუქმებულია. „სად არ ჩანს“ — უცვლელი; PID-ით ძებნა არ არსებობს.

**ცვლილება:** 11-06-ის წესი „პირადი ნომერი არასოდეს“ ამ API-ში იცვლება ლუკას გადაწყვეტილებით (2026-11-25).

**დროშა `QCP_DIST_STORE_PID`** (ნაგულისხმევად `0`):
- `0` — `item_person_pids`-ში **არაფერი** იწერება; მიბმა პირადი ნომრით (§8.4 (1)) მაინც მუშაობს — ნომერი მხოლოდ მოთხოვნის
  დროს გამოიყენება და იკარგება;
- `1` — ინახება ქვემოთ მოცემული წესით. Production-ზე `1` ჩაირთვება მხოლოდ **სალომეს** დადასტურების შემდეგ.

ორივე რეჟიმში ქვემოთ „სად არ ჩანს“ ერთნაირად მოქმედებს.

| | წესი |
|---|---|
| რა ინახება | შემსრულებლის `personal_id` — მხოლოდ ახალ ცხრილში `item_person_pids` (`item_person_id` PK/FK → `item_people.id` ON DELETE CASCADE, `personal_id` String(11) NOT NULL, index, ღია ტექსტი — `pid-storage-v1.md`) |
| რისთვის | სეხნიების გარჩევა და მომავალი მიბმა. სხვა გამოყენება — ცალკე თანხმობით |
| სად **არ** ჩანს | HTML (ბარათი, სიები, ძებნა, ადმინის გვერდები), ნებისმიერი JSON პასუხი (ამ API-ს ჩათვლით), Excel / CSV ექსპორტი, ლოგი, `audit_log`, `qc_events.data`, `distribution_runs.source_info/summary`, `dist_api_runs.response`, 422-ის შეცდომა |
| მოთხოვნის სხეული | **არ ინახება**. ინახება მხოლოდ Idempotency-Key (SHA-256 მთელ სხეულზე — PID-ის აღდგენა მისგან შეუძლებელია) |
| ძებნა | საიტის ძებნა PID-ით **არ** ეძებს |
| ადმინი | თუ ოდესმე საჭიროა — მხოლოდ `mask_pid` (ბოლო 4), ცალკე ამოცანით |
| `users.personal_id` | მხოლოდ კითხვა (მიბმა); ავტომატური შევსება — არა |
| backfill | არა |
| წაშლა | ოქმის წაშლა / run-ის გაუქმება → CASCADE |
| ტესტი | გამოგონილი PID-ის სტრიქონი იძებნება ყველა გვერდზე, API-ს პასუხში, ექსპორტში, `audit_log`-ში, `qc_events`-ში, ლოგში — ვერ უნდა მოიძებნოს |

## 11. ახალი ცხრილები და მათი შექმნა (D3 — ვარიანტი A)

ახალი: `dist_api_tokens`, `dist_api_runs`, `item_person_pids`. არსებულ ცხრილებში სვეტი არ ემატება.

**დღევანდელი მექანიზმი (კოდი):** `app/main.py` start-ზე უშვებს
`Base.metadata.create_all(engine, tables=[... if t.name not in _MIGRATION_ONLY])` — ქმნის მხოლოდ **არარსებულ** ცხრილს
(ALTER-ს არა); წინ `db.verify_database()` ამოწმებს `QCP_DATABASE_EXPECT`-ს და არა-superuser-ს. `_MIGRATION_ONLY`-ის
ცხრილები ავტომატურად **არ** იქმნება.

**v1.1:** სამი ცხრილი → `_MIGRATION_ONLY` (`services/distribution_api.TABLES`). merge/deploy ბაზას არ ცვლის.

`scripts/migrate_dist_api.py` (წინა `migrate_*.py`-ის ნიმუშით):

| ბრძანება | რას აკეთებს |
|---|---|
| (არგუმენტის გარეშე) | მხოლოდ კითხვა: რომელი ცხრილი არსებობს, რამდენი Desktop run და ტოკენია |
| `--dry-run` | ბეჭდავს DDL-ს (`CREATE TABLE IF NOT EXISTS …` + ინდექსები) მოდელიდან; ბაზაში არაფერს წერს |
| `--apply` | ერთი ტრანზაქცია; lock-ის ლოდინი ≤ 5 წმ; იდემპოტენტური (მეორედ — შეცდომის გარეშე, ცვლილების გარეშე) |

- PostgreSQL — `perf_indexes.py`-ის კავშირის წესით; `QCP_DATABASE_EXPECT` / არა-superuser მოწმდება, როგორც
  `verify_database`-ში. URL და პაროლი არ იბეჭდება.
- SQLite (ლოკალური / დემო) — `QCP_DATA_DIR`-ის `platform.db` (აგენტის რეჟიმში მხოლოდ დემო, `config._agent_safe`).
- **დროშა ჩართულია, ცხრილი არ არის** → სამივე endpoint 503; სერვერი ჩვეულებრივად ირთვება და მუშაობს.
- **უკან დაბრუნება:** `DROP TABLE item_person_pids, dist_api_runs, dist_api_tokens` — დასაშვებია **მხოლოდ** მანამ, სანამ
  არცერთი Desktop run არ არსებობს (`dist_api_runs` ცარიელია). სკრიპტი ამას არ აკეთებს; ბრძანება — PR-ის აღწერაში.

## 12. ღია საკითხები

### გადაწყვეტილებები — §0 (D1–D5)

D4-ის რისკები (Hosted `/distribution` უცვლელია; დაცვა — T-043):
- **დუბლიკატი კოდით:** Desktop კოდით ამოწმებს, Hosted კი ოქმის ნომრით და `(protocol_number, cadcode)`-ით
  (`services/distribution/service.py`). Desktop-ის ჩაწერილი კოდი Hosted-მა შეიძლება მეორე ოქმით ხელახლა ჩაწეროს და პირიქით;
- **T-035 (Excel-ის იმპორტი, `/distribution/import`):** იგივე რისკი — ის კოდით არ ამოწმებს Desktop-ის ჩაწერილ ოქმებს
  და პირიქით; რჩება სარეზერვოდ, უცვლელად. ფარავს T-043;
- **ორმაგი კვოტა:** ოპერატორი რამდენიმე წყაროდან იღებს;
- **სხვადასხვა წესი:** Hosted-ის `source.py` სისტემური სერვისის ოქმს უშვებს, Desktop — არა;
- **ერთდროულობა:** advisory lock მხოლოდ ამ API-ს იცავს.

**T-043 (2026-11-25, `backend/T-043-distribution-guard`):** დუბლიკატისა და ერთდროულობის რისკი დახურულია — ოთხივე გზა
(ეს API, Hosted, T-035, სპორადული) კოდს ერთი წესით ამოწმებს (`app/services/cad_guard.py`: ნებისმიერი არსებული ჩანაწერი
ამ კოდით, ნებისმიერი kind / state → ახალი არ იქმნება) და ერთ საერთო საკეტს იღებს (key 420042 / BEGIN IMMEDIATE).
ამ API-ს კონტრაქტი არ იცვლება. „ორმაგი კვოტა“ და „სხვადასხვა წესი“ — ორგანიზაციული საკითხია, კოდი მათ არ ცვლის.

### ტექნიკური — პასუხები (კოორდინატორი, 2026-11-25)

| # | საკითხი | პასუხი |
|---|---|---|
| 6 | Pre-QC-ზე განაწილების ტოკენი | Pre-QC **არ** იცვლება → 401 (§3.2) |
| 7 | `dist_api_runs` ცალკე ცხრილი | ✅ |
| 8 | seed ≤ 2³¹−1 | Desktop-ის seed ყოველთვის 1 … 2 000 000 000; `maximum` რჩება, modulo არ არის |
| 9 | ერთი ოქმის ნომერი რამდენიმე კოდზე | ნორმალურია (REGFIELDALL-ში ~16 ასეთი ოქმი) |
| 10 | `checked` და `archived` | `archived` არ ითვლება |
| 11 | „შეხებულის“ მკაცრი განმარტება (§9) | ✅ რჩება |
| 12 | 5000 ოქმი ≤ 30 წმ | ✅ Desktop თითო დადასტურებაზე ერთ run-ს აგზავნის, ≤ 5000 (მეტზე თავად უარს ამბობს) |

## 13. ლოკალური ტესტი (Desktop-ის ერთობლივი ტესტი)

მხოლოდ სინთეტიკური მონაცემი, `127.0.0.1`. Production ბაზა / ტოკენი არ გამოიყენება. PowerShell, რეპოს ძირიდან
(`$py` = `.venv\Scripts\python.exe` ან `$env:QCP_PY`):

⚠ ყველა ნაბიჯი — **ერთსა და იმავე** PowerShell ფანჯარაში (`$env:` ცვლადი მხოლოდ ამ ფანჯარაში მოქმედებს). დემო
საქაღალდე — **აბსოლუტური** გზა და **ახალი, ცარიელი** ქვესაქაღალდე: ასე build_demo_db, migrate, dist_token და run_local
ერთსა და იმავე `platform.db`-ს იყენებენ, worktree-შიც (T-043, 2026-11-25). არსებული დემო ბაზა არ გადაიწერება:
build_demo_db მას `--force`-ის გარეშე არ ეხება და `--force`-ითაც მხოლოდ დემოდ მონიშნულს გადაწერს.

```powershell
$py = ".venv\Scripts\python.exe"
$demo = Join-Path (Split-Path (Get-Location) -Parent) "qc-demo-data\t042-desktop"   # აბსოლუტური, git-ის გარეთ
$env:QCP_DATA_DIR = $demo
"დემო საქაღალდე: $demo"

# 1. დემო ბაზა (ნულიდან) — იგივე საქაღალდე პირდაპირ (--out); უკვე არსებობს → უარი (გადაწერა — მხოლოდ --force)
& $py scripts\build_demo_db.py --out $demo

# 2. migration — ჯერ ნახვა, მერე შექმნა (SQLite, იგივე QCP_DATA_DIR)
& $py scripts\migrate_dist_api.py --dry-run
& $py scripts\migrate_dist_api.py --apply

# 3. დემო მონაწილეები — ყველა აქტიური დემო ოპერატორი და საველე მენეჯერი (მხოლოდ დემო ბაზაზე; სხვაზე უარს ამბობს)
& $py scripts\dist_token.py --demo-participants

# 4. ტოკენი დემო ადმინზე: ჯერ ელფოსტა, მერე ტოკენი (secret იბეჭდება ერთხელ — Desktop-ის კონფიგში ჩასვით)
& $py scripts\dist_token.py --users                       # აქტიური admin / qc_manager: id, სახელი, ელფოსტა
& $py scripts\dist_token.py --issue luka-test --user <ელფოსტა-სიიდან>

# 5. სერვერი (--reload-ის გარეშე)
$env:QCP_DIST_API = "1"; $env:QCP_DIST_STORE_PID = "1"
& $py scripts\run_local.py --no-browser                   # http://127.0.0.1:8200 (ან $env:QCP_PORT)
```

შემოწმება (სხვა ფანჯრიდან):

```powershell
$h = @{ Authorization = "Bearer <secret>" }
Invoke-RestMethod http://127.0.0.1:8200/api/v1/distribution/context -Headers $h
```

- Desktop-ის `decided_by` = მე-4 ნაბიჯის ელფოსტა (§3.3).
- თავიდან დაწყება: `& $py scripts\build_demo_db.py --out $demo --force` (მხოლოდ დემოდ მონიშნულ ბაზას გადაწერს) →
  ნაბიჯები 2–4 თავიდან (ძველი ტოკენი აღარ მუშაობს).
- `build_demo_db.py` `--out`-ის გარეშეც `QCP_DATA_DIR`-ს იყენებს, თუ ის დაყენებულია (T-043).
- `QCP_DIST_STORE_PID=0`-ით გაშვება — იგივე, მე-5 ნაბიჯში `"0"`.
- Desktop-ის PUT (v1.2): სხეული — `json.dumps(body, ensure_ascii=False).encode("utf-8")`, `Content-Type:
  application/json`, ზომა ≤ 25 165 824 ბაიტი (§7.7); Idempotency-Key — §7.2 (უცვლელი). `role` — §7.3.1-ის კოდი.
- ერთდროულად მხოლოდ ერთი PUT: მეორე → 503 + `Retry-After` (იგივე run_key-ით გამეორება).
- `run_local.py` ერთ worker-ს უშვებს (§7.7).
- მაგალითი v1.2-ით: `docs/api/distribution-v1/run.request.v1_2.json` (+ მისი ჰეში `run.request.v1_2.idempotency-key.txt`).
  `run.request.json` + `run.request.idempotency-key.txt` — **ჰეშის უცვლელი fixture** (v1.1-ის `role`-ით; v1.2 schema-ს
  ვეღარ გადის, მაგრამ ალგორითმის შესამოწმებლად რჩება).
- ტოკენის გაუქმება: `dist_token.py --list` → `dist_token.py --revoke <id>`.

---

## ცვლილებები v1 → v1.1 (2026-11-25)

1. §0 — D1–D5 გადაწყვეტილებები (ლუკა).
2. §1, §10 — დროშა `QCP_DIST_STORE_PID` (ნაგულისხმევად `0`); §1, §11 — დროშა ჩართული, ცხრილი არ არის → 503.
3. §3.1 — ერთ მომხმარებელს რამდენიმე ტოკენი; `dist_token.py --list` / `--users` / `--demo-participants`.
4. §3.2 — Pre-QC არ იცვლება: განაწილების ტოკენი Pre-QC-ზე → 401.
5. §5 — დრო: `qc_notes.TBILISI` (UTC+4), არა `zoneinfo`.
6. §6, §7.5 — კოდის შედარება ჰარეების გარეშე; პასუხში შენახული კოდი.
7. §7.3 — `params.operators` ინფორმაციისთვის; §7.5 (12) — `audit_log.operators` სერვერი ითვლის.
8. §8.1 — `protocol_creator_id` = მთავარი ამზომველის მომხმარებელი (ცალკე სახელით ძებნა აღარ არის).
9. §11 — ვარიანტი A: `_MIGRATION_ONLY` + `scripts/migrate_dist_api.py` (`--dry-run` / `--apply`), უკან დაბრუნება.
10. §12 — პასუხები; §13 — ლოკალური ტესტი (ახალი).
11. (იმპლემენტაციისას, კოორდინატორის დაზუსტებით) §6 — whitespace-ის ზუსტი სიმრავლე Python / SQL-ში; §1 — 415 მხოლოდ
    POST / PUT-ზე, `GET /context` Content-Type-ის გარეშე; §12 D4 — T-035-ის რისკი.

## ცვლილებები v1.1 → v1.2 (2026-11-25, P1-02)

1. §7.3 / §7.3.1 — `performers[].role` → მოკლე კოდი `^[a-z][a-z0-9_]{0,31}$`; მნიშვნელობების სია — შესათანხმებელი
   Desktop-თან. `performers` ≤ 10 და სახელი ≤ 200 — უცვლელი.
2. §2, §7.6, §7.7 — run-ის სხეული ≤ 24 MiB (25 165 824 ბაიტი) — 5000-ოქმიანი ლიმიტისგან დამოუკიდებლად; schema-ით
   ვალიდურიც შეიძლება იყოს 413. `lookup` — უცვლელი (1 MiB).
3. §7.7 — UTF-8 (`ensure_ascii=False`); ბაიტების წინასწარი შემოწმება Desktop-ზე; ავტომატური დაყოფა / 413-ის გამეორება —
   არა; 503 + `Retry-After` → იგივე run_key / Idempotency-Key.
4. §7.7 — სერვერი: `Content-Length`-ის ადრეული 413, ნაკადის ლიმიტი, ერთი აქტიური run (503) — სხეულის წაკითხვამდე.
5. §7.7 — მხოლოდ ერთი worker (deployment-ის მოთხოვნა).
6. §7.2 — Idempotency-Key-ის ალგორითმი უცვლელი; §13 — განახლდა; ახალი მაგალითი `run.request.v1_2.json`.
7. (Desktop-თან შეთანხმების შემდეგ) §7.3.1 — `role`: `enum: ["field_executor"]`, სხვა კოდი → 422; §7.7 — worker-ების
   მდგომარეობა გაშვების ლოგში ყოველთვის (`QCP_DIST_API=1`), დაუდასტურებელი რაოდენობის გარეშე.
8. (T-043, 2026-11-25) §13 — ერთი აბსოლუტური დემო საქაღალდე ოთხივე ბრძანებისთვის (`--out $demo`, ერთ ფანჯარაში);
   `build_demo_db.py` `--out`-ის გარეშე `QCP_DATA_DIR`-ს იყენებს. API-ს კონტრაქტი არ იცვლება.

## ცვლილებები v1.2 → v1.3 (2026-11-25, T-044 / T-045 — კონტრაქტი)

1. აუზი (`PUT /pool/{upload_key}`, lookup-ის `state = "pool"`, ძრავა, ადმინის ინტერფეისი) — `distribution-pool-v1.3.md`;
   schema / fixtures — `distribution-v1/pool.*`, `lookup.response.pool.json`, `error.503-pid-vault.json`.
2. §10 — PID-ის შენახვა T-045-ით (`pid-vault-v1.md`): HMAC + AES-256-GCM, fail-closed (503 `pid_vault`).
3. v1.2-ის `/runs` და Desktop v1.2-ის თავსებადობა — უცვლელი.
