# VE – AI-Lead Research: Codebase Audit (Phase 1)

**Audit Date:** 2026-12-14  
**Scope:** Complete inspection of `backend/app/`, `backend/tests/`, `frontend/src/`, `docker-compose.yml`, `render.yaml`, `backend/.env.example`, `frontend/.env.example`, and `backend/requirements.txt`.

---

## 1. Repository Architecture & Dependencies

### Backend (`backend/app/`)
- **Entrypoint & Lifespan (`main.py`):** FastAPI `1.0.0` (`create_app`), CORS middleware, `X-Request-ID` context middleware, standard `ok_response` / `error_response` envelope handlers, `/api/v1` router, and `/mcp` JSON-RPC 2.0 endpoint. Lifespan runs `configure_logging()`, `Base.metadata.create_all(...)`, `ensure_bootstrap_admin(db)`, and a 15s `asyncio` outbox sweeper when `APP_ENV != "test"` and `CELERY_TASK_ALWAYS_EAGER=false`.
- **Core (`core/`):**
  - `config.py`: `Settings` (`pydantic-settings`), Redis URL synchronization, masked URL helper, secret redaction list, free-tier quota limits (`0 = disabled`, `-1 = unlimited`, `>0 = monthly cap`).
  - `security.py`: Argon2id password verification, SHA-256 `ve_pat_` PATs, 5-role RBAC (`service`, `viewer`, `analyst`, `manager`, `admin`), HMAC-SHA256 webhook validation, SSRF IP/port/hostname validator, prompt-injection line sanitizer, private lead field filter, legal-safe language filter, Redis/in-memory `RateLimiter`, `LoginBruteForceGuard`.
  - `logging.py`: Structured JSON formatter with `request_id`/`job_id` contextvars and regex/value secret masking.
  - `bootstrap.py`: Admin user bootstrap and CLI password-hash/token utilities.
- **Database (`db/`):** SQLAlchemy 2.0 + Alembic (`f7f911314296_initial_schema.py`), `psycopg[binary]>=3.2.0`, 25 ORM tables in `models.py`, `PortableJSON` (`JSONB` on Postgres).
- **Orchestrator (`services/orchestrator/`):**
  - `intake.py`: Lead normalization, SHA-256 idempotency keys, PostgreSQL advisory locks, `Company` history reuse, atomic `ResearchJob` + `OutboxEvent` persistence.
  - `outbox.py`: Transactional outbox dispatch (`RESEARCH_JOB_CREATED`, `CRM_DELIVERY`), `DISPATCHED` pre-commit before Celery publish, exponential backoff (`WAITING_FOR_WORKER`), abandoned `DISPATCHED` recovery (>120s), stalled `RUNNING`/`RETRYING` recovery, orphaned `QUEUED` recovery.
  - `events.py`: `JobEventBus` (in-process history + Redis Pub/Sub `job:{id}:events`).
  - `graph.py`: LangGraph `StateGraph(ResearchState)` compiling a fixed DAG (`START -> a1_website -> [a3_reputation, a2_legal] -> curator -> a4_business -> cross_verifier -> a5_a6 -> finalize -> END`).
- **Workers (`workers/`):** `celery_app.py` (JSON serialization, `acks_late=True`, `reject_on_worker_lost=True`, `rediss://` TLS cert verification) and `tasks.py` (`ve.run_research_job` with `max_retries=2`, `ve.dispatch_outbox`, `ve.ping`, `ve.cleanup_retention`, `worker_ready` recovery hook).
- **LLM (`services/llm.py`):** `LLMManager` with privacy filtering (`filter_private_lead_data`), JSON schema retry, and failover chain (`groq` primary `openai/gpt-oss-120b` -> `groq` secondary `openai/gpt-oss-20b` -> `ollama` `llama3.2:3b` -> `disabled`).
- **Dependencies (`backend/requirements.txt`):** FastAPI `<0.120`, Uvicorn, Pydantic v2, SQLAlchemy 2, Alembic, psycopg v3, Redis, Celery, LangGraph, httpx, truststore, trafilatura, BeautifulSoup4, dnspython, ReportLab, python-multipart, sse-starlette, argon2-cffi, pytest, pytest-asyncio.

### Frontend (`frontend/src/`)
- React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + TanStack React Query + React Router v7 (`App.tsx`, `lib/api.ts`, 7 pages, `CompanyReport.tsx`, `TriageBadge.tsx`, `LoginScreen.tsx`).
- Build verified via `tsc -b && vite build`; unit tests via Vitest + Testing Library (`src/__tests__/app.test.tsx`).

### Deployment Files
- `docker-compose.yml`: Defines `redis`, `api`, `worker`, `frontend`. (Previously also included a local `postgres:16-alpine` service overriding Neon `DATABASE_URL`; removed in Phase 1.)
- `render.yaml`: Defines `ve-lead-research-api`, `ve-lead-research-worker`, and `ve-lead-research-redis`.

---

## 2. Inspection of Existing Six Research Agents

1. **`A1_WEBSITE` (`services/agents/a1_website.py`):** Discovers website when missing (filtering social/directory hosts), runs `inspect_domain_network` (DNS A/MX, IPv4-first TLS handshake, RDAP) in parallel with `crawl_company_site` (robots.txt check, SSRF IP-pinned redirects, `trafilatura` + BeautifulSoup signal extraction, up to 4 concurrent subpages), evaluates authenticity flags (`curator.py`), persists `WebsiteSnapshot` and `Evidence`. Distinguishes HTTP 404, 401/403/429, DNS failure, and temporary unavailability.
2. **`A2_LEGAL` (`services/agents/a2_legal.py` + `providers/registry.py`):** Country-aware lookup (`GB` -> Companies House + GLEIF; `US` -> SEC EDGAR 10-K + GLEIF; others -> `NOT_COVERED` + GLEIF). Persists `RegistryRecord`, `Officer`, and `Evidence`.
   - **Defect observed:** `candidate_names` from `A1` is passed into `lookup_company_registry` but ignored in `registry.py`; `fca` is registered in `ProviderManager` as an unimplemented placeholder; cache read in `registry.py` mutated `cached.pop("officers", [])` in place (fixed in Phase 1).
3. **`A3_REPUTATION` (`services/agents/a3_reputation.py`):** Records official website social backlinks (`verified=True`) and searches public snippets for LinkedIn/Facebook/X/Google Maps and adverse mentions, gated by `_matches_target_entity` and `enforce_legal_safe_language`. Never logs in or bypasses auth walls.
   - **Defect observed:** `ReputationReport.inconsistent_profiles` is never populated by `A3`, making check #5 in `cross_verifier.py` unreachable dead logic.
4. **`A4_BUSINESS` (`services/agents/a4_business.py`):** Feeds up to 12 curated/crawled `<untrusted_data>`-wrapped excerpts to `LLMManager` with `BusinessActivityReport` schema, falling back to deterministic `_CAPABILITY_KEYWORDS` regex matching.
   - **Defect observed:** Deterministic fallback sets `matches_stated_identity` only to `True` or `None` (never `False`), so industry discrepancy conflict detection in `cross_verifier.py` never fires when LLMs are disabled/unavailable.
5. **`A5_RISK` (`services/agents/a5_risk.py`):** Deterministic rules over website reachability/authenticity, RDAP domain age, email domain checks, registry warnings/coverage, conflicts, and adverse mentions, with optional LLM narrative summary. Persists `RiskFlag` rows.
   - **Weakness observed:** Calls `llm_manager.generate_structured(..., response_model=RiskReport)` solely to populate a single `summary_text` string, wasting tokens/latency on a full `RiskReport` schema.
6. **`A6_OPPORTUNITY` (`services/agents/a6_opportunity.py`):** Consumes `BusinessActivityReport` (A4) and employee signals (A3) to evaluate Virtual Employee's 10-service catalog (`VE_SERVICE_CATALOG`) via LLM or deterministic keyword matching, estimating conservative size/maturity bands.

---

## 3. LangGraph Execution, Providers, Pipeline & Celery Lifecycle

- **LangGraph (`graph.py`):**
  - Execution uses `execution_id`-scoped claim (`UPDATE ... WHERE status IN ('QUEUED','DISPATCHED','RETRYING') AND execution_id=:exec_id`) to prevent duplicate execution.
  - **Confirmed bugs fixed in Phase 1:**
    - `node_a5_a6` lacked `try/except` isolation (crashed entire job on A5/A6 exception instead of recording `FAILED` `AgentRun` and producing `PARTIAL`), and measured `o_lat` starting after A5 finished (`max(o_lat, r_lat)`).
    - Cancelled branches in `node_curator`, `node_a4`, `node_cross_verifier`, `node_a5_a6`, and `node_finalize` returned full `state` instead of `{}` into `ResearchState` reducers.
  - **Architectural gaps for later phases:** Static DAG (no intelligent planner), 6 agents instead of 8, no dedicated Enricher stage, no claim-level epistemic table/verification, no bounded self-healing loop, no final report fact-checking gate.
- **Providers, Quotas & Caching (`providers/`):**
  - `ProviderManager` enforces `0 = DISABLED`, `-1 = UNLIMITED`, `>0 = monthly cap` using `pg_advisory_xact_lock` on Postgres and `QuotaReservation` (`RESERVED`/`CONSUMED`/`RELEASED`).
  - `http_crawler` runs before Firecrawl; `search_web_public` runs `tavily -> searxng -> duckduckgo` with `max_search_calls_per_job` cap and DB `SourceFetch` TTL caching.
  - **Defect fixed in Phase 1:** `domain.py` (`rdap.org`) and `search.py` (`duckduckgo`) followed redirects without SSRF redirect target checks and without `trust_env=False`.
- **Pipeline (`pipeline/`):**
  - **Confirmed bug fixed in Phase 1:** `normalization.py` line 125 used `.lstrip("www.")` instead of `.removeprefix("www.")`, corrupting domains beginning with `w` (e.g., `wise.com` -> `ise.com`).
  - `report_content.py` strictly validates citations (`CompanyReport`), deduplicates findings, and filters unattributable sources; however, opportunity recommendations are re-gated on literal keyword substring matches in website excerpts, which can drop valid A4-inferred recommendations.
- **Celery & Outbox (`workers/`, `outbox.py`):**
  - Outbox commits `DISPATCHED` before `apply_async` to prevent worker race conditions; retries with exponential backoff; recovers orphaned `QUEUED`, abandoned `DISPATCHED` (>120s), and stalled `RUNNING`/`RETRYING` jobs.

---

## 4. Confirmed Security Weaknesses, Duplication & Incorrect Assumptions

### Security Weaknesses & Insecure Defaults (Addressed in Phase 1)
1. **Production Demo Admin Default:** `Settings.demo_mode` defaulted to `True` with a hardcoded Argon2id hash for `admin123` even in `APP_ENV=production`. Fixed so `production` defaults `demo_mode=False` and clears the dev demo hash.
2. **Production Static Webhook Secret Default:** `Settings.webhook_hmac_secret` defaulted to `"dev-webhook-hmac-secret-change-in-prod"` even in `production`. Fixed so insecure placeholders are cleared in `production` and surfaced in `/health/ready` warnings.
3. **Local SQLite Default & Leftover DB File:** `Settings.database_url` defaulted to `"sqlite:///./ve_lead_research.db"`, `backend/ve_lead_research.db` existed on disk, and `docker-compose.yml` ran a local `postgres` service. Removed `backend/ve_lead_research.db`, removed the local `postgres` service from `docker-compose.yml`, updated `backend/.env.example`, and rejected SQLite/local DBs outside `test` mode.
4. **URI Password Masking Gap:** `mask_secrets()` in `logging.py` and `sensitive_values()` in `config.py` did not redact credentials inside `postgresql+psycopg://` or `rediss://` URLs. Fixed in Phase 1.
5. **Remaining Security Notes (For Later Phases / Deployment):**
   - `auth.py` trusts `X-Forwarded-For` directly for brute-force lockout keys (should be bounded by trusted reverse-proxy configuration).
   - `main.py` calls `Base.metadata.create_all()` during lifespan startup instead of delegating schema management exclusively to Alembic.
   - `render.yaml` and `config.py` still default `LLM_PROVIDER=groq` instead of VE 2.0's target `ollama` local-first -> `groq` fallback -> deterministic policy (planned for Phase 2/1-transition).

### Duplicate Logic & Incorrect Assumptions
- **Duplicated Redis circuit-breaker:** `RateLimiter._get_redis()` (`security.py`) and `JobEventBus._get_redis()` (`events.py`) duplicate identical Redis connection + 15s cooldown logic.
- **Mandatory `country` & `contact_email` assumptions:** `LeadCreate`, `LeadWebhookPayload`, `Lead.contact_email` (`nullable=False`), and `LeadsPage.tsx` assume `country` is always required, whereas VE 2.0 specifies only `company_name` is mandatory.
- **Frontend vs. SSE mismatch:** `ResearchProgressPage.tsx` uses 2s polling rather than subscribing to `/api/v1/research/{job_id}/events` SSE; `CompanyIntelligencePage.tsx` and `CompanyReport.tsx` previously omitted `DISPATCHED` and `RETRYING` from active-job checks (fixed in Phase 1).

---

## 5. Unresolved Blockers

1. **Local Redis & Celery Worker:** Redis (`localhost:6379`) and a Celery worker are not running on this host; live multi-process queue delivery requires Redis + Celery (`celery -A app.workers.celery_app worker -l info -P threads -c 2` on Windows).
2. **Sandbox Network Isolation for Neon in Tests:** Standard sandboxed `pytest` runs without outbound network egress to Neon, so `conftest.py` supports `TEST_DATABASE_URL` (Neon branch/schema) when provided and uses an ephemeral temp DB only in `APP_ENV=test` when `TEST_DATABASE_URL` is unset.
3. **Live Ollama Instance & Groq Quota:** Local Ollama hardware availability and live Groq free-tier rate limits must be verified in the target runtime before switching default `LLM_PROVIDER` priority in Phase 2.
