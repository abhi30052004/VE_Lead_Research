# VE Lead Research — System Audit & Compliance Report

**Audit Date:** 11 December 2026  
**Overall Status:** **Partially functional · Not production-ready** (local application code, tests, build, and isolated live-web workflow verified; staging/production Redis broker + Celery worker + Neon write path require deployment verification)

---

## 1. Existing Architecture & Actual Execution Path

### Components
- **Frontend:** React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + TanStack Query + React Router (`frontend/src`), calling `/api/v1` with Bearer Personal Access Tokens (`ve_pat_...`) issued by `/api/v1/auth/login` (Argon2id demo admin) or manual PATs.
- **API Server:** FastAPI (`backend/app/main.py`) with lifespan startup creating tables (`Base.metadata.create_all`), ensuring bootstrap admin (`app/core/bootstrap.py`), and running an `asyncio` background outbox sweeper every 15s when `APP_ENV != "test"` and `CELERY_TASK_ALWAYS_EAGER=false`. Also mounts `/mcp` JSON-RPC endpoint (`app/mcp_server/server.py`).
- **Database:** PostgreSQL (Neon `us-east-2` configured in `backend/.env`; Alembic head `f7f911314296`, 26 tables including `alembic_version`). SQLite is used for isolated unit/integration tests.
- **Queue & Workers:** Transactional Outbox (`outbox_events`) → Redis broker + Celery (`app/workers/celery_app.py`, `app/workers/tasks.py`) → LangGraph (`app/services/orchestrator/graph.py`).
- **Research & Scoring Pipeline:**
  1. `A1_WEBSITE`: Website discovery (if missing), DNS/MX/TLS/RDAP (`domain.py`), site crawling (`crawl.py`), authenticity checks (`curator.py`).
  2. `A2_LEGAL` & `A3_REPUTATION` (parallel after A1): Country-aware registry lookup (`companies_house`, `sec_edgar`, `gleif`, `fca` unimplemented) and social/reputation public search (`tavily` → `searxng` → `duckduckgo`).
  3. `CURATOR`: URL normalization, content-hash deduplication, primary-source prioritization.
  4. `A4_BUSINESS`: Structured business activity extraction (`LLMManager`: Groq primary `openai/gpt-oss-120b` → Groq secondary `openai/gpt-oss-20b` → Ollama → deterministic keyword fallback), strictly citation-validated.
  5. `CROSS_VERIFIER`: Deterministic comparison across Lead, A1, A2, A3, and A4 (`cross_verifier.py`).
  6. `A5_RISK` & `A6_OPPORTUNITY` (parallel after Cross-Verifier): Evidence-backed risk flags + cautious language enforcement; VE outsourcing opportunity assessment (`a6_opportunity.py`).
  7. `SCORING` & `FINALIZE`: Deterministic scoring across 5 dimensions (`scoring.py`), deterministic triage (`triage.py`: Low → Proceed, Medium → Review, High → Escalate), unified `CompanyReport` snapshot persistence (`report_content.py`), and on-demand Markdown/PDF rendering (`reports.py`).

---

## 2. Root Causes of Stuck & Slow Research Jobs (Verified)

### Why `Google` and `Safaricom PLC` remained `QUEUED (0%)`
Read-only inspection of the configured Neon PostgreSQL database and live local `/api/v1/health/ready` confirmed:
1. **No Redis broker or Celery worker was running on the configured `localhost:6379` endpoints:**
   - `Google` (`217b575c-dea6-4449-a782-20e73659f77d`) and `Safaricom PLC` (`7d7484de-52c2-42f5-84e5-a8962a48285f`) were created with `ResearchJob.status = "QUEUED"` and `OutboxEvent.delivery_status = "PENDING"`.
   - Outbox dispatch failed on `check_redis_endpoint("redis://localhost:6379/1")` with `Celery broker unreachable (TimeoutError)`.
   - `recover_outbox_events()` returned `0` early while Redis was unreachable without recording the queue delay on `ResearchJob.error_message` or exposing queue/outbox diagnostics in `/api/v1/research/{job_id}` and the UI.
2. **Missing `DISPATCHED` and `RETRYING` lifecycle transitions & abandoned-job recovery:**
   - `dispatch_outbox_events()` left `ResearchJob.status` as `QUEUED` after publishing to Celery, and `run_research_job_task` did not persist `RETRYING` state or use exponential backoff before retrying.
   - There was no recovery for `DISPATCHED` jobs left unclaimed by a worker beyond threshold.
3. **Redis connection timeout drag on every API request & progress event when Redis is unavailable:**
   - `RateLimiter._get_redis()` and `JobEventBus.publish()` attempted synchronous TCP connections to `redis://localhost:6379/0` on **every** HTTP request and **every** workflow progress event with no failure cooldown/circuit-breaker, adding ~0.6–1.0s per request/event (~6+ seconds per job and >60s drag on test suites).
4. **Why completed jobs were slow (`TeckValley India Pvt Ltd`: 132s total, `A1_WEBSITE`: 78.3s):**
   - `crawl_company_site()` crawled up to 12 subpages **sequentially** and tried Firecrawl (`/v2/scrape`, 2–5s/page, 15.8s on timeout) **before** free `http_crawler`.
   - `inspect_domain()` ran sequentially before crawling instead of concurrently.
   - `A5_RISK` and `A6_OPPORTUNITY` ran sequentially inside `node_a5_a6`.
   - `finalize_reservation()` marked `http_crawler` globally `ERROR` in `ProviderHealth` whenever a target website returned 404/403.

---

## 3. Changes Implemented

### Backend & Worker Reliability
- `backend/app/core/config.py`: Added `uses_local_redis` check and `mask_url()` non-secret endpoint metadata helper.
- `backend/app/core/security.py` & `backend/app/services/orchestrator/events.py` & `backend/app/main.py`: Added 15s failure cooldown circuit-breaker, shared TLS-capable `create_redis_client()`, production localhost-Redis startup warning, and backoff-aware sweeper (`respect_backoff=True`).
- `backend/app/services/orchestrator/intake.py` & `outbox.py`: Recorded `_lifecycle` (`received_at`, `queued_at`, `dispatched_at`), transitioned jobs to `DISPATCHED` on Celery publish, added exponential backoff with jitter (`_next_retry_at`) and `WAITING_FOR_WORKER` stage when broker/worker unavailable, added abandoned `DISPATCHED` (120s) and stalled `RUNNING`/`RETRYING` recovery, and unified `rediss://` TLS cert checks.
- `backend/app/workers/celery_app.py` & `backend/app/workers/tasks.py`: Added `result_expires=3600` and `worker_hijack_root_logger=False`; persisted `RETRYING` status with bounded exponential backoff (`min(60, 5 * 2**retries)`) for recoverable errors and skipped retries on permanent `ValueError`.
- `backend/app/api/v1/health.py`: Separated `/health/live`, `/health/ready` (`healthy`/`degraded`/`unhealthy`), `/health/queue` (`503` when broker/worker down, with backlog/oldest pending age/failed attempts/waiting jobs), and admin-only `/health/admin`.
- `backend/app/services/orchestrator/graph.py`: Claimed `QUEUED`/`DISPATCHED`/`RETRYING` atomically while preserving `_lifecycle`; wired `depth` (`quick`/`standard`/`deep`) to page budgets; enforced `research_job_budget_seconds`; parallelized `A5_RISK` and `A6_OPPORTUNITY`; recorded `latency_ms` on `CURATOR`, `CROSS_VERIFIER`, and `SCORING`.
- `render.yaml`: Aligned worker environment variables (`COMPANIES_HOUSE_API_KEY`, `SEARXNG_BASE_URL`, `SEC_EDGAR_USER_AGENT`, `RESEARCH_JOB_BUDGET_SECONDS`) with API service.

### Research Performance & Quality (Six Categories)
- `backend/app/services/providers/manager.py`: Added `affect_health` flag to `finalize_reservation()` so target-site 404/403 responses do not mark `http_crawler`/`rdap_dns_tls` globally `ERROR`.
- `backend/app/services/providers/crawl.py` & `domain.py` & `a1_website.py`: Switched to **free-first** `http_crawler` primary with Firecrawl fallback only on blocked/JS-empty/failed pages; preferred IPv4 addresses first; parallelized uncached subpage HTTP fetches (`ThreadPoolExecutor`, max 4 workers) and overlapped `inspect_domain_network()` with root crawl; excluded social share/intent URLs; extracted `<address>` tags and section tags (`about`, `services`, `contact`, `team`, `portfolio`); distinguished HTTP 404, 401/403/429, DNS not found, and unavailable.
- `backend/app/services/providers/search.py`: Enforced `max_search_calls_per_job` per job.
- `backend/app/services/providers/registry.py`: Normalized country names (`Kenya` → `KE`, `India` → `IN`, etc.) for GLEIF matching; fixed SEC EDGAR regex to strip ticker symbols (e.g. `(GOOG, GOOGL)`) before `(CIK ...)`.
- `backend/app/services/agents/a3_reputation.py`: Added `_matches_target_entity()` verification before associating social profiles or complaints/news with the target company.
- `backend/app/services/agents/a5_risk.py` & `services/pipeline/report_content.py`: Prevented HTTP 404 from creating a high-severity fraud/unreachable flag; included suitability level (`High`/`Medium`/`Low opportunity (inferred)`) in opportunity findings.

### API & Frontend Improvements
- `backend/app/api/v1/leads.py`: Moved `triage_tier` filter into SQL `WHERE` clause before `offset`/`limit`.
- `backend/app/api/v1/research.py`: Expanded `dashboard_stats` with `research_queued`, `research_actively_running`, and `recent_research` limit 25 with stage/error/timestamps; expanded `GET /research/{job_id}` with `updated_at`, `dispatched_at`, `elapsed_seconds`, `lifecycle`, and `outbox` delivery diagnostics.
- `backend/app/api/v1/review_queue.py`: Added `job_status` query parameter (e.g. `PARTIAL`).
- `frontend/src/pages/DashboardPage.tsx`: Fixed dynamic Tailwind `text-${tone}-600` class interpolation; added live `/health/ready` queue degradation banner, queued vs active breakdown, auto-polling, manual Refresh button, and `?job_id=` on Intelligence links.
- `frontend/src/pages/LeadsPage.tsx`: Added status filter, newly created lead confirmation banner with links to Progress/Intelligence, row-by-row CSV validation error list, file input reset, and live status polling.
- `frontend/src/pages/ResearchProgressPage.tsx`: Added job switcher dropdown, persisted workflow stage checklist, elapsed time & timestamps, live queue/outbox diagnostics banner, and confirmation prompt on Cancel.
- `frontend/src/pages/ReviewQueuePage.tsx`: Added Partial Research & Insufficient Evidence filters, button pending states, and `dashboard-stats` cache invalidation.
- `frontend/src/pages/ReportsPage.tsx`: Merged `listCompanies` with `recent_research` so older finalized reports are selectable.
- `frontend/src/pages/ProvidersAdminPage.tsx`: Removed 5x duplicated `probeMutation.isError` error alerts; added latency column and Queue/Worker Infrastructure card.

---

## 4. Requirements Compliance Matrix

| Requirement | Status | Verified Evidence & Notes |
|---|---|---|
| Automatic lead research | PASS (local/mocked) / PARTIAL (prod) | UI, CSV, API, webhook, and MCP intake atomically create `ResearchJob` + `OutboxEvent`. Live execution requires reachable Redis + Celery worker. |
| Website verification | PASS | Verified on live `stripe.com` E2E run (`http_crawler` + `rdap_dns_tls`, 5.78s); distinguishes 404, 401/403/429, DNS failure, and extracts contacts/addresses/sections. |
| Company registration | PARTIAL | Country-aware (`GB` Companies House + GLEIF, `US` SEC EDGAR + GLEIF); `NOT_COVERED` distinct from `NO_MATCH`. Free national APIs for `IN`, `KE`, and most non-US/UK countries are `NOT_COVERED`; FCA unautomated. |
| Online presence | PARTIAL | Website social backlinks + entity-verified search snippets; DuckDuckGo HTML fallback can be rate-limited/challenged (`SearchUnavailable`) when Tavily/SearXNG are disabled/exhausted; auth-walled profiles not scraped. |
| Business activity | PASS | `A4_BUSINESS` ran live with Groq `openai/gpt-oss-120b` (4.54s, 3619 tokens) and deterministic fallback when LLM disabled. |
| Risk indicators | PASS | Deterministic rules + cautious wording; HTTP 404 no longer treated as high-risk; entity-matched adverse media only; golden dataset (30 cases) passes. |
| Business potential | PASS | `A6_OPPORTUNITY` ran live with Groq `openai/gpt-oss-120b` (6.00s, 3739 tokens), outputs opportunity level, justification, citations, confidence, and explicit `INFERRED` status without inventing headcount/revenue. |
| Cross-verification | PASS | Deterministic conflict detection across name, email domain, website redirect, country, social backlinks, and industry (`0ms`). |
| Deterministic scoring | PASS | Deterministic Python scoring across 5 dimensions; LLM cannot alter scores or triage; verified by unit & 30-company golden dataset tests. |
| Risk triage | PASS | Exact threshold boundaries verified: Low (<35 & ID>=70) → Proceed, Medium (35–64 / conflicts / insufficient data) → Review, High (>=65 / official warning) → Escalate. |
| Human review | PASS | `ReviewQueuePage` + `POST /research/{job_id}/review` persist reviewer identity, reason, timestamps, original decision, and `AuditLog`; manager RBAC enforced. |
| Evidence storage | PASS | Full `Evidence` rows with content hash, source type, verification status, confidence, and timestamps retained per job (`12` rows in live `Stripe` run). |
| Company Intelligence | PASS | All 11 required sections rendered from unified `CompanyReport` schema; clickable source URLs and expandable evidence details. |
| JSON export | PASS | `GET /api/v1/reports/{job_id}/json` serves exact `CompanyReport` schema. |
| Markdown export | PASS | `GET /api/v1/reports/{job_id}/markdown` renders from same `CompanyReport` (6,011 chars in live `Stripe` run). |
| PDF export | PASS | `GET /api/v1/reports/{job_id}/pdf` renders from same `CompanyReport` (`%PDF-`, 55,316 bytes with `/URI` links in live `Stripe` run). |
| Research Progress | PASS | Displays persisted status, stage tracker, elapsed time, timestamps, agent latency/provider, retry info, and queue/outbox diagnostics. |
| Queue processing | PARTIAL | Outbox/DISPATCHED/RETRYING/recovery verified in backend integration tests with mocked broker; **real Redis + Celery worker E2E not verified** because no Redis server is available in this environment. |
| Provider health | PASS | Distinguishes `ENABLED`, `DISABLED`, `UNVERIFIED`, `ERROR`, `QUOTA_EXCEEDED`; respects `monthly_limit = 0`; target 404/403 no longer poisons `http_crawler` global health. |
| Free-first policy | PASS | `http_crawler` runs before Firecrawl; `TAVILY_MONTHLY_LIMIT=0` and `FIRECRAWL_MONTHLY_LIMIT=0` strictly enforced; quotas reserved/released atomically. |
| Authentication | PASS | Argon2id login, SHA-256 hashed PATs, RBAC (`viewer`, `analyst`, `manager`, `admin`, `service`), brute-force lockout, token revocation. |
| Production deployment | NOT TESTED | Neon PostgreSQL read-only check passed (`alembic` head `f7f911314296`); configured `localhost:6379` Redis is offline locally; Render/Vercel deployment not exercised. |

---

## 5. Verification Summary

- **Backend tests (`pytest`):** `59 passed, 0 failed` in `14.17s` (SQLite isolated DB; includes tests for `DISPATCHED` recovery, outbox exponential backoff & `WAITING_FOR_WORKER`, `/health/queue` & `/health/admin`, SQL `triage_tier` filtering, progress metadata, 404 risk handling, entity matching, and country normalization).
- **Frontend tests (`vitest`):** `13 passed, 0 failed` in `4.61s` (includes tests for Dashboard queue degradation & separated Queued/Active KPIs, Research Progress safe-queued message, Review Queue Confirm/Override, Reports JSON/MD/PDF export actions, and Providers single error alert).
- **Frontend production build (`tsc -b && vite build`):** Passed cleanly.
- **Controlled live public-company E2E (`Stripe`, `TAVILY_MONTHLY_LIMIT=0`, `FIRECRAWL_MONTHLY_LIMIT=0`, isolated SQLite):** `COMPLETED` in **23.19s** (`A1`: 5.78s, `A2`: 3.35s, `A3`: 2.14s, `A4`: 4.54s via Groq, `A5`: 2.00s, `A6`: 6.00s via Groq, `SCORING`: 1.45s, `Report+MD+PDF`: 0.19s; 12 evidence rows; `LOW/PROCEED`).
- **Neon PostgreSQL (read-only):** `SELECT 1` succeeded, Alembic `f7f911314296`, 26 tables verified; `Google` & `Safaricom PLC` confirmed `QUEUED` due to unreachable `localhost:6379` Redis broker.

---

## 6. Remaining Limitations

1. **Redis & Celery Worker Not Running Locally:** No Redis server (`localhost:6379`) is installed/running on this Windows host, so live multi-process Celery + Redis queue delivery (and unblocking `Google` / `Safaricom PLC` in Neon) requires running Redis + Celery worker (e.g., via Docker Compose, Render Key Value + Worker, or a managed `rediss://` Redis instance). On Windows, run Celery with `-P threads -c 2` because `prefork` is unsupported on Windows.
2. **Free-Tier Search Rate Limits:** DuckDuckGo HTML fallback (`html.duckduckgo.com`) frequently challenges automated traffic when Tavily (`TAVILY_MONTHLY_LIMIT=0`) and SearXNG are unavailable; configuring a self-hosted SearXNG instance or enabling a bounded Tavily free-tier limit improves `A3_REPUTATION` hit rates.
3. **Registry Coverage Gaps:** Only `GB` (Companies House, requires API key) and `US` (SEC EDGAR, public filers only) plus global `GLEIF` (LEI holders only) are covered; private US LLCs and companies in `IN`, `KE`, etc. remain `NOT_COVERED` / `NO_MATCH` and require human review when needed.
4. **Live Browser E2E:** Vitest component tests and Vite production build passed, and local running API on `:8000` still holds pre-edit memory until restarted. Full interactive browser verification across all routes against a restarted API + Redis + Worker remains to be run in staging.
