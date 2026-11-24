# T-036 / T-040: baseline comparison procedure

Only generated synthetic data is permitted. No Production URL, credentials,
`.env`, real workbook or real database is used. These tools do not authorize a
deploy; the 25 November morning-peak Stability assessment remains the release gate.

## Fixture and measurement

Use Python 3.12+ and the application dependencies (including test dependencies).
Run from this QA worktree, with the same interpreter for all comparisons:

```powershell
$env:QCP_AGENT = '1'
& $env:QCP_PY scripts/build_demo_db.py --items 45000 --today 2026-10-26 --out "$env:TEMP/qcp-perf-demo-45000"
& $env:QCP_PY scripts/smoke_perf.py --data-dir "$env:TEMP/qcp-perf-demo-45000" --output docs/reports/T-036-perf-baseline.md
& $env:QCP_PY -m pytest -q tests/test_smoke_perf.py
```

Choose a NEW temporary fixture directory if that path already exists. Do not use
`--force`. Keep this fixture outside Git for the later comparison. Its source is
not changed by the benchmark: each worker uses a private backup and closes both
SQLAlchemy pools before removing its own snapshot. The measured fixture has:

- 45,000 QC items, 123,386 history events, 34 synthetic users;
- seed 20261026, generator date 2026-10-26;
- 34,167 systematic and 10,833 sporadic items;
- 5,503 pending, 6,976 awaiting field, 443 awaiting manager, 442 awaiting QCM,
  3,122 awaiting QC, 28,514 closed, zero historical returned-to-manager items.

The report contains the fixture SHA256, script SHA256, code SHA, interpreter and
library versions, all five timings/SQL counts, and their medians. SQL is counted
at `Engine.before_cursor_execute` across all engines, not only the primary pool.
It counts SQLAlchemy statement executions, not rows or driver-internal PRAGMAs.
No SQL parameter, user name, cookie or credential is written to the report.

The base application is exactly `0b344510560026f8c834d701d06a79f915ec25bc`.
The baseline's `tracked changes: True` is the QA-only `smoke_pages.py` change;
there were **no application-code changes** during measurement. The benchmark was
untracked at measurement time; its exact bytes are identified by the script hash.

The nine page scenarios use one untimed warm-up, then five requests. `/api/stats`
uses five fresh-process pairs, with the first and immediate second GET measured
in the same authenticated Admin session. Explicit identical date filters are
used for `/stats` and `/api/stats`; they cover the 120 days through the fixed demo
date. The first API request is not a claim of cold OS/disk caches. TestClient
measures complete server responses; browser assets, JavaScript Session Cache,
network latency, concurrent users and Production PostgreSQL are outside scope.

## After Backend changes

1. Use a new, independent QA worktree at the **exact candidate SHA**. Never edit
   or push to the Backend/UI author's worktree or branch.
2. Use this exact `smoke_perf.py` version/hash. If not yet merged into the
   candidate, copy only this script into the QA worktree's `scripts/` directory.
   Run it THERE: imports deliberately come from the script's containing checkout.
   Do not launch the baseline checkout's script to measure another checkout.
3. Reuse the SAME original generated fixture with the same SHA256. Do not rebuild
   it using a changed workflow. Keep the same machine, interpreter, dependency
   versions, flags, scenario order and fixed dates. Stop other local tests/demo
   servers before timing. Never stop another agent's Desktop/REDI process.
4. Run the command above with a new `--output` report name. The source fixture is
   revalidated and remains unchanged. Any required schema/index preparation must
   be performed only on an explicitly isolated synthetic copy and recorded; it
   must not silently change the shared reference fixture.
5. Compare each scenario's median milliseconds AND all five SQL counts. The same
   sample IDs, query paths and 200 response statuses are checked/recorded. Review
   semantic/statistical correctness separately: faster timing is not a substitute
   for workflow, role or numeric regression tests.

These measurements establish a baseline, not an arbitrary CI speed threshold.

## Default-demo page smoke

`smoke_pages.py` now reports an explicit SKIP only for the historical detail
scenario when no `RETURNED_TO_MANAGER` item exists. It neither fabricates a state
nor weakens the other status/permission expectations. If an item in that state
exists, its detail page is still tested.

Verified with a fresh default 400-item demo on a private localhost uvicorn
instance (no reload), `QCP_AGENT=1`, `QCP_DEMO_LOGIN=1`, `QCP_API_DOCS=1`,
`QCP_PREQC_FIELD_VISIBLE=1` (synthetic-only legacy smoke configuration), archive
and decision change OFF: **ERRORS: 0**, one explicitly reported historical-state
SKIP. The benchmark itself uses field PreQC visibility OFF as recorded above.

## Q1 independent integration QA

- Base: `0b344510560026f8c834d701d06a79f915ec25bc`.
- PR #1 reviewed SHA: `5085ee2e6e59312ef39d46c063d240652e63a64c`.
- PR #2 reviewed SHA: `a98b9b76611f92117b12479123026e5352384027`.
- Private disposable clone/worktree simulation: base -> #1 -> #2, zero conflicts.
- Health preserves function-scoped DB cleanup AND the additive sanitized commit.
- Health tests: 2 PASS; combined DB-budget integration test: 1 PASS; hook: 8 PASS.
- Requested full pytest once: **2242 passed, 6 skipped, 7 known baseline failures**.
  No new failure; known failure causes were not re-investigated.
- GO reviews were posted to both PRs with `REVIEWED_SHA` and this base. This is
  not merge authorization. PR #2 depends on #1; changed HEAD/base means STOP.
- Real PostgreSQL concurrency and real multi-tab lifecycle remain NOT VERIFIED.
