# T-042 — ტესტები PostgreSQL-ზე (იზოლირებული ბაზა)

🔐 **Production / Render-ის ბაზა არასოდეს.** `tests/conftest.py` მხოლოდ ლოკალურ (`localhost`) ბაზას იღებს, რომლის სახელი
`qcp_test`-ით იწყება; ყოველ ტესტზე ცხრილები იშლება და თავიდან იქმნება. მონაცემი — მხოლოდ სინთეტიკური.

## რას ფარავს

| ტესტი | ფაილი |
|---|---|
| migration-ის იდემპოტენტურობა (dry-run → apply ×2, აპლიკაციის ბაზაზე) | `tests/test_distribution_api.py::test_migration_on_app_engine_idempotent` |
| გადამფარავი run-ები — მხოლოდ DB-ის საკეტით (advisory lock), პროცესის Lock-ის გარეშე | `tests/test_distribution_api_concurrency.py::test_overlapping_runs_db_lock_only` |
| გაუქმება ↔ QC ჩაწერა (დრაფტი, კომენტარი, ვერდიქტი, გადანაწილება), ორივე თანმიმდევრობით | `…_concurrency.py::test_qc_write_in_progress_blocks_rollback_and_is_kept`, `::test_rollback_holding_lock_rejects_later_qc_write` |
| პარალელური გაუქმება | `…_concurrency.py::test_parallel_rollbacks_exactly_one` |
| 5000 ოქმი ≤ 30 წმ (4 შემსრულებელი) | `…_concurrency.py::test_run_5000_items_within_30s` (`QCP_TEST_PERF=1`) |

## ვარიანტი A — GitHub Actions (არსებული workflow, PostgreSQL 16)

`.github/workflows/postgres-tests.yml` — ერთჯერადი service container, არა-superuser როლი, სრული suite.

```powershell
gh workflow run postgres-tests.yml --ref backend/T-042-desktop-distribution-api
gh run list --workflow postgres-tests.yml --limit 1
```

5000-ოქმიანი გაზომვა ამ workflow-შიც ეშვება (`QCP_TEST_FULL_PG=1`); დრო ჩანს warnings summary-ში:
`T-042 perf: 5000 items … s, … dialect postgresql`.

**შედეგი (2026-11-25, run 45588137602, HEAD `7c11421`):** T-042-ის ყველა ტესტი გავიდა; 5000 ოქმი — 4.87 წმ (PostgreSQL 16).
დანარჩენი 9 failed + 5 errors — იგივე, რაც `pilot/integration`-ის PG baseline-ზე (`ce60d3e`, run 45563691833).

## ვარიანტი B — ლოკალური PostgreSQL 16 (Docker)

```powershell
# 1. ერთჯერადი სერვერი (მხოლოდ ამ კომპიუტერზე)
docker run --rm -d --name qcp-pg -e POSTGRES_USER=qcp_ci_admin -e POSTGRES_PASSWORD=ci-admin-not-secret `
  -p 127.0.0.1:5432:5432 postgres:16

# 2. არა-superuser როლი და ბაზა (როგორც CI-ში; app.db.verify_database superuser-ს არ უშვებს)
.venv\Scripts\python.exe -c "import psycopg; c=psycopg.connect('host=localhost dbname=postgres user=qcp_ci_admin password=ci-admin-not-secret', autocommit=True); c.execute(\"CREATE ROLE qcp_app LOGIN PASSWORD 'ci-app-not-secret' NOSUPERUSER NOCREATEDB NOCREATEROLE\"); c.execute('CREATE DATABASE qcp_test_app OWNER qcp_app')"

# 3. ტესტები
$env:PGPASSWORD = "ci-app-not-secret"
$env:QCP_TEST_DATABASE_URL = "postgresql+psycopg://qcp_app@localhost:5432/qcp_test_app"
$env:QCP_TEST_FULL_PG = "1"
$env:QCP_TEST_PERF = "1"                       # 5000-ოქმიანი გაზომვა (არჩევითი)
.venv\Scripts\python.exe -m pytest -q -s -p no:cacheprovider tests/test_distribution_api.py tests/test_distribution_api_concurrency.py

# 4. გაწმენდა
docker stop qcp-pg
```

`-s` ბეჭდავს 5000-ოქმიანი run-ის დროს (`5000 items: … s, body … bytes, dialect postgresql`).

## T-043 — ოთხივე გზის დაცვა (`tests/test_cad_guard.py`)

იგივე ბრძანებით, ფაილის დამატებით: `… tests/test_cad_guard.py`. ფარავს: არსებული კოდი × ოთხივე გზა × ყველა kind / state
(+ ჰარე / NBSP / ტაბი / CR-LF); stale preview → სხვა გზა წერს → confirm (12 კომბინაცია); batch-ის შიდა დუბლიკატები;
Hosted overflow / backlog; ექვსივე წყვილის ერთდროულობა (პროცესის Lock-ების გარეშე; საკეტის ლოდინი / დაკავება იბეჭდება
`-s`-ით); სპორადული ↔ სისტემური + convert; rollback-ზე საკეტის გათავისუფლება; SQLite SAVEPOINT საკეტის შიგნით.

## შენიშვნები

- concurrency ტესტები ნაკადებით და დამოუკიდებელი სესიებით მუშაობს; თანმიმდევრობას Event-ები ადგენს. „ელოდება“-ს
  შემოწმება — 0.6 წმ (ნელ CI-ზეც საკმარისია: დამლოდებელი საკეტის მოხსნამდე ვერ სრულდება).
- 5000-ოქმიანი ტესტი ლიმიტზე დიდ სხეულს (P1-02, ჯერ შეუთანხმებელი) სერვისით პირდაპირ აგზავნის — ზომავს ჩაწერას და არა HTTP-ს.
