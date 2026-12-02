# ბაზის სრული ექსპორტი IT-სთვის (Oracle) — ინსტრუქცია სალომესთვის

**რას აკეთებს:** Production ბაზას (`qcp_pilot`) **მხოლოდ კითხულობს** და ლოკალურ საქაღალდეში ქმნის ვერსია-ნეიტრალურ
პაკეტს: CSV თითო ცხრილზე, `manifest.json` (რაოდენობები, sha256), `schema.json` (სტრუქტურა) და Oracle 19c DDL +
SQL*Loader ფაილები. ბაზაში **არაფერი იწერება** — კავშირი read-only-ია, ერთ `REPEATABLE READ READ ONLY` ტრანზაქციაში.
სკრიპტი: `scripts/export_full.py`. ცხრილების / სვეტების აღწერა და PII ნიშნები: `docs/DB-DICTIONARY.md`.

> 🔐 **პაკეტი შეიცავს პერსონალურ მონაცემს** (სახელები, პირადი ნომრები, ელფოსტა, QC კომენტარები). გაშვება — მხოლოდ
> **ლუკას / სალომეს ავტორიზაციით** (PII-ის გადაცემა IT-ზე და გათიშვის დრო), ჩანაწერით `00_CONTROL/APPROVALS/`-ში.
> პაკეტი **არ** იდება Y:\-ზე, OneDrive-ში, რეპოში და არ იგზავნება ელფოსტით — მხოლოდ IT-თან შეთანხმებული დაცული გზით.

**PowerShell-ში ჩასვი მხოლოდ ნაცრისფერი ჩარჩოები, თითო ცალკე, ყოველის შემდეგ Enter.**

## 0. მომზადება (გათიშვამდე)
- სუფთა ასლი Live კოდზე (Backend მოამზადებს, როგორც `Desktop\qc-pilot\t063-dryrun`): `Desktop\qc-pilot\t065-export`.
- Render-იდან ორი რამ (როგორც T-060-ზე): **A** = web service → Environment → `QCP_DATABASE_URL`;
  **B** = PostgreSQL → Connect → External Database URL-ის ნაწილი `@`-ის შემდეგ, `/`-მდე (`dpg-….render.com`).
- საქაღალდე ექსპორტისთვის ლოკალურ დისკზე, მაგ. `C:\qcp-export\20261203` (ახალი ან ცარიელი). Y:\ / OneDrive / რეპო —
  სკრიპტი უარს იტყვის.
- **სურვილისამებრ — სტრუქტურა წინასწარ** (PII-ის გარეშე, საიტის გათიშვა არ სჭირდება; ცალკე READ-ONLY ავტორიზაციით):
  ნაბიჯი 2-ის ბრძანება `--schema-only`-ით → IT-ს შეუძლია DDL-ს ადრევე გადახედოს.

## 1. საიტის გაჩერება (თანმიმდევრული ასლისთვის)
Render → web service → **Settings → Suspend Web Service**. ბაზა მუშაობს, საიტი — არა (ახალი ჩანაწერი აღარ იქმნება).
(snapshot ისედაც თანმიმდევრულია; Suspend საჭიროა, რომ ექსპორტის შემდეგ ახალი ცვლილება არ „დაიკარგოს“ გადასვლისას.)

## 2. ექსპორტი (ახალი Windows PowerShell ფანჯარა)
```
cd C:\Users\SDAVITASHVILI\Desktop\qc-pilot\t065-export
```
```
$s = Read-Host "A" -AsSecureString; $env:QCP_PERF_DB_URL = [System.Net.NetworkCredential]::new("", $s).Password
```
```
$env:QCP_PERF_DB_HOST = Read-Host "B"
```
```
..\pilot-integration\.venv\Scripts\python.exe -I scripts\export_full.py --whoami
```
→ უნდა ეწეროს `database=qcp_pilot` და `host=dpg-…render.com`. სხვა შემთხვევაში **STOP**.
```
..\pilot-integration\.venv\Scripts\python.exe -I scripts\export_full.py --out C:\qcp-export\20261203
```
→ ეკრანზე მხოლოდ `ცხრილი: რაოდენობა` (58 ხაზამდე) და ბოლოს `დასრულდა: N ცხრილი, M სტრიქონი; snapshot …`.
შეცდომაზე (`STOP`, `connection failed`, `Traceback`) → **STOP**, ტექსტი ჩასვი Backend-ის ფანჯარაში.

## 3. სარეზერვო ორიგინალი — pg_dump (სურვილისამებრ, რეკომენდებული)
`pg_dump` 16 ამ კომპიუტერზე PATH-ში არ არის; ლოკალური ასლი (ტესტის runtime, დროებითი საქაღალდე):
`C:\Users\SDAVITASHVILI\AppData\Local\Temp\qcp-pg16-final-f03109a38d764ff195543a5dfc78cc7c\runtime\pgsql\bin\pg_dump.exe`
(16.15). თუ ის აღარ არის — PostgreSQL 16-ის ოფიციალური „command line tools“. ვერსია ≥ სერვერის ვერსიაზე
(`manifest.json` → `server_version`). URL ეკრანზე **არ** იბეჭდება:
```
..\pilot-integration\.venv\Scripts\python.exe -I -c "import sys,subprocess; sys.path.insert(0,'scripts'); import perf_indexes as P; subprocess.run([sys.argv[1],'-Fc','--no-owner','--no-privileges','-f',sys.argv[2],'-d',P._url()],check=True); print('pg_dump OK')" "C:\Users\SDAVITASHVILI\AppData\Local\Temp\qcp-pg16-final-f03109a38d764ff195543a5dfc78cc7c\runtime\pgsql\bin\pg_dump.exe" C:\qcp-export\20261203\qcp_pilot.dump
```

## 4. მისამართის წაშლა
```
Remove-Item Env:QCP_PERF_DB_URL, Env:QCP_PERF_DB_HOST; Remove-Variable s
```

## 5. შემოწმება
```
notepad C:\qcp-export\20261203\manifest.json
```
- `tables` — 58 ცხრილი (ან ნაკლები, თუ `--exclude` გამოიყენე), თითოზე `rows` და `sha256`; `snapshot_utc`, `code_sha`.
- ერთი ფაილის ჰეში (უნდა დაემთხვეს manifest-ის `qc_items.sha256`-ს, დიდი ასოებით):
```
Get-FileHash C:\qcp-export\20261203\data\qc_items.csv -Algorithm SHA256
```

## 6. საიტის ჩართვა (ან არა)
- **ჩვეულებრივ:** Render → **Resume Web Service** (ექსპორტი მხოლოდ კითხვაა — rollback = Resume).
- **სრული გადასვლა Oracle-ზე:** არ ჩართო — გადაწყვეტილება ლუკასთან / IT-სთან.

**სავარაუდო დრო:** ბაზა ~180 MB → ექსპორტი ~2–5 წთ, pg_dump ~1–3 წთ; Suspend → Resume სულ ~10–15 წთ.

## 7. გადაცემა IT-ზე
- საქაღალდე → დაშიფრული არქივი (მაგ. 7-Zip, AES-256, პაროლი — ცალკე არხით) → IT-თან შეთანხმებული გზით.
- გადაცემის შემდეგ ლოკალური ასლი წაიშალოს (ან IT-თან შეთანხმებული ვადით შეინახოს).
- `sessions`, `form_tokens`, `*_api_tokens` (🔑) გადატანა არ სჭირდება — ტოკენები ხელახლა გაიცემა. საჭიროებისას:
  `--exclude sessions --exclude form_tokens` (გადაწყვეტილება IT-თან).

## IT-სთვის — Oracle-ის შენიშვნები (`oracle/ddl.sql`, `oracle/ctl/*.ctl`)
1. **რიგი:** `ddl.sql`-ის 1-ლი ნაწილი (CREATE TABLE) → SQL*Loader თითო ცხრილზე (`sqlldr userid=… control=oracle/ctl/<ცხრილი>.ctl`)
   → 3-ე ნაწილი (PK / UNIQUE / FK, ინდექსები) → 4-ე (IDENTITY-ის გაგრძელება მაქსიმუმიდან).
2. **19c — უმცირესი საერთო:** boolean → `NUMBER(1)` + `CHECK IN (0,1)`; JSON → `CLOB` + `IS JSON`; timestamp →
   `TIMESTAMP(6)`; ტექსტი → `VARCHAR2(n CHAR)` (≤ 1333; უფრო გრძელი → `CLOB`); სერიული PK → `GENERATED BY DEFAULT ON NULL AS IDENTITY`.
   21c / 23ai: ნატიური `JSON`, 23ai — `BOOLEAN` (მხოლოდ რეკომენდაცია).
3. **Oracle-ში `''` ≡ NULL:** CSV-ში ცარიელი სტრიქონი (`""`) და NULL (ცარიელი ველი) განსხვავდება, Oracle-ში ორივე NULL-ია.
   სადაც NOT NULL სვეტში ცარიელი სტრიქონებია, DDL-ში NOT NULL მოხსნილია (კომენტარით).
4. **ხელით გადასათარგმნი:** PG-ის CHECK შეზღუდვები, ნაწილობრივი / გამოსახულების / `*_pattern_ops` ინდექსები — DDL-ში
   კომენტარად (`-- CHECK …`, `-- INDEX …`), ორიგინალი განმარტებით.
5. **დრო:** `timestamp` — ბაზაში შენახული მნიშვნელობა ზონის გარეშე (აპლიკაცია წერს სერვერის საათით; Render — UTC).
6. CSV: UTF-8, header, RFC 4180, ხაზის დასასრული LF, ახალი ხაზი ველში — ბრჭყალებში (`FIELDS CSV WITH EMBEDDED`).
