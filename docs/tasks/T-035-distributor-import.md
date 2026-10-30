# T-035 · Distributor-ის Excel-ის იმპორტი (MVP)

| | |
|---|---|
| **შემსრულებელი** | backend + ui + qa |
| **სტატუსი** | ✍️ პრომპტი მზადაა |
| **ბრენჩი** | `backend/T-035-distributor-import` · `ui/T-035-import-page` · `qa/T-035-import-tests` |
| **შექმნა** | 2026-10-30, lead (დროებით — სალომეს ui Claude) |

სტატუსები: 📝 ბრიფი → ✍️ პრომპტი მზადაა → 👀 ჩასაბარებელი → ✅ ჩაბარდა · ↩ დაბრუნდა · ⛔ დაბლოკილი

## 1. ბრიფი — lead

**მიზანი:** NAPR_Distributor-ის მიერ უკვე გაკეთებული განაწილება (Excel) Pilot-ში შემოვიდეს **ზუსტად ისე, როგორც არის**.
შემთხვევითი განაწილება არ ხდება. არსებული ოქმი, მისი შეფასება, სტატუსი და ისტორია არ იცვლება.

**შედის:** ატვირთვა → გადახედვა (ბაზაში არაფერი იწერება) → დადასტურება „ეს საბოლოო, შესრულებული განაწილებაა“ → ახალი ოქმების ჩაწერა
→ ანგარიში და აუდიტი; Pilot-ის მონაწილეების სია (ადმინი ირჩევს).

**არ შედის:** Google Sheets-თან კავშირი; ძველი შეფასებების გადმოტანა; `legacy_import.py`-ის ცვლილება; განაწილების ალგორითმი;
`models.py`-ის ცვლილება (მიგრაცია არ სჭირდება); ოქმების რაოდენობის ცხრილი (`cad_protocol_counts`, T-017); რეალური ფაილის ატვირთვა.

### 1.1 შემავალი ფორმატი (დადასტურებული — Distributor-ის `app/excel_export.py`)

- `.xlsx`, ≤ 10 MB, ≤ 50 000 მონაცემის ხაზი; ფურცელი **`განაწილება`**; 1-ლი ხაზი — სათაურები, მონაცემი — მე-2 ხაზიდან.
- სათაურები **ზუსტად ამ რიგით** (შედარება ჰარეების ნორმალიზებით). სხვა რიგი, აკლებული ან ზედმეტი სვეტი — **მთელი ფაილი უარყოფილია**:

| სვ. | სათაური | ველი | წესი |
|---|---|---|---|
| A | ნახაზის შეტანის დრო | `drawing_at` | `დდ.თთ.წწწწ სს:წწ:წწ` ტექსტი ან Excel-ის თარიღი; ვერ წაიკითხა → ცარიელი (შეცდომა არ არის) |
| B | საკადასტრო | `cadcode` | ჰარეები ნორმალიზდება; ცარიელი ან > 64 სიმბოლო → `invalid_cadcode` |
| C | ბლოკი | `block_key` | ცარიელია → `algo.block_key(cadcode)` |
| D | პირველი ოქმის N | `protocol` | რიცხვი / `"1234567.0"` / ტექსტი → `str(int(round(float(x))))`; შედეგი `^\d{4,9}$` თუ არ არის → `invalid_protocol` |
| E | ოქმების რაოდენობა | `protocol_count` | მხოლოდ ინახება მოვლენის `data`-ში |
| F | ამზომველი | `surveyor` | `ItemPerson(kind=surveyor)`: მომხმარებელი `People.get`-ით, ვერ იპოვა → ნედლი სახელი. **ახალი მომხმარებელი არ იქმნება** |
| G | მენეჯერი | `manager` | სავალდებულო; იხ. 1.2 |
| H | კონტროლის სპეციალისტი | `operator` | სავალდებულო; იხ. 1.2 |

- სრულიად ცარიელი ხაზი ჩუმად გამოტოვდება (`blank`, ითვლება).
- **უნიკალური გასაღები:** (`protocol`, `cadcode`) = `qc_items.uq_item_protocol_cad`.

### 1.2 ადამიანები და Pilot-ის მონაწილეები

- სახელი → მომხმარებელი: `services.seed.People` (`name_key` + `person_aliases`). **არასოდეს** `People.ensure` — იმპორტი მომხმარებელს არ ქმნის.
- მონაწილეები — `Setting` გასაღებით **`pilot_import_people`** = `{"operators": [user_id…], "managers": [user_id…]}`.
  ცვლის მხოლოდ ადმინი, იმპორტის გვერდიდან. ოპერატორად ირჩევა მხოლოდ აქტიური `qc_operator` როლით, მენეჯერად — აქტიური `field_manager`.
  🔐 რეალური სახელები კოდში, ტესტში, fixture-სა და git-ში არ იწერება — მხოლოდ ბაზაში.
- H ცარიელი → `empty_operator`; ვერ მოიძებნა → `unknown_operator`; მოიძებნა, სიაში არ არის → `out_of_pilot_operator`. იგივე G-სთვის (`*_manager`).

### 1.3 ხაზის შედეგები (დახურული სია — `domain.IMPORT_OUTCOMES`, lead ამატებს)

| კოდი | როდის | რა ხდება |
|---|---|---|
| `new` | გასაღები ბაზაში არ არის, ყველაფერი ვალიდურია | იქმნება |
| `same` | არსებობს, იგივე ოპერატორი და მენეჯერი | გამოტოვდება (განმეორებითი იმპორტი) |
| `conflict_operator` | არსებობს, სხვა ოპერატორით | არ იცვლება, ანგარიშშია |
| `conflict_manager` | არსებობს, იგივე ოპერატორი, სხვა მენეჯერი | არ იცვლება, ანგარიშშია |
| `locked` | არსებობს და `state ≠ pending` ან `verdict`/`draft_saved_at` შევსებულია | არ იცვლება (შეფასება დაცულია) |
| `dup_in_file` | ფაილში ორჯერ, იგივე ოპერატორი/მენეჯერი | ერთად ითვლება |
| `dup_in_file_conflict` | ფაილში ორჯერ, სხვადასხვა ოპერატორი/მენეჯერი | **ორივე** უარყოფილი |
| `invalid_protocol`, `invalid_cadcode` | 1.1 | უარყოფილი |
| `empty_operator`, `unknown_operator`, `out_of_pilot_operator` | 1.2 | უარყოფილი |
| `empty_manager`, `unknown_manager`, `out_of_pilot_manager` | 1.2 | უარყოფილი |
| `blank` | ცარიელი ხაზი | ჩუმად |
| `race_skipped` | დადასტურებისას სხვამ უკვე ჩაწერა (unique) | გამოტოვდება |

რიგი: ჯერ ხაზის ვალიდაცია (ცარიელი/არასწორი/ადამიანები), მერე ფაილის შიდა დუბლიკატი, ბოლოს ბაზასთან შედარება.

### 1.4 ახალი ოქმის ჩანაწერი (`new`)

`QcItem(protocol_number, cadcode, kind=systematic, state=pending, block_key, zone=algo.zone_of, sector=algo.sector_of,
drawing_date=A, protocol_creator_name=F, protocol_creator_id=People.get(F)?.id, operator_id=H, field_manager_id=G, assigned_at=now,
distribution_run_id=None)` + `item_people` (ამზომველი F — primary; მენეჯერი G — primary) +
`QcEvent(action="assigned", to_state=pending, actor=ამტვირთველი, data={"source": "napr_distributor_xlsx", "import_run": id, "row": N, "protocol_count": E})`.

ხილვადობა უცვლელია (`app/scope.py`): ოპერატორი ხედავს მხოლოდ `operator_id = მე`; საველე მენეჯერი — ველზე გაგზავნის შემდეგ.

### 1.5 გადახედვა და დადასტურება

- **ფაილი:** ატვირთვა → `tempfile` (`QCP_DATA_DIR/tmp`) → წაკითხვა → `finally: unlink`. ფაილი და მისი ასლი არსად რჩება.
  ინახება მხოლოდ: სახელი, ზომა, SHA-256.
- **გადახედვა:** მხოლოდ `SELECT`. შედეგი სერვერის მეხსიერებაში (30 წთ, token, **მიბმულია ამტვირთველზე** — სხვა ვერ დაადასტურებს).
  იგივე SHA-256-ის ფაილი უკვე დადასტურებულია → გაფრთხილება (`duplicate_of_run`), დაბლოკვა — არა (შედეგი მაინც `same` იქნება).
- **დადასტურება:** სავალდებულო ჩეკბოქსი `final_confirmed=1` — ტექსტი: „ვადასტურებ, რომ ეს ფაილი Distributor-ში **საბოლოოდ შესრულებულ**
  (კონტროლის ცხრილში ჩაწერილ) განაწილებას შეესაბამება და არა მხოლოდ გადახედვას“. მის გარეშე — უარი, ბაზაში არაფერი.
  - ერთ ტრანზაქციაში: ხელახლა კლასიფიკაცია მიმდინარე ბაზით (preview-ს შემდეგ რამე შეიძლება შეიცვალა) → მხოლოდ `new` → თითო ხაზი
    `begin_nested()`-ში; `IntegrityError` → `race_skipped`.
  - იგივე token-ით მეორე დადასტურება აბრუნებს იმავე იმპორტს (ახალს არ ქმნის).
  - `ImportRun(kind="distributor_xlsx", source={filename, size, sha256, sheet, uploaded_by, final_confirmed: true,
    confirmed_text, confirmed_at}, report=<1.6-ის შედეგი>, item_count=created)`.
  - `audit(db, user, "distributor_import_confirmed", "import_run", run.id, detail={sha256, filename, counts, final_confirmed: true})`.
  - PostgreSQL-თან თავსებადი: მხოლოდ ORM, SQLite-ის სპეციფიკური SQL — არა.

### 1.6 კონტრაქტი (backend ↔ ui)

უფლება: `require(D.QC_MANAGER, D.ADMIN)`; მონაწილეების შეცვლა — მხოლოდ `D.ADMIN`. სხვა როლი → 403 (როგორც `/distribution`).

| route | შედეგი | შაბლონი და ცვლადები |
|---|---|---|
| `GET /distribution/import` | გვერდი | `distribution/import.html`: `participants`, `candidates` (ადმინს), `runs` (ბოლო 20 `ImportRun`), `can_edit_participants` |
| `POST /distribution/import/preview` (multipart `file`) | partial | `distribution/_import_preview.html`: `pv` ან `err` |
| `POST /distribution/import/confirm` (`token`, `final_confirmed`) | redirect | → `/distribution/import/runs/{id}` (`ok`) ან `/distribution/import` (`err`) |
| `GET /distribution/import/runs/{id}` | შედეგი | `distribution/import_run.html`: `run`, `report` |
| `POST /distribution/import/participants` (`operators[]`, `managers[]`) | redirect | მხოლოდ ადმინი |

ქვე-ნავიგაცია: `routes/distribution.py`-ის ჩანართებში დაემატება `("/distribution/import", "იმპორტი", "import")`.

**`pv` / `report` (dict):**
```
token, filename, size, sha256, sheet, rows_total, duplicate_of_run: int | None, expires_at (მხოლოდ pv)
counts:   {<outcome>: int}                           # ყველა კოდი 1.3-დან, 0-ებიც
matrix:   [{operator_id, operator, manager_id, manager, new: int, same: int}]   # ოპერატორი × მენეჯერი
samples:  {<outcome>: [{row, protocol, cadcode, operator, manager, detail}]}     # ≤ 50 თითოზე, `blank`-ის გარეშე
participants: {operators: [[id, name]], managers: [[id, name]]}
created, race_skipped                                # მხოლოდ report
```
ui იწყებს ამ ფორმის ყალბ dict-ზე და backend-ს არ ელოდება.

**ფაილები (ზონა):**
- **lead:** `docs/tasks/T-035-*.md`, `docs/TASKS.md`, `app/domain.py` (`IMPORT_OUTCOMES` — კოდი → ქართული წარწერა, `PILOT_IMPORT_SETTING`).
- **backend:** ახალი `app/services/distributor_import.py` (`read_file`, `classify`, `prepare`, `get_preview`, `confirm`),
  ახალი `app/routes/distributor_import.py`, `app/main.py` (router), `app/routes/distribution.py` (მხოლოდ ჩანართის ხაზი).
  ბირთვი (`classify`/`confirm`) იღებს ნორმალიზებულ ხაზებს და არა Excel-ს — მომავალი წყაროსთვის (S2b).
- **ui:** ახალი `app/templates/distribution/import.html`, `_import_preview.html`, `import_run.html`; `app/static/css/app.css`
  (ცალკე სექცია); `app/static/js/app.js` — მხოლოდ თუ საჭიროა (ჩეკბოქსი → ღილაკის ჩართვა).
- **qa:** ახალი `tests/distributor_fixtures.py`, `tests/test_distributor_import.py`, `scripts/smoke_distributor_import.py`.

### 1.7 სინთეტიკური fixture-ები (qa — `tests/distributor_fixtures.py`, openpyxl-ით `tmp_path`-ში)

🔐 მხოლოდ გამოგონილი: ადამიანები „ოპერატორი ა/ბ/გ“, „მენეჯერი ა/ბ/გ“, „ამზომველი 01…“; ოქმი `9000001…`; კოდი `999.01.01.01.001.001…`.

| # | ფაილი | მოსალოდნელი |
|---|---|---|
| F1 | 20 ხაზი, 2 ოპერატორი × 2 მენეჯერი, ყველა ვალიდური | 20 `new`, matrix 4 უჯრა |
| F2 | D: `9000001`, `9000002.0`, `"9000003"`, `9000004.4` | ოთხივე ნორმალიზდება |
| F3 | G ან H ცარიელი (Distributor-ის „მენეჯერის გარეშე“) | `empty_*` |
| F4 | უცნობი სახელები; სახელი ზედმეტი ჰარეებით | `unknown_*`; ჰარეები — ემთხვევა |
| F5 | „ოპერატორი გ“ / „მენეჯერი გ“ — ბაზაშია, სიაში არა | `out_of_pilot_*` |
| F6 | ერთი გასაღები ორჯერ: იგივე / სხვა ოპერატორი | `dup_in_file` / `dup_in_file_conflict` |
| F7 | ფურცლის სხვა სახელი | ფაილი უარყოფილი |
| F8 | სათაური აკლია / გადარქმეულია / რიგი შეცვლილია / მე-9 სვეტი | ფაილი უარყოფილი |
| F9 | ცარიელი ხაზები შუაში და ბოლოს | `blank`, შეცდომა არა |
| F10 | D=`ABC`, B ცარიელი | `invalid_*` |
| F11 | ბაზაში უკვე: იგივე op/mgr · სხვა op · სხვა mgr · შეფასებული · draft | `same` · `conflict_operator` · `conflict_manager` · `locked` · `locked` |
| F12 | 10 000 ხაზი | გადახედვა < 10 წმ |
| F13 | `.xls`/`.csv`/დაზიანებული/> 10 MB | უარი, გასაგები შეცდომით |

**დასრულების პირობა** (ტესტირებადი):
1. QC ოპერატორი, საველე მენეჯერი, ამზომველი, კოორდინატორი, უფროსი — ოთხივე route-ზე 403; მონაწილეებს მხოლოდ ადმინი ცვლის.
2. F1–F13 ზუსტად 1.3-ის შედეგებს იძლევა.
3. გადახედვა ბაზაში **არაფერს** წერს (ყველა ცხრილის რაოდენობა უცვლელია) და ატვირთული ფაილი დროებით საქაღალდეში არ რჩება (წარმატებისა და შეცდომის დროსაც).
4. `final_confirmed`-ის გარეშე დადასტურება უარყოფილია და ბაზაში არაფერი იცვლება.
5. იგივე ფაილის მეორე იმპორტი: 0 ახალი, ყველა `same`; იგივე token-ით ორი დადასტურება → ერთი `ImportRun`.
6. არსებული ოქმის ყველა ველი, `qc_events` და `item_people` იმპორტის შემდეგ ბაიტ-ბაიტ უცვლელია (F11).
7. იმპორტის შემდეგ „ოპერატორი ა“ `/qc`-ში და API-ში ხედავს მხოლოდ თავის ოქმებს; „ოპერატორი ბ“-ს ოქმი → 404.
8. `ImportRun.source.final_confirmed = true` და `audit_log`-ში `distributor_import_confirmed` (SHA-256-ით).
9. იმპორტი ახალ მომხმარებელს არ ქმნის (`users` რაოდენობა უცვლელია).
10. pytest სრულად მწვანეა; F1, F5, F6, F11 გადის PostgreSQL-ზეც (`QCP_TEST_DATABASE_URL`, თუ ხელმისაწვდომია — სხვა შემთხვევაში qa წერს „არ შემოწმდა“).
11. smoke: ყველა როლი, ყველა გვერდი — შეცდომა 0.

**ჩაბარებისას შევამოწმებ:** უსაფრთხოება — ფაილი არ ინახება, უფლებები, აუდიტი, რეალური სახელი/ნომერი git-ში 0;
ვიზუალი — გაფრთხილება „მხოლოდ გადახედვის ფაილი“ თვალსაჩინოა, შეცდომები გასაგები ქართულით, 390px და მუქი თემა.

### 1.8 ინტეგრაციის რიგი

0. lead: ეს ბრიფი + `domain.py` → `main` (სალომეს თანხმობით).
1. პარალელურად: backend (სერვისი + route) · ui (შაბლონები ყალბ `pv`-ზე) · qa (fixture-ები + ტესტები, `xfail` სანამ backend არ შევა).
2. backend → qa ამოწმებს → lead აერთიანებს `main`-ში.
3. ui → `main`-იდან განახლება → qa ამოწმებს მთლიანად → lead აერთიანებს.
4. qa: სრული რეგრესია + PostgreSQL → lead: ჩაბარება.

### 1.9 S2b — ძველი შეუმოწმებელი ოქმები კონტროლის ცხრილიდან (გადადებულია)

`legacy_import.import_control` პირდაპირ **არ გამოდგება**: ყველა `is_legacy` ჩანაწერს შლის და თავიდან წერს, ყველა სახელზე მომხმარებელს ქმნის
და შეფასებებს გადმოიტანს. საჭიროა: (1) `fetch_sheets.py`-ით წაკითხვა — სხვა პროექტის token-ით, რეალური მონაცემი `data/raw`-ში
(მხოლოდ ადამიანი უშვებს); (2) ახალი ადაპტერი `row_to_rec`-ით → „შეუმოწმებელი“ (E, I, D ცარიელი) → იგივე `classify`/`confirm` ბირთვი.
ბირთვი T-035-ში ისე იწერება, რომ ეს მხოლოდ ახალი წამკითხველი იყოს. Google Sheets-თან კავშირი — ცალკე თანხმობით.

## 2. პრომპტი შემსრულებლისთვის — qa (Codex)

> ამ ამოცანაზე სამივე პრომპტი lead-მა მოამზადა (სალომეს დავალება, 2026-10-30), რომ სამივე პარალელურად დაიწყოს.
> qa-ს შეუძლია დაამატოს „როგორ“, ბრიფს (ნაწილი 1) არ ცვლის.

**საერთო ყველასთვის**
- რეპო: მხოლოდ `salomedavitashvilii/qc-platforma-pilot` (`origin`). ლუკას რეპო, `apisaiti\*` საქაღალდეები და `qc-pilot\qc-platforma` (ძველი ისტორია) — **არა**.
- Python: `C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-platforma-pilot\.venv\Scripts\python.exe` (შემდეგში `$py`).
- გარემო ყოველ ბრძანებამდე: `$env:QCP_AGENT = "1"`; `$env:QCP_DATA_DIR = "C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-demo-data\<როლი>"`;
  `$env:QCP_PORT` — backend `8301`, ui `8302`, qa `8303`. სერვერი: `& $py scripts\run_local.py --no-browser` (`--reload`-ის გარეშე).
- 🔐 მხოლოდ გამოგონილი მონაცემი. რეალური Distributor Excel, `*.sqlite`, `config.json`, Google Sheets, Production — **არა**. რეალური მომხმარებელი არ იქმნება.
- საერთო კონტრაქტი უკვე `main`-შია: `app/domain.py` → `PILOT_IMPORT_SETTING`, `IMPORT_KIND_DISTRIBUTOR`, `IMPORT_SOURCE_DISTRIBUTOR`,
  `IMPORT_OUTCOMES` (17 კოდი), `IMPORT_OUTCOME_STYLE`, `IMPORT_MAX_MB`, `IMPORT_MAX_ROWS`, `IMPORT_SAMPLE_LIMIT`, `IMPORT_FINAL_CONFIRM_TEXT`.
  რამე თუ აკლია — კითხვა lead-ს, `domain.py`-ს თავად არ ცვლი.
- commit: `T-035: <რა>`; push მხოლოდ საკუთარ ბრენჩზე (`git push -u origin <ბრენჩი>`), `--force`/`--no-verify` — არა. `main`-ში — მხოლოდ lead.
- დასრულებისას: `& $py -m pytest -q` მწვანე; საბოლოო პასუხში — HEAD, ტესტების შედეგი, „სხვა როლებისგან სჭირდება“.

### 2.1 Backend Claude — `C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-platforma-pilot-backend`, ბრენჩი `backend/T-035-distributor-import`

ააწყვე ბრიფის 1.1–1.6 ზუსტად. ზონა: ახალი `app/services/distributor_import.py`, ახალი `app/routes/distributor_import.py`,
`app/main.py` (router-ის ჩართვა), `app/routes/distribution.py` (მხოლოდ ჩანართის ერთი ხაზი). სხვა ფაილი — არა.

1. `read_file(path) -> list[dict]` — openpyxl `read_only=True, data_only=True`; ფურცელი `განაწილება`; სათაურების ზუსტი შედარება
   (ჰარეები ნორმალიზდება) — შეუსაბამობისას `ValueError` გასაგები ქართული ტექსტით (რა აკლია / რა ზედმეტია). ხაზი → ნორმალიზებული dict
   (`row, drawing_at, cadcode, block_key, protocol, protocol_count, surveyor, manager, operator`), `> IMPORT_MAX_ROWS` — შეცდომა.
2. `classify(db, rows, participants) -> dict` — **წყაროსგან დამოუკიდებელი ბირთვი** (S2b-სთვის): მხოლოდ `SELECT`, აბრუნებს
   1.6-ის `counts / matrix / samples` და შიდა `items` (`new` ხაზები გადაწყვეტილი `operator_id`/`manager_id`/`creator_id`-ით).
   სახელი → მომხმარებელი `services.seed.People.get` (`People.ensure` — **არასოდეს**). რიგი და შედეგები — 1.3.
3. `prepare(db, path, filename, user) -> pv` — `read_file` + `classify` + SHA-256 + `duplicate_of_run` (წინა `ImportRun`, იგივე hash);
   `_PREVIEWS` (30 წთ, `threading.Lock`, `pv["user_id"]`). `get_preview(token)`.
4. `confirm(db, token, user, role, final_confirmed: bool, request=None) -> ImportRun` — `final_confirmed` არა → `ValueError`;
   token სხვისია / ვადაგასულია → `ValueError`; უკვე დადასტურებული → იგივე `ImportRun`. შიგნით: ხელახლა `classify` მიმდინარე ბაზით →
   მხოლოდ `new` → თითო ხაზი `db.begin_nested()`-ში → `QcItem` + `item_people` + `QcEvent("assigned", data=…)` (1.4);
   `IntegrityError` → `race_skipped`. `ImportRun(kind=IMPORT_KIND_DISTRIBUTOR, source=…, report=…, item_count)` და
   `audit(..., "distributor_import_confirmed", "import_run", run.id, detail=…)`. ერთი `commit`.
5. route-ები 1.6-ის ცხრილით; გვერდები — `render(..., active="distribution", sub="import", subnav=distribution._subnav())`,
   `_subnav()`-ში — `("/distribution/import", "იმპორტი", "import")`. ატვირთვა — როგორც `sporadic_preview`: `IMPORT_MAX_MB`-ის შემოწმება, `tempfile.mkstemp(dir=DATA_DIR/"tmp")`,
   `finally: unlink`. არა-`.xlsx`/დაზიანებული ფაილი → `err` (500 — არა). მონაწილეები — `Setting(PILOT_IMPORT_SETTING)`,
   მხოლოდ `D.ADMIN`; არჩევანი იფილტრება აქტიური `qc_operator` / `field_manager` როლით.
6. შაბლონები ui-ს ზონაა: route-ები დაარენდერე 1.6-ის სახელებით. სანამ ui არ შევა, დროებით გამოიყენე მინიმალური შაბლონი **მხოლოდ შენს ბრენჩზე**
   და commit-ში დაწერე „დროებითი, ui ჩაანაცვლებს“ — ან დაელოდე ui-ს ბრენჩს. merge-ისას ui-ს ვერსია რჩება.
7. საკუთარი სწრაფი შემოწმება — სინთეტიკური xlsx `tmp`-ში (ტესტის ფაილები qa-ს ზონაა, `tests/`-ში არ წერ).

### 2.2 UI Claude — `C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-platforma-pilot-ui`, ბრენჩი `ui/T-035-import-page` (ცალკე სესია, `/role ui`)

დიზაინი „იზოხაზი“ (`DESIGN.md`, სკილი `qc-design`); ახალი დიზაინის სისტემა, CDN, გარე ფონტი — არა. ზონა: ახალი
`app/templates/distribution/import.html`, `_import_preview.html`, `import_run.html`; `app/static/css/app.css` (ცალკე სექცია „T-035“);
`app/static/js/app.js` — მხოლოდ საჭიროებისას.

1. **ატვირთვის გვერდი** (`import.html`, `sporadic.html`-ის სტრუქტურით: `page-head` + `{% include "distribution/_subnav.html" %}`;
   ჩანართს „იმპორტი“ backend ამატებს, `sub="import"`): ფაილის ველი (`accept=".xlsx"`), ლიმიტები
   (`D.IMPORT_MAX_MB`), HTMX `hx-post="/distribution/import/preview"` → `#import-preview`; ბოლო იმპორტების სია (`runs`: თარიღი, ვინ, ფაილი, შექმნილი);
   ადმინს — მონაწილეების ფორმა (`candidates`, ორი სია: ოპერატორები / მენეჯერები, `POST /distribution/import/participants`).
2. **⚠ გაფრთხილება** (ყოველთვის ჩანს, preview-ის თავში): „Distributor იგივე ფაილს გადახედვისთვისაც ქმნის. ფაილის არსებობა არ ამტკიცებს,
   რომ განაწილება შესრულდა.“ `pv.duplicate_of_run` → ცალკე შენიშვნა ბმულით.
3. **preview** (`_import_preview.html`): შეჯამება `counts` — `D.IMPORT_OUTCOMES` წარწერით, `D.IMPORT_OUTCOME_STYLE` ფერით, 0-იანები მკრთალად;
   ოპერატორი × მენეჯერი ცხრილი (`matrix`, `new`/`same`); `samples` — ჩაკეცვადი სექციები (`<details>`) თითო შედეგზე, ხაზის ნომრით და `detail`-ით.
   დადასტურების ფორმა: ჩეკბოქსი `final_confirmed` (`D.IMPORT_FINAL_CONFIRM_TEXT`), ღილაკი „იმპორტი (N ოქმი)“ — გამორთულია, სანამ ჩეკბოქსი
   არ მოინიშნება; `counts.new == 0`-ზე ფორმის ნაცვლად — „შემოსატანი ახალი ოქმი არ არის“. ფარული ველი — `token`. `err` → გასაგები შეცდომის ბლოკი.
4. **შედეგი** (`import_run.html`): იგივე შეჯამება `report`-იდან + `created`, `race_skipped`, ფაილის სახელი, SHA-256 (მოკლედ), ვინ/როდის, დადასტურების ტექსტი.
5. სანამ backend შევა: შაბლონები შეამოწმე ყალბი `pv`/`report` dict-ით (1.6-ის ფორმა; გამოგონილი სახელები) — Jinja-ს რენდერი scratch სკრიპტით, რეპოში არ ინახება.
6. ხელმისაწვდომობა: ცხრილს `caption`/`th scope`, ფერი მარტო არ ატარებს აზრს (ტექსტი + ფერი), ფოკუსი; 390px — ერთი სვეტი, ჰორიზონტალური გადაცდენა 0; მუქი თემა.

### 2.3 Codex QA — `C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-platforma-pilot-qa`, ბრენჩი `qa/T-035-import-tests`

ზონა: ახალი `tests/distributor_fixtures.py`, `tests/test_distributor_import.py`, `scripts/smoke_distributor_import.py`; ამ ფაილის ნაწილი 3.

1. `distributor_fixtures.py`: `make_xlsx(tmp_path, rows, sheet="განაწილება", header=HEADER) -> Path` (openpyxl) და F1–F13-ის მწარმოებლები
   (ბრიფი 1.7). მხოლოდ გამოგონილი: „ოპერატორი ა/ბ/გ“, „მენეჯერი ა/ბ/გ“, `9000001…`, `999.01.01.01.001.001…`. xlsx რეპოში არ ინახება.
2. მომხმარებლები `conftest`-ის სტილით (`db`, `people` fixture) + `Setting(D.PILOT_IMPORT_SETTING)`.
3. ტესტები — დასრულების პირობა 1–11 (ნაწილი 1), თითო პირობას თავისი ტესტი; სერვისის დონეზეც (`prepare`/`confirm`) და HTTP-ზეც (`TestClient`).
   - „გადახედვა არაფერს წერს“ — ყველა ცხრილის `COUNT(*)` წინ/შემდეგ; „ფაილი არ რჩება“ — `DATA_DIR/tmp` ცარიელია (შეცდომის შემთხვევაშიც).
   - F11: არსებული ოქმის სრული ანაბეჭდი (ყველა სვეტი + `qc_events` + `item_people`) წინ/შემდეგ — ტოლი.
   - ხილვადობა: „ოპერატორი ა“ `/qc` და `/api/...` — მხოლოდ თავისი; „ოპერატორი ბ“-ს ოქმი → 404.
   - ერთი token-ით ორი დადასტურება (ორი thread) → ერთი `ImportRun`.
4. სანამ backend-ის ბრენჩი არ შევა: ტესტები `pytest.importorskip("app.services.distributor_import")`-ით — არ ვარდება, გამოტოვდება.
5. PostgreSQL: F1, F5, F6, F11 — თუ `QCP_TEST_DATABASE_URL` არის; არ არის → ოქმში „არ შემოწმდა“ (არ იგონებ შედეგს).
6. ოქმი (ნაწილი 3): ბრენჩი/commit, pytest, smoke, თითო პირობა ✅/❌ მტკიცებულებით.

## 3. ტესტის ოქმი — qa (Codex)

…

## 4. ჩაბარება — lead

…
