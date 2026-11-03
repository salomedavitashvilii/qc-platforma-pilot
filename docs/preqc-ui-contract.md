# Pre-QC Validator — Backend → UI კონტრაქტი

ვისთვის: UI Claude (`pilot/ui-preqc`, `6a7763a`). წყარო: backend ბრენჩი `pilot/preqc-sync-hardening`.
ქულებს, კოდებს და ბლოკირების ლოგიკას UI არ ცვლის — მხოლოდ აჩვენებს.

## 1. ხილვადობა

- Validator-ის მიღებული შედეგები — **მხოლოდ Admin** (`QCP_PREQC_FIELD_VISIBLE` ნაგულისხმევად გამორთულია).
- ოქმის ნომრით დამთხვევა **არ არის** მფლობელობის დადასტურება (payload-ში `cadcode` არ არის).

## 2. კავშირი QC-ის ოქმთან (Admin)

**არ გამოიყენოთ** შენახული `validation.item_id` „დაუკავშირებლის“ დასადგენად — ის მიღების მომენტის მდგომარეობაა.

| სად | ცვლადი | შიგთავსი |
|---|---|---|
| `/preqc` სია (Admin) | `row.item_id` | **წაკითხვისას** დადგენილი: ერთადერთი დამთხვევის QC ID, სხვა შემთხვევაში `None` |
| `/preqc` სია (Admin) | `row.link` | `{kind, count, item_id}` |
| `/preqc/received/{id}`, `/preqc/validator/{item_id}` (Admin) | `preqc_link` | `{kind, count, item_id, range_items}`; ველის როლებზე — `None` |

`kind`:

| `kind` | ტექსტის ნიმუში | შენიშვნა |
|---|---|---|
| `unique` | „ოქმის ნომრით ემთხვევა ოქმს #`item_id` — ხელით დადასტურებული არ არის“ | ბმული `/items/{item_id}` |
| `ambiguous` | „ამ ნომრით `count` შემთხვევაა — ავტომატურად არ მიება, საჭიროა ხელით დადასტურება“ | `item_id = None` |
| `none` | „ამ ნომრით ოქმი QC-ში იმპორტირებული არ არის“ | |
| `none` + `range_items` | „შესაძლოა Excel-ის მრავალოქმიანი ხაზის ნაწილია: #ID … — ავტომატურად არ მიება“ | „პირველი ოქმის N“ + „ოქმების რაოდენობა“ |

ერთი საკადასტრო რამდენიმე ოქმს შეიძლება ფარავდეს — თითოეული ნომერი ცალკე ითვლება.

## 3. ქულა, სტატუსი, ბლოკირება

- `result.score` — Validator-ის **საბოლოო** ქულა, უცვლელად. ითვლის მხოლოდ შიდა, შეწონილ წესებს.
  GIS-ის, REDI-ის ანგარიშებისა და `score: False` წესების ხარვეზი ქულას **არ** ცვლის — სტატუსს და ბლოკირებას ცვლის.
  ⇒ `100/100` და FAIL ერთად მოსალოდნელია (Validator v7, `rules.merge_external`).
- `result.status` — Validator-ის საბოლოო სტატუსი (`fail | review | warn | pass`), უცვლელად.
- `result.blocking` — Validator-მა იპოვა ≥ 1 **კრიტიკული, არა-advisory FAIL** (მისი Hard Gate).
  **QC-ში ინფორმაციულია: ოფიციალურ QC პროცესს არ ცვლის და არ აჩერებს.** (schema-ს აღწერა ამაზე გასწორდა.)
  WARN და UNKNOWN ბლოკირებას არ იწვევს.
- ბლოკირების წესები (UI-ში ჩამოსათვლელი): `findings` სადაც `severity == "fail"` **და** `critical == true`
  **და** `advisory` არ არის `true` (Validator v7 `rules._is_critical` = `crit and not advisory`). advisory FAIL
  Hard Gate-ის მიზეზად **არასოდეს** ჩანს — მაშინაც, თუ schema-ვალიდური payload ორივე დროშას შეიცავს.
  თითოეულზე `official_code` (თუ არის) + `code` (Validator-ის შიდა წესი).
  თუ `result.blocking == true`, მაგრამ ასეთი წესი არ არის — ეს ცხადად ითქმის, მიზეზი არ მოიგონება.
- `result.counts` — Validator-ის finding-ებიდან; შეუსაბამობის შეტყობინება (6a7763a) შენარჩუნდეს.

## 4. კოდები

- `official_code` / `official_title` — ოფიციალური QC კოდი, რომელიც Validator-მა **წინასწარ** მიაკუთვნა
  (მაგ. `REPORT_FIELD` → `PRC-01`, Validator v7 `qc_codes.py`). ეს QC ოპერატორის გადაწყვეტილება არ არის.
- `code` — Validator-ის შიდა წესი. `official_code` შეიძლება იყოს `null` (მაგ. `GIS_GAP`).

## 5. GIS და F2

- `gis.status`: `checked` შემოწმებულია · `partial` ნაწილობრივ შემოწმდა · `unavailable` ვერ შემოწმდა (GIS მიუწვდომელი) · `not_run` არ ჩატარებულა.
  `gis.fail_codes` / `warn_codes` / `unknown_codes` — რა ჩავარდა / გაფრთხილება / რა ვერ შემოწმდა.
- `f2.present` — მხოლოდ F2 ველის **არსებობა**. შინაარსი და ხარისხი არ ფასდება და QC-ში არ იგზავნება.

## 6. დრო და ფილტრები

- `checked_at` payload-ში — ISO-8601 ოფსეტით; ბაზაში `PreqcValidation.checked_at` — UTC (naive).
- ჩვენება — თბილისის დროით (`tbilisi_dt`, 6a7763a).
- `v_day` ფილტრი — **თბილისის დროის კალენდარული დღე** (UTC+4). ⚠️ `_validator_list.html`-ის წარწერა
  „შემოწმების დღე (UTC)“ უნდა გახდეს „შემოწმების დღე (თბილისის დროით)“.
- `v_code` — შიდა **ან** ოფიციალური კოდი, ზუსტი დამთხვევით, რეგისტრისა და ზედმეტი ჰარის მიუხედავად (`doc-01` = `DOC-01`).
