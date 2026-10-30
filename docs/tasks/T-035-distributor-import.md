# T-035 · Distributor-ის Excel-ის იმპორტი (MVP)

| | |
|---|---|
| **შემსრულებელი** | backend + ui + qa |
| **სტატუსი** | 📝 ბრიფი |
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

…

## 3. ტესტის ოქმი — qa (Codex)

…

## 4. ჩაბარება — lead

…
