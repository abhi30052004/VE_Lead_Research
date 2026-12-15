# Test results

Date: 2026-12-15, after batch 7. Run locally on Windows.

## Offline and mocked

| Suite | Passed | Failed | Skipped |
|---|---|---|---|
| Backend (`pytest`) | 338 | 0 | 27 |
| Frontend unit (`vitest`) | 16 | 0 | 0 |
| TypeScript (`tsc -b`) | Pass | | |
| Browser (`playwright`, desktop and mobile) | 16 | 2 | 0 |
| 100-company benchmark | No regression | | |
| 11-company-type benchmark | No regression | | |

- **2 browser failures:** one cause. The "Workspace" label in the owner's uncommitted `Layout.tsx` has a contrast of 2.63; the minimum is 4.5. Changing `text-slate-400` to `text-slate-500` fixes it.
- **27 skipped:** database tests that need `TEST_DATABASE_URL`. They drop and recreate every table, so they need a separate Neon branch.

## Live

| Check | Result |
|---|---|
| Research on real companies | **Not run** |
| PostgreSQL locking (batch 2 change) | **Not run.** Run before release |
| `live-audit.mjs` against the real backend | **Not run.** It signs in to the real system |
| Public job boards (Greenhouse, Lever, Ashby) | One read each, all HTTP 200. Not integrated |

## Run them again

From `backend`: `APP_ENV=test DATABASE_URL= DIRECT_DATABASE_URL= TEST_DATABASE_URL= LLM_PROVIDER=disabled .venv/Scripts/python.exe -m pytest`

From `frontend`: `npx tsc -b`, `npx vitest run`, `npx playwright test`

Benchmark: `.venv/Scripts/python.exe scripts/archetype_benchmark.py` from `backend`
