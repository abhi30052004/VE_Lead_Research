# VE – AI-Lead Research: Full Codebase Analysis & Technical Summary

> **Scope:** Comprehensive technical documentation of the entire `VE – AI-Lead Research` codebase derived directly from source code (`backend/`, `frontend/`, `docker-compose.yml`, `render.yaml`).
>
> **System Purpose:** Automated B2B lead intake, OSINT company verification, multi-agent research orchestration, deterministic scoring, rule-based risk triage, human-in-the-loop review, and evidence-backed intelligence reporting (`JSON`, `Markdown`, `PDF`) for Virtual Employee.

---

## 1. Architecture Overview

The platform is a decoupled **full-stack monorepo** with an asynchronous, event-driven research pipeline:

1. **Frontend SPA (`frontend/`)**: React 19 + TypeScript + Vite + Tailwind CSS v4 + TanStack React Query. Communicates with the backend via `/api/v1` using Bearer Personal Access Tokens (`ve_pat_...`) stored in `localStorage`.
2. **Backend API (`backend/app/main.py`)**: FastAPI REST service (`/api/v1/*`) + authenticated JSON-RPC 2.0 Model Context Protocol endpoint (`/mcp`). Enforces RBAC, rate limiting, request-ID tracing, and structured JSON logging with secret redaction.
3. **Transactional Outbox & Worker Queue (`outbox.py`, `workers/`)**: Lead intake and manual research requests atomically persist a `ResearchJob` and an `OutboxEvent` in PostgreSQL/SQLite. A Celery worker (backed by Redis) executes the workflow, while an in-process FastAPI asyncio sweeper (every 15s) and Celery `worker_ready` hook provide automatic outbox recovery.
4. **LangGraph Orchestration (`services/orchestrator/graph.py`)**: A stateful directed graph runs 6 specialized investigators (`A1`–`A6`), a Source Curator, a Deterministic Cross-Verifier, a Deterministic 5-Dimension Scorer, a 6-Rule Triage Engine, and a Report Builder.
5. **Free-First Provider & LLM Tiering (`services/providers/`, `services/llm.py`)**: Defaults to zero-cost public web/DNS/RDAP/registry sources and configurable LLM failover (`Groq` -> `Ollama` -> `deterministic fallback`), with strict monthly quota reservations and DB-backed `SourceFetch` caching.

```mermaid
flowchart LR
    UI["React SPA / CSV / Webhook / CRM / MCP"] --> API["FastAPI (/api/v1 & /mcp)"]
    API -->|"Atomic Tx"| DB[("PostgreSQL 16 / SQLite")]
    API -->|"Outbox Dispatch"| Broker[("Redis Broker")]
    Sweeper["15s Asyncio Outbox Sweeper"] --> DB
    Sweeper --> Broker
    Broker --> Worker["Celery Worker (ve.run_research_job)"]
    Worker --> LG["LangGraph Pipeline (A1..A6 + Scoring + Triage)"]
    LG --> DB
    LG -->|"Progress Events"| PubSub["Redis Pub/Sub (job:{id}:events)"]
    PubSub -->|"SSE (/research/{id}/events)"| UI
```

---

## 2. Technology Stack

### 2.1 Backend (`backend/requirements.txt`, `backend/Dockerfile`)

| Layer | Technology | Version / Package | Usage in Codebase |
|---|---|---|---|
| **Runtime** | Python | `3.12` (`3.12-slim` / `3.12.9`) | Core backend & worker runtime |
| **Web API** | FastAPI + Uvicorn | `fastapi>=0.115.0,<0.120.0`, `uvicorn[standard]>=0.32.0` | REST API (`/api/v1`), lifespan sweeper, middleware, exception handlers |
| **Validation & Settings** | Pydantic v2 + pydantic-settings | `pydantic>=2.9.0,<3.0.0`, `pydantic-settings>=2.6.0` | Request/response schemas, `CompanyReport` invariant validation, `.env` config |
| **Database & ORM** | SQLAlchemy + Alembic | `sqlalchemy>=2.0.35`, `alembic>=1.13.3`, `psycopg[binary]>=3.2.0` | 25 ORM tables, `PortableJSON` (`JSONB` on Postgres, `JSON` on SQLite), WAL SQLite pragmas |
| **Task Queue & Cache** | Celery + Redis | `celery>=5.4.0`, `redis>=5.1.0` | Background job execution, `rediss://` TLS support, sliding-window rate limit, SSE Pub/Sub |
| **Workflow Engine** | LangGraph | `langgraph>=0.2.40` | `StateGraph(ResearchState)` orchestrating `A1`–`A6` with fan-out/fan-in |
| **Real-time Streaming** | sse-starlette | `sse-starlette>=2.1.3` | Server-Sent Events endpoint (`GET /api/v1/research/{job_id}/events`) |
| **HTTP & Web Scraping** | httpx, trafilatura, BeautifulSoup4, dnspython, truststore | `httpx>=0.27.2`, `trafilatura>=1.12.0`, `beautifulsoup4>=4.12.3`, `dnspython>=2.7.0`, `truststore>=0.10.0` | SSRF-pinned crawler, HTML main-text extraction, DNS/MX/TLS/RDAP probing |
| **PDF Rendering** | ReportLab | `reportlab>=4.2.5` | Multi-page PDF company intelligence report generation (`SimpleDocTemplate`, `LongTable`) |
| **Security & Hashing** | argon2-cffi + stdlib (`hmac`, `hashlib`, `ssl`, `ipaddress`) | `argon2-cffi>=23.1.0`, `python-multipart>=0.0.12` | Argon2id password verification, SHA-256 PAT hashing, HMAC-SHA256 webhooks, SSRF IP filtering |
| **Testing** | pytest + pytest-asyncio | `pytest>=8.3.0`, `pytest-asyncio>=0.24.0` | Unit, integration, API/MCP, report, and 30-company golden dataset tests |

### 2.2 Frontend (`frontend/package.json`, `frontend/Dockerfile`)

| Layer | Technology | Version / Package | Usage in Codebase |
|---|---|---|---|
| **UI Framework** | React + React DOM | `react@^19.0.0`, `react-dom@^19.0.0` | Component-based SPA with `React.lazy` route code-splitting |
| **Language & Build** | TypeScript + Vite | `typescript@^5.7.2`, `vite@^6.0.5`, `@vitejs/plugin-react@^4.3.4` | Strict TS compilation (`tsc -b && vite build`), dev proxy `/api -> 127.0.0.1:8000` |
| **Routing** | React Router | `react-router-dom@^7.1.0` | 7 client routes under `Layout` |
| **Data Fetching** | TanStack React Query | `@tanstack/react-query@^5.62.0` | Caching, conditional polling (`refetchInterval`), mutation invalidation |
| **Styling & Icons** | Tailwind CSS v4 + Lucide | `tailwindcss@^4.0.0`, `@tailwindcss/vite@^4.0.0`, `lucide-react@^0.468.0` | Utility-first responsive UI |
| **Testing** | Vitest + Testing Library | `vitest@^5.1.2`, `@testing-library/react@^16.2.0`, `jsdom@^25.0.1` | Component and API integration unit tests |

### 2.3 Infrastructure & Deployment (`docker-compose.yml`, `render.yaml`, `frontend/vercel.json`)

- **Docker Compose**: 5 services (`postgres:16-alpine`, `redis:7-alpine`, `api`, `worker` with `-c 2`, `frontend` on `node:24-alpine`).
- **Render Blueprint (`render.yaml`)**: `ve-lead-research-api` (web, health check `/api/v1/health/ready`), `ve-lead-research-worker` (worker, `celery -A app.workers.celery_app worker -l info -c 2`), and `ve-lead-research-redis` (managed keyvalue store).
- **Vercel (`frontend/vercel.json`)**: Vite build (`dist/`) with SPA catch-all rewrite `/(.*) -> /index.html`.

---

## 3. Core Features & How They Work

### 3.1 Authentication, RBAC & Session Management (`api/v1/auth.py`, `api/v1/deps.py`, `core/security.py`, `core/bootstrap.py`)

- **Personal Access Tokens (PATs)**: Generated with prefix `ve_pat_` (`secrets.token_urlsafe(32)`), stored exclusively as SHA-256 hashes in `access_tokens`. Accepted via `Authorization: Bearer <token>` or `X-API-Key: <token>`. Supports expiration (`expires_at`), revocation (`revoked_at`), scopes, and `last_used_at` tracking.
- **Bootstrap Admin**: On FastAPI startup (`lifespan`), `ensure_bootstrap_admin` ensures `admin@virtualemployee.local` exists and registers `BOOTSTRAP_ADMIN_TOKEN` if set. CLI utilities in `app.core.bootstrap` can provision users/tokens (`create_cli_user_token`) or generate Argon2id password hashes (`--hash-password`).
- **Demo Login (`POST /api/v1/auth/login`)**: Enabled when `DEMO_MODE=true` and `DEMO_ADMIN_PASSWORD_HASH` is set (defaults to `admin` / Argon2id hash of `admin123` in development/test only; the default hash is cleared in every other environment). Protected by:
  - Constant-time username check (`hmac.compare_digest`) + Argon2id password verification (`verify_password`).
  - `LoginBruteForceGuard`: Locks out `client_ip:username` for `300s` after `5` consecutive failed attempts (`HTTP 429`).
  - Sliding-window rate limit (`rate_limit_login_per_min`, default 10/min).
  - Audit logging (`DEMO_LOGIN_SUCCESS`, `DEMO_LOGIN_FAILED`, `LOGOUT`, `TOKEN_CREATED`, `TOKEN_REVOKED`).
- **Role-Based Access Control (RBAC)**:
  - `service` (level `5`): Strictly isolated to `POST /api/v1/integrations/crm/leads` (cannot access viewer/analyst/manager/admin endpoints).
  - `viewer` (level `10`): Read-only access to dashboards, leads (without `contact_email`), companies, research jobs, reports, review queue, providers, and read MCP tools.
  - `analyst` (level `20`): Create/update/delete leads, CSV import, trigger/retry/cancel research, submit sales feedback, create PATs, run `research_company` MCP tool.
  - `manager` (level `30`): Confirm or override triage decisions in Review Queue, run `list_review_queue` MCP tool.
  - `admin` (level `40`): Full access including `GET /health/admin`, `POST /research/outbox/recover`, `DELETE /companies/{company_id}`, and revoking any user's tokens.

### 3.2 Multi-Channel Lead Intake & Deduplication (`services/orchestrator/intake.py`, `api/v1/leads.py`, `api/v1/webhooks.py`)

- **Four Intake Channels**:
  1. **UI / REST API** (`POST /api/v1/leads`): Supports optional `business_email` and `WORLDWIDE` country, plus research `depth` (`quick`, `standard`, `deep`).
  2. **Bulk CSV Upload** (`POST /api/v1/leads/import`): UTF-8 (`utf-8-sig`) CSV parser accepting flexible header aliases (`company_name`/`company`, `business_email`/`email`/`contact_email`, `website`, `country`, `industry`, `notes`). Returns per-row counts (`created_count`, `deduplicated_count`, `failed_count`) and row-level errors.
  3. **Public HMAC Webhook** (`POST /api/v1/webhooks/leads`): Verifies `X-VE-Signature` (`sha256=<hex>` over `"{timestamp}.".encode() + raw_body`) and `X-VE-Timestamp` within `webhook_timestamp_tolerance_seconds` (default `300s`). Replay attacks are blocked by storing a SHA-256 nonce in `webhook_replays`.
  4. **CRM Service Integration** (`POST /api/v1/integrations/crm/leads`): Authenticated via `service` or `admin` token.
- **Normalization & Deduplication**:
  - `normalize_company_name`: Lowercases, strips punctuation, iteratively removes trailing corporate suffixes (`inc`, `llc`, `llp`, `ltd`, `limited`, `corp`, `pvt`, `private`, `gmbh`, `sa`, etc.).
  - `extract_domain` & `normalize_website_url`: Normalizes scheme and strips `www.`.
  - **Idempotency**: Computes `idempotency_key` (explicit key or SHA-256 of `norm_name|domain|norm_email|COUNTRY`). Uses PostgreSQL `pg_advisory_xact_lock` on both the lead idempotency key and `(norm_name, country)` company key.
  - **History Preservation**: Reuses existing `Company` records (matching `(domain, normalized_name, country)` or `(normalized_name, country)`) so multiple leads or manual re-research jobs accumulate historical `ResearchJob` runs under the same company.
- **Lead Deletion (`DELETE /api/v1/leads/{lead_id}`)**: Deletes the lead, its lead-scoped `ResearchJob`s, and the parent `Company` (and all its jobs) only if no other leads reference that company, writing a `LEAD_DELETED` `AuditLog` entry.

### 3.3 Transactional Outbox, Celery Dispatch & Self-Healing Recovery (`services/orchestrator/outbox.py`, `workers/tasks.py`)

- **Transactional Outbox Pattern**: Every `intake_lead` or `create_manual_research_job` call writes `ResearchJob (QUEUED)` + `OutboxEvent (RESEARCH_JOB_CREATED, PENDING)` + `AuditLog` in a single DB commit.
- **Race-Safe Dispatch**: `dispatch_outbox_events` checks broker connectivity (`PING`), updates `OutboxEvent` and `ResearchJob` to `DISPATCHED` and commits *before* calling `run_research_job_task.apply_async(task_id="research:{job_id}:{execution_id}", ignore_result=True)` so a fast worker transition to `RUNNING` is never clobbered.
- **Failure & Backoff**: If Redis/broker is unavailable, `_record_dispatch_failure` schedules exponential backoff (`min(60, 5 * 2^(attempts-1)) + jitter(0..3s)`), sets `job.current_stage = "WAITING_FOR_WORKER"`, and after `5` attempts marks the outbox row `FAILED` (which remains eligible for recovery).
- **Multi-Layer Recovery (`recover_outbox_events`)**:
  - Triggered automatically every `15s` by FastAPI's lifespan asyncio sweeper (`main.py`), on Celery `worker_ready`, and manually via `POST /api/v1/research/outbox/recover`.
  - Reconciles `RUNNING`/`RETRYING` jobs exceeding `research_job_budget_seconds + 60` (`FAILED`).
  - Re-queues `DISPATCHED` jobs unclaimed after `120s` (up to `3` dispatch recoveries before `FAILED`).
  - Resets `FAILED` outbox rows back to `PENDING` for still-`QUEUED` jobs once Redis recovers, and recreates missing outbox events for orphaned `QUEUED` jobs older than `60s`.
- **Celery Execution & Retries (`ve.run_research_job`)**:
  - Time limit: `research_job_budget_seconds` (`480s`). `max_retries=2` with countdown `min(60, 5 * 2^retries)`.
  - Atomic compare-and-swap claim (`UPDATE research_jobs SET status='RUNNING' WHERE status IN ('QUEUED','DISPATCHED','RETRYING') AND execution_id=:exec_id`) guarantees only one worker executes a given `execution_id`.
  - Retrying a terminal job (`POST /api/v1/research/{job_id}/retry`) generates a fresh `execution_id` so prior runs or checkpoints never collide.

### 3.4 LangGraph Multi-Agent Research Pipeline (`services/orchestrator/graph.py`)

```mermaid
flowchart TD
    S(["START"]) --> A1["a1_website (20%)"]
    A1 --> A3["a3_reputation (35%)"]
    A1 --> A2["a2_legal (50%)"]
    A3 --> CUR["curator (60%)"]
    A2 --> CUR
    CUR --> A4["a4_business (72%)"]
    A4 --> CV["cross_verifier (80%)"]
    CV --> A56["a5_a6: A5 Risk + A6 Opportunity (90-92%)"]
    A56 --> FIN["finalize: Score + Triage + Report + CRM Outbox (100%)"]
    FIN --> E(["END"])
```

- **Depth Page Caps**: `quick` -> `min(4, max_pages_per_job)`, `standard` -> `min(8, max_pages_per_job)`, `deep` -> `max_pages_per_job` (default `12`).
- **Cancellation & Fault Tolerance**: Every node checks `_is_cancelled` before starting; if an individual agent (`A1`–`A4`) raises an exception, it logs an `AgentRun(status="FAILED")`, emits a typed fallback report, sets `had_failures=True`, and lets downstream nodes continue so a `PARTIAL` report is still produced.

#### Detailed Stage Breakdown

1. **A1 Website Investigator (`services/agents/a1_website.py`, `providers/domain.py`, `providers/crawl.py`)**:
   - Normalizes `supplied_website` or discovers candidate URL via `search_web_public` (filtering out `_NON_OFFICIAL_HOSTS` like LinkedIn, Facebook, X, Wikipedia, Crunchbase, Bloomberg, Glassdoor, Yelp).
   - Runs **Domain Intel** (`inspect_domain_network`) in parallel with **Web Crawling** (`crawl_company_site`):
     - DNS A-record resolution (`resolve_public_addresses`) + MX lookup (`dnspython`) + TLS handshake inspection (`ssl.create_default_context`) + RDAP lookup (`https://rdap.org/domain/{domain}`) for registration date, age in days, and registrar.
     - Polite crawling respecting `robots.txt`, max `4` redirects, `2MB` body cap, SSRF IP pinning, `trafilatura` + `BeautifulSoup` text/contact/social/link extraction, and `ThreadPoolExecutor(max_workers=4)` for subpages (`/about`, `/about-us`, `/services`, `/contact`, `/contact-us`, `/team`, `/careers`, `/portfolio`).
   - Runs `analyze_website_authenticity` to flag `parked_domain_indicators`, `placeholder_text_detected`, `generic_template_boilerplate`, `identical_content_across_pages`, `missing_public_contact_details`, `minimal_website_content`, `invalid_or_missing_tls`.
   - Persists `WebsiteSnapshot` and `Evidence` records (`rdap_dns_tls`, `official_website`, `search_*`).

2. **A2 Legal Investigator (`services/agents/a2_legal.py`, `providers/registry.py`)**:
   - Explicit country coverage policy (`COVERED_COUNTRIES`):
     - **GB / UK / United Kingdom**: `companies_house` (requires `COMPANIES_HOUSE_API_KEY`; fetches up to 10 officers) -> fallback `gleif`.
     - **US / USA / United States**: `sec_edgar` (`efts.sec.gov` 10-K search with `SEC_EDGAR_USER_AGENT`) -> fallback `gleif`.
     - **All other countries**: `coverage_status="NOT_COVERED"`, queries global open `gleif` LEI API (`api.gleif.org`, ISO-2 country filtered).
   - Requires an **unambiguous exact normalized name match** (`len(matches) == 1`) to prevent conflating similarly named companies.
   - Persists `RegistryRecord`, `Officer` rows, and `Evidence`.

3. **A3 Reputation & Online Presence Investigator (`services/agents/a3_reputation.py`)**:
   - Never logs in or bypasses authentication walls.
   - Records social links published directly on the official website (`links_to_official_domain=True`, `verified=True`).
   - Searches public snippets for `linkedin.com/company`, `facebook.com`, `x.com`, `google.com/maps` and public reviews/complaints/news (`_ADVERSE_KEYWORDS`), enforcing `_matches_target_entity` and `enforce_legal_safe_language`.
   - Persists `SocialProfile` and `Evidence`.

4. **Source Curator (`services/pipeline/curator.py`)**:
   - Strips tracking query params (`utm_*`, `gclid`, `fbclid`, `ref`), deduplicates by normalized URL and SHA-256 content hash, ranks primary official sources first, and caps at `max_curated_sources_per_category` (`6`).

5. **A4 Business Activity Investigator (`services/agents/a4_business.py`)**:
   - Feeds up to 12 verified, `<untrusted_data>`-wrapped evidence excerpts into `llm_manager.generate_structured` (with `BusinessActivityReport` schema) to extract industry, business model, services/products, operating regions, identifiable clients/projects, hiring signals, tech capabilities, and stated-identity consistency.
   - **Deterministic Fallback**: If LLMs are disabled/unavailable or `research_job_budget_seconds` is exceeded, classifies capabilities via `_CAPABILITY_KEYWORDS` regex matching.

6. **Cross-Verifier (`services/pipeline/cross_verifier.py`)**:
   - Deterministically compares Lead Input vs A1 vs A2 vs A3 vs A4 across 6 checks, creating `Conflict` rows without auto-resolving:
     - `company_name` (Lead vs Registry legal name, `HIGH`)
     - `business_email` (Free-mail domain, `MEDIUM`) or `email_vs_website_domain` (Corporate mismatch, `HIGH`)
     - `website_domain` (Supplied URL vs Final redirect domain, `MEDIUM`)
     - `country` (Lead country vs Registry registered address, `MEDIUM`)
     - `social_profiles` (Unverified/inconsistent profiles, `LOW`)
     - `business_activity` (Stated industry vs A4 observed activity, `LOW`)

7. **A5 Risk & A6 Opportunity Investigators (`a5_risk.py`, `a6_opportunity.py`)**:
   - **A5 Risk** evaluates website reachability (404 / 401 / 403 / 429 classified as `UNKNOWN` / `LOW`, unreachable as `HIGH`), parked/placeholder flags, domain age `<180` days, email domain checks, registry warnings/uncovered status (`UNKNOWN`), cross-verification conflicts, and adverse media. Optional LLM prose synthesis strictly sanitized by `enforce_legal_safe_language`. Persists `RiskFlag` rows.
   - **A6 Opportunity** runs concurrently in a `ThreadPoolExecutor` and evaluates Virtual Employee's 10-service catalog (`Software Development`, `Dedicated Developers`, `AI/ML`, `AI Automation`, `Data Engineering`, `QA & Testing`, `IT Support`, `Customer Support`, `Back-Office Operations`, `Digital Marketing`) via LLM or deterministic keyword mapping over A4/A3 signals.

### 3.5 Deterministic Scoring & Triage (`services/pipeline/scoring.py`, `services/pipeline/triage.py`)

#### Five Independent 0–100 Scores (`Scorecard` + `ScoreFactor`)
High opportunity **never** lowers risk; missing/uncovered data reduces `research_coverage` and populates `missing_information` rather than inflating `risk`.

| Score Dimension | Baseline | Key Positive / Risk Drivers |
|---|---|---|
| `identity_confidence` | `15.0` | `+25` reachable website & DNS; `+20` corporate email domain match (`-10` mismatch); up to `+30` registry match (`+15` partial web allowance if `NOT_COVERED` & domain age >= 365d & TLS valid); `+15` official backlinked socials (`+7` unverified socials) |
| `credibility` | `20.0` | `+15` valid TLS; `+20` domain age >= 365d (`+10` if >= 180d); `+20` >= 2 substantive non-parked/non-placeholder pages; `+15` active registry match; `+10` identifiable clients/projects |
| `risk` | `10.0` | `+25` unreachable website; `+35` parked domain; `+20` placeholder copy; `+25`–`+30` new domain (`<180d` / `<60d`); `+15` free-mail (`+20` domain mismatch); `+10` missing public contacts; `+4`/`+8`/`+15` per conflict (`LOW`/`MEDIUM`/`HIGH`); `+35` official warning; `+15` template duplication |
| `opportunity` | `20.0` | Up to `+45` (`15 * HIGH` + `8 * MEDIUM` VE service recommendations); `+15` hiring/expansion signals; `+10` tech/ops capabilities |
| `research_coverage` | `0.0` | `+25` reachable website; `+15` RDAP age available; `+25` registry match (`+10` if `NOT_COVERED` attempted); `+15` reputation/social data; `+10` business activity extracted; `+10` >= 3 verified/partially-verified unique evidence URLs |

#### Six Deterministic Triage Rules (`evaluate_triage`)

| Priority | Condition | Tier | Action | `insufficient_data` | `rule_fired` |
|---|---|---|---|---|---|
| 1 | `official_warnings` present AND `identity_confidence >= 80` | `HIGH` | `ESCALATE` | `False` | `RULE_1_OFFICIAL_WARNING_AND_IDENTITY_GE_80` |
| 2 | `risk >= 65` | `HIGH` | `ESCALATE` | `False` | `RULE_2_RISK_GE_65` |
| 3 | `risk >= 35` OR any `MEDIUM`/`HIGH` conflict | `MEDIUM` | `REVIEW` | `coverage < 50` | `RULE_3_RISK_GE_35_OR_MATERIAL_CONFLICTS` |
| 4 | `research_coverage < 50` OR `identity_confidence < 60` | `MEDIUM` | `REVIEW` | `True` | `RULE_4_INSUFFICIENT_DATA_COV_LT_50_OR_ID_LT_60` |
| 5 | `risk < 35` AND `identity_confidence >= 70` | `LOW` | `PROCEED` | `False` | `RULE_5_RISK_LT_35_AND_IDENTITY_GE_70` |
| 6 | Fallback | `MEDIUM` | `REVIEW` | `False` | `RULE_6_DEFAULT_HUMAN_REVIEW` |

*Additional Finalization Guard*: If the job status is `PARTIAL` (stage failed or no meaningful verified evidence) and triage would otherwise be `LOW`, `node_finalize` forces `MEDIUM` / `REVIEW` (`insufficient_data=True`, `rule_fired="INCOMPLETE_RESEARCH"`).

### 3.6 Reports, Review Queue & Exports (`report_content.py`, `reports.py`, `api/v1/reports.py`, `api/v1/review_queue.py`)

- **Strict Evidence Attribution (`CompanyReport`)**:
  - Filters out unattributable, 404, or invalid-URL evidence from `sources`, assigns sequential references (`S1`, `S2`, ...), and validates via Pydantic `@model_validator` that all 6 sections (`website`, `registry`, `reputation`, `business`, `risk`, `opportunity`) exist in order and every `references` entry maps to a real `ReportSource`.
  - Optional LLM editorial highlight selection picks 1–3 top findings for `executive_summary` (gracefully falling back to the top 3 candidates if LLM fails).
- **Export Formats**:
  - **JSON**: `GET /api/v1/reports/{job_id}/json` (stored inline in `reports.summary_json` keyed by `execution_id`).
  - **Markdown**: `GET /api/v1/reports/{job_id}/markdown` (escaped GFM tables with source links).
  - **PDF**: `GET /api/v1/reports/{job_id}/pdf` (ReportLab with Unicode/Indic font fallback, clickable source links, striped tables, and footer).
- **Human Review Queue & Feedback**:
  - `GET /api/v1/review-queue` lists finalized (`COMPLETED` / `PARTIAL`) jobs where `tier IN ('MEDIUM', 'HIGH')` OR `insufficient_data = True`.
  - `POST /api/v1/research/{job_id}/review` (Manager+) lets reviewers `CONFIRM` or `OVERRIDE` tier/action (enforcing tier-action alignment `LOW->PROCEED`, `MEDIUM->REVIEW`, `HIGH->ESCALATE`) with a mandatory reason, updating `TriageDecision`, `Lead.status`, `ReviewAction`, and `AuditLog`.
  - `POST /api/v1/research/{job_id}/feedback` (Analyst+) logs `FEEDBACK_CORRECT` / `FEEDBACK_WRONG`.

### 3.7 Free-First Provider Strategy, Quota Enforcement & LLM Failover (`providers/manager.py`, `services/llm.py`)

| Capability | Priority 1 | Priority 2 | Priority 3 | Caching (`source_fetches`) |
|---|---|---|---|---|
| **Web Search** | `tavily` (quota-guarded) | `searxng` (`SEARXNG_BASE_URL`) | `duckduckgo` HTML | `cache_ttl_search_seconds` (`86400s` / 24h) |
| **Web Crawl** | `http_crawler` (free, SSRF-pinned) | `firecrawl` (quota-guarded fallback on 401/403/429/JS shell) | — | `cache_ttl_crawl_seconds` (`86400s` / 24h) |
| **Domain Intel** | `rdap_dns_tls` (DNS + MX + TLS + `rdap.org`) | — | — | `cache_ttl_rdap_seconds` (`604800s` / 7d) |
| **Corporate Registry** | `companies_house` (GB) / `sec_edgar` (US) | `gleif` (Global open LEI API) | `NOT_COVERED` (`fca` unimplemented) | `cache_ttl_registry_seconds` (`604800s` / 7d) |
| **Structured LLM** | `groq` (`openai/gpt-oss-120b`) | `groq` (`openai/gpt-oss-20b`) | `ollama` (`llama3.2:3b`) -> `disabled` deterministic | — |

- **Quota Policy**: `0` = **DISABLED** (zero external calls permitted); `>0` = strict monthly cap enforced via `QuotaReservation` + PostgreSQL `pg_advisory_xact_lock`; `-1` = unlimited.
- **Per-Job Caps**: `max_search_calls_per_job` (`8`), `max_pages_per_job` (`12`), `research_job_budget_seconds` (`480s`).

### 3.8 Security, Privacy & Compliance (`core/security.py`, `core/logging.py`, `workers/tasks.py`)

- **SSRF Defense (`validate_url_ssrf`, `resolve_public_addresses`)**: Restricts schemes to `http`/`https`, standard ports `80`/`443`, no URL credentials, blocks `localhost`, `*.local`, `*.internal`, cloud metadata IPs (`169.254.169.254`, `100.100.100.200`), private/loopback/link-local/reserved/multicast/CGNAT (`100.64.0.0/10`), and pins the resolved public IP on every redirect hop (`_safe_fetch_with_redirects`).
- **Prompt Injection & LLM Privacy**: `sanitize_untrusted_text` filters instruction-override phrases (`ignore previous instructions`, `system:`, `<|im_start|>`, `[INST]`), `wrap_untrusted_content` wraps scraped text in `<untrusted_data>` XML tags, and `filter_private_lead_data` strips `contact_email`, `email`, `phone`, `notes`, `crm_data`, `raw_payload` before any LLM call.
- **Secret Masking**: `JsonFormatter` redacts `gsk_`, `tvly-`, `fc-`, `ve_pat_`, Bearer tokens, credential key-value pairs, and configured secrets from all logs.
- **DPDP / GDPR Compliance**: `DELETE /api/v1/companies/{company_id}` cascades deletion across all company intelligence; Celery task `ve.cleanup_retention` purges expired `SourceFetch` cache rows (`raw_fetch_retention_days=30`) and expired `WebhookReplay` nonces.

### 3.9 Model Context Protocol (MCP) Server (`app/mcp_server/server.py`)

- Exposed at `POST /mcp` (authenticated JSON-RPC 2.0, protocol `2024-11-05`, rate-limited at `60/min`) and optionally via stdio (`python -m app.mcp_server.server` using `VE_MCP_TOKEN`).
- Supports `initialize`, `tools/list`, and `tools/call`:
  - `research_company` (`analyst`+): Find/create company & queue research job.
  - `get_research_status` (`viewer`+): Job status, progress, scores, and triage.
  - `get_company_report` (`viewer`+): `markdown` or `json` report (no raw lead contacts).
  - `get_evidence` (`viewer`+): Evidence list, optionally filtered by `agent`.
  - `list_review_queue` (`manager`+): Pending Medium/High/Insufficient-data review items.
- **Guardrail**: Explicitly rejects `override_triage` and `push_crm` with `HTTP 403 Forbidden`. All MCP tool calls write `AuditLog` entries.

### 3.10 Frontend Application (`frontend/src/`)

| Route | Component | Features & Behavior |
|---|---|---|
| `/` | `DashboardPage` | Live queue health banner, 5 KPI cards, triage risk distribution bars, opportunity overview, recent 25 jobs table; polls every 4s while jobs are running and `/health/ready` every 15s |
| `/leads` | `LeadsPage` | Search + status/triage filters, single-lead intake form (60+ countries, 18 industries, depth selector), CSV bulk upload, delete confirmation modal with cascade warning; polls every 3s while jobs active |
| `/companies/:companyId` | `CompanyIntelligencePage` | Renders `CompanyReport`, "Research again" trigger, sales "Verdict correct/wrong" feedback buttons, and historical runs switcher |
| `/progress/:jobId?` | `ResearchProgressPage` | Live progress bar, elapsed timer, queue/outbox diagnostic alert, 11-stage workflow tracker, Cancel / Retry actions, per-agent latency/model/error cards; polls every 2s until terminal |
| `/review-queue` | `ReviewQueuePage` | Filter by `HIGH`, `MEDIUM`, `PARTIAL`, `INSUFFICIENT`; one-click `Confirm` or modal `Override` with mandatory audit reason |
| `/reports` | `ReportsPage` | Finalized job selector, live `CompanyReport` preview (with expandable source evidence records), and `PDF` / `Markdown` / `JSON` blob downloads |
| `/providers` | `ProvidersAdminPage` | LLM fallback chain card, cache/usage stats, Queue & Worker infrastructure panel with manual `Retry Outbox Dispatch` trigger, and live `Run Live Health Probe` for all 10 providers |

---

## 4. API Specification (`/api/v1` & `/mcp`)

### 4.1 Response Envelope (`schemas/common.py`)

All `/api/v1` JSON endpoints return:
```json
{
  "success": true,
  "data": {},
  "error": null,
  "request_id": "<X-Request-ID or uuid4 hex>",
  "meta": {}
}
```
Errors return `"success": false`, `"data": null`, and `"error": { "code": "...", "message": "...", "details": ... }`.

### 4.2 Endpoints Reference

#### Health & Diagnostics (`api/v1/health.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `GET /api/v1/health/live` | Public | Liveness probe (`{"status": "alive"}`) |
| `GET /api/v1/health/ready` | Public | Readiness probe (DB, Redis, Celery broker/backend, worker ping & registered task check, outbox backlog). Returns `503` if DB is down |
| `GET /api/v1/health/queue` | Public | Queue health check; returns `503` if DB or broker/worker is unhealthy |
| `GET /api/v1/health/admin` | `admin` | Detailed diagnostics including environment, eager mode, and masked Redis/broker/backend endpoints |

#### Authentication & Tokens (`api/v1/auth.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `GET /api/v1/auth/config` | Public | Returns `{ demo_mode, demo_username }` (never exposes hashes/secrets) |
| `POST /api/v1/auth/login` | Public (RL 10/min) | Verifies `{ username, password }` with Argon2id + brute-force lockout; returns `{ token, expires_at, user }` |
| `POST /api/v1/auth/logout` | Any authenticated | Revokes the active Bearer / `X-API-Key` token |
| `GET /api/v1/auth/me` | Any authenticated | Returns current `UserInfo` |
| `GET /api/v1/auth/tokens` | Any authenticated | Lists PAT metadata (`id`, `name`, `scopes`, `expires_at`, `revoked_at`, `last_used_at`, `created_at`) |
| `POST /api/v1/auth/tokens` | `analyst`+ | Creates a new PAT (`201 Created`); plaintext token returned once |
| `POST /api/v1/auth/tokens/{token_id}/revoke` | Owner or `admin` | Revokes a PAT |

#### Leads & Intake (`api/v1/leads.py`, `api/v1/webhooks.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `POST /api/v1/leads` | `analyst`+ (RL 30/min) | Create lead & auto-start research (`202 Accepted`; `409` on duplicate explicit `idempotency_key`) |
| `GET /api/v1/leads` | `viewer`+ | List leads with filters `q`, `status`, `country`, `triage_tier`, `limit` (1–200), `offset`. Hides `contact_email` for `viewer` |
| `PATCH /api/v1/leads/{lead_id}` | `analyst`+ | Update `website`, `industry`, `notes`, `status` |
| `DELETE /api/v1/leads/{lead_id}` | `analyst`+ | Delete lead, lead-scoped jobs, and orphaned company if unreferenced |
| `POST /api/v1/leads/import` | `analyst`+ (RL 10/min) | Multipart CSV bulk import (`file`); creates/deduplicates leads and dispatches research (`202 Accepted`) |
| `POST /api/v1/webhooks/leads` | HMAC (`X-VE-Signature`, `X-VE-Timestamp`) (RL 60/min) | Replay-protected public webhook intake (`202 Accepted`, `401` invalid HMAC, `409` replay) |
| `POST /api/v1/integrations/crm/leads` | `service` or `admin` (RL 60/min) | Authorized CRM lead intake (`202 Accepted`) |

#### Companies (`api/v1/companies.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `GET /api/v1/companies` | `viewer`+ | List companies (`q`, `country`, `limit`) with latest job status, triage, and risk/opportunity scores |
| `GET /api/v1/companies/{company_id}` | `viewer`+ | Company intelligence view (`job_id`, `include_details`). Returns `CompanyReport`, snapshots, registry records, socials, conflicts, risk flags, scorecard, triage, evidence |
| `GET /api/v1/companies/{company_id}/research` | `viewer`+ | Full historical `ResearchJob` list for a company |
| `DELETE /api/v1/companies/{company_id}` | `admin` | DPDP/GDPR cascade deletion of company and all child records |

#### Research Jobs, Streaming & Review (`api/v1/research.py`, `api/v1/review_queue.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `GET /api/v1/research/dashboard/stats` | `viewer`+ | KPI counts, triage distribution, average/high opportunity metrics, recent 25 jobs |
| `POST /api/v1/research` | `analyst`+ (RL 30/min) | Start manual/re-research job (`company_id` or `lead_id`, `depth`, optional `idempotency_key`; `202 Accepted`) |
| `GET /api/v1/research/{job_id}` | `viewer`+ | Detailed job status, elapsed time, lifecycle/outbox metadata, `agent_runs`, `scorecard`, `triage`, `report` |
| `GET /api/v1/research/{job_id}/events` | `viewer`+ | SSE progress stream subscribing to Redis Pub/Sub `job:{job_id}:events` + `JobEventBus` + DB snapshots |
| `POST /api/v1/research/{job_id}/retry` | `analyst`+ (RL 15/min) | Retry terminal job with a new `execution_id` (`202 Accepted`; `409` if non-terminal) |
| `POST /api/v1/research/{job_id}/cancel` | `analyst`+ | Cancel active job (`409` if already terminal) |
| `GET /api/v1/research/{job_id}/evidence` | `viewer`+ | List job evidence (`agent`, `verification_status` filters) |
| `GET /api/v1/research/{job_id}/conflicts` | `viewer`+ | List job cross-verification conflicts |
| `GET /api/v1/research/{job_id}/triage` | `viewer`+ | Fetch job `TriageDecision` |
| `POST /api/v1/research/{job_id}/review` | `manager`+ | `CONFIRM` or `OVERRIDE` triage (`tier`, `action`, `reason` >= 3 chars); updates lead status |
| `POST /api/v1/research/{job_id}/feedback` | `analyst`+ | Record sales feedback (`verdict_correct`, `reason`) |
| `POST /api/v1/research/outbox/recover` | `admin` | Manually recover pending/failed/stalled outbox jobs |
| `GET /api/v1/review-queue` | `viewer`+ | List finalized `MEDIUM`/`HIGH` or `insufficient_data` jobs (`tier`, `insufficient_data`, `job_status`, `limit`) |

#### Reports & Providers (`api/v1/reports.py`, `api/v1/providers.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `GET /api/v1/reports/{job_id}/json` | `viewer`+ | Finalized `CompanyReport` JSON (`409` if job not `COMPLETED`/`PARTIAL`) |
| `GET /api/v1/reports/{job_id}/markdown` | `viewer`+ | Downloadable `.md` report (`text/markdown`) |
| `GET /api/v1/reports/{job_id}/pdf` | `viewer`+ | Downloadable `.pdf` report (`application/pdf`) |
| `GET /api/v1/providers` | `viewer`+ | Provider configuration, quota status, and LLM summary |
| `GET /api/v1/providers/health` | `viewer`+ | Executes live probes for configured providers (`Tavily`, `Firecrawl`, `GLEIF`, `SearXNG`) |
| `GET /api/v1/providers/usage` | `viewer`+ | Current month (`YYYY-MM`) provider calls/units, `SourceFetch` cache counts, LLM summary |

#### MCP JSON-RPC 2.0 (`app/mcp_server/server.py`)
| Method & Path | Auth / Role | Description |
|---|---|---|
| `POST /mcp` | Any authenticated (RL 60/min) | JSON-RPC 2.0 handler (`initialize`, `tools/list`, `tools/call`) for internal AI clients |

---

## 5. Database Schema (`backend/app/db/models.py`, Alembic `f7f911314296`)

All primary keys are `UUID` (`Uuid(as_uuid=True)`), all timestamps are timezone-aware `DateTime(timezone=True)`, and structured columns use `PortableJSON` (`JSONB` in PostgreSQL, `JSON` in SQLite).

```mermaid
erDiagram
    users ||--o{ access_tokens : owns
    users ||--o{ leads : creates
    users ||--o{ review_actions : performs
    users ||--o{ audit_logs : triggers
    companies ||--o{ leads : has
    companies ||--o{ research_jobs : has
    leads ||--o{ research_jobs : initiates
    research_jobs ||--o{ agent_runs : records
    research_jobs ||--o{ evidence : collects
    research_jobs ||--o{ website_snapshots : captures
    research_jobs ||--o{ registry_records : stores
    research_jobs ||--o{ social_profiles : discovers
    research_jobs ||--o{ conflicts : detects
    research_jobs ||--o{ risk_flags : flags
    research_jobs ||--o| scorecards : produces
    research_jobs ||--o| triage_decisions : yields
    research_jobs ||--o{ review_actions : logs
    research_jobs ||--o{ reports : exports
    research_jobs ||--o{ outbox_events : emits
    registry_records ||--o{ officers : lists
    scorecards ||--o{ score_factors : explains
```

### 5.1 Table-by-Table Schema

1. **`users`**: `id` (PK), `email` (`String(255)`, unique, indexed), `full_name` (`String(255)`), `role` (`String(32)`, default `"analyst"`), `is_active` (`Boolean`, default `True`), `created_at`.
2. **`access_tokens`**: `id` (PK), `user_id` (FK -> `users.id`, `CASCADE`, indexed), `name` (`String(120)`), `token_hash` (`String(64)`, unique, indexed), `scopes` (`JSON`), `expires_at`, `revoked_at`, `last_used_at`, `created_at`.
3. **`companies`**: `id` (PK), `name` (`String(255)`), `normalized_name` (`String(255)`, indexed), `domain` (`String(255)`, nullable, indexed), `country` (`String(64)`, indexed), `industry` (`String(160)`, nullable), `created_at`, `updated_at`. Composite index: `ix_companies_norm_country(normalized_name, country)`.
4. **`leads`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `source` (`String(32)`, default `"ui"`), `company_name` (`String(255)`), `website` (`String(512)`, nullable), `contact_email` (`String(255)`), `country` (`String(64)`, indexed), `industry` (`String(160)`, nullable), `notes` (`Text`, nullable), `status` (`String(32)`, default `"NEW"`, indexed), `idempotency_key` (`String(128)`, unique, indexed), `created_by_user_id` (FK -> `users.id`, `SET NULL`), `created_at`, `updated_at`.
5. **`research_jobs`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `lead_id` (FK -> `leads.id`, `SET NULL`, indexed), `status` (`String(32)`, default `"QUEUED"`, indexed), `depth` (`String(32)`, default `"standard"`), `progress_pct` (`Integer`, default `0`), `current_stage` (`String(64)`, default `"QUEUED"`), `retry_count` (`Integer`, default `0`), `execution_id` (`String(64)`), `request_id` (`String(64)`), `idempotency_key` (`String(128)`, unique, indexed), `error_message` (`Text`, nullable), `partial_results` (`JSON`), `started_at`, `completed_at`, `created_at`, `updated_at`.
6. **`agent_runs`**: `id` (PK), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `agent` (`String(48)`, indexed), `attempt` (`Integer`, default `1`), `status` (`String(32)`, default `"PENDING"`), `result` (`JSON`, nullable), `error` (`Text`, nullable), `provider` (`String(64)`, nullable), `model` (`String(128)`, nullable), `latency_ms` (`Integer`, nullable), `tokens_used` (`Integer`, default `0`), `created_at`, `completed_at`.
7. **`evidence`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `agent` (`String(48)`, indexed), `title` (`String(255)`), `summary` (`Text`), `url` (`String(1024)`), `source_type` (`String(64)`), `published_at` (nullable), `retrieved_at`, `excerpt` (`Text`), `verification_status` (`String(32)`, default `"UNVERIFIED"`, indexed), `confidence` (`Float`, default `0.5`), `related_score_factor` (`String(96)`, nullable), `is_primary_source` (`Boolean`, default `False`), `content_hash` (`String(64)`), `created_at`.
8. **`registry_records`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `registry` (`String(64)`), `country` (`String(64)`), `coverage_status` (`String(32)`, default `"NOT_COVERED"`), `registration_number` (`String(128)`, nullable), `legal_name` (`String(255)`, nullable), `legal_status` (`String(64)`, nullable), `registered_address` (`Text`, nullable), `record` (`JSON`), `match_confidence` (`Float`), `match_reasoning` (`Text`), `evidence_id` (FK -> `evidence.id`, `SET NULL`), `created_at`.
9. **`officers`**: `id` (PK), `registry_record_id` (FK -> `registry_records.id`, `CASCADE`, indexed), `name` (`String(255)`), `role` (`String(128)`, nullable), `appointed_on` (`String(32)`, nullable), `resigned_on` (`String(32)`, nullable), `created_at`.
10. **`website_snapshots`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `url` (`String(1024)`), `final_url` (`String(1024)`, nullable), `http_status` (`Integer`, nullable), `tls_valid` (`Boolean`, nullable), `dns_resolved` (`Boolean`, nullable), `domain_age_days` (`Integer`, nullable), `rdap_data` (`JSON`), `metadata` (`JSON`), `authenticity_flags` (`JSON`), `content_hash` (`String(64)`), `fetched_at`.
11. **`social_profiles`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `platform` (`String(48)`), `url` (`String(1024)`), `handle` (`String(160)`, nullable), `links_to_official_domain` (`Boolean`), `verified` (`Boolean`), `employee_signal` (`String(128)`, nullable), `evidence_id` (FK -> `evidence.id`, `SET NULL`), `created_at`.
12. **`conflicts`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `field` (`String(64)`), `values` (`JSON`), `evidence_ids` (`JSON`), `confidence` (`Float`), `severity` (`String(16)`), `description` (`Text`), `resolved` (`Boolean`, default `False`), `created_at`.
13. **`risk_flags`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `category` (`String(64)`), `severity` (`String(16)`), `status` (`String(16)`), `title` (`String(255)`), `description` (`Text`), `evidence_ids` (`JSON`), `confidence` (`Float`), `created_at`.
14. **`scorecards`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, unique), `identity_confidence` (`Float`), `credibility` (`Float`), `risk` (`Float`), `opportunity` (`Float`), `research_coverage` (`Float`), `rationale` (`Text`), `missing_information` (`JSON`), `created_at`.
15. **`score_factors`**: `id` (PK), `scorecard_id` (FK -> `scorecards.id`, `CASCADE`, indexed), `score_name` (`String(48)`), `factor` (`String(128)`), `weight` (`Float`), `contribution` (`Float`), `reasoning` (`Text`), `evidence_ids` (`JSON`), `confidence` (`Float`), `missing_info` (`Text`, nullable).
16. **`triage_decisions`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, unique), `tier` (`String(16)`, indexed), `action` (`String(16)`), `insufficient_data` (`Boolean`), `rule_fired` (`String(160)`), `decided_by` (`String(128)`), `is_override` (`Boolean`), `override_reason` (`Text`, nullable), `created_at`, `updated_at`.
17. **`review_actions`**: `id` (PK), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `user_id` (FK -> `users.id`, `SET NULL`), `action` (`String(32)`), `previous_tier` (`String(16)`, nullable), `new_tier` (`String(16)`, nullable), `previous_action` (`String(16)`, nullable), `new_action` (`String(16)`, nullable), `reason` (`Text`), `created_at`.
18. **`reports`**: `id` (PK), `company_id` (FK -> `companies.id`, `CASCADE`, indexed), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `format` (`String(16)`), `storage_reference` (`String(255)`), `content_text` (`Text`, nullable), `summary_json` (`JSON`), `created_at`.
19. **`outbox_events`**: `id` (PK), `job_id` (FK -> `research_jobs.id`, `CASCADE`, indexed), `event_type` (`String(64)`, indexed), `payload` (`JSON`), `delivery_status` (`String(24)`, indexed, default `"PENDING"`), `attempts` (`Integer`), `last_error` (`Text`, nullable), `dispatched_at`, `created_at`.
20. **`provider_usage_logs`**: `id` (PK), `provider` (`String(64)`, indexed), `operation` (`String(64)`), `job_id` (FK -> `research_jobs.id`, `SET NULL`, indexed), `month_key` (`String(7)`, indexed), `units` (`Integer`), `success` (`Boolean`), `latency_ms` (`Integer`, nullable), `cached` (`Boolean`), `error` (`Text`, nullable), `created_at`.
21. **`quota_reservations`**: `id` (PK), `provider` (`String(64)`, indexed), `month_key` (`String(7)`, indexed), `job_id` (FK -> `research_jobs.id`, `SET NULL`), `reserved_units` (`Integer`), `consumed_units` (`Integer`), `status` (`String(24)`, indexed), `created_at`, `updated_at`.
22. **`provider_health`**: `id` (PK), `provider` (`String(64)`, unique, indexed), `status` (`String(24)`), `detail` (`Text`), `latency_ms` (`Integer`, nullable), `checked_at`.
23. **`source_fetches`**: `id` (PK), `cache_key` (`String(128)`, unique, indexed), `provider` (`String(64)`, indexed), `url_or_query` (`String(1024)`), `status_code` (`Integer`, nullable), `content_json` (`JSON`), `expires_at` (indexed), `created_at`.
24. **`audit_logs`**: `id` (PK), `user_id` (FK -> `users.id`, `SET NULL`), `actor` (`String(128)`), `action` (`String(64)`, indexed), `target_type` (`String(64)`), `target_id` (`String(128)`), `detail` (`JSON`), `request_id` (`String(64)`), `created_at`.
25. **`webhook_replays`**: `id` (PK), `nonce_hash` (`String(64)`, unique, indexed), `expires_at` (indexed), `created_at`.

*(Note: Total 25 tables defined in `backend/app/db/models.py` and `f7f911314296_initial_schema.py`.)*

---

## 6. Configuration & Environment Variables (`backend/app/core/config.py`, `frontend/`)

### Backend (`Settings`)
- **App & DB**: `APP_NAME`, `APP_ENV` (`development|staging|production|test`), `DEBUG`, `API_V1_PREFIX` (`/api/v1`), `LOG_LEVEL`, `DATABASE_URL` (auto-normalized to `postgresql+psycopg://` for Postgres/Neon).
- **Redis & Celery**: `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER` (auto-syncs managed Redis URLs and blocks silent localhost fallback in `production`).
- **Auth & Security**: `CORS_ALLOWED_ORIGINS`, `CORS_ORIGIN_REGEX`, `WEBHOOK_HMAC_SECRET`, `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (`300`), `ACCESS_TOKEN_DEFAULT_TTL_HOURS` (`720`), `BOOTSTRAP_ADMIN_TOKEN`, `DEMO_MODE` (`true`), `DEMO_ADMIN_USERNAME` (`admin`), `DEMO_ADMIN_PASSWORD_HASH`.
- **Rate Limits (`/min`)**: `RATE_LIMIT_LOGIN_PER_MIN` (`10`), `RATE_LIMIT_RESEARCH_PER_MIN` (`30`), `RATE_LIMIT_RETRY_PER_MIN` (`15`), `RATE_LIMIT_IMPORT_PER_MIN` (`10`), `RATE_LIMIT_WEBHOOK_PER_MIN` (`60`), `RATE_LIMIT_MCP_PER_MIN` (`60`).
- **LLM**: `LLM_PROVIDER` (`groq|ollama|disabled`), `GROQ_API_KEY`, `GROQ_PRIMARY_MODEL` (`openai/gpt-oss-120b`), `GROQ_SECONDARY_MODEL` (`openai/gpt-oss-20b`), `OLLAMA_BASE_URL`, `OLLAMA_MODEL` (`llama3.2:3b`), `LLM_TIMEOUT_SECONDS` (`30`), `LLM_MAX_RETRIES` (`1`).
- **Providers & Budgets**: `TAVILY_API_KEY`, `TAVILY_MONTHLY_LIMIT` (`0`), `SEARXNG_BASE_URL`, `FIRECRAWL_API_KEY`, `FIRECRAWL_MONTHLY_LIMIT` (`0`), `COMPANIES_HOUSE_API_KEY`, `SEC_EDGAR_USER_AGENT`, `PROVIDER_TIMEOUT_SECONDS` (`15`), `RESEARCH_JOB_BUDGET_SECONDS` (`480`), `MAX_SEARCH_CALLS_PER_JOB` (`8`), `MAX_PAGES_PER_JOB` (`12`), `MAX_CRAWL_DEPTH` (`2`), `MAX_CURATED_SOURCES_PER_CATEGORY` (`6`), `CACHE_TTL_SEARCH_SECONDS` (`86400`), `CACHE_TTL_CRAWL_SECONDS` (`86400`), `CACHE_TTL_RDAP_SECONDS` (`604800`), `CACHE_TTL_REGISTRY_SECONDS` (`604800`).
- **Scoring, Triage & Compliance**: `DOMAIN_NEW_AGE_DAYS` (`180`), `TRIAGE_HIGH_RISK_THRESHOLD` (`65`), `TRIAGE_MEDIUM_RISK_THRESHOLD` (`35`), `TRIAGE_MIN_COVERAGE_THRESHOLD` (`50`), `TRIAGE_MIN_IDENTITY_REVIEW_THRESHOLD` (`60`), `TRIAGE_LOW_IDENTITY_MIN_THRESHOLD` (`70`), `TRIAGE_OFFICIAL_WARNING_IDENTITY_THRESHOLD` (`80`), `RAW_FETCH_RETENTION_DAYS` (`30`), `RESEARCH_HISTORY_RETENTION_DAYS` (`365`).
- **Outbound CRM**: `CRM_WEBHOOK_URL`, `CRM_WEBHOOK_SECRET`, `CRM_AUTO_PUSH_LOW_RISK` (`false`).

### Frontend (`frontend/.env*`)
- `VITE_API_BASE` (defaults to `/api/v1` via Vite proxy in dev, or Render API URL in production)
- `VITE_DEMO_USERNAME` / `VITE_DEMO_PASSWORD` (optional overrides for demo sign-in card)

---

## 7. Test Coverage Inventory

- **Backend (`backend/tests/`, `pytest`)**:
  - `test_unit_core.py`: Normalization, email domain analysis, website authenticity & curator, cross-verification conflicts, deterministic scoring & triage rules, quota `0=disabled`, SSRF/prompt-injection/privacy/legal-wording guardrails, deployment settings & CORS/Redis validation, default demo login, HTTP 404/entity-matching handling, SEC EDGAR & country ISO normalization.
  - `test_integration_workflow.py`: End-to-end LangGraph execution, retry with new `execution_id`, partial failure survival, unavailable sources -> `PARTIAL` (never auto-`PROCEED`), LLM failover chain & JSON retry, outbox Redis disconnect/reconnect & duplicate delivery guards, backoff & recovery, Celery task registration & `ve.ping`.
  - `test_api_and_mcp.py`: Auth/RBAC/token revocation, lead creation/CSV import/review/report exports (`JSON`/`MD`/`PDF`), webhook HMAC/replay/deduplication, MCP JSON-RPC tools & guardrails, rate limiting, providers health/quota states, demo login & brute-force lockout, `/health/ready` & `/health/queue` & `/health/admin`, lead cascade delete, email-optional & `WORLDWIDE` intake.
  - `test_company_report.py`: Report decision preservation, deduplication, and unrelated-source rejection.
  - `test_golden_dataset.py`: 30-company benchmark suite validating scoring/triage invariants across varied company profiles.
- **Frontend (`frontend/src/__tests__/app.test.tsx`, `vitest`)**:
  - React Testing Library + JSDOM suite covering authentication flow, dashboard rendering, leads intake/deletion, progress monitoring, review queue actions, report previews, and provider admin views.
