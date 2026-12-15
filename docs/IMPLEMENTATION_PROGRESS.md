# Implementation progress

Last updated: 2026-12-15. Branch: `improve/batch-1`. Checkpoint commit: `ab8bacf` (docs only); last code before this work: `d15b5db`.

**To resume:** read this file, then start at "Next batches". Batch 1 is commit `ad6982e`. Batch 2 is commit `d104e4f`. Batch 3 is commit `6ac05ab`. Batch 4 is commit `b75f722`. Batch 5 is commit `66adf39`. Batch 6 is commit `c5a08c6`. Batch 7 is commit `ecf3d00`. Batches 8 to 11 are commit `8778699`. The edits to `frontend/src/components/Layout.tsx` and `frontend/src/index.css` belong to the user and are not part of this work.

Status values: VERIFIED_COMPLETE, PARTIALLY_IMPLEMENTED, PENDING, FAILED, BLOCKED, NOT_APPLICABLE. "Verified" below means covered by offline regression tests. No live research job has been run.

## Batch 1: security and confirmed pipeline defects

Tests are in `backend/tests/test_improve_batch1.py` unless stated.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| SEC-1 | No default admin password outside development | VERIFIED_COMPLETE | `core/config.py`, `core/bootstrap.py` | Production with `DEMO_MODE` unset or false seeded `admin` with the public default password | Default hash cleared outside development/test; no fallback password; critical log if an existing admin row still uses it |
| SEC-2 | Login page does not reveal admin credentials | VERIFIED_COMPLETE | `LoginScreen.tsx`, `app.test.tsx` | Autofill button always offered the default login | Button removed; default password never shown in production |
| SEC-3 | CORS restricted | VERIFIED_COMPLETE | `core/config.py`, `render.yaml`, `test_unit_core.py` | Any `*.vercel.app` site allowed with credentials | Regex empty by default; only listed origins allowed |
| SEC-4 | Provider limits match free-only policy | PARTIALLY_IMPLEMENTED | `render.yaml` | Tavily 1000 and Firecrawl 500 enabled | Both set to 0. Local `backend/.env` still has Tavily 1000 and DuckDuckGo on; left for the owner |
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

## Batch 2: budget, reruns, stale rows, locks and token scopes

Tests are in `backend/tests/test_improve_batch2.py`. They store rows in a temporary SQLite file, so they cover the ORM, the full graph and the HTTP routes, but **not** PostgreSQL locking.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| PIPE-10 | Shared research budget | PARTIALLY_IMPLEMENTED | `budget_manager.py`, `graph.py`, `research_planner.py`, A3, A7, A8 | Budget recreated before A7/A8, so earlier use was forgotten | Budget carried in workflow state; units held per agent; follow-up reserve used by re-research. A1 and A2 page/registry calls, and A5/A6 LLM calls, are limited only by the per-job quota |
| PIPE-11 | No pointless or duplicated re-research | VERIFIED_COMPLETE | `quality_gate.py`, `graph.py` | Rounds started when nothing could change; every round reran A4, A7, A8 and inserted claims and conflicts again | Round starts only for a failed source or an untried query; if nothing improved the job moves on; a rerun replaces this run's claims and conflicts |
| PIPE-12 | Retry does not show the previous run | VERIFIED_COMPLETE | `run_scope.py`, `research.py`, `companies.py`, `report_content.py`, `server.py`, `graph.py`, A3 | Evidence, conflicts, agent runs, providers used, triage and MCP tools mixed runs; A3 skipped URLs found by an earlier run | One shared cutoff; earlier rows stay in the database |
| PIPE-13 | No database lock during external calls | PARTIALLY_IMPLEMENTED | `manager.py`, `graph.py` | Provider quota lock held until the agent committed, so A5 and A6 waited for each other; an agent rollback also erased recorded usage | Quota, usage, health and cache rows use their own short transaction. Finalisation still holds its job row during the optional LLM report edit. **Needs a PostgreSQL test before release** |
| PIPE-18 | Claim summary and checkpoint saved | VERIFIED_COMPLETE | `graph.py` | Both were overwritten before being saved | Saved with the progress update |
| SEC-5 | Token scopes enforced | VERIFIED_COMPLETE | `deps.py`, `auth.py`, `security.py`, `schemas/auth.py`, `server.py` | Scopes never checked; any analyst could create an `admin`-scoped token; stdio MCP accepted expired tokens and inactive users | Checked on every request; unknown scopes rejected; stdio uses the same checks as HTTP |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 226 passed, 27 skipped | 273 passed, 27 skipped |
| New tests run on batch 1 code | 42 of 47 fail (some only because the functions are new) | 47 pass |
| Registry stays down: runs of each of A4, A7, A8 | 3 | 1 |
| Registry recovers on retry: runs of each of A4, A7, A8 | 3 | 2 |
| Same mocked job: claim rows / conflict rows | 9 / 3 | 3 / 1 |
| 11-archetype mocked benchmark | 11 of 11 domains, 70 evidence rows, 23 duplicates | Identical apart from timing |
| 100-company mocked benchmark | 67.8 average coverage | 67.8 |

No accuracy gain is claimed. The benefit is fewer repeated calls and correct data after a retry.

### Behaviour changes to know about

- Existing tokens with only `read` and `write` stop working for MCP and for admin-only routes. Create replacements with the right scopes.
- In standard depth, a lead with no known website can use its whole initial search allowance before A7, which then skips its funding search and says so in the report's limitations.
- A worker that crashes during a provider call leaves one unit reserved. It keeps counting towards that month's quota.

## Batch 3: ambiguous companies, duplicate evidence and planned searches

Tests are in `backend/tests/test_improve_batch3.py`, using mocked providers and the same temporary SQLite file as batch 2.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| PIPE-14 | Ambiguous company does not get a guessed website | VERIFIED_COMPLETE | `a1_website.py`, `quality_gate.py`, `research_planner.py` | With no known website, A1 took the first search result even when the identity was ambiguous, and could take a site entity resolution had opened and found not to name the company | Ambiguous: only a website or corporate email domain from the lead is used. Otherwise sites that do not name the company are skipped and a validated site is preferred |
| PIPE-15 | One row per observation | VERIFIED_COMPLETE | `base.py`, `a2_legal.py`, `entity_resolver.py` | Entity resolution and A1/A2 each stored the same homepage, registry record and search result | Same job run, URL, source type, status and excerpt returns the existing row. Any difference is still stored separately |
| PIPE-17 | Planned A4 searches run | VERIFIED_COMPLETE | `a4_business.py`, `graph.py`, `research_planner.py` | Planner reserved searches for A4 and could call Groq for more, but A4 never searched | A4 runs them from its reserved units. Only independent pages with the full company name or official domain are kept, at most 4. A failed search is listed under missing information |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 273 passed, 27 skipped | 294 passed, 27 skipped |
| New tests run on batch 2 code | 12 of 21 fail; the other 9 check behaviour that must not change | 21 pass |
| 11-archetype mocked benchmark: evidence rows / duplicates | 70 / 23 | 52 / 6 |
| "Apex Solutions" (ambiguous) website | `example.com` | None |
| 11-archetype average coverage, triage tiers | 73.6 | 73.6, no tier changed |
| 100-company mocked benchmark | 67.8 average coverage | 67.8, all other metrics unchanged |

The archetype script now passes the entity result to A1, as the real workflow does. Both columns use that version. The 6 remaining duplicates are one URL returned for searches with different purposes, which the source type keeps apart. The benchmark does not cover planned A4 searches; only the tests do.

### Behaviour changes to know about

- Ambiguous leads without a website now get a thinner report that asks for the website or registration number.
- An unresolved (not ambiguous) company can still get a website from search if the page names the company but ownership is not proven.
- Shared rows keep the first agent's name, so filtering evidence by `A2_LEGAL` or `A1_WEBSITE` can miss a row stored by `ENTITY_RESOLVER`.
- Deep research now uses at least one more search per job. Standard research no longer asks Groq for extra queries, which keeps one search for A7.
- Saving evidence now makes two extra database reads per row. The effect on Neon has not been measured.

## Batch 4: browser tests and quota test

Only tests and test fixtures changed. No application code changed.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| E2E-1 | Playwright suite | PARTIALLY_IMPLEMENTED | `e2e/ui.spec.ts`, `e2e/fixtures.ts`, `e2e/live-audit.mjs` | Tests used old menu names and login buttons; the mock returned no job for the progress panel that now opens after a lead is created | Updated to the current UI; one-click demo login has its own test; the lead test also fails on page errors. `live-audit.mjs` updated but **not run**, because it signs in to the real backend |
| PIPE-16 | Failed Tavily/Groq calls stay charged | VERIFIED_COMPLETE | `test_provider_gateway_and_llm.py`, `test_improve_batch2.py` | Two database tests contradicted each other; both are skipped without a test database | Charging kept, because a failed call may still have been billed. The wrong test was corrected and an offline test added |

### Results

| Check | Before | After |
|---|---|---|
| Playwright, committed UI | 5 of 12 (baseline) | 14 of 14 |
| Playwright, with the owner's uncommitted sidebar edit | 5 of 12 | 12 of 14 |
| Backend tests | 294 passed, 27 skipped | 297 passed, 27 skipped |
| Frontend unit tests | 13 passed | 13 passed |

All browser tests use a mocked API. The 2 remaining failures are one issue: the "Workspace" label in the uncommitted `Layout.tsx` uses `text-slate-400`, contrast 2.63 where WCAG AA needs 4.5. The committed `text-slate-500` passes. Left for the owner.

## Batch 5: cleanup inventory

`docs/CODE_CLEANUP_REPORT.md` lists every candidate with evidence and a recommendation. No code was removed. Group A (items A1 to A7) was tried in a throwaway copy: 231 lines removed, 297 tests passed, 27 skipped.

One batch 1 test (`test_planner_passes_db_and_job_to_llm`) passed only with the local `.env`, because it relied on a search limit above the default. It now sets its own limit. The whole backend suite also passes without a `.env` file.

## Batch 6: approved removals and website check

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| CLEAN-2 | Remove unused code (Group A) | VERIFIED_COMPLETE | See cleanup report | Unused imports, functions, schemas, settings and frontend API methods | Removed. No API route changed |
| CLEAN-3 | Remove Ollama and SearXNG (B1) | VERIFIED_COMPLETE | `config.py`, `llm.py`, `manager.py`, `diagnose_providers.py`, `render.yaml`, `.env.example` | Blocked but still present | Removed; tests check that old settings cannot reactivate them |
| PIPE-19 | Review sites accepted as official website | VERIFIED_COMPLETE | `a1_website.py`, `entity_resolver.py`, `test_improve_batch6.py` | A1 accepted Trustpilot, BBB, G2, Capterra, Clutch and GoodFirms pages found by search | One shared host list |
| PIPE-20 | Website legal names ignored by registry lookup | NOT_APPLICABLE | None | Wrongly reported as a bug in batch 5 | Deliberate identity safeguard from `c9d7037`; left as it is |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 297 passed, 27 skipped | 308 passed, 27 skipped |
| Frontend unit tests | 13 passed | 13 passed |
| Playwright, with the owner's uncommitted sidebar edit | 12 of 14 | 12 of 14 |
| 100-company benchmark (mocked), average coverage | 67.8 | 67.8 |
| 11-archetype benchmark (mocked) | Batch 3 result | No differences |

All results are mocked or offline. The 2 browser failures are the "Workspace" label contrast issue from batch 4.

### Behaviour changes to know about

- `LLM_PROVIDER=ollama` now fails at startup. The repository's deploy file uses `groq`.
- `/providers` and `/providers/health` no longer list Ollama or SearXNG, and the LLM status no longer includes `ollama_base_url` or `ollama_model`.
- Older overview documents such as `CODEBASE_SUMMARY.md` still mention both providers.

## Batch 7: optional country, report sections and source tracking

Tests are in `backend/tests/test_improve_batch7.py`, `frontend/src/__tests__/sources-evidence.test.tsx` and `frontend/e2e/ui.spec.ts`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| REQ-1 | Optional country and email | VERIFIED_COMPLETE | `schemas/leads.py`, `mcp_server/server.py`, `LeadsPage.tsx` | Country was required everywhere. Email was already optional | Missing country becomes `WORLDWIDE`, which the pipeline already supports |
| REP-1 | Missing report sections | VERIFIED_COMPLETE | `report_sections.py`, `report_content.py`, `reports.py`, `crawl.py`, A1, `CompanyReport.tsx` | Collected facts were not shown | 11 sections; every finding cites a source; empty ones are listed with a reason |
| REP-2 | Archive evidence in reports | VERIFIED_COMPLETE | `report_content.py` | Always discarded as not attributable | Attributed through the checked domain |
| SRC-1 | Research Sources & Evidence | PARTIALLY_IMPLEMENTED | `source_activity.py`, `graph.py`, `SourcesEvidence.tsx` | Attempts were logged but never shown | Counts, statuses, reasons, filters and exports. Collection is tested on SQLite; finalisation is not exercised on PostgreSQL |
| TOOLS-1 | Tool evaluation (Step 7) | PARTIALLY_IMPLEMENTED | `docs/PROVIDER_EVALUATION.md` | | Desk evaluation. Job-board APIs approved and added in batch 8 |
| REVIEW-1 | Human review page | NOT_APPLICABLE | None | | Owner confirmed the removal. Backend kept |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 308 passed, 27 skipped | 338 passed, 27 skipped |
| Frontend unit tests | 13 passed | 16 passed |
| Playwright, with the owner's uncommitted sidebar edit | 12 of 14 | 16 of 18, same 2 label failures |
| 100-company benchmark (mocked), average coverage | 67.8 | 67.8 |
| 11-archetype benchmark (mocked) | Batch 6 result | No differences |

### Behaviour changes to know about

- Reviews and news moved from "Online presence and reputation" into their own sections.
- A page blocked by robots.txt is now logged as a restricted attempt and counts towards the job's call limit.
- Reports finished earlier keep their old layout.

## Batch 8: open vacancies from public job boards

Approved by the owner on 2026-12-15. Tests are in `backend/tests/test_improve_batch8.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| HIRE-1 | Open vacancies | PARTIALLY_IMPLEMENTED | `job_boards.py`, `crawl.py`, A1, A4, `manager.py`, `report_sections.py`, `report_content.py`, `source_activity.py` | Vacancies were never counted | Count, departments, locations, newest titles and last-30-day count from Greenhouse, Lever and Ashby. Only companies whose page source shows the board link are covered |
| HIRE-2 | Careers page missed on busy sites | VERIFIED_COMPLETE | `crawl.py` | The page limit ran out before the careers page | The main careers page is visited first. The page limit is unchanged |

### Results

| Check | Before | After |
|---|---|---|
| Backend tests | 338 passed, 27 skipped | 374 passed, 27 skipped |
| Frontend unit tests | 16 passed | 16 passed, no frontend change |
| Playwright, with the owner's uncommitted sidebar edit | 16 of 18 | 16 of 18, same 2 label failures |
| 11-archetype benchmark (mocked) | Batch 7 result | No differences |
| **Live:** read one known board per provider | n/a | 3 of 3 |
| **Live:** board found by crawling 8 company websites | 2 of 8 before HIRE-2 | 3 of 8 (Monzo, Linear, Figma) |

The live checks used an in-memory database. Of the five sites without a result, GitLab, Ashby and Ramp do not show the link in the page source, Palantir needs JavaScript, and no link was found on Virtual Employee.

### Rules

- A board is read only if the company's website links to it and its name matches the company name or domain. Names are never guessed.
- A job board counts as the company's own statement, not as independent proof.
- It costs at most one provider call per company, cached for a day. `ENABLE_PUBLIC_JOB_BOARDS=false` turns it off.
- Vacancies can add the existing 15-point hiring factor to the opportunity score when the site text alone gave no hiring signal. The weight was not changed.

## Batch 9: sources design and the queue warning

Tests are in `backend/tests/test_improve_batch9.py`, `frontend/src/__tests__/sources-evidence.test.tsx` and `frontend/e2e/ui.spec.ts`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| SRC-2 | Research Sources & Evidence matches the owner's mock-up | VERIFIED_COMPLETE | `SourcesEvidence.tsx`, `source_activity.py`, `report_content.py` | Plain table layout; evidence was not linked to the source that produced it | Expandable cards with icon, method, status and exact links. LinkedIn, Glassdoor and similar sites have their own rows |
| SRC-3 | Wrong website status | VERIFIED_COMPLETE | `crawl.py`, `source_activity.py` | A blocked site was shown as "Failed"; missing guessed pages made a good site "Partial" | The HTTP status is recorded; guessed pages that do not exist are ignored |
| OPS-1 | "Background queue unavailable" on the dashboard | VERIFIED_COMPLETE | `backend/scripts/start-local-queue.ps1` | Redis and the worker were not running on the PC | One script starts both. It must be run again after a restart |

Results: backend 381 passed, 27 skipped; frontend unit 16 passed; Playwright 16 of 18 (same label failures). The waiting lead was dispatched and completed in 102 seconds.

Google Search, Google News and the GitHub API appear in the mock-up but are not connected, so they are never shown.

## Batch 10: slow lead submission and slow pages

Cause: the database is in Ohio (US) and each trip to it from the office PC takes about 0.27 seconds. One lead submit made 32 trips. Tests are in `backend/tests/test_improve_batch10.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| PERF-1 | Fast lead submission | VERIFIED_COMPLETE (offline) | `leads.py`, `intake.py`, `outbox.py`, `research.py` | The user waited while the job was also sent to the queue, then the lead was read again | The answer is sent once the lead is saved; the queue step follows. If that step is lost, the 15-second sweeper does it. 32 trips became 10 |
| PERF-2 | Fast pages | VERIFIED_COMPLETE | `session.py`, `deps.py`, `research.py`, `companies.py`, `reports.py`, `report_content.py` | Every request tested the connection, opened a transaction, read the token and user separately and wrote "last used" | Connections are tested only after 30 idle seconds; reads need no transaction; token and user are read together; "last used" is written at most every 5 minutes; page queries are merged |
| PERF-3 | Fast health check | VERIFIED_COMPLETE | `health.py` | Eight queries, and four worker questions asked one after another | Two queries; the four questions are asked together |
| PERF-4 | CSV import froze the whole API | VERIFIED_COMPLETE (offline) | `leads.py` | The import ran on the server's main loop, so every other page waited | It runs in a worker thread |
| PERF-5 | Pages feel instant when reopened | VERIFIED_COMPLETE | `main.tsx`, `DashboardPage.tsx`, `LeadsPage.tsx` | Data was dropped after 5 minutes; each key typed in search sent a request | Data is kept for 30 minutes and refreshed in the background; leads and companies load ahead from the dashboard; search waits 0.3 seconds |

Results: backend 397 passed, 27 skipped; frontend unit 16 passed; Playwright 16 of 18 (same label failures). Timings are in `PERFORMANCE_COMPARISON.md`.

### Behaviour changes to know about

- A new lead, retry or manual start now answers `QUEUED` instead of `DISPATCHED`. The status changes a moment later.
- A token's "last used" time can be up to 5 minutes old. Revoked, expired and deactivated access still ends at once.
- A connection dropped within 30 seconds of its last use can fail one request. Pages retry by themselves; a failed submit can be sent again without creating a duplicate.
- CSV import still makes about 7 trips per row, so roughly 2 seconds per row. Fixed in batch 15.
- Moving the database closer to the users is the largest gain left. It needs the owner's decision.

## Batch 11: source totals, in-report references and no homepage evidence

Tests are in `backend/tests/test_improve_batch11.py`, `frontend/src/__tests__/sources-evidence.test.tsx` and `frontend/e2e/ui.spec.ts`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| SRC-4 | Separate totals and status filters | VERIFIED_COMPLETE | `SourcesEvidence.tsx`, `source_activity.py`, `report_content.py` | Restricted, failed and nothing found were one number; pages never opened counted as attempted | Six totals and matching filters. Linked pages are "Link found, not opened" and are not counted |
| SRC-5 | Clicking a reference shows its evidence | VERIFIED_COMPLETE | `CompanyReport.tsx`, `SourcesEvidence.tsx` | A reference opened the external site | It opens, scrolls to and highlights the source card. The card keeps the external link |
| SRC-6 | References on the financial and news panels | VERIFIED_COMPLETE | `CompanyReport.tsx` | The panels cited nothing | Stored evidence is cited. Otherwise "No source recorded" is shown |
| SRC-7 | No generic homepages as evidence | VERIFIED_COMPLETE | `curator.py`, `report_content.py`, `reports.py` | A homepage passed if its excerpt named the company | Third-party homepages are left out. A registry match without its own page shows "No direct record link" |
| SRC-8 | Full collection time | VERIFIED_COMPLETE | `SourcesEvidence.tsx`, `reports.py` | Only the date was shown | Date and time in UTC |

Results: backend 413 passed, 27 skipped; frontend unit 19 passed; Playwright 16 of 18 (same label failures).

Scores could still count a homepage at this point; batch 12 fixed that. Reports saved before this batch keep their findings; only their links and totals are updated.

## Batch 12: homepage rule before scoring

Tests are in `backend/tests/test_improve_batch12.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| SRC-9 | Homepages never affect scores, risk or claims | VERIFIED_COMPLETE (offline) | `curator.py`, `a3_reputation.py`, `a4_business.py`, `a7_financial.py`, `a8_regulatory.py`, `quality_gate.py`, `report_content.py` | The rule ran only when the report was built | Search results and profile links that are third-party homepages are dropped when found. Leftover website candidates are excluded from claims and scoring |

Website discovery still uses homepages, because finding the company's own homepage is its purpose. Registry matches are never dropped.

Benchmark (11 company types, mocked): 10 unchanged. The ambiguous company fell from 25 to 15 coverage because two unrelated firms' homepages no longer count. Its triage stayed MEDIUM.

Finished research is not rescored. Run it again to apply the rule.

## Batch 13: page-code technologies, vacancy skills and label contrast

Tests are in `backend/tests/test_improve_batch13.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| TECH-1 | Website platform, frameworks, analytics and support tools | VERIFIED_COMPLETE | `page_technology.py`, `crawl.py`, `a1_website.py`, `report_sections.py` | Only technologies named in the page text were reported | Read from the code of pages already fetched, with their own source entry. Page text, ordinary links and files on other companies' sites are ignored |
| HIRE-1 | Skills named in open vacancies | VERIFIED_COMPLETE | `job_boards.py`, `report_sections.py` | Not collected | Number of vacancies naming each of 56 known skills, top 10 shown |
| A11Y-1 | "Workspace" label contrast | VERIFIED_COMPLETE | `Layout.tsx` (owner's uncommitted file) | Contrast 2.63, minimum 4.5 | `text-slate-500` |

Results: backend 456 passed, 27 skipped; frontend unit 19 passed; Playwright 18 of 18.

Live, without the database: skills read from 3 public boards (a fourth was empty); technologies found on 7 of 10 websites, 1 blocked, 2 with nothing recognised. The results were not checked by hand.

### Behaviour changes to know about

- No new provider and no extra request, except a Greenhouse board over 10 MB, which needs a second one for the counts.
- Neither item changes a score.
- Pages saved in the cache before this batch show no technologies until they expire.

## Batch 14: earlier homepage from the Wayback Machine

Tests are in `backend/tests/test_improve_batch14.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| HIST-1 | Earlier site name and what the company said about itself | IMPLEMENTED, switched on 2026-12-15 | `archived_homepage.py`, `a1_website.py`, `report_sections.py`, `report_content.py`, `source_activity.py`, `curator.py`, `graph.py` | Only the existence of archived copies was reported | One homepage copy from about three years ago is read. Its title, description and date are quoted next to today's title. If the address led to another domain, that is stated |
| HIST-2 | Archive answer lost when its second lookup fails | VERIFIED_COMPLETE (offline) | `archive.py` | A refused second lookup discarded the first answer | The first answer is kept |

Results: backend 474 passed, 27 skipped; frontend unit 19 passed; Playwright 18 of 18. The 11-company benchmark (mocked) is unchanged apart from timings.

Live, without the database: 8 of 9 real sites gave a usable result in about 2 to 15 seconds each. The ninth, gymshark.com, has only a saved refusal page. After about 30 requests in a few minutes the archive refused connections for a while.

### Behaviour changes to know about

- `ENABLE_HISTORICAL_CHECKS` is false by default. The owner turned it on for this installation on 2026-12-15. That also turns on the older Wayback and Common Crawl checks, whose evidence can affect scores.
- The old homepage supports no claim and is not counted in the scores.
- At most 3 old pages are read per minute in each process, and reading stops for 10 minutes after a failure. In a large import many companies will have no earlier homepage.
- Past services are not listed. Matching service words was tried, and both of its live results were wrong.
- The report never says a company was renamed, because the domain may have had another owner.

## Batch 15: fast CSV import

Tests are in `backend/tests/test_improve_batch15.py`.

| ID | Requirement | Status | Files | Defect found | Correction |
|---|---|---|---|---|---|
| PERF-6 | Fast CSV import | VERIFIED_COMPLETE (offline) | `intake.py`, `leads.py` | About 7 database trips per row | Up to 200 rows are saved together in about 12 trips, with the same matching rules as a single lead |
| IMP-1 | One bad row must not spoil the import | VERIFIED_COMPLETE (offline) | `leads.py` | A row the database refused made every later row fail and lost the whole import | Only that row is reported; the others are saved |
| IMP-2 | Readable row errors | VERIFIED_COMPLETE | `leads.py` | Raw validation or database text was shown | A short reason per row |

Results: backend 483 passed, 28 skipped; frontend unit 19 passed. The browser tests were not run again because the frontend did not change.

Trips were counted on SQLite. The new lock statement was run once on the real PostgreSQL in a read-only transaction: 200 locks in one trip, 0.25 seconds. The full import has not been run on PostgreSQL; the new test for it needs `TEST_DATABASE_URL`.

### Behaviour changes to know about

- A file may have at most 2,000 rows and 5 MB. Above that nothing is imported and the message says why. There was no limit before.
- Each group of 200 rows is saved on its own. If the connection drops halfway, the earlier groups stay saved. Uploading the same file again creates no duplicates.

## Next batches

| ID | Requirement | Status | Notes |
|---|---|---|---|
| CLEAN-1 | Code cleanup (Step 6) | PARTIALLY_IMPLEMENTED | Group A, B1 and C1 done. B2 to B4, C3 and C4 wait for approval |
| RET-1 | Retention task not scheduled | PENDING | Would delete research older than 365 days. Owner decision |
| REQ-2 | Remaining `improvement.md` gaps (Step 8) | PENDING | Only gaps that need a new provider, restricted sites or more page reads are left. Listed in `REQUIREMENTS_COVERAGE.md` |
| MEAS-1 | Live accuracy comparison (Step 9) | BLOCKED | Needs real companies with hand-checked facts |

## Blockers

1. `TEST_DATABASE_URL` is not set, so 28 database tests are skipped and the batch 2 lock changes are untested on PostgreSQL. Needs a separate Neon branch.
2. Groq is off until the free allowance is confirmed (`GROQ_FREE_ALLOWANCE_CONFIRMED`).
3. With Tavily and DuckDuckGo both off there is no general web search. Tavily needs confirmation that pay-as-you-go is disabled.
