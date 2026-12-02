# მონაცემთა ლექსიკონი — QC პლატფორმა

> გენერირებულია `scripts/db_dictionary.py`-ით `app/models.py`-დან (ხელით არ რედაქტირდება — შეცვალეთ მოდელის
> კომენტარი და გაუშვით სკრიპტი). ზუსტი ტიპები, შეზღუდვები და ინდექსები (perf ინდექსების ჩათვლით) — Production-ის
> კატალოგში (`information_schema`, `pg_catalog`; IT — `it_readonly` მომხმარებლით). ბაზა: PostgreSQL 16, schema `public`.
> დრო (`timestamp`) — ზონის გარეშე, აპლიკაცია წერს სერვერის საათით (Render — UTC). JSON სვეტები — PostgreSQL `json`.

**ნიშნები:** 🔐 PII — პირადი მონაცემი (პირადი ნომერი, სახელი, ელფოსტა, ტელეფონი); ⚠ შესაძლო PII — თავისუფალი ტექსტი / JSON, სადაც პირადი მონაცემი შეიძლება ეწეროს; 🔑 საიდუმლო — ტოკენი / ჰეში (გადატანა არ სჭირდება ან ხელახლა გაიცემა); ქონების იდენტიფიკატორი — საკადასტრო კოდი / ოქმის ნომერი.

ცხრილები: **58**.

## სარჩევი

- [attachments](#attachments)
- [audit_log](#audit-log)
- [cad_protocol_counts](#cad-protocol-counts)
- [decision_change_requests](#decision-change-requests)
- [defect_codes](#defect-codes)
- [dist_api_runs](#dist-api-runs)
- [dist_api_tokens](#dist-api-tokens)
- [dist_operator_state](#dist-operator-state)
- [dist_pool_items](#dist-pool-items)
- [dist_pool_missions](#dist-pool-missions)
- [dist_pool_pids](#dist-pool-pids)
- [dist_pool_restore_grants](#dist-pool-restore-grants)
- [dist_pool_rules](#dist-pool-rules)
- [dist_pool_uploads](#dist-pool-uploads)
- [distribution_backlog](#distribution-backlog)
- [distribution_presets](#distribution-presets)
- [distribution_runs](#distribution-runs)
- [emails](#emails)
- [feedback_note_context](#feedback-note-context)
- [feedback_notes](#feedback-notes)
- [form_tokens](#form-tokens)
- [import_runs](#import-runs)
- [item_archive](#item-archive)
- [item_delete_requests](#item-delete-requests)
- [item_people](#item-people)
- [item_person_pids](#item-person-pids)
- [manager_deputies](#manager-deputies)
- [manager_overrides](#manager-overrides)
- [missions](#missions)
- [operator_block_order](#operator-block-order)
- [person_aliases](#person-aliases)
- [preqc_api_tokens](#preqc-api-tokens)
- [preqc_checks](#preqc-checks)
- [preqc_f2_notes](#preqc-f2-notes)
- [preqc_findings](#preqc-findings)
- [preqc_maps](#preqc-maps)
- [preqc_name_mappings](#preqc-name-mappings)
- [preqc_surveyor_links](#preqc-surveyor-links)
- [preqc_surveyor_names](#preqc-surveyor-names)
- [preqc_surveyor_refs](#preqc-surveyor-refs)
- [preqc_token_owners](#preqc-token-owners)
- [preqc_validations](#preqc-validations)
- [presence](#presence)
- [qc_events](#qc-events)
- [qc_item_codes](#qc-item-codes)
- [qc_items](#qc-items)
- [qc_reviews](#qc-reviews)
- [report_adjustments](#report-adjustments)
- [sessions](#sessions)
- [settings](#settings)
- [source_protocol_numbers](#source-protocol-numbers)
- [source_protocol_sets](#source-protocol-sets)
- [sporadic_imports](#sporadic-imports)
- [team_members](#team-members)
- [teams](#teams)
- [user_roles](#user-roles)
- [users](#users)
- [verdict_requests](#verdict-requests)

## attachments

ოქმზე მიმაგრებული ფაილები (ფაილი დისკზე, აქ — მეტამონაცემი).

**PK:** `id` · **FK:** `event_id` → `qc_events.id`; `item_id` → `qc_items.id`; `uploaded_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `event_id` | integer | კი | მიმართვა → `qc_events.id` |  |
| `uploaded_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `filename` | varchar(255) | არა | ფაილის სახელი |  |
| `stored_name` | varchar(255) | არა | დისკზე შენახული ფაილის სახელი | 🔐 PII — სახელი |
| `content_type` | varchar(100) | არა |  |  |
| `size` | integer | არა | ზომა (ბაიტი) |  |

## audit_log

აუდიტის ჟურნალი — ადმინისტრაციული და მგრძნობიარე მოქმედებები (ვინ / რა / როდის).

**PK:** `id` · **FK:** `actor_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `actor_id` | integer | კი | მიმართვა → `users.id` |  |
| `action` | varchar(64) | არა |  |  |
| `entity` | varchar(64) | კი |  |  |
| `entity_id` | integer | კი |  |  |
| `detail` | JSON | კი |  | ⚠ შესაძლო PII — JSON |
| `ip` | varchar(64) | კი | IP მისამართი |  |

## cad_protocol_counts

რამდენი ოქმია შედგენილი საკადასტრო კოდზე — განაწილებისას, წყაროდან (ბარათზე „ოქმების რაოდენობა“).

**PK:** `cadcode`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `cadcode` | varchar(64) | არა | საკადასტრო კოდი | ქონების იდენტიფიკატორი |
| `count` | integer | არა |  |  |
| `updated_at` | timestamp | არა | ბოლო ცვლილების დრო |  |

## decision_change_requests

QC გადაწყვეტილების („გასწორდა — დადასტურება“ / „არ არის გასწორებული — დაბრუნება“) შეცვლა (2026-11-17, სალომე): QC ოპერატორის მოთხოვნა → QC მენეჯერის / ადმინის განხილვა, ან QC მენეჯრის პირდაპირი შეცვლა საკუთარ გადაწყვეტილებაზე (direct). მოთხოვნის განხილვამდე ძველი გადაწყვეტილება ძალაშია. ჩანაწერი არ იშლება (სრული ისტორია) — services/decision_change.

**PK:** `id` · **FK:** `decided_by_id` → `users.id`; `decision_event_id` → `qc_events.id`; `item_id` → `qc_items.id`; `requested_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `decision_event_id` | integer | არა | შესაცვლელი (ბოლო) გადაწყვეტილება |  |
| `from_decision` | varchar(16) | არა | confirm \| return |  |
| `to_decision` | varchar(16) | არა |  |  |
| `requested_by_id` | integer | არა | მიმართვა → `users.id` |  |
| `requested_by_role` | varchar(32) | არა |  |  |
| `requested_at` | timestamp | არა | დრო |  |
| `reason` | text | არა | მიზეზი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `data` | JSON | კი | manager_required და სხვ. | ⚠ შესაძლო PII — JSON |
| `direct` | boolean | არა |  |  |
| `status` | varchar(16) | არა | pending \| approved \| rejected \| void |  |
| `decided_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `decided_by_role` | varchar(32) | კი |  |  |
| `decided_at` | timestamp | კი | დრო |  |
| `decision_comment` | text | კი | გადაწყვეტილების კომენტარი | ⚠ შესაძლო PII — თავისუფალი ტექსტი |

## defect_codes

ხარვეზის კოდების კატალოგი (ჯგუფი, სიმძიმე, დასახელება).

**PK:** `code`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `code` | varchar(16) | არა | კოდი |  |
| `name` | varchar(400) | არა | დასახელება ან სახელი | 🔐 PII — სახელი |
| `group` | varchar(120) | არა |  |  |
| `severity` | varchar(16) | არა | Critical \| Major \| pending |  |
| `page` | integer | კი |  |  |
| `description` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `active` | boolean | არა | აქტიურია (0 / 1) |  |
| `sort` | integer | არა | დალაგების რიგი |  |

## dist_api_runs

Desktop-ის ერთი run (Idempotency). 🔐 მოთხოვნის სხეული არ ინახება — მხოლოდ მისი SHA-256 და 201-ის პასუხი (PID-ის გარეშე).

**PK:** `run_key` · **FK:** `distribution_run_id` → `distribution_runs.id`; `token_id` → `dist_api_tokens.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `run_key` | varchar(36) | არა |  |  |
| `idempotency_key` | varchar(64) | არა | განმეორებითი მოთხოვნის დაცვის გასაღები |  |
| `distribution_run_id` | integer | კი | მიმართვა → `distribution_runs.id` |  |
| `token_id` | integer | კი | მიმართვა → `dist_api_tokens.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `response` | JSON | კი |  |  |
| `rolled_back_at` | timestamp | კი | დრო |  |

## dist_api_tokens

მანქანური ტოკენი, მიბმული ერთ მომხმარებელზე (admin / qc_manager). ნედლი secret არ ინახება — მხოლოდ SHA-256.

**PK:** `id` · **FK:** `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `label` | varchar(64) | არა | წარწერა |  |
| `digest` | varchar(64) | არა | შიგთავსის ჰეში |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `revoked` | boolean | არა | გაუქმებულია (0 / 1) |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## dist_operator_state

განაწილების აუზი: ოპერატორის მიმდინარე მდგომარეობა.

**PK:** `operator_id` · **FK:** `operator_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `operator_id` | integer | არა | მიმართვა → `users.id` |  |
| `singles_credit` | integer | არა |  |  |
| `last_refill_at` | timestamp | კი | დრო |  |
| `last_refill_try_at` | timestamp | კი | დრო |  |

## dist_pool_items

აუზის ჩანაწერი. status: open / assigned / removed. `cad_key` — partial UNIQUE (status != 'removed').

**PK:** `id` · **FK:** `assigned_to_id` → `users.id`; `manager_id` → `users.id`; `qc_item_id` → `qc_items.id`; `upload_id` → `dist_pool_uploads.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `upload_id` | integer | არა | მიმართვა → `dist_pool_uploads.id` |  |
| `cadcode` | varchar(64) | არა | საკადასტრო კოდი | ქონების იდენტიფიკატორი |
| `cad_key` | varchar(64) | არა | საკადასტრო კოდის ნორმალიზებული გასაღები |  |
| `protocol_number` | varchar(32) | არა | ოქმის ნომერი | ქონების იდენტიფიკატორი |
| `block_key` | varchar(64) | არა | ბლოკი — საკადასტრო კოდი ბოლო სეგმენტის გარეშე |  |
| `zone` | varchar(8) | კი | ზონა (კოდის სეგმენტი) |  |
| `sector` | varchar(16) | კი | სექტორი (კოდის სეგმენტი) |  |
| `drawing_date` | timestamp | კი |  |  |
| `manager_id` | integer | კი | მიმართვა → `users.id` |  |
| `record` | JSON | კი | 🔐 PID-ის გარეშე |  |
| `status` | varchar(16) | არა | სტატუსი (ცხრილის კონტექსტში) |  |
| `removed_reason` | varchar(32) | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `qc_item_id` | integer | კი | მიმართვა → `qc_items.id` |  |
| `assigned_to_id` | integer | კი | მიმართვა → `users.id` |  |
| `assigned_at` | timestamp | კი | დრო |  |
| `returned_count` | integer | არა |  |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## dist_pool_missions

განაწილების აუზი: მისიების შეზღუდვები.

**PK:** `id` · **FK:** `created_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `name` | varchar(120) | არა | დასახელება ან სახელი | 🔐 PII — სახელი |
| `date_from` | date | არა |  |  |
| `date_to` | date | არა |  |  |
| `coverage_pct` | integer | არა |  |  |
| `active` | boolean | არა | აქტიურია (0 / 1) |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `updated_at` | timestamp | არა | ბოლო ცვლილების დრო |  |

## dist_pool_pids

🔐 T-045 (საბოლოო) — აუზის შემსრულებლის PID, ღია ტექსტი; position = record.performers[].position.

**PK:** `pool_item_id`, `position` · **FK:** `pool_item_id` → `dist_pool_items.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `pool_item_id` | integer | არა | მიმართვა → `dist_pool_items.id` |  |
| `position` | integer | არა | რიგითობა |  |
| `personal_id` | varchar(11) | არა | პირადი ნომერი | 🔐 PII — პირადი ნომერი |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## dist_pool_restore_grants

T-053 P2 — ადმინის ერთჯერადი აღდგენის ავტორიზაცია: ზუსტი ამოღებული ჩანაწერები (item_ids), უფლებამოსილი Desktop ტოკენი (გამგზავნი), ვადა. ტექსტური კოდი არ ინახება — მხოლოდ sha256; გამოიყენება ერთხელ, მხოლოდ წარმატებულ ტრანზაქციაში (used_at + used_upload_key). განმეორებითი ამოღება / გაუქმება → revoked_at. 🔐 PID / სახელები აქ არ ინახება. migration: scripts/migrate_t053_restore_grants.py (additive).

**PK:** `id` · **FK:** `created_by_id` → `users.id`; `token_id` → `dist_api_tokens.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `code_hash` | varchar(64) | არა |  | 🔑 საიდუმლო |
| `token_id` | integer | არა | მიმართვა → `dist_api_tokens.id` |  |
| `item_ids` | JSON | არა |  |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `expires_at` | timestamp | არა | დრო |  |
| `used_at` | timestamp | კი | დრო |  |
| `used_upload_key` | varchar(36) | კი |  |  |
| `revoked_at` | timestamp | კი | დრო |  |

## dist_pool_rules

განაწილების აუზი: წესები.

**PK:** `id` · **FK:** `created_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `kind` | varchar(16) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `value` | varchar(32) | არა | მნიშვნელობა |  |
| `level` | varchar(16) | არა |  |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## dist_pool_uploads

განაწილების აუზი: ატვირთული ფაილები.

**PK:** `id` · **FK:** `created_by_id` → `users.id`; `distribution_run_id` → `distribution_runs.id`; `token_id` → `dist_api_tokens.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `upload_key` | varchar(36) | არა |  |  |
| `idempotency_key` | varchar(64) | არა | განმეორებითი მოთხოვნის დაცვის გასაღები |  |
| `token_id` | integer | კი | მიმართვა → `dist_api_tokens.id` |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `distribution_run_id` | integer | კი | მიმართვა → `distribution_runs.id` |  |
| `ranges` | JSON | კი |  |  |
| `snapshot` | varchar(200) | კი | მდგომარეობის ასლი (JSON) |  |
| `item_count` | integer | არა | ოქმების რაოდენობა |  |
| `response` | JSON | კი | 🔐 PID-ის გარეშე |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `rolled_back_at` | timestamp | კი | დრო |  |

## distribution_backlog

შერჩეული, მაგრამ ოპერატორების რაოდენობაში ვერ ჩატეული — შემდეგ განაწილებაზე პირველი შედის.

**PK:** `id` · **FK:** `run_id` → `distribution_runs.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `protocol_number` | varchar(32) | არა | ოქმის ნომერი | ქონების იდენტიფიკატორი |
| `cadcode` | varchar(64) | არა | საკადასტრო კოდი | ქონების იდენტიფიკატორი |
| `block_key` | varchar(64) | კი | ბლოკი — საკადასტრო კოდი ბოლო სეგმენტის გარეშე |  |
| `record` | JSON | არა |  |  |
| `run_id` | integer | კი | მიმართვა → `distribution_runs.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `status` | varchar(16) | არა | open \| assigned \| excluded (T-033) |  |

## distribution_presets

შენახული წესი: „შემდეგ დღეებში ეს დიაპაზონი ამ ოპერატორებზე, ამ რაოდენობით".

**PK:** `id` · **FK:** `created_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `name` | varchar(200) | არა | დასახელება ან სახელი | 🔐 PII — სახელი |
| `params` | JSON | არა | პარამეტრები (JSON) |  |
| `valid_from` | date | კი | მოქმედების დასაწყისი |  |
| `valid_to` | date | კი | მოქმედების დასასრული (NULL — მიმდინარე) |  |
| `active` | boolean | არა | აქტიურია (0 / 1) |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## distribution_runs

ოქმების განაწილების გაშვებები (ვინ / როდის / რამდენი).

**PK:** `id` · **FK:** `created_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `params` | JSON | არა | პარამეტრები (JSON) |  |
| `seed` | integer | არა |  |  |
| `source_info` | JSON | კი |  |  |
| `summary` | JSON | კი | შეჯამება (JSON / ტექსტი) |  |
| `item_count` | integer | არა | ოქმების რაოდენობა |  |

## emails

გასაგზავნი/გაგზავნილი მეილი. SMTP-ის გარეშე რჩება „preview" სტატუსით (ნახვა ადმინში).

**PK:** `id` · **FK:** `created_by_id` → `users.id`; `item_id` → `qc_items.id`; `to_user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `to_user_id` | integer | კი | მიმართვა → `users.id` |  |
| `to_email` | varchar(320) | კი | ადრესატის ელფოსტა | 🔐 PII — ელფოსტა |
| `cc` | JSON | კი |  |  |
| `subject` | varchar(300) | არა | წერილის თემა | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `html` | text | არა |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `text` | text | არა | ტექსტი | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `item_id` | integer | კი | მიმართვა → `qc_items.id` |  |
| `kind` | varchar(32) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `status` | varchar(16) | არა | preview \| sent \| failed \| no_address |  |
| `sent_at` | timestamp | კი | დრო |  |
| `error` | varchar(500) | კი |  |  |

## feedback_note_context

შენიშვნის კონტექსტი (ახალი ცხრილი; `feedback_notes`-ს არ ცვლის): განზრახვა, Pre-QC ვალიდაცია და მონიშნული წესები (finding `code`-ები). ვალიდაცია/წესები შენახვისას მოწმდება — მხოლოდ ავტორს ხელმისაწვდომი შედეგიდან.

**PK:** `note_id` · **FK:** `note_id` → `feedback_notes.id`; `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `note_id` | integer | არა | მიმართვა → `feedback_notes.id` | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `intent` | varchar(16) | კი |  |  |
| `validation_id` | varchar(45) | კი | მიმართვა → `preqc_validations.validation_id` |  |
| `rules` | JSON | კი |  |  |

## feedback_notes

მომხმარებლის შენიშვნა პლატფორმაზე. ოქმთან კავშირი სურვილისამებრაა (`item_id`) და ოქმს არ ცვლის. ავტორის ტექსტი არ იცვლება — მენეჯერი მხოლოდ სტატუსს ცვლის.

**PK:** `id` · **FK:** `author_id` → `users.id`; `item_id` → `qc_items.id`; `status_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `author_id` | integer | არა | მიმართვა → `users.id` |  |
| `author_role` | varchar(32) | არა |  |  |
| `section` | varchar(16) | არა | განყოფილება |  |
| `kind` | varchar(16) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `text` | text | არა | ტექსტი | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `item_id` | integer | კი | მიმართვა → `qc_items.id` |  |
| `status` | varchar(16) | არა | სტატუსი (ცხრილის კონტექსტში) |  |
| `status_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `status_at` | timestamp | კი | დრო |  |

## form_tokens

გამოყენებული `once` token. ჩაიწერება იმავე ტრანზაქციაში, რაც კომენტარი; მეორედ იგივე token → PRIMARY KEY-ის დარღვევა → კომენტარი და მეილი აღარ იქმნება (ორჯერ დაჭერა, განმეორებითი POST). ახალი ცხრილია — `create_all` არსებულ ბაზაშიც ქმნის. ძველი ჩანაწერები (> 1 დღე) შეიძლება წაიშალოს.

**PK:** `token` · **FK:** `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `token` | varchar(64) | არა | ტოკენი (საიდუმლო) | 🔑 საიდუმლო |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `used_at` | timestamp | არა | დრო |  |

## import_runs

იმპორტის გაშვებები (წყარო, შედეგი, რაოდენობები).

**PK:** `id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `kind` | varchar(32) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `source` | JSON | კი | წყარო (საიდან შეიქმნა: manual / import / …) |  |
| `report` | JSON | კი |  |  |
| `item_count` | integer | არა | ოქმების რაოდენობა |  |

## item_archive

არქივირების ჩანაწერი (ერთხელ იწერება): ვინ, როდის, რატომ; მოთხოვნა — თუ იყო. ოქმი თავად qc_items-შია (archived).

**PK:** `item_id` · **FK:** `archived_by_id` → `users.id`; `item_id` → `qc_items.id`; `request_id` → `item_delete_requests.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `archived_at` | timestamp | არა | დრო |  |
| `archived_by_id` | integer | არა | მიმართვა → `users.id` |  |
| `archived_by_role` | varchar(32) | არა |  |  |
| `reason` | text | არა | მიზეზი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `previous_state` | varchar(24) | არა |  |  |
| `request_id` | integer | კი | მიმართვა → `item_delete_requests.id` |  |

## item_delete_requests

QC ოპერატორის მოთხოვნა: გასავლელი ოქმის წაშლა (არქივირება) — QC მენეჯერის გადაწყვეტილებით (services/archive).

**PK:** `id` · **FK:** `decided_by_id` → `users.id`; `item_id` → `qc_items.id`; `requested_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `requested_by_id` | integer | არა | მიმართვა → `users.id` |  |
| `requested_at` | timestamp | არა | დრო |  |
| `reason` | text | არა | მიზეზი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `status` | varchar(16) | არა | pending \| approved \| rejected |  |
| `decided_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `decided_at` | timestamp | კი | დრო |  |
| `decision_reason` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |

## item_people

ოქმზე მიბმული ადამიანი: ამზომველი (ოქმის შემსრულებელი) ან მიკუთვნებული მენეჯერი.

**PK:** `id` · **FK:** `item_id` → `qc_items.id`; `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `user_id` | integer | კი | მიმართვა → `users.id` |  |
| `name` | varchar(200) | კი | ნედლი სახელი (თუ ვერ დაუკავშირდა) | 🔐 PII — სახელი |
| `kind` | varchar(16) | არა | surveyor \| manager |  |
| `position` | integer | არა | რიგითობა |  |
| `is_primary` | boolean | არა | ამზომველზე — ოქმის შემდგენი; მენეჯერზე — პასუხისმგებელი (მოქმედებს მხოლოდ ის) |  |
| `source` | varchar(16) | არა | წყარო (საიდან შეიქმნა: manual / import / …) |  |

## item_person_pids

🔐 შემსრულებლის პირადი ნომერი (მხოლოდ QCP_DIST_STORE_PID=1) — T-045 (საბოლოო): ღია ტექსტი, ნორმალიზებული (services/pid_store). მხოლოდ შიდა მიბმისთვის (D-7); არსად ჩანს: HTML, JSON, ექსპორტი, ლოგი, audit, events.

**PK:** `item_person_id` · **FK:** `item_person_id` → `item_people.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `item_person_id` | integer | არა | მიმართვა → `item_people.id` |  |
| `personal_id` | varchar(11) | არა | პირადი ნომერი | 🔐 PII — პირადი ნომერი |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## manager_deputies

მენეჯერის დროებითი მონაცვლე (2026-11-19) — scripts/migrate_deputies.py (main.create_all არ ქმნის). kind: field_manager (მონაცვლე — ამზომველი) | qc_manager (მონაცვლე — QC ოპერატორი). მოქმედებს მხოლოდ [starts_at, ends_at) პერიოდში და revoked_at-მდე; ყოველ მოთხოვნაზე მოწმდება (services/deputies). არ იშლება.

**PK:** `id` · **FK:** `created_by_id` → `users.id`; `deputy_id` → `users.id`; `principal_id` → `users.id`; `revoked_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `kind` | varchar(16) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `principal_id` | integer | არა | ვის ანაცვლებს |  |
| `deputy_id` | integer | არა | მონაცვლე |  |
| `starts_at` | timestamp | არა | დრო |  |
| `ends_at` | timestamp | არა | დრო |  |
| `created_by_id` | integer | არა | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `revoked_at` | timestamp | კი | დრო |  |
| `revoked_by_id` | integer | კი | მიმართვა → `users.id` |  |

## manager_overrides

QC მენეჯერმა ხელით მიუწერა მენეჯერი ამზომველს, რომელიც FIELD_GROUP_272-ში აღარ არის.

**PK:** `id` · **FK:** `manager_id` → `users.id`; `set_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `person_key` | varchar(200) | არა |  |  |
| `person_name` | varchar(200) | არა |  | 🔐 PII — სახელი |
| `manager_id` | integer | არა | მიმართვა → `users.id` |  |
| `set_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `set_at` | timestamp | არა | დრო |  |
| `note` | varchar(300) | კი | შენიშვნა (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |

## missions

მისიების (სამუშაო მიმართულებების) ცნობარი.

**PK:** `n`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `n` | integer | არა |  |  |
| `start` | date | არა |  |  |
| `end` | date | არა |  |  |

## operator_block_order

QC ოპერატორის „გასავლელის“ ბლოკების გაყინული რიგი (2026-11-20) — services/block_order; scripts/migrate_operator_block_order.py (main.create_all არ ქმნის). ბლოკი ერთხელ ემატება, rank აღარ იცვლება, არ იშლება.

**PK:** `id` · **FK:** `operator_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `operator_id` | integer | არა | მიმართვა → `users.id` |  |
| `block_key` | varchar(64) | არა | საკადასტრო კოდი ბოლო სეგმენტის გარეშე |  |
| `rank` | integer | არა | 1 — პირველი |  |
| `initial_count` | integer | არა | გასავლელი რაოდენობა დამატებისას (ცნობა) |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## person_aliases

სახელის ვარიანტი → მომხმარებელი (ძველი ცხრილის ნედლი ჩანაწერებისთვის).

**PK:** `id` · **FK:** `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `alias_key` | varchar(200) | არა |  |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `source` | varchar(32) | არა | წყარო (საიდან შეიქმნა: manual / import / …) |  |

## preqc_api_tokens

Write-only machine credentials; raw bearer secrets are never stored.

**PK:** `id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `label` | varchar(64) | არა | წარწერა |  |
| `digest` | varchar(64) | არა | შიგთავსის ჰეში |  |
| `revoked` | boolean | არა | გაუქმებულია (0 / 1) |  |

## preqc_checks

Pre-QC შემოწმება (ავტომატური წინასწარი შემოწმება ოქმზე).

**PK:** `id` · **FK:** `field_manager_id` → `users.id`; `item_id` → `qc_items.id`; `surveyor_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `protocol_number` | varchar(32) | არა | ოქმის ნომერი | ქონების იდენტიფიკატორი |
| `cadcode` | varchar(64) | კი | საკადასტრო კოდი | ქონების იდენტიფიკატორი |
| `item_id` | integer | კი | მიმართვა → `qc_items.id` |  |
| `surveyor_id` | integer | კი | მიმართვა → `users.id` |  |
| `field_manager_id` | integer | კი | მიმართვა → `users.id` |  |
| `zone` | varchar(8) | კი | ზონა (კოდის სეგმენტი) |  |
| `mission_n` | integer | კი |  |  |
| `protocol_date` | date | კი |  |  |
| `checked_on` | date | კი |  |  |
| `score` | integer | არა | ქულა |  |
| `status` | varchar(16) | არა | pass \| warn \| review \| fail |  |
| `is_demo` | boolean | არა | დემო / სინთეტიკური ჩანაწერი (0 / 1) |  |

## preqc_f2_notes

🔐 F2 შენიშვნის სრული ტექსტი (`preqc.pilot.f2.v1`) — ერთი ვალიდაციისთვის ერთი, append-only. `text_json` — ტექსტის JSON-სტრიქონი ASCII-ით (`json.dumps(text, ensure_ascii=True)`): ყოველთვის უდანაკარგოდ ბრუნდება `json.loads`-ით, NUL-ისა და წყვილის გარეშე surrogate-ის ჩათვლით (PostgreSQL-ის `text` მათ პირდაპირ ვერ ინახავს). ტექსტი პირად მონაცემს შეიცავს: მხოლოდ Admin ხედავს, ყოველი ნახვა აუდიტში იწერება.

**PK:** `validation_id` · **FK:** `token_id` → `preqc_api_tokens.id`; `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა | მიმართვა → `preqc_validations.validation_id` |  |
| `token_id` | integer | არა | მიმართვა → `preqc_api_tokens.id` |  |
| `state` | varchar(16) | არა | მდგომარეობა |  |
| `text_json` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `char_count` | integer | არა |  |  |
| `nul_count` | integer | არა |  |  |
| `surrogate_count` | integer | არა |  |  |
| `text_sha256` | varchar(64) | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `received_at` | timestamp | არა | UTC |  |

## preqc_findings

Pre-QC შემოწმების ცალკეული მიგნებები.

**PK:** `id` · **FK:** `check_id` → `preqc_checks.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `check_id` | integer | არა | მიმართვა → `preqc_checks.id` |  |
| `code` | varchar(32) | არა | კოდი |  |
| `official_code` | varchar(16) | კი |  |  |
| `severity` | varchar(16) | არა | fail \| warn \| unknown |  |
| `title` | varchar(300) | არა | სათაური |  |
| `message` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `recommendation` | text | კი |  |  |

## preqc_maps

Pre-QC რუკის snapshot (`preqc.pilot.map.v1`) — ერთი ვალიდაციისთვის ერთი, append-only. პირველი ჩანაწერი არასოდეს იცვლება (სხვა შიგთავსი → 409). ახალი ცხრილია — `create_all` ქმნის.

**PK:** `validation_id` · **FK:** `token_id` → `preqc_api_tokens.id`; `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა | მიმართვა → `preqc_validations.validation_id` |  |
| `token_id` | integer | არა | მიმართვა → `preqc_api_tokens.id` |  |
| `status` | varchar(16) | არა | სტატუსი (ცხრილის კონტექსტში) |  |
| `reason` | varchar(32) | კი | მიზეზი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `captured_at` | timestamp | კი | UTC; Sender-ის აღების დრო |  |
| `received_at` | timestamp | არა | UTC |  |
| `feature_count` | integer | არა |  |  |
| `byte_size` | integer | არა |  |  |
| `body` | JSON | არა |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `body_digest` | varchar(64) | არა |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |

## preqc_name_mappings

D2-ის სახელი (`name_key`) → Hosted-ის ამზომველი, **Admin-ის დადასტურებით**. ისტორია არ იშლება: გაუქმება = `revoked_at`. ერთ სახელს ერთდროულად მხოლოდ ერთი აქტიური ჩანაწერი აქვს (Admin-ის მარშრუტი ამოწმებს). ახალი ცხრილი.

**PK:** `id` · **FK:** `approved_by` → `users.id`; `revoked_by` → `users.id`; `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `name_key` | varchar(200) | არა | სახელის შესადარებელი (ნორმალიზებული) გასაღები |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `approved_by` | integer | კი | მიმართვა → `users.id` |  |
| `approved_at` | timestamp | არა | დრო |  |
| `revoked_by` | integer | კი | მიმართვა → `users.id` |  |
| `revoked_at` | timestamp | კი | დრო |  |

## preqc_surveyor_links

Pre-QC შედეგი ↔ რეგისტრირებული ამზომველი — D2-ის სახელიდან (`protocol.surveyor_name`), შემოსვლისას ერთხელ. matched — ზუსტად ერთი აქტიური ამზომველი (და QC შემთხვევის ამზომველიც, თუ შემთხვევა არსებობს); unresolved / ambiguous / conflict — მხოლოდ Admin. ახალი ცხრილი, არსებულს არ ცვლის.

**PK:** `validation_id` · **FK:** `surveyor_id` → `users.id`; `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა | მიმართვა → `preqc_validations.validation_id` |  |
| `status` | varchar(16) | არა | სტატუსი (ცხრილის კონტექსტში) |  |
| `surveyor_id` | integer | კი | მიმართვა → `users.id` |  |
| `resolved_at` | timestamp | არა | დრო |  |

## preqc_surveyor_names

Pre-QC შედეგი ↔ D2-ის სახელი (`protocol.surveyor_names` / `surveyor_name`, ველის შემსრულებლის როლით), `name_key`-ით. თავისთავად წვდომას არ იძლევა: ვინ არის სახელის მფლობელი, მხოლოდ Admin-ის დადასტურებული `PreqcNameMapping` ადგენს, წაკითხვისას. 🔐 სახელს მხოლოდ Admin ხედავს. ახალი ცხრილი, არსებულს არ ცვლის.

**PK:** `validation_id`, `name_key` · **FK:** `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა | მიმართვა → `preqc_validations.validation_id` |  |
| `name_key` | varchar(200) | არა | სახელის შესადარებელი (ნორმალიზებული) გასაღები |  |
| `name` | varchar(200) | არა | დასახელება ან სახელი | 🔐 PII — სახელი |

## preqc_surveyor_refs

Pre-QC შედეგი ↔ ამზომველის ანაბეჭდი (`hs1-…`, HMAC პირადი ნომრიდან). ერთ შედეგს რამდენიმე ამზომველი შეიძლება ჰქონდეს. ვინ არის ანაბეჭდის მფლობელი, ყოველ წაკითხვაზე დგინდება `users.personal_id`-იდან (preqc_identity), ამიტომ აქ user_id არ ინახება. ახალი ცხრილი, არსებულს არ ცვლის.

**PK:** `validation_id`, `surveyor_ref` · **FK:** `validation_id` → `preqc_validations.validation_id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა | მიმართვა → `preqc_validations.validation_id` |  |
| `surveyor_ref` | varchar(68) | არა |  |  |

## preqc_token_owners

ტოკენის (კომპიუტერის) მფლობელი ამზომველი — Admin ანიჭებს. ამ ტოკენით მიღებულ შედეგებს QC-ში გადაგზავნამდეც ხედავს ეს ამზომველი და მისი გუნდის მენეჯერი. ახალი ცხრილია — `create_all` არსებულ ბაზაშიც ქმნის.

**PK:** `token_id` · **FK:** `token_id` → `preqc_api_tokens.id`; `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `token_id` | integer | არა | მიმართვა → `preqc_api_tokens.id` |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |

## preqc_validations

Append-only received snapshots, with a conservative optional case link.

**PK:** `validation_id` · **FK:** `item_id` → `qc_items.id`; `token_id` → `preqc_api_tokens.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `validation_id` | varchar(45) | არა |  |  |
| `item_id` | integer | კი | მიმართვა → `qc_items.id` |  |
| `token_id` | integer | არა | მიმართვა → `preqc_api_tokens.id` |  |
| `checked_at` | timestamp | არა | დრო |  |
| `payload` | JSON | არა |  | ⚠ შესაძლო PII — JSON |
| `payload_digest` | varchar(64) | არა |  |  |

## presence

ვინ ხსნის ოქმს ახლა (ყვითელი მოციმციმე ნიშანი). ძველი ჩანაწერები ავტომატურად იშლება.

**PK:** `item_id`, `user_id` · **FK:** `item_id` → `qc_items.id`; `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `role` | varchar(32) | კი |  |  |
| `last_seen` | timestamp | არა |  |  |

## qc_events

ისტორიის ერთი ჩანაწერი. **არასოდეს იცვლება და არასოდეს იშლება.**

**PK:** `id` · **FK:** `actor_id` → `users.id`; `item_id` → `qc_items.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `actor_id` | integer | კი | მიმართვა → `users.id` |  |
| `actor_role` | varchar(32) | კი |  |  |
| `action` | varchar(32) | არა | მოვლენის სახე — იხ. „ისტორიის მოვლენა“ |  |
| `from_state` | varchar(24) | კი | მდგომარეობა მოვლენამდე |  |
| `to_state` | varchar(24) | კი | მდგომარეობა მოვლენის შემდეგ |  |
| `comment` | text | კი | მოვლენის ტექსტი (QC-ის შიდა მოვლენები ველს არ უჩანს) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `data` | JSON | კი | მოვლენის დეტალები (JSON) | ⚠ შესაძლო PII — JSON |
| `approx` | boolean | არა | ძველი მონაცემიდან გამოყვანილი დრო |  |

## qc_item_codes

ოქმზე მინიჭებული ხარვეზის კოდები (defect_codes).

**PK:** `item_id`, `code` · **FK:** `item_id` → `qc_items.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `code` | varchar(16) | არა | კოდი |  |
| `source` | varchar(16) | არა | auto \| manual \| legacy |  |

## qc_items

**მთავარი ცხრილი** — ერთი ოქმის ხარისხის კონტროლის შემთხვევა: ვერდიქტი, მდგომარეობა, ველის პასუხი, QC მენეჯრის გადაწყვეტილება, დროები. ისტორია — qc_events.

**PK:** `id` · **FK:** `distribution_run_id` → `distribution_runs.id`; `field_manager_id` → `users.id`; `field_responder_id` → `users.id`; `operator_id` → `users.id`; `protocol_creator_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `protocol_number` | varchar(32) | არა | ოქმის ნომერი | ქონების იდენტიფიკატორი |
| `cadcode` | varchar(64) | არა | საკადასტრო კოდი | ქონების იდენტიფიკატორი |
| `kind` | varchar(16) | არა | სისტემური / სპორადული — იხ. „სახეობა“ |  |
| `block_key` | varchar(64) | კი | ბლოკი — საკადასტრო კოდი ბოლო სეგმენტის გარეშე |  |
| `zone` | varchar(8) | კი | ზონა (კოდის სეგმენტი) |  |
| `sector` | varchar(16) | კი | სექტორი (კოდის სეგმენტი) |  |
| `drawing_date` | timestamp | კი | U — ნახაზის შეტანა |  |
| `field_status` | varchar(120) | კი | საველე წარმოების სტატუსი |  |
| `protocol_creator_name` | varchar(200) | კი | ოქმის შემდგენი (OQMI_CREATOR) — მისი მენეჯერია პასუხისმგებელი | 🔐 PII — სახელი |
| `protocol_creator_id` | integer | კი | მიმართვა → `users.id` |  |
| `operator_id` | integer | კი | QC ოპერატორი, რომელზეც ოქმია |  |
| `assigned_at` | timestamp | კი | დრო |  |
| `field_manager_id` | integer | კი | პასუხისმგებელი მენეჯერი (შემდგენის მენეჯერი). ყველა მიკუთვნებული მენეჯერი — people-ში |  |
| `distribution_run_id` | integer | კი | მიმართვა → `distribution_runs.id` |  |
| `verdict` | varchar(16) | კი | QC ვერდიქტი |  |
| `original_verdict` | varchar(16) | კი | პირველი გაგზავნილი სტატუსი |  |
| `clarified` | boolean | არა | დაზუსტების გავლით |  |
| `qc_comment` | text | კი | QC-ის კომენტარი (ველს უჩანს) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `draft_saved_at` | timestamp | კი | შენახული, არ გაგზავნილა |  |
| `checked_at` | timestamp | კი | D — სტატუსის პირველი გაგზავნის დრო; რეპორტები მისით ითვლება და აღარ იცვლება |  |
| `first_sent_at` | timestamp | კი | პირველი გაგზავნა ნებისმიერი ვერდიქტით (დაზუსტების კითხვაც) — დღის რაოდენობა |  |
| `sent_at` | timestamp | კი | დრო |  |
| `state` | varchar(24) | არა | მდგომარეობა — იხ. „ოქმის მდგომარეობა“ |  |
| `close_reason` | varchar(16) | კი | დახურვის მიზეზი — იხ. ქვემოთ | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `closed_at` | timestamp | კი | დრო |  |
| `field_response` | varchar(16) | კი | ველის პასუხი (J, K, L) |  |
| `field_comment` | text | კი | ველის კომენტარი | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `field_responded_at` | timestamp | კი | დრო |  |
| `field_responder_id` | integer | კი | მიმართვა → `users.id` |  |
| `corrected_confirmed` | boolean | არა | QC-ის საბოლოო დადასტურება (M) — მხოლოდ უარყოფითზე/რეკომენდაციაზე |  |
| `confirmed_at` | timestamp | კი | დრო |  |
| `returned_comment` | text | კი | O — ბოლო დაბრუნება | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `false_fix_count` | integer | არა | „გასწორდა" მოინიშნა, QC-მ კი გაუსწორებელი ნახა — ცალკე აღრიცხვა (არა საერთო სტატისტიკაში) |  |
| `return_count` | integer | არა |  |  |
| `dispute_count` | integer | არა |  |  |
| `manager_visa_comment` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `qcm_explanation` | text | კი |  | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `qcm_decision` | varchar(16) | კი | stand \| field_right \| both_right |  |
| `qc_error` | boolean | არა | QC მენეჯერი: ველი მართალია → ოპერატორის შეცდომა (შეზღუდული სტატისტიკა) |  |
| `both_right` | boolean | არა |  |  |
| `manager_required` | boolean | არა | მიმდინარე დაბრუნებაზე სავალდებულოა საველე მენეჯერის ჩართვა (CC პრინციპი) |  |
| `sporadic_meta` | JSON | კი |  | ⚠ შესაძლო PII — JSON |
| `is_legacy` | boolean | არა | ძველი ცხრილიდან გადმოტანა |  |
| `legacy_source` | varchar(120) | კი |  |  |
| `legacy_row` | integer | კი |  |  |
| `legacy_extra` | JSON | კი |  |  |
| `version` | integer | არა | ერთდროული ცვლილებისგან დაცვა |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `updated_at` | timestamp | არა | ბოლო ცვლილების დრო |  |

## qc_reviews

QC მენეჯერის შეფასება ოპერატორის გავლილ ოქმზე (ერთი მიმდინარე; ისტორია — QcEvent-ში).

**PK:** `item_id` · **FK:** `item_id` → `qc_items.id`; `reviewer_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `reviewer_id` | integer | კი | მიმართვა → `users.id` |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `marks` | JSON | არა | REVIEW_MARKS-ის ქვესიმრავლე |  |
| `comment` | text | კი | კომენტარი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `source` | varchar(16) | არა | manual \| legacy |  |

## report_adjustments

ოპერატორის დღის რეპორტის ხელით კორექცია. **არ იშლება** — გაუქმება `revoked_*`-ით, რომ ჩანდეს, ვინ რა შეცვალა. სტატუსი (შვებულება და სხვ.) — თითო დღეზე თითო ჩანაწერი. `kind` ∈ `D.REPORT_ADJ_KINDS` — მოწმდება კოდში და არა CHECK-ით, რომ ახალი სახე ბაზის შეცვლას არ ითხოვდეს.

**PK:** `id` · **FK:** `created_by_id` → `users.id`; `operator_id` → `users.id`; `revoked_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `operator_id` | integer | არა | მიმართვა → `users.id` |  |
| `day` | date | არა |  |  |
| `kind` | varchar(16) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `delta` | integer | არა | მხოლოდ D.ADJ_COUNT-ზე: +N / −N |  |
| `note` | varchar(300) | კი | შენიშვნა (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `revoked_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `revoked_at` | timestamp | კი | დრო |  |

## sessions

სერვერის მხარის სესია — cookie-ში მხოლოდ ხელმოწერილი sid.

**PK:** `sid` · **FK:** `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `sid` | varchar(64) | არა |  |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `active_role` | varchar(32) | კი |  |  |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |
| `expires_at` | timestamp | არა | დრო |  |
| `revoked_at` | timestamp | კი | დრო |  |
| `ip` | varchar(64) | კი | IP მისამართი |  |
| `user_agent` | varchar(300) | კი | ბრაუზერის იდენტიფიკატორი |  |

## settings

სისტემის პარამეტრები (გასაღები → JSON მნიშვნელობა).

**PK:** `key`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `key` | varchar(64) | არა |  |  |
| `value` | JSON | კი | მნიშვნელობა |  |

## source_protocol_numbers

წყაროს ოქმის ნომრები (T-058 — კოდის ყველა ოქმი).

**PK:** `set_id`, `protocol_id` · **FK:** `set_id` → `source_protocol_sets.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `set_id` | integer | არა | მიმართვა → `source_protocol_sets.id` |  |
| `protocol_id` | varchar(32) | არა |  |  |

## source_protocol_sets

T-058 §3–4 — წყაროს მეტამონაცემი: canonical საკადასტრო კოდის ყველა სტაბილური ოქმის ID (FLD_PAPER_ID) წყაროს snapshot-ში. QC ოქმს არ ქმნის და lookup / conflict / D3 / T-053-ის აკრძალვას / უფლებებს არ ცვლის. 🔐 PID / სახელი აქ არ ინახება. migration: scripts/migrate_t058_protocol_meta.py (additive).

**PK:** `id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `source_system` | varchar(32) | არა |  |  |
| `cad_key` | varchar(64) | არა | საკადასტრო კოდის ნორმალიზებული გასაღები |  |
| `snapshot` | varchar(200) | კი | მდგომარეობის ასლი (JSON) |  |
| `snapshot_at` | timestamp | კი | დრო |  |
| `version` | integer | არა | ოპტიმისტური ბლოკირება: ყოველ ცვლილებაზე +1 (UPDATE … WHERE version = …) |  |
| `checksum` | varchar(64) | არა |  |  |
| `protocol_count` | integer | არა |  |  |
| `updated_at` | timestamp | არა | ბოლო ცვლილების დრო |  |

## sporadic_imports

სპორადულის სიის ატვირთვა და განაწილება (IT-ის ყოველდღიური ფაილი).

**PK:** `id` · **FK:** `created_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `at` | timestamp | არა | მოვლენის დრო |  |
| `created_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `filename` | varchar(255) | კი | ფაილის სახელი |  |
| `params` | JSON | კი | პარამეტრები (JSON) |  |
| `summary` | JSON | კი | შეჯამება (JSON / ტექსტი) |  |
| `item_count` | integer | არა | ოქმების რაოდენობა |  |

## team_members

წევრობა თარიღებით — ისტორიული მიკუთვნებისთვის.

**PK:** `id` · **FK:** `team_id` → `teams.id`; `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `team_id` | integer | არა | მიმართვა → `teams.id` |  |
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `valid_from` | date | კი | მოქმედების დასაწყისი |  |
| `valid_to` | date | კი | მოქმედების დასასრული (NULL — მიმდინარე) |  |
| `source` | varchar(32) | არა | წყარო (საიდან შეიქმნა: manual / import / …) |  |

## teams

საველე გუნდი = მენეჯერი + მისი ამზომველები (Field Group-იდან).

**PK:** `id` · **FK:** `manager_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `name` | varchar(200) | არა | დასახელება ან სახელი | 🔐 PII — სახელი |
| `kind` | varchar(16) | არა | სახე / ტიპი (ცხრილის კონტექსტში) |  |
| `manager_id` | integer | კი | მიმართვა → `users.id` |  |
| `active` | boolean | არა | აქტიურია (0 / 1) |  |

## user_roles

მომხმარებლის როლები (ერთ მომხმარებელს შეიძლება რამდენიმე ჰქონდეს).

**PK:** `user_id`, `role` · **FK:** `user_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `user_id` | integer | არა | მიმართვა → `users.id` |  |
| `role` | varchar(32) | არა | როლი — იხ. „როლი“ ქვემოთ |  |

## users

მომხმარებლები (QC, ველი, ადმინი, კოორდინატორი); შესვლა, როლები — user_roles.

**PK:** `id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `full_name` | varchar(200) | არა | სახელი და გვარი | 🔐 PII — სახელი |
| `name_key` | varchar(200) | არა | შესადარებელი გასაღები — ჰარეებისა და პირადი ნომრის გარეშე |  |
| `email` | varchar(320) | კი | პირადი Gmail, რომლითაც შევა (მენეჯერები აგროვებენ) | 🔐 PII — ელფოსტა |
| `personal_id` | varchar(32) | კი | 🔐 მხოლოდ ვინაობის შესადარებლად; ინტერფეისში არასოდეს ჩანს სრულად | 🔐 PII — პირადი ნომერი |
| `active` | boolean | არა | აქტიურია (0 / 1) |  |
| `is_demo` | boolean | არა | დემო / სინთეტიკური ჩანაწერი (0 / 1) |  |
| `source` | varchar(32) | არა | წყარო (საიდან შეიქმნა: manual / import / …) |  |
| `note` | varchar(300) | კი | შენიშვნა (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `prefs` | JSON | კი | პირადი პარამეტრები, მაგ. QC მენეჯერის ნაგულისხმევი მიმართულება {"kind": "sporadic"} | ⚠ შესაძლო PII — JSON |
| `created_at` | timestamp | არა | შექმნის დრო (სერვერის საათი; Render — UTC) |  |

## verdict_requests

ოპერატორის მოთხოვნა: გაგზავნილი სტატუსის შეცვლა — QC მენეჯერის დადასტურებით.

**PK:** `id` · **FK:** `decided_by_id` → `users.id`; `item_id` → `qc_items.id`; `requested_by_id` → `users.id`

| სვეტი | ტიპი | NULL | მნიშვნელობა | PII |
|---|---|---|---|---|
| `id` | integer | არა | უნიკალური იდენტიფიკატორი |  |
| `item_id` | integer | არა | მიმართვა → `qc_items.id` |  |
| `requested_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `requested_at` | timestamp | არა | დრო |  |
| `from_verdict` | varchar(16) | კი |  |  |
| `to_verdict` | varchar(16) | არა |  |  |
| `comment` | text | კი | კომენტარი (თავისუფალი ტექსტი) | ⚠ შესაძლო PII — თავისუფალი ტექსტი |
| `status` | varchar(16) | არა | pending \| approved \| rejected |  |
| `decided_by_id` | integer | კი | მიმართვა → `users.id` |  |
| `decided_at` | timestamp | კი | დრო |  |
| `decision_comment` | text | კი | გადაწყვეტილების კომენტარი | ⚠ შესაძლო PII — თავისუფალი ტექსტი |

## მნიშვნელობების სიები (enum)

ბაზაში ინახება **გასაღები** (მარცხნივ); ინტერფეისის წარწერა — მარჯვნივ.

### როლი — `user_roles.role`

| გასაღები | მნიშვნელობა |
|---|---|
| `coordinator` | კოორდინატორი |
| `head_of_service` | სამსახურის უფროსი |
| `field_manager` | საველე მენეჯერი |
| `qc_manager` | კონტროლის მენეჯერი |
| `qc_operator` | კონტროლის ოპერატორი |
| `surveyor` | ამზომველი |
| `admin` | ადმინისტრატორი |

### ოქმის მდგომარეობა — `qc_items.state`

| გასაღები | მნიშვნელობა |
|---|---|
| `pending` | გასავლელი |
| `awaiting_field` | ველზე — პასუხის მოლოდინში |
| `awaiting_manager` | მენეჯერის დადასტურება |
| `awaiting_qcm` | არ დათანხმებული — QC მენეჯერთან |
| `returned_to_manager` | დაბრუნებულია მენეჯერთან |
| `awaiting_qc` | პასუხი მოვიდა — გადასამოწმებელი |
| `closed` | დახურული |
| `archived` | არქივირებული |

### ვერდიქტი (QC სტატუსი) — `qc_items.verdict / original_verdict`

| გასაღები | მნიშვნელობა |
|---|---|
| `positive` | დადებითი |
| `negative` | უარყოფითი |
| `recommendation` | რეკომენდაცია |
| `clarification` | დაზუსტება |

### ველის პასუხი — `qc_items.field_response`

| გასაღები | მნიშვნელობა |
|---|---|
| `corrected` | შესწორდა |
| `disagree` | არ ვეთანხმები |
| `acknowledge` | გავითვალისწინებთ |
| `answer` | პასუხი დაზუსტებაზე |

### დახურვის მიზეზი — `qc_items.close_reason`

| გასაღები | მნიშვნელობა |
|---|---|
| `positive` | დადებითი |
| `corrected` | გასწორდა |
| `acknowledged` | გათვალისწინებულია |
| `qc_error` | ველი მართალია → დადებითი |
| `both_right` | ორივე მართალია → დადებითი |
| `closed_no_fix` | დაიხურა გამოსწორების გარეშე |

### QC მენეჯრის გადაწყვეტილება — `qc_items.qcm_decision`

| გასაღები | მნიშვნელობა |
|---|---|
| `stand` | ხარვეზი რჩება |
| `field_right` | ველი მართალია — ოპერატორის შეცდომა |
| `both_right` | ორივე მართალია |

### სახეობა — `qc_items.kind`

| გასაღები | მნიშვნელობა |
|---|---|
| `systematic` | სისტემური |
| `sporadic` | სპორადული |

### QC მენეჯრის შეფასება — `qc_reviews.marks (JSON სია)`

| გასაღები | მნიშვნელობა |
|---|---|
| `correct` | სწორია |
| `wrong_defect` | არასწორი ხარვეზი |
| `missed_defect` | გამორჩენილი ხარვეზი |
| `incomplete_info` | არასრულყოფილი ინფორმაცია ხარვეზზე |

### ისტორიის მოვლენა — `qc_events.action`

| გასაღები | მნიშვნელობა |
|---|---|
| `assigned` | დაინიშნა ოპერატორზე |
| `reassigned` | გადანაწილდა |
| `review_saved` | შენახულია (გაუგზავნელი) |
| `sent` | გაიგზავნა |
| `edited` | შეიცვალა გაგზავნის შემდეგ |
| `verdict_changed` | სტატუსი შეიცვალა (QC მენეჯერი) |
| `verdict_change_requested` | მოთხოვნილია სტატუსის შეცვლა |
| `verdict_change_approved` | სტატუსის შეცვლა დადასტურდა |
| `verdict_change_rejected` | სტატუსის შეცვლა უარყოფილია |
| `field_responded` | ველის პასუხი |
| `manager_approved` | მენეჯერმა დაადასტურა „არ ვეთანხმები“ |
| `manager_rejected` | მენეჯერმა ამზომველს დაუბრუნა |
| `manager_responded` | მენეჯერის პასუხი |
| `state_migrated` | ტექნიკური გადაყვანა — ველზე, მენეჯრის დადასტურებით |
| `state_migration_reverted` | ტექნიკური გადაყვანის გაუქმება |
| `qcm_stand` | QC მენეჯერი: ხარვეზი რჩება |
| `qcm_field_right` | QC მენეჯერი: ველი მართალია |
| `qcm_both_right` | QC მენეჯერი: ორივე მართალია |
| `qc_confirmed` | QC-მ დაადასტურა |
| `qc_returned` | QC-მ დააბრუნა — არ არის გასწორებული |
| `qc_closed_no_fix` | QC: დაიხურა გამოსწორების გარეშე |
| `clarification_resolved` | დაზუსტდა — მიენიჭა სტატუსი |
| `clarify_again` | დამატებითი კითხვა |
| `qc_reviewed` | QC მენეჯერის შეფასება |
| `manager_assigned` | მიეწერა მენეჯერი |
| `converted_to_sporadic` | გადავიდა სპორადულში |
| `comment` | კომენტარი |
| `operator_note_to_qcm` | QC ოპერატორის კომენტარი QC მენეჯერს |
| `qcm_returned_to_operator` | QC მენეჯერმა დაუბრუნა QC ოპერატორს ხელახლა განსახილველად |
| `operator_resubmitted` | QC ოპერატორმა დაასრულა ხელახალი განხილვა |
| `operator_returned_to_field` | QC ოპერატორმა დაუბრუნა ამზომველს — შენიშვნით |
| `return_note_edited` | დაბრუნების შენიშვნა შეიცვალა |
| `delete_requested` | წაშლის მოთხოვნა |
| `delete_rejected` | წაშლის მოთხოვნა უარყოფილია |
| `archived` | ოქმი არქივირებულია (წაშლილი) |
| `surveyor_assigned` | ამზომველი მიეთითა ხელით (სპორადული) |
| `decision_change_requested` | გადაწყვეტილების შეცვლის მოთხოვნა |
| `decision_change_rejected` | გადაწყვეტილების შეცვლის მოთხოვნა უარყოფილია |
| `decision_change_void` | გადაწყვეტილების შეცვლის მოთხოვნა ბათილია |
| `decision_changed` | QC-მ გადაწყვეტილება შეცვალა |
| `legacy_import` | გადმოტანილია ძველი ცხრილიდან |
| `dispute_to_operator` | „არ ვეთანხმები“ გადაეცა QC ოპერატორს |
| `operator_dispute_stand` | QC ოპერატორი: ხარვეზი რჩება — გადაეცა QC მენეჯერს |
| `operator_dispute_field_right` | QC ოპერატორი: ველი მართალია |
| `dispute_operator_reverted` | „არ ვეთანხმები“ დაუბრუნდა QC მენეჯერს (ტექნიკური) |
| `operator_dispute_note` | QC ოპერატორის განმარტება („ველი მართალია“) |
| `qcm_note_to_operator` | QC მენეჯრის შენიშვნა ოპერატორისთვის |
