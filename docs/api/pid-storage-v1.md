# T-045 — შემსრულებლის პირადი ნომრის შენახვა — კონტრაქტი v1 (საბოლოო)

**სტატუსი:** ლუკასა და სალომეს საბოლოო შეთანხმება, 2026-11-25. **ცვლის:** `pid-vault-v1.md`. ის გაუქმებულია: არ არის
HMAC, AES-GCM, გასაღებები, როტაცია და 503 `pid_vault`. Desktop-ის payload უცვლელია.
**კოდი:** `app/services/pid_store.py`, `app/models.py` (`ItemPersonPid`, `DistPoolPid`).

## 1. ცხრილები (migration-only: `migrate_dist_api.py`, `migrate_dist_pool.py`)

| ცხრილი | სვეტები |
|---|---|
| `item_person_pids` | `item_person_id` PK/FK → `item_people.id` ON DELETE CASCADE · `personal_id` String(11) NOT NULL, index · `created_at` |
| `dist_pool_pids` | (`pool_item_id`, `position`) PK · `pool_item_id` FK → `dist_pool_items.id` ON DELETE CASCADE · `personal_id` String(11) NOT NULL, index · `created_at` |

Production-ზე ეს ცხრილები ჯერ არ არსებობს. ისინი migration-ით იქმნება უკვე ამ სქემით.

## 2. ნორმალიზაცია

whitespace იშლება; დაიშვება მხოლოდ 9–11 ციფრი (წინა ნულები რჩება). სხვა მნიშვნელობა → `None` (არ ინახება).

## 3. `QCP_DIST_STORE_PID`

- **`1`** — ინახება ღია ტექსტად (`item_person_pids` / `dist_pool_pids`).
- **`0`** — ახალი PID არ ინახება; არსებული ჩანაწერი რჩება და არ იშლება.
- **ორივე რეჟიმში:** მიბმა PID-ით მოთხოვნის დროს მუშაობს. აუზიდან გადატანა (pool → item → pool) და CASCADE არ იცვლება — თუ PID-ის ჩანაწერი არსებობს, ის რიგთან ერთად გადადის.

## 4. D-7 — მიბმა

**წესი:** `normalize(PID) = normalize(users.personal_id)`; მიბმა ხდება, როცა ნომერი ზუსტად ერთ აქტიურ surveyor / field_manager-ს აქვს.

- **დუბლიკატი:** PID-ით არ მიება — მოქმედებს სახელის წესი. იწერება audit `pid_link_ambiguous` (`{user_id, accounts}`), PID-ის გარეშე.
- **რა ივსება:** მხოლოდ ცარიელი `item_people.user_id`. არსებული მიბმა არასოდეს იცვლება.
- **როდის ხდება:**
  - Desktop-ის `/runs`;
  - აუზიდან მიცემისას — ხელახალი მიბმა;
  - ადმინის მიერ `personal_id`-ის ცვლილებისას (`link_by_pid`).

## 5. ადმინის რედაქტირება

`POST /admin/users/{id}/personal-id`:
- მხოლოდ admin, `same_origin` (CSRF); View As-ში ცენტრალურად იბლოკება;
- ეკრანზე მხოლოდ ბოლო 4 ციფრი ჩანს;
- audit `user_personal_id_set` — `{user_id, had_pid}`, PID-ის გარეშე;
- შეცდომაში და redirect-ში მნიშვნელობა არ ბრუნდება.

## 6. 🔐 სად არასოდეს ჩანს

UI (ყველა გვერდი), API პასუხი, Excel / CSV ექსპორტი, `audit_log`, `qc_events.data`, `dist_pool_items.record`,
`dist_api_runs.response` / `dist_pool_uploads.response`, ლოგი, შეცდომის ტექსტი (422 / 500 / SQL). `__repr__` PID-ს არ ბეჭდავს.
**PID-ით ძებნა** — UI-სა და API-ში არ არსებობს; მხოლოდ შიდა მიბმა (§4).

## 7. რა გაუქმდა

- `pid_idx`, `idx_key_id`, `pid_enc`, `enc_key_id`;
- `QCP_PID_*` გასაღებები;
- `services/pid_vault.py`, `scripts/pid_rotate.py`;
- 503 `pid_vault`;
- `cryptography` dependency — სხვა ფუნქციონალი მას არ იყენებს.
