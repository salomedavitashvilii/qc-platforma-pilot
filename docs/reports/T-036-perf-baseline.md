# T-036 synthetic performance baseline

- Code SHA: `0b344510560026f8c834d701d06a79f915ec25bc`; tracked changes: `True`.
- Benchmark script SHA256: `48fed96f48de91ef3283810e675d44f9be483e10cf6959abed6559d502cd8326`.
- Fixture: 45000 items; SHA256 `313cdc363b600ae18f4e83bd46e7ab1360837f8bd7f1533cd14d58d7f80d0f51`.
- Generator marker: `{"generator": "scripts/build_demo_db.py", "items": 45000, "seed": 20261026, "today": "2026-10-26", "version": 1}`.
- Environment: Windows AMD64, 12 logical CPUs; Python 3.12.15; fastapi=0.162.0, sqlalchemy=2.1.6, httpx=0.28.1.
- Measured at: 2026-11-24T11:08:46.516753+00:00.

## Method

Local FastAPI TestClient, sequential requests; includes middleware, SQL, rendering and full response body. Excludes process startup, login, browser/assets and network. SQL counts statement executions across ALL SQLAlchemy engines, including auth and the auxiliary pool; no SQL text or names are recorded.

Each worker uses a fresh SQLite backup of the verified synthetic fixture. The nine page scenarios have one untimed warm-up followed by five measured requests. Stats API has five independent fresh-process pairs: first request then immediate second request in the same authenticated session. OS disk cache is not flushed; 'first' means first application request, not cold physical disk. Browser Session Cache is not tested.

Stats dates are explicit and fixed relative to the generator date (120 days through demo today). Use the SAME source fixture, machine, flags, scenario order and script for before/after comparisons; run without competing tests/servers. Timings are local SQLite diagnostics, not Production PostgreSQL predictions.

Flags: QCP_AGENT=1, QCP_DEMO_LOGIN=1, QCP_API_DOCS=1; archive, decision change, write pause and field PreQC visibility OFF. Inherited QCP settings are replaced. No real credentials or data are used.

| Scenario | Role | Request | Median ms | Median SQL | 5 times (ms) | 5 SQL counts |
|---|---|---|---:|---:|---|---|
| operator_home | qc_operator | `/` | 332.993 | 26 | 299.689, 370.01, 299.813, 332.993, 349.228 | 26, 26, 26, 26, 26 |
| operator_queue | qc_operator | `/qc` | 195.507 | 23 | 198.282, 194.045, 199.477, 195.507, 192.397 | 23, 23, 23, 23, 23 |
| operator_detail | qc_operator | `/items/21` | 120.860 | 29 | 112.303, 114.78, 121.784, 132.431, 120.86 | 29, 29, 29, 29, 29 |
| qcm_all | qc_manager | `/qc?tab=all` | 150.248 | 18 | 144.561, 160.829, 145.699, 150.248, 159.123 | 18, 18, 18, 18, 18 |
| admin_all | admin | `/qc?tab=all` | 70.761 | 18 | 70.705, 73.859, 70.761, 70.474, 71.753 | 18, 18, 18, 18, 18 |
| admin_htmx_search | admin | `/qc?tab=all&protocol=9500000` (HTMX) | 142.060 | 16 | 143.454, 142.06, 143.86, 133.479, 128.738 | 16, 16, 16, 16, 16 |
| manager_field | field_manager | `/field` | 266.096 | 14 | 266.05, 273.422, 266.096, 254.998, 270.877 | 14, 14, 14, 14, 14 |
| manager_htmx_search | field_manager | `/field?protocol=9500012` (HTMX) | 259.931 | 14 | 248.561, 259.931, 256.574, 267.85, 275.112 | 14, 14, 14, 14, 14 |
| stats_page | admin | `/stats?date_from=2026-06-28&date_to=2026-10-26` | 24.994 | 10 | 26.515, 22.296, 25.903, 22.651, 24.994 | 10, 10, 10, 10, 10 |
| stats_api_first | admin | `/api/stats?date_from=2026-06-28&date_to=2026-10-26` | 6361.305 | 32 | 6655.754, 6361.305, 5996.871, 5963.427, 7036.035 | 32, 32, 32, 32, 32 |
| stats_api_second | admin | `/api/stats?date_from=2026-06-28&date_to=2026-10-26` | 6043.807 | 32 | 6755.623, 6091.948, 5855.127, 6012.296, 6043.807 | 32, 32, 32, 32, 32 |
