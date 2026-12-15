# Implementation progress

Last updated: 2026-12-15. Branch: `improve/batch-1`. Checkpoint commit: `ab8bacf` (docs only); last code before this work: `d15b5db`.

**To resume:** read this file, then start at "Next batches". Batch 1 code is in the working tree and not yet committed. The edits to `frontend/src/components/Layout.tsx` and `frontend/src/index.css` belong to the user and are not part of this work.

Status values: VERIFIED_COMPLETE, PARTIALLY_IMPLEMENTED, PENDING, FAILED, BLOCKED, NOT_APPLICABLE. "Verified" below means covered by offline regression tests. No live research job has been run.

## Batch 1: security and confirmed pipeline defects

Tests are in `backend/tests/test_improve_batch1.py` unless stated.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| SEC-1 | No default admin password outside development | VERIFIED_COMPLETE | `core/config.py`, `core/bootstrap.py` | Production with `DEMO_MODE` unset or false seeded `admin` with the public default password | Default hash cleared outside development/test; no fallback password; critical log if an existing admin row still uses it |
| SEC-2 | Login page does not reveal admin credentials | VERIFIED_COMPLETE | `LoginScreen.tsx`, `app.test.tsx` | Autofill button always offered the default login | Button removed; default password never shown in production |
| SEC-3 | CORS restricted | VERIFIED_COMPLETE | `core/config.py`, `render.yaml`, `test_unit_core.py` | Any `*.vercel.app` site allowed with credentials | Regex empty by default; only listed origins allowed |
| SEC-4 | Provider limits match free-only policy | PARTIALLY_IMPLEMENTED | `render.yaml` | Tavily 1000 and Firecrawl 500 enabled | Both set to 0. Local `backend/.env` still has Tavily 1000 and DuckDuckGo on; left for the owner |
| SEC-5 | Token scopes enforced | PENDING | `api/v1/auth.py`, `deps.py`, `mcp_server/server.py` | Scopes are stored but never checked. Roles still apply, so this is not privilege escalation | Next batch |
| ER-1 | Legal-name normalisation | VERIFIED_COMPLETE | `normalization.py` | "X Corporation Private Limited" became "x corporation", so registry records were rejected | "private" handled inside the suffix loop |
| PIPE-1 | Source enrichment works | PARTIALLY_IMPLEMENTED | `curator.py`, `graph.py` | Wrong `fetch_page` arguments; it always failed silently | Correct call, bounded attempts, social and review sites never fetched. Graph node not exercised against a database |
| PIPE-2 | Planner LLM call has context | PARTIALLY_IMPLEMENTED | `research_planner.py` | `db` and `job_id` missing | Passed through. Only reachable in deep mode: in standard depth the base queries use the whole initial search allowance |
| PIPE-3 | Groq status is truthful | VERIFIED_COMPLETE | `llm.py` | Reported configured while disabled | Reports real availability and the reason |
| PIPE-4 | Report keeps outcome and provider failures | VERIFIED_COMPLETE | `fact_checker.py` | Metadata rebuilt without them | Copied with updates |
| PIPE-5 | Zero search results are not an outage | VERIFIED_COMPLETE | `search.py` | Raised `SearchUnavailable` | Returns an empty list; an unreadable results page still fails |
| PIPE-6 | Technical failure is not negative evidence | VERIFIED_COMPLETE | `a5_risk.py`, `scoring.py` | A5 did not recognise `TECHNICAL_FAILURE` | Recognised; unused copy in scoring removed |
| PIPE-7 | Reputation coverage is earned | VERIFIED_COMPLETE | `scoring.py` | +15 always awarded | Needs profiles, mentions or a completed search |
| PIPE-8 | Country aliases | VERIFIED_COMPLETE | `cross_verifier.py`, `identity.py` | False conflicts for DE, SG and worldwide leads | Shared alias tables, whole-word matching |
| PIPE-9 | Common Crawl collection list cached | VERIFIED_COMPLETE | `archive.py` | Read from cache but never written | Written after fetch |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 178 passed, 27 skipped | 226 passed, 27 skipped |
| Frontend unit tests | 12 passed | 13 passed |
| New tests run on old code | 33 of 48 fail | 48 pass |
| 100-company mocked benchmark | 67.8 average coverage | 67.8, all other metrics unchanged |
| 11-archetype mocked benchmark, domain correct | 11 of 11 | 11 of 11 |

Both archetype columns use the corrected fixtures (`backend/scripts/archetype_benchmark.py`), so this batch shows **no measured gain in domain accuracy**. Coverage fell by 15 points in four archetypes because unearned reputation credit was removed: small business 90 to 75, restricted 40 to 25, nonexistent 15 to 0, incorrect domain 100 to 85. No triage tier changed.

### Behaviour changes to know about

- A new production database has an admin account with no password. Sign in with `BOOTSTRAP_ADMIN_TOKEN` or set `DEMO_ADMIN_PASSWORD_HASH`.
- An existing admin row is not changed. Rotate it by hand if it used the default password.
- Vercel preview URLs are refused unless `CORS_ORIGIN_REGEX` is set for this project.
- Companies stored earlier with a normalised name such as "x corporation" will not deduplicate against the new "x".

## Next batches

| ID | Requirement | Status | Notes |
|---|---|---|---|
| PIPE-10 | Shared research budget across agents | PENDING | Recreated in `graph.py` `node_a7_a8`; also decide planner LLM allowance in standard depth |
| PIPE-11 | Re-research reruns downstream stages, duplicating claims and conflicts | PENDING | Retry trigger when search is unavailable confirmed in `quality_gate.py`; duplicates not re-verified |
| PIPE-12 | Stale rows mixed in after job retry | PENDING | Audit finding, not re-verified |
| PIPE-13 | Database locks held during external calls | PENDING | Audit finding, not re-verified. Now also applies to the planner's Groq call |
| PIPE-14 | Ambiguous entity still picks up a website | PENDING | "Apex Solutions" archetype ends on `example.com` |
| PIPE-15 | Duplicate evidence rows | PENDING | 23 of 70 rows in the corrected archetype run |
| PIPE-16 | Quota charged for failed Tavily/Groq calls | PENDING | Code comments show this is deliberate; the skipped test expects the opposite. Recommend keeping the code and fixing the test |
| E2E-1 | Playwright suite | FAILED | 7 of 12 failed in the previous run; not rerun |
| CLEAN-1 | Code cleanup (Step 6) | PENDING | |
| TOOLS-1 | Tool evaluation (Step 7) | PENDING | |
| REQ-1 | Remaining `improvement.md` requirements (Step 8) | PENDING | Optional country/email, Research Sources & Evidence section, missing report sections |
| MEAS-1 | Live accuracy comparison (Step 9) | BLOCKED | Needs real companies with hand-checked facts |

## Blockers

1. `TEST_DATABASE_URL` is not set, so 27 database tests are skipped. Needs a separate Neon branch.
2. Groq is off until the free allowance is confirmed (`GROQ_FREE_ALLOWANCE_CONFIRMED`).
3. With Tavily and DuckDuckGo both off there is no general web search. Tavily needs confirmation that pay-as-you-go is disabled.
