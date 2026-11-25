# T-044 — განაწილების აუზი — კონტრაქტი v1.3

**სტატუსი:** 📝 კონტრაქტი, იმპლემენტაციამდე (2026-11-25). ლუკას D-1–D-8 გადაწყვეტილებები ასახულია.
**v1.3.1 (2026-11-25):** Codex-ის ხუთი P1-ის შესწორება (§14) + UI-სთან შეთანხმებული ინტერფეისი (§7, UI `4600238`).
**v1.3.2 (2026-11-25):** ოთხი P2-ის გადაწყვეტა (§15) — **ლუკამ დაამტკიცა, საბოლოო დაზუსტებებით** (§15, „საბოლოო“); UI `a8a59bd` (View As).
**ავტორი:** Backend Claude (salome-2). **საფუძველი:** T-042 `3a988b6` (v1.2), T-043 `b9ef317` (QA მიმდინარეობს —
იმპლემენტაციის საწყისი HEAD საბოლოო QA-ის შემდეგ დაფიქსირდება). **დამოკიდებულება:** T-045 (`pid-vault-v1.md`) — go-live-მდე.
**არ იცვლება:** v1.2 (`PUT /runs`, `context`, Idempotency-Key, ლიმიტები, `role` enum, worker guard) — `distribution-v1.md`.
Desktop-ის `luka/distribution-v2` ფორმატი (T-044 დოკუმენტის §2.1) — **უცვლელად** მიღებულია.
სინთეტიკური fixture-ები: `docs/api/distribution-v1/pool.*`.

---

## 1. მოდელი მოკლედ

Desktop ტვირთავს დიაპაზონის ოქმებს **აუზში** (`PUT /pool`); საიტი ოპერატორებს ცოცხლად აძლევს **ბლოკებს** (`algo.block_key`,
განუყოფელი) და **ცალკეულებს** (1-კოდიანი ბლოკი), დაფარვის %-ის (მივლინებები), პრიორიტეტის / შეჩერების და `singles_credit`-ის
მიხედვით, ისე, რომ ოპერატორს ≥ `min_visible` გაუვლელი ოქმი უჩანდეს (მიზანი, არა გარანტია — D-5).

## 2. `PUT /api/v1/distribution/pool/{upload_key}`

### 2.1 მოთხოვნა

- გზა, header-ები, ავტორიზაცია (ტოკენი მომხმარებელზე, `decided_by` = მფლობელი), cookie → 403, 415 (POST / PUT), 422 (§7.4,
  მნიშვნელობის გარეშე), ზომა (`Content-Length` > 24 MiB → 413, ნაკადის ლიმიტი), 5000 ოქმი, ერთდროულობა — **ზუსტად როგორც
  `PUT /runs`** (v1.2 §3, §7.1–§7.4, §7.7).
- **ერთი აქტიური ჩაწერა სერვისზე:** semaphore **საერთოა** `/runs`-თან (503 `busy` + `Retry-After`, სხეულის წაკითხვამდე).
- `upload_key` — UUID lowercase, = სხეულის `upload_key`.
- სხეული — `pool.request.schema.json`; მაგალითი `pool.request.json`; Idempotency-Key — v1.2 §7.2 **უცვლელად**
  (`pool.request.idempotency-key.txt` = `8a915b10b245e469765da66d1a8ff63ee1e2517b1a11eca52945edbd8b46fdbf`).

| ველი | წესი |
|---|---|
| `schema` | `"qc.distribution.pool.v1"` |
| `upload_key` / `decided_by` / `decided_at` / `source.*` | როგორც `run_key` და v1.2 §7.3 (`source.rule` ≤ 64, ინფორმაციისთვის) |
| `params` | **მხოლოდ** `ranges` (1–31 წყვილი, from ≤ to) |
| `items[]` | v1.2 §7.3-ის ველები **`operator_id`-ის გარეშე**; ყველა სავალდებულო (ცარიელი — `null`); 1–5000 |
| `items[].manager_id` | `context.managers[].id` — სხვა → 422 `unknown_manager` |
| `items[].block_key` | **სერვერი დამოუკიდებლად ითვლის** (P1-5): `canonical = algo.block_key(norm_code(cadcode))`. კლიენტის მნიშვნელობა `null` → canonical; არა-`null` და ≠ canonical → **422** `block_key_mismatch` (ველი `items[i].block_key`), **არაფერი იწერება**. Desktop-ის payload უცვლელია (ის იგივე `algo.block_key`-ს აგზავნის) |
| `items[].performers[].role` | `enum: ["field_executor"]` (v1.2 §7.3.1) |
| `items[].performers[].personal_id` | `^\d{9,11}$` ან `null` (v1.2); ინახება მხოლოდ T-045-ით |

### 2.2 ჩაწერა — ერთი ტრანზაქცია

1. დროშები (§10) → ავტორიზაცია → `Content-Length` → 415 → semaphore → JSON → Idempotency-Key → schema → ბიზნეს-ვალიდაცია.
   T-045 fail-closed (`QCP_DIST_STORE_PID=1`, საცავი არ არის მზად) → 503 `pid_vault`.
2. **საერთო საკეტი** — `cad_guard.begin_locked(db, "pool_upload")` (420042 / SQLite `BEGIN IMMEDIATE`).
3. `dist_pool_uploads.upload_key`: იგივე Idempotency-Key → **200** შენახული პასუხით; სხვა → 409 `run_key_reused`;
   გაუქმებული → 409 `run_key_rolled_back` (კოდები იგივე, რაც `/runs`-ზე — Desktop ერთნაირად ამუშავებს).
4. **კოდით არსებობა** (`cad_guard.existing_by_code`, whitespace-ის გარეშე): `qc_items` (ნებისმიერი kind / state) **ან**
   `dist_pool_items` სტატუსით **≠ `removed`** (ანუ `open` / `assigned`; `removed` ისტორიაა და არ ბლოკავს) → 409 `{"error":"conflict","conflicts":[{"cadcode","protocol_number","reason":"exists"}]}` — არაფერი იწერება.
   ერთი კოდი სხეულში ორჯერ → 422 `duplicate` (v1.2).
5. `distribution_runs` — ერთი ჩანაწერი ატვირთვაზე: `created_by_id` = ტოკენის მფლობელი, `params` = `{"ranges": …}`,
   `seed` = 0, `item_count` = ოქმები, `source_info` = `{"source": "desktop_pool", "upload_key", "token_label",
   "idempotency_key", "system", "snapshot", "snapshot_at", "rule", "decided_at"}`. მიცემულ ოქმებს `distribution_run_id`
   ამ ჩანაწერზე ექნებათ (რეპორტები — ჩვეულებრივად; `params.operators` არ არის).
6. თითო ოქმი → `dist_pool_items` (`status = open`): `cadcode`, `cad_key` = `norm_code(cadcode)`, `protocol_number`,
   `block_key` = **canonical** (P1-5, §2.1), `zone` / `sector` (`algo`), `drawing_date` (v1.2 §5, თბილისი, naive),
   `manager_id`, `record` (§3.2), `upload_id`.
7. **შემსრულებლების მიბმა** — v1.2 §8.3–§8.4-ის წესით (PID → სახელი → მიუბმელი); შედეგი `record.performers`-ში
   (**PID-ის გარეშე**). PID → `dist_pool_pids` (T-045; მხოლოდ `QCP_DIST_STORE_PID=1`).
8. `audit_log` `desktop_pool_uploaded`: `{upload_key, token_label, items, blocks, singles, performers}` — PID არა.

### 2.3 პასუხი 201 (`pool.response.schema.json`, `pool.response.201.json`)

```json
{"schema": "qc.distribution.pool-result.v1", "upload_key": "…", "pool_upload_id": 12, "created": 272,
 "blocks": 167, "singles": 112, "performers": {"by_personal_id": 401, "by_name": 9, "unlinked": 3}}
```

`blocks` / `singles` — ამ ატვირთვის ოქმების დაჯგუფება `block_key`-ით (ატვირთვის მომენტში, ამ ატვირთვის შიგნით).
200 — შენახული 201-ის პასუხი. შეცდომები — v1.2 §7.6 (+ 503 `pid_vault`).

### 2.4 `POST /lookup` (v1.3)

| ჩანაწერი | lookup-ის `existing[]` |
|---|---|
| აუზში `open` (დაბრუნებულის ჩათვლით) | `kind = "systematic"`, `state = "pool"`, `match` — იგივე წესით |
| აუზიდან `assigned` | **`qc_items`-ის ჩანაწერით** (მისი `state`) — `pool` არა |
| აუზში `removed` (D-1: კოდი სხვა გზით უკვე იყო) | **`qc_items`-ის** კონფლიქტური ჩანაწერით — `pool` არა |
| გაუქმებული ატვირთვის **ღია** ჩანაწერი | **იშლება** → lookup ცარიელია → ხელახალი ატვირთვა **ახალი** `upload_key`-ით |
| გაუქმებული ატვირთვის **მიცემული** ჩანაწერი | რჩება → `qc_items`-ით |

Desktop (უცვლელი): `match ∈ {cadcode, both}` → არ ტვირთავს. იგივე `upload_key` გაუქმების შემდეგ → 409 `run_key_rolled_back`.

### 2.5 ატვირთვის გაუქმება (ადმინი)

`POST /distribution/pool/uploads/{id}/rollback` (CSRF, აკრეფილი დასტური `წაშლა #id`): საერთო საკეტი → ამ ატვირთვის
**ღია** ჩანაწერები იშლება (CASCADE → `dist_pool_pids`); მიცემული და `removed` რჩება; `rolled_back_at`; audit
`desktop_pool_rolled_back` (`{upload_id, deleted, kept}`). ნაწილობრივ მიცემულზე — ჩამონათვალი, რამდენი დარჩა.

## 3. ცხრილები (migration-only, `scripts/migrate_dist_pool.py`)

### 3.1 სტრუქტურა

| ცხრილი | სვეტები / ინდექსები |
|---|---|
| `dist_pool_uploads` | `id` PK · `upload_key` String(36) **UNIQUE** · `idempotency_key` String(64) · `token_id` FK dist_api_tokens · `created_by_id` FK users · `distribution_run_id` FK distribution_runs · `ranges` JSON · `snapshot` String(200) · `item_count` · `response` JSON (PID-ის გარეშე) · `created_at` · `rolled_back_at` |
| `dist_pool_items` | `id` PK · `upload_id` FK (index) · `cadcode` String(64) · `cad_key` String(64) — **partial UNIQUE** `WHERE status != 'removed'` (PostgreSQL / SQLite partial index; აქტიური დუბლიკატი დაუშვებელია, `removed` ისტორია რჩება) · `protocol_number` String(32) · `block_key` String(64) · `zone` String(8) · `sector` String(16) · `drawing_date` DateTime · `manager_id` FK users · `record` JSON · `status` (`open` / `assigned` / `removed`, CHECK) · `removed_reason` String(32) · `qc_item_id` FK qc_items **UNIQUE NULL** · `assigned_to_id` FK users · `assigned_at` · `returned_count` · `created_at` · ინდექსები: `(status, block_key)`, `(block_key, status)`, `(status, zone)`, `(status, manager_id)`, `(status, drawing_date)`, `(assigned_to_id, status)` |
| `dist_pool_pids` | T-045 §4 (`pool_item_id` FK CASCADE + `position` PK, `pid_idx`, `idx_key_id`, `pid_enc`, `enc_key_id`) |
| `dist_pool_missions` | `id` · `name` String(120) · `date_from` Date · `date_to` Date · `coverage_pct` 0–100 (CHECK) · `active` · `created_by_id` · `created_at` · `updated_at` |
| `dist_pool_rules` | `id` · `kind` (`zone` / `sector` / `manager`, CHECK) · `value` String(32) · `level` (`priority` / `paused`, CHECK) · `created_by_id` · `created_at` · UNIQUE(`kind`, `value`) |
| `dist_operator_state` | `operator_id` PK FK users · `singles_credit` INTEGER (ასედები: 100 = 1 ცალკეული) · `last_refill_at` · `last_refill_try_at` |
| პარამეტრები | არსებული `settings` ცხრილი, key `dist_pool` = `{"min_visible": 10, "singles_ratio_pct": 35, "default_coverage_pct": 100}` (ახალი ცხრილი არა) |

### 3.2 `dist_pool_items.record` (JSON, PID-ის გარეშე)

`{"protocol_created_at", "field_status", "protocol_count", "drawing_author", "protocol_author",
"performers": [{"position", "user_id", "name", "how": "by_personal_id|by_name|unlinked", "is_primary"}]}` —
`position` = რიგი მიბმის შემდეგ (= `dist_pool_pids.position`).

### 3.3 migration

`migrate_dist_pool.py` — status / `--dry-run` / `--apply` (`migrate_dist_api.py`-ის ნიმუში: `verify_database`, ერთი
ტრანზაქცია, `lock_timeout` 5 წმ, იდემპოტენტური). ცხრილები `_MIGRATION_ONLY`-ში. **წინაპირობა:** `migrate_dist_api.py`
(T-042 + T-045-ის სვეტები). **უკან დაბრუნება:** `DROP` შვიდივე ცხრილის — მხოლოდ მაშინ, თუ `dist_pool_uploads` ცარიელია.

## 4. ძრავა (`services/pool_engine.py`)

### 4.1 „ჩანს“ და დეფიციტი

`visible(op)` = ოპერატორის `qc_items`: `kind = systematic`, `state = pending`, `first_sent_at IS NULL`, `state != archived`
(დრაფტიანიც ითვლება; არსებული ოქმებიც — ნებისმიერი გზით მიცემული). `deficit(op) = max(0, min_visible − visible(op))`.
ინდექსი — არსებული `ix_item_operator_state` + `first_sent_at`.

### 4.2 ბლოკის ატრიბუტები (ერთი ფუნქცია `block_facts`, SQL `GROUP BY block_key`)

- **ზონა / სექტორი** — ბლოკისაა (`block_key` შეიცავს).
- **მენეჯერი** — `manager_id` **უმრავლესობით** ბლოკის **ღია + მიცემულ** ჩანაწერებში; ტოლობისას — უმცირესი id.
- **მენეჯერების სიმრავლე** — ყველა `manager_id` (პრიორიტეტი / შეჩერება).
- **მივლინება** — აქტიური მივლინებებიდან, რომელთა `[date_from, date_to]` ბლოკის **რომელიმე** ჩანაწერის `drawing_date`-ის
  თარიღს მოიცავს, **უდიდესი** `coverage_pct`; ტოლობისას — უმცირესი id; არცერთი → `default` (`default_coverage_pct`).
- **ფენა** = (მივლინება / default, ზონა, მენეჯერი).

### 4.3 დაფარვა (D-4) — ერთი ფუნქცია `coverage(db)`

- ბლოკის **ყველა** ჩანაწერი (გარდა `removed`-ის — D-1) ეკუთვნის ბლოკის ფენას.
- `total(S)` = ფენის ბლოკების `open + assigned`; `given(S)` = `assigned`; `target(S) = ceil(total × pct / 100)`.
- ბლოკი დასაშვებია, თუ `given(S) < target(S)` (ბოლო ბლოკი ცოტას გადააცილებს — დასაშვებია). `pct = 0` → არასოდეს.
- მივლინება / % იცვლება → ყოველ შევსებაზე **ხელახლა** ითვლება (შენახული მრიცხველი არ არის); მიცემული არ ბრუნდება.
- იგივე ფუნქცია — ძრავასა და ადმინის მიმოხილვაში.

**მაგალითი (მრავალმენეჯერიანი, ორ მივლინებაში):** ბლოკი `202.43.12.42.095`, ღია ჩანაწერები:

| კოდი | `drawing_date` | `manager_id` |
|---|---|---|
| `…095.001` | 17.11 | 5 |
| `…095.002` | 18.11 | 7 |
| `…095.003` | 18.11 | 5 |

მივლინებები: M1 „17–17.11“ 30%, M2 „18–20.11“ 50% → ბლოკის მივლინება **M2** (უდიდესი %, რადგან ერთი ჩანაწერი მაინც მის
დიაპაზონშია); მენეჯერი **5** (2 : 1); ფენა = (M2, ზონა 43, მენეჯერი 5); სამივე ჩანაწერი ამ ფენის `total`-ში ითვლება (17.11-ისაც).
შეჩერება: თუ მენეჯერი **7** `paused`-ია → ბლოკი **არ** იცემა (ნებისმიერი მენეჯერი — შეჩერება სძლევს); თუ 7 `priority`-ია
(და არაფერი `paused`) → ბლოკი პრიორიტეტულია.

### 4.4 პრიორიტეტი / შეჩერება (P8, P9)

- **შეჩერებული** — ზონა, სექტორი ან ბლოკის **ნებისმიერი** მენეჯერი `paused` → არ იცემა (შეჩერება სძლევს პრიორიტეტს).
- **პრიორიტეტული** — სხვაგვარად ზონა, სექტორი ან ნებისმიერი მენეჯერი `priority`.
- წესის ცვლილება — მხოლოდ შემდეგ შევსებებზე.

### 4.5 ერთი ოპერატორის შევსება — `refill(db, op, wait_s)`

```
begin_locked(db, "pool_refill", wait_s)        # 420042 — ოპერატორის მოთხოვნაზე wait_s = 2 (D-8); ვერ აიღო → None
need = deficit(op);  if need <= 0 or op არ არის აქტიური მონაწილე: commit; return
credit = dist_operator_state.singles_credit
# (ა) D-3 / P2-3 — „მიბმული“ ახალი კოდები: ღია ჩანაწერები ბლოკებში, რომელთა აუზიდან მიცემული გაუვლელი
#     (first_sent_at IS NULL) ოქმების **მიმდინარე** ოპერატორი (`qc_items.operator_id`) არის **ზუსტად ერთი** — op;
#     op აქტიური მონაწილეა; ბლოკი არ არის შეჩერებული და ფენა დასაშვებია. რამდენიმე ოპერატორი → არცერთი (ჩვეულებრივი აუზი)
for b in such_blocks(op):
    r = give(b.open, op)                       # P1-4: რეალური შედეგი
    credit += len(r.given) * singles_ratio_pct;  need -= len(r.given)
# (ბ) ჩვეულებრივი — P1–P3, P9
while need > 0:
    E = დასაშვები ღია ბლოკები (არა შეჩერებული, ფენა < target, არც სხვა ოპერატორის „მიბმული“ ბლოკი)
    tier = E-ს პრიორიტეტული ნაწილი, თუ არ არის ცარიელი, სხვაგვარად — ჩვეულებრივი;  tier ცარიელია → break
    S = tier-ის 1-კოდიანი;  M = tier-ის 2+-კოდიანი
    if credit >= 100 and S:  b = random(S);  kind = "single_paid"
    elif M:                  b = უდიდესი(M), ტოლობისას random;  kind = "block"
    elif S:                  b = random(S);  kind = "single_free"
    r = give(b, op)                            # P1-4: {given: [...], removed: [...]} — რეალური
    candidates.discard(b)                      # ბლოკი აღარ არის კანდიდატი, მიუხედავად შედეგისა
    if not r.given: continue                   # ყველა removed → credit / need არ იცვლება
    if kind == "single_paid":  credit -= 100
    elif kind == "block":      credit += len(r.given) * singles_ratio_pct
    else:                      credit = max(0, credit − 100)
    need −= len(r.given);  coverage.apply(r)   # ფენის given += len(given), total −= len(removed)
შენახვა credit, last_refill_at;  commit
```

- „მიბმული“ ბლოკი (D-3) სხვა ოპერატორის შევსებაში **არ** მონაწილეობს, სანამ მფლობელს ამ ბლოკიდან გაუვლელი ოქმი აქვს და
  ის აქტიური მონაწილეა; სხვაგვარად — ჩვეულებრივ აუზშია (ბლოკად / ცალკეულად).
- **P1-4:** credit, need (deficit), coverage (`given` / `total`) და კანდიდატების მდგომარეობა იცვლება **`give`-ის რეალური
  შედეგით** (`len(given)`, `len(removed)`), არა საწყისი `n(b)`-ით. `removed` ჩანაწერი `total`-იდან მაშინვე გამოდის (D-1).
- random — `random.SystemRandom` (ტესტში — seed-ის ინექცია `pool_engine.RNG`-ით).
- ერთი SQL აგრეგატი (`block_facts` + `coverage`) თითო შევსებაზე; არჩევა — მეხსიერებაში; ბლოკზე მოთხოვნა არ არის.

### 4.6 მიცემა — `give(block_items, op) → GiveResult(given: list[pool_item_id], removed: list[pool_item_id])` (D-1, P1-4)

1. საკეტის ქვეშ ბლოკის **ყველა** ღია ჩანაწერი ერთად: `cad_guard.existing_by_code(codes, exclude_pool_ids=ამ ბლოკის
   ჩანაწერები)` — **საკუთარი აუზის ჩანაწერი კონფლიქტად არ ითვლება**; `qc_items`-ში უკვე არსებული კოდი → ჩანაწერი
   `removed`, `removed_reason = "exists"`, audit `pool_item_removed` (`{pool_item_id, cadcode, protocol_number, reason}`),
   `total`-ში აღარ ითვლება.
2. დანარჩენი — **ერთად**, იმავე ტრანზაქციაში: v1.2 §7.5 ნაბიჯები 7–11-ის **საერთო** ფუნქცია (`distribution_api.write_items`,
   არა ასლი): `qc_items` (`kind=systematic`, `state=pending`, `operator_id=op`, `assigned_at=_now()`,
   `field_manager_id=manager_id`, `distribution_run_id` = ატვირთვის run), `item_people` (D-7: მიბმა **ხელახლა** —
   `record.performers` + PID-ით T-045-დან + სახელით; მხოლოდ ცარიელი ივსება), `item_person_pids` (`dist_pool_pids`-იდან,
   T-045 §7), `cad_protocol_counts`, `qc_events` `assigned` (`data = {"source": "pool", "pool_item_id", "upload_key",
   "protocol_author", "protocol_created_at", "protocol_count"}`).
3. აუზის ჩანაწერი → `assigned`, `qc_item_id`, `assigned_to_id`, `assigned_at`.
3ა. დაბრუნება: `GiveResult(given, removed)` — გამომძახებელი (§4.5, §4.7) **მხოლოდ** ამით ანახლებს credit / need / coverage-ს.
4. „გასავლელის“ რიგი — `services/block_order`, **თუ** მისი ცხრილი არსებობს (`block_order.present`); სხვაგვარად — ჩვეულებრივი
   დალაგება (შეცდომა არა).

### 4.7 ყველას შევსება — `refill_all(db)` (D-5, ადმინის ღილაკი)

ერთი საკეტი (ბლოკირებადი, `wait_s` = 30); რაუნდებად: თითო რაუნდში თითო ოპერატორზე **ერთი** ბლოკი (ან ცალკეული — §4.5-ის
წესით), რიგი — **ყველაზე დიდი დეფიციტი** პირველი, ტოლობისას შემთხვევით; რაუნდი მეორდება, სანამ ვინმეს დეფიციტი აქვს
და რამე იცემა. შეზღუდულ აუზზე `min_visible` მიზანია, არა გარანტია. შედეგი: `{operator_id: given}` → audit `pool_refill_all`.

### 4.8 აუზში დაბრუნება (D-2) — `return_operator(db, op)`

1. საერთო საკეტი (`begin_locked(db, "pool_return")`) → op-ის **აუზიდან მიცემული** ოქმები `SELECT … FOR UPDATE`
   (PostgreSQL; T-042 P1-01-ის წესი).
2. დაჯგუფება `block_key`-ით (ამ ოპერატორზე აუზიდან მიცემული, D-3-ის მიბმულების ჩათვლით).
3. ბლოკი ბრუნდება **მხოლოდ მთლიანად**, თუ **ყველა** მისი ოქმი შეუხებელია — T-042 `rollback_plan`-ის საერთო ფუნქციით:
   `state = pending`, `verdict IS NULL`, `draft_saved_at IS NULL`, `first_sent_at IS NULL`, მოვლენებში მხოლოდ `assigned`
   (`source = pool`), არც კოდი / ფაილი / მეილი / შეფასება / მოთხოვნა / Pre-QC / შენიშვნა / წაშლის-არქივის-გადაწყვეტილების
   მოთხოვნა. ერთი შეხებულიც → ბლოკი ოპერატორთან რჩება; ადმინი ხედავს ბლოკს და მიზეზს (ოქმი + მიზეზების კოდები).
4. დაბრუნება — **ერთ ჩაკეტილ ტრანზაქციაში, ზუსტად ამ რიგით** (P1-2; ნებისმიერი შეცდომა → სრული rollback, არაფერი
   იცვლება):
   1. PID-ის **კოპირება** `item_person_pids` → `dist_pool_pids` (pool_item_id + position; `pid_idx` / `pid_enc` / key_id
      უცვლელად — AAD item-ზე არ არის მიბმული);
   2. აუზის ჩანაწერი: `qc_item_id = NULL` (**FK-ის გათავისუფლება**), `status = open`, `assigned_to_id = NULL`,
      `assigned_at = NULL`, `returned_count + 1`;
   3. `qc_items`-ის წაშლა (`presence`, `qc_events`, `item_people` → CASCADE `item_person_pids`);
   4. audit `pool_returned` (`{operator_id, blocks, items}`). `singles_credit` — უცვლელი.
5. QC ჩაწერა, რომელიც დაბრუნებას ემთხვევა: P1-01-ის წესით — QC პირველია → დაბრუნება ელოდება და ბლოკს ტოვებს; დაბრუნება
   პირველია → QC ჩაწერა 0 მწკრივი / FK → კონტროლირებადი „ოქმი წაიშალა“ (303), არაფერი ინახება.
6. არსებული „გადანაწილება“ (`reassign`) — უცვლელი (ის სხვა ფუნქციაა; გადანაწილებული ოქმი „შეხებულია“ და არ ბრუნდება).

## 5. შევსების გამოძახება და დაკავებული საკეტი (D-8)

| როდის | როგორ | ლოდინი |
|---|---|---|
| ოპერატორი ხსნის „გასავლელს“ (სიის GET, სიის აგებამდე) | `refill(op, wait_s=2)` | ≤ 2 წმ; ვერ აიღო → გვერდი ჩვეულებრივ იხსნება, ბანერი „რიგი ივსება…“ + polling |
| პირველი გაგზავნის შემდეგ (action route, commit-ის შემდეგ) | ცალკე მოკლე ტრანზაქცია, `wait_s=2` | ვერ აიღო / შეცდომა → ლოგი (PID-ის გარეშე), გაგზავნა არ ვარდება |
| polling (მხოლოდ თუ `visible < min_visible`) | `POST /qc/pool/refill` | ≤ 2 წმ |

**🔐 View As (P1-3):** მნახველის რეჟიმში (`ctx.viewer` — ადმინი სხვის სახელით) **არანაირი** ავტომატური განაწილება:
სიის GET → მხოლოდ კითხვა (refill არ ეშვება, `pool_filling = False`, `pool_poll = None`); `POST /qc/pool/refill` → **403**
`{"error": "forbidden", "reason": "view_as"}`, არაფერი იწერება; გაგზავნის შემდეგი refill — არა (View As-ში გაგზავნა ისედაც
არსებული წესით იზღუდება). ეს მოწმდება სერვერზე, `ctx.viewer`-ით (`security.current`), UI-ზე დამოკიდებულების გარეშე.
| ადმინის „შევსება ახლა“ | `refill_all` | ≤ 30 წმ |

- **PostgreSQL:** `pg_try_advisory_xact_lock(420042)` მცირე ინტერვალებით ≤ `wait_s` (ან `SET LOCAL lock_timeout`); SQLite —
  `BEGIN IMMEDIATE` დროებითი `busy_timeout = wait_s`. ფონური ნაკადი — **არა**.
- **`POST /qc/pool/refill`** (ოპერატორის სესია, `qc_operator` როლი, მონაწილე):
  - CSRF — არსებული `same_origin` (Origin / Referer); GET არა (მდგომარეობას ცვლის).
  - პასუხი JSON, `Cache-Control: no-store`: `{"visible": 7, "min_visible": 10, "filling": false, "retry_after": 45}`;
    `filling = true` → საკეტი დაკავებული იყო.
  - **სერვერის throttle:** ერთ ოპერატორზე `last_refill_try_at`-დან < 30 წმ → შევსება არ ეშვება, პასუხი არსებული
    რიცხვებით და `retry_after` = დარჩენილი წამები (მრავალი ჩანართი / ხშირი მოთხოვნა სერვერს არ ტვირთავს).
  - **კლიენტი (UI):** polling 30–60 წმ-ში ერთხელ (`retry_after`-ის მიხედვით, + შემთხვევითი 0–15 წმ), **მხოლოდ** თუ
    `visible < min_visible`; წყდება, როცა `visible ≥ min_visible` ან გვერდი დამალულია (`document.hidden`); ერთი ჩანართი
    ლიდერია (`BroadcastChannel` / `localStorage` lock), დანარჩენი polling-ს არ აკეთებს.
  - სხვა როლი / არა-მონაწილე → 403; View As → 403 (P1-3); `QCP_DIST_POOL=0` → 404.

## 6. დაცვა ყველა გზაზე (T-043-ის გაფართოება)

- `cad_guard.existing_by_code` ამოწმებს **`qc_items` + `dist_pool_items`**-ს (ნებისმიერი სტატუსი), თუ აუზის ცხრილი
  არსებობს (დროშისგან დამოუკიდებლად) → ავტომატურად ფარავს: `/runs`, `/pool`, Hosted `/distribution`, T-035, სპორადული,
  `legacy_write`. პარამეტრი `exclude_pool_ids` — მხოლოდ აუზიდან მიცემისთვის (§4.6).
- ყველა ჩაწერა (ატვირთვა, შევსება, მიცემა, დაბრუნება, გაუქმება, refill-all) — **ერთი საკეტი** 420042, პირველ ნაბიჯად;
  QC ჩაწერა advisory-ს არ იღებს → deadlock-ის თანმიმდევრობა არ იქმნება (advisory → row locks ყველგან ერთნაირად).
- `QCP_DIST_POOL=1` → Hosted `/distribution`-ის **დადასტურება** გამორთულია („ერთი გზა“, ლუკა P10); T-035 და სპორადული —
  სარეზერვოდ, დაცვით.
- აუზში მყოფი კოდი ველს / მენეჯერს / ოპერატორს **არ** უჩანს (ის `qc_items`-ში არ არის); ძებნაშიც არა.

## 7. ადმინის ინტერფეისი — Backend ↔ UI

`/distribution/pool` — მხოლოდ `admin`, `QCP_DIST_POOL=1` (სხვა → 404). ყველა POST: `same_origin`, `require(ADMIN)`,
redirect `?ok=` / `?err=`, audit.

| Route (Backend) | UI |
|---|---|
| `GET /distribution/pool` → `render("distribution/pool.html", …)` — კონტექსტი ქვემოთ | ერთი გვერდი, ჩანართები / სექციები |
| `POST /distribution/pool/settings` (`min_visible` 1–100, `singles_ratio_pct` 0–500, `default_coverage_pct` 0–100) | ფორმა |
| `POST /distribution/pool/missions` (create) · `/missions/{id}` (update) · `/missions/{id}/toggle` | სია + ფორმა, გადაფარვის გაფრთხილება |
| `POST /distribution/pool/rules` (`kind`, `value` — არჩევით, `level`) · `/rules/{id}/delete` | სია + ფორმა, „მოქმედებს შემდეგ დამატებებზე“ |
| `POST /distribution/pool/refill-all` | ღილაკი + შედეგი |
| `GET /distribution/pool/operators/{id}/return-plan` → `distribution/_pool_return_plan.html` (HTMX) — კონტექსტი `rp` (ქვემოთ) | ბლოკები, „შესაძლებელია / არა“ + მიზეზები |
| `POST /distribution/pool/operators/{id}/return` (აკრეფილი დასტური `დაბრუნება #id`) | ღილაკი |
| `POST /distribution/pool/uploads/{id}/rollback` (აკრეფილი დასტური `წაშლა #id`) | ღილაკი |

**`pool.html`-ის კონტექსტი** (Backend აწვდის, UI ხატავს; PID — არსად):
`overview` = `{open, blocks, singles, by_zone: [{zone, open}], by_manager: [{manager_id, name, open}]}` ·
`strata` = `[{mission_id|null, mission_name, zone, manager_id, manager_name, pct, total, given, target}]` (`coverage()`) ·
`settings` · `missions` · `rules` (+ `zone_options`, `sector_options`, `manager_options`) ·
`operators` = `[{id, name, visible, deficit, sent_today, credit, last_refill_at}]` ·
`uploads` = `[{id, created_at, created_by, ranges, item_count, open_left, rolled_back_at}]` · `balance` =
`{singles_share_pct, singles_ratio_pct}` (T-044 §4.3-ის ⚠).
**options** — `(value, label)` წყვილების სიები: `zone_options` = `[("43", "<ზონის სახელი>")]`, `sector_options` =
`[("43.12", "43.12 — …")]`, `manager_options` = `[(manager_id, "<სახელი>")]` (წესის `value` მენეჯერზე = id სტრიქონად).
**`rp`** (return plan, §4.8) = `{"operator": {"id", "name"}, "blocks": [{"block_key", "items": int, "returnable": bool,
"touched": [{"item_id", "protocol_number", "cadcode", "why": ["state"|"verdict"|"draft"|"events"|"codes"|"attachment"|
"email"|"review"|"verdict_request"|"preqc"|"feedback"|"delete_request"|"archive"|"decision_change"]}]}]}` — `why` = T-042
`rollback_plan`-ის კოდები (+ `"sent"` — `first_sent_at`).
**შეტყობინება** — არსებული `?ok=` / `?err=` (`common.render` აწვდის `ok` / `err`-ს).
**ოპერატორის სია** (`qc/list.html` → `qc/_pool_banner.html`): `pool_filling: bool`, `pool_poll: {url: "/qc/pool/refill",
retry_after: int} | None` — კონტექსტში **მხოლოდ** `QCP_DIST_POOL=1`-ზე და არა View As-ში (P1-3); polling — `static/js/pool.js`.
**PID-ის რედაქტირება** (T-045 §8, `admin/_pid_edit.html`, `admin/user_edit.html`-ში): `pid_edit = {url:
"/admin/users/{id}/personal-id", has_pid: bool, masked: mask_pid(...), duplicate: int, err: str|None}`; POST → redirect
`/admin/users/{id}?ok=…` / `?err=…`.

## 8. 🔐 PID — T-045

ყველაფერი `pid-vault-v1.md`-ის მიხედვით: `dist_pool_pids` (HMAC + AES-GCM), მიცემისას → `item_person_pids`, დაბრუნებისას →
უკან CASCADE-მდე, გაუქმებისას CASCADE. `record` / `response` / audit / events / UI / ექსპორტი / ლოგი — PID არასოდეს.
`QCP_DIST_STORE_PID=1` + საცავი მზად არ არის → `/pool` და `/runs` 503 `pid_vault`.

## 9. წარმადობა

- სამიზნე (PostgreSQL CI): აუზი **10 000 ღია + 50 000 მიცემული** — ერთი `refill` < 300 მწ (საკეტის ლოდინის გარეშე);
  `PUT /pool` 5000 ოქმით ≤ 30 წმ (batch insert, როგორც v1.2).
- ერთი `GROUP BY block_key` აგრეგატი (ბლოკის ფაქტები + ფენა) და ერთი `coverage` აგრეგატი; ინდექსები §3.1.
- Render-ის (0.1 CPU) რეალური წარმადობა — ცალკე გაზომვა go-live-მდე (შეიძლება 3–10-ჯერ ნელი იყოს).

## 10. დროშები

| დროშა | ნაგულისხმევი | ეფექტი |
|---|---|---|
| `QCP_DIST_API` | 0 | 0 → `/runs`, `/pool`, `context`, `lookup` — 404 |
| `QCP_DIST_POOL` | 0 | 0 → `/pool` 404, ადმინის გვერდი / polling 404, ძრავა არ მუშაობს. 1 + ცხრილები არ არის → 503 |
| `QCP_DIST_STORE_PID` | 0 | 1 → T-045 სავალდებულოა (fail-closed) |

## 11. მიღების ტესტები (T-044 დოკუმენტის §8-ის 20 ტესტი + ქვემოთ)

**API / lookup:** v1.3 fixture-ის ჰეში (`pool.request.idempotency-key.txt`); 201 / 200 / 409 reused / 409 rolled_back;
კოდი `qc_items`-ში ან აუზში (NBSP / ტაბი / ჰარე) → 409; lookup-ის 5 მდგომარეობა (§2.4); საერთო semaphore `/runs`-თან (503);
`QCP_DIST_POOL=0` → 404; ცხრილები არ არის → 503; `pid_vault` → 503.
**ბლოკის განუყოფლობა (D-1, D-2, D-3):** კონფლიქტური კოდი → `removed` + audit + `total`-იდან ამოვარდნა, დანარჩენი ერთად;
დაბრუნება — მხოლოდ მთლიანი ბლოკი, შეხებული → უარი მიზეზით; მოგვიანებით ატვირთული კოდი → იმავე ოპერატორს (მხოლოდ
პირობებით), credit იზრდება; სხვა შემთხვევაში — ჩვეულებრივ აუზში.
**დაფარვა (D-4):** §4.3-ის მაგალითი ზუსტად; მივლინების ცვლილება → ხელახლა; გადაფარვა → დიდი %; 0% → არაფერი.
**სამართლიანობა (D-5):** refill-all რაუნდებად, დეფიციტის რიგით; შეზღუდული აუზი.
**საკეტი (D-8):** ოპერატორის GET ≤ 2 წმ, დაკავებულზე გვერდი იხსნება + `pool_filling`; polling-ის throttle (30 წმ);
CSRF / როლი / მონაწილე; ფონური ნაკადი არ არის.
**ერთდროულობა** (დამოუკიდებელი სესიები, პროცესის Lock-ების გარეშე, SQLite + PostgreSQL CI): ორი ოპერატორის შევსება →
ერთი ბლოკი ორს არ ხვდება; შევსება / ატვირთვა / დაბრუნება / გაუქმება ↔ `/runs` / Hosted / T-035 / სპორადული / legacy →
თითო კოდზე ერთი ჩანაწერი; დაბრუნება ↔ QC (დრაფტი / კომენტარი / ვერდიქტი / `first_sent_at` / გადანაწილება) ორივე
თანმიმდევრობით.
**საკუთარი ჩანაწერი:** აუზიდან მიცემისას საკუთარი აუზის ჩანაწერი კონფლიქტად არ ითვლება.
**🔐 PID:** T-045 §10 + აუზის ჯაჭვი; გამოგონილი PID არსად (გვერდები, polling-ის პასუხი, ადმინის გვერდი, ექსპორტი, audit,
events, `record`, `response`, ლოგი).
**regression:** v1.2-ის ყველა ტესტი (Desktop v1.2 თავსებადობა); T-043; არსებული სუიტა (SQLite + PostgreSQL).
**წარმადობა:** §9.

## 12. ეტაპები და დამოკიდებულებები

1. T-043 — საბოლოო QA → იმპლემენტაციის საწყისი HEAD.
2. **T-045** — PID-ის საცავი (lead: `requirements.txt` `cryptography`, `config.py` გასაღებები; Backend: `pid_vault`,
   `item_person_pids`-ის სვეტები, `link_by_pid`, `pid_rotate`) → QA. **T-042-ის go-live-ის წინაპირობაც** (STORE_PID=1).
3. **T-044 Backend A** — ცხრილები + migration, `/pool`, lookup, `cad_guard`-ის აუზი, ატვირთვის გაუქმება → QA.
4. **T-044 Backend B** — ძრავა (§4), გამოძახების წერტილები (§5), polling endpoint, ადმინის POST-ები, წარმადობა; **UI**
   (`pool.html`, ოპერატორის ბანერი + polling) — პარალელურად, §7-ის კონტრაქტით → QA (SQLite + PostgreSQL CI).
5. ერთობლივი ლოკალური ტესტი — §13 + `migrate_dist_pool.py --apply`, `QCP_DIST_POOL=1`, სინთეტიკური გასაღებები (T-045).
6. Go-live — მხოლოდ ლუკასა და სალომეს თანხმობით (merge-ების რიგი: T-042 → T-043 → T-045 → T-044; migration-ები;
   env: `QCP_DIST_API`, `QCP_DIST_POOL`, `QCP_DIST_STORE_PID=1` + T-045 გასაღებები; ერთი worker; Render-ის წარმადობა).

## 15. v1.3.2 — P2-ების გადაწყვეტა (2026-11-25; ბიზნესქცევა — ლუკას საბოლოო თანხმობით)

### P2-1 — AAD-ის გარანტია

AAD = `"qcp-pid-v1|" + pid_idx + "|" + enc_key_id` (T-045 §5). **გარანტია:** ciphertext მიბმულია **ანაბეჭდსა და გასაღებზე**,
**არა** კონკრეტულ DB რიგზე. ამიტომ: (ა) ciphertext-ის დაზიანება → `InvalidTag`; (ბ) სხვა ანაბეჭდთან / სხვა `enc_key_id`-თან
შეერთება → `InvalidTag`; (გ) **სრული პაკეტის** (`pid_idx`, `idx_key_id`, `pid_enc`, `enc_key_id`) გადატანა `dist_pool_pids` ↔
`item_person_pids` — **ნებადართულია** და გაშიფვრას არ საჭიროებს. სხვა ადამიანის სრული პაკეტის სხვა რიგში ჩასმას
კრიპტოგრაფია ვერ აღმოაჩენს — ამას იცავს DB-ზე წვდომის კონტროლი და ტრანზაქციული ლოგიკა (გადატანა მხოლოდ
`give` / `return`-ში, საერთო საკეტით). ტესტები: დაზიანება; არასწორი ანაბეჭდი / გასაღები; ნებადართული გადატანა pool ↔ item.

### P2-2 — გაუქმებული ატვირთვა / removed

| სიტუაცია | ქცევა |
|---|---|
| ატვირთვის გაუქმება | ღია (`open`) ჩანაწერები იშლება; **მიცემული** (`assigned`) ოქმები ოპერატორებთან რჩება, ისტორია — უცვლელი |
| გაუქმებული ატვირთვის მიცემული ოქმის შემდგომი დაბრუნება (§4.8) | **საბოლოო (ლუკა):** QC ოქმი **და** აუზის ჩანაწერი ორივე იშლება, ერთ ჩაკეტილ ტრანზაქციაში, audit `pool_returned` (`deleted_cancelled: n`) — ხელახალი განაწილება გაუქმებული აუზიდან არ ხდება; კოდი თავისუფლდება, lookup ცარიელია, **ახალი** `upload_key`-ით ატვირთვა დასაშვებია. PID-ის პაკეტი (P2-4): `dist_pool_pids` CASCADE-ით იშლება აუზის ჩანაწერთან ერთად — ეს არის **ავტორიზებული** წაშლა (ოქმის აუზიდან სამუდამოდ გატანა), არა STORE_PID=0-ის შედეგი |
| `removed` (D-1 კონფლიქტი) | რჩება **ისტორიულ მტკიცებულებად**; ავტომატურად **არ** აღდგება |
| კონფლიქტური QC ოქმი მოგვიანებით წაიშალა და აქტიური დაკავება აღარ არის | **ახალი** `upload_key`-ით ხელახალი ატვირთვა დასაშვებია → **ახალი** `dist_pool_items` რიგი; ძველი `removed` / `withdrawn` უცვლელი |

**uniqueness:** `cad_key` — partial UNIQUE `WHERE status != 'removed'`. **cad_guard:** ბლოკავს `qc_items` (ნებისმიერი) +
`dist_pool_items` (`status != 'removed'`); `removed` — არა. **lookup:** `state = "pool"` მხოლოდ `open`; `assigned` —
`qc_items`-ით; `removed` — არ ჩანს (თუ `qc_items`-ში კოდი არის — ის ჩანს).

### P2-3 — გადანაწილება (reassign)

- მიმდინარე მფლობელობის **ავტორიტეტული წყარო** — `qc_items.operator_id` (არა თავდაპირველი `assigned_to_id`). ძრავა,
  return-plan და დაბრუნება მფლობელს `qc_items`-ით ადგენენ (JOIN `dist_pool_items.qc_item_id`).
- `dist_pool_items.assigned_to_id` **სინქრონულია**: არსებული `reassign` მოქმედება (workflow) იმავე ტრანზაქციაში ანახლებს
  `assigned_to_id`-ს, თუ ოქმი აუზიდანაა (ცხრილი არსებობს — სხვაგვარად არაფერი).
- D-3 (§4.5 (ა)): ბლოკის აუზიდან მიცემული **გაუვლელი** ოქმების მიმდინარე ოპერატორი **ზუსტად ერთია** და აქტიური მონაწილეა →
  ახალი კოდები მას (დანარჩენი D-3 პირობებით); **რამდენიმე** ოპერატორი → არცერთს, ახალი კოდები ჩვეულებრივ აუზში.
- დაბრუნება (§4.8) — ოპერატორის **მიმდინარე** ოქმები; გადანაწილებული ოქმი ისედაც „შეხებულია“ (`events`) და არ ბრუნდება.

### P2-4 — `QCP_DIST_STORE_PID=0`

`0` = **ახალი** PID-ის შენახვის გამორთვა (`/runs`, `/pool` PID-ს აღარ წერს), **არა** არსებულის წაშლა. არსებული დაშიფრული
მონაცემის წაშლა — **მხოლოდ** ცალკე ავტორიზებული სკრიპტით და ლუკა + სალომეს თანხმობით (საბოლოო). არსებული დაშიფრული
პაკეტები **ინარჩუნება** და `give` / `return`-ისას **გადადის** (გადატანა გაშიფვრას არ საჭიროებს — P2-1 (გ)). გადატანა ვერ
მოხერხდა → **fail-closed**: მთელი ტრანზაქცია rollback (წყაროს პაკეტი არასოდეს იშლება ასლის გარეშე); ჩუმი დაკარგვა —
არა. გასაღებები არ არის (`pid_vault` არ არის მზად) → გადატანა მაინც მუშაობს; PID-ით ხელახალი მიბმა (D-7) — გამოტოვება
(სახელის წესი), PID-ის დაკარგვის გარეშე.

### UI (a8a59bd) და View As

UI-ის ინტერფეისი — §7 (უცვლელი); View As-ში UI ქმედებებს / ბანერს / polling-ს არ ხატავს. **სერვერი:** View As-ში ყველა
POST / PUT / PATCH / DELETE ცენტრალურად იბლოკება (`main.csrf_guard` → `security.view_as_blocks`, დაშვებულია მხოლოდ
`/view-as/stop`, `/logout`) — ანუ `/qc/pool/refill`, `/distribution/pool/*` POST-ები ავტომატურად; GET-ზე refill — **არა**
(`ctx.viewer` → მხოლოდ კითხვა, P1-3). ხელით განაწილების არცერთი write View As-ში არ დაიშვება.

**დამატებითი მიღების ტესტები:** P2-1 (სამი შემთხვევა); P2-2 (გაუქმებული ატვირთვის მიცემული ოქმის დაბრუნება → QC ოქმი და
აუზის ჩანაწერი იშლება, audit, lookup ცარიელი, ახალი `upload_key`-ით ატვირთვა 201; `removed` რჩება; კონფლიქტის წაშლის შემდეგ
ახალი ატვირთვა → ახალი რიგი; აქტიური დუბლიკატი → partial unique / 409); P2-3 (reassign → `assigned_to_id`
სინქრონი; ერთი / რამდენიმე მიმდინარე ოპერატორი D-3-ში); P2-4 (STORE_PID=0-ზე give / return პაკეტს გადაიტანს; გადატანის
შეცდომა → rollback, წყარო უცვლელი); View As (GET არაფერს წერს; POST-ები 403/blocked).

## 14. v1.3.1 — Codex-ის P1-ების შესწორება (2026-11-25)

| # | შესწორება | სად |
|---|---|---|
| P1-1 | PID-ის ანაბეჭდი — `"pv1-"` + SHA-256 hex = **68** სიმბოლო; ორივე საცავში `String(68)` (model, migration, validation) | T-045 §4 |
| P1-2 | დაბრუნება: PID-ის კოპირება → `qc_item_id`-ის FK-ის გათავისუფლება → QC ოქმის წაშლა; ერთი ჩაკეტილი ტრანზაქცია, სრული rollback | §4.8.4 |
| P1-3 | View As: auto-refill, polling-ის ჩაწერა და ნებისმიერი ავტომატური განაწილება აკრძალულია სერვერზე; GET — მხოლოდ კითხვა | §5 |
| P1-4 | `give` → `GiveResult(given, removed)`; credit / deficit / coverage / კანდიდატები — რეალური შედეგით | §4.5, §4.6 |
| P1-5 | `block_key` — სერვერის canonical (`algo.block_key(norm_code(cadcode))`); შეუსაბამობა → 422 `block_key_mismatch`, ჩაწერის გარეშე | §2.1, §2.2.6 |

მიღების ტესტები (§11-ს ემატება): P1-1 — 68-სიმბოლოიანი ანაბეჭდი ორივე ცხრილში ინახება / იძებნება; P1-2 — დაბრუნების ყოველ
ნაბიჯზე შეცდომის ინექცია → სრული rollback (PID / აუზი / ოქმი უცვლელი); P1-3 — View As-ში GET არაფერს წერს, POST 403;
P1-4 — ბლოკი, რომლის ნაწილი `removed`-ია → credit / need / coverage = რეალური `given`; P1-5 — არასწორი `block_key` → 422,
ცხრილები უცვლელი; `null` → canonical.

## 13. ცვლილებები v1.2 → v1.3

1. ახალი: `PUT /pool/{upload_key}` (§2), `pool.*` schema / fixtures, ატვირთვის გაუქმება (§2.5).
2. `lookup`: `state = "pool"` მხოლოდ ღია აუზის ჩანაწერზე (§2.4).
3. ცხრილები `dist_pool_*` (§3), ძრავა (§4), შევსების გამოძახება / polling (§5), დაცვის გაფართოება (§6), ადმინის
   ინტერფეისი (§7).
4. PID — T-045 (`pid-vault-v1.md`): v1.2 §10-ის „ღია ტექსტი `item_person_pids`-ში“ იცვლება HMAC + AES-GCM-ით.
5. v1.2-ის `/runs` — უცვლელი.
