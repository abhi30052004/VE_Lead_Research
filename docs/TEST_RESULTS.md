# Test results

Date: 2026-12-15, after batch 13. Run locally on Windows.

## Offline and mocked

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend (`pytest`) | 474 | 0 | 27 |
| Frontend unit (`vitest`) | 19 | 0 | 0 |
| TypeScript (`tsc -b`) | Pass | | |
| Browser (`playwright`, desktop and mobile) | 18 | 0 | 0 |
| 100-company benchmark (last run after batch 7) | No regression | | |
| 11-company-type benchmark | No regression | | |

- **Mobile menu test:** it failed twice in early batch 10 runs, then passed 110 of 110 repeats. The same repeats without the new page preloading also passed, so the cause was not found.
- **27 skipped:** database tests that need `TEST_DATABASE_URL`. They drop and recreate every table, so they need a separate Neon branch.

## Live

| Check | Result |
|---|---|
| Research on real companies | One lead (Tata Consultancy Services) completed in 102 seconds, partly from saved results. Accuracy was not checked |
| Page timings against the real database, read-only | See `PERFORMANCE_COMPARISON.md` |
| Lead submission against the real database | **Not run**, to avoid creating test leads. Its lock and lookup step ran in a read-only transaction |
| PostgreSQL locking (batch 2 change) | **Not run.** Run before release |
| `live-audit.mjs` against the real backend | **Not run.** It signs in to the real system |
| Public job boards (Greenhouse, Lever, Ashby) | 3 of 3 boards read through the application code |
| Finding the job board by crawling 8 company websites | 3 of 8 found, none matched to another company |
| Page-code technologies on 10 public websites | Found on 7, 1 blocked, 2 with nothing recognised. Not checked by hand |
| Skills from 4 public job boards | Read from 3; 1 was empty |

## Run them again

From `backend`: `APP_ENV=test DATABASE_URL= DIRECT_DATABASE_URL= TEST_DATABASE_URL= LLM_PROVIDER=disabled .venv/Scripts/python.exe -m pytest`

From `frontend`: `npx tsc -b`, `npx vitest run`, `npx playwright test`

Benchmark: `.venv/Scripts/python.exe scripts/archetype_benchmark.py` from `backend`
