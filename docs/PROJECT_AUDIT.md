# VE – AI Lead Research System: Complete Project Audit (Phase 0)

**Audit Date:** 2026-12-15  
**Scope:** Complete inspection of backend (`backend/app`, `backend/alembic`, `backend/scripts`, `backend/tests`), frontend (`frontend/src`, `frontend/e2e`), infrastructure (`docker-compose.yml`, `render.yaml`, Dockerfiles, env templates), and historical documentation (`docs/*`, `mds/*`, root `.md` files) prior to any production code changes.  
**Classification Standard:** Every finding below is explicitly tagged as **[CONFIRMED]** (directly verified in source files/configs) or **[SUSPECTED]** (requires live runtime, network, or concurrency verification).

> **Corrections (2026-12-15, after re-verification; see `IMPLEMENTATION_PROGRESS.md`):**
> - Section 10 item 2: production does not inherit `DEMO_MODE=True`; `config.py` turns it off. The default admin password was still seeded, both when unset and when false.
> - Section 12 item 3: token scopes are unenforced, but role checks still apply.
> - Section 6 item 7: only A5 was affected; the scoring variable was unused.
> - Section 6 item 2: the planner LLM call is reachable only in deep mode.
> - Section 6 item 15: charging failed Tavily/Groq calls appears deliberate.

---

## 1. Existing Architecture

### 1.1 Tech Stack & Deployment Topology
- **Backend API:** FastAPI (`backend/app/main.py:create_app`), SQLAlchemy 2.x + psycopg3 (`backend/app/db/session.py`), Alembic (`backend/alembic/`), Argon2id + PAT token auth (`backend/app/core/security.py`), mounted MCP JSON-RPC/stdio server (`backend/app/mcp_server/server.py` at `/mcp`).
- **Async Worker & Queue:** Celery (`backend/app/workers/celery_app.py`, `tasks.py`) + Redis broker/result backend/Pub-Sub (`redis://` or TLS `rediss://`) + PostgreSQL-backed transactional `OutboxEvent` dispatcher & 15s FastAPI lifespan sweeper (`backend/app/services/orchestrator/outbox.py`, `main.py:_outbox_sweeper`).
- **Persistence:** Neon PostgreSQL exclusively (SQLite and local Postgres blocked by `Settings.enforce_production_and_db_safety` in `backend/app/core/config.py:203-274`). Schema has **29 tables** across **6 Alembic migrations** (head: `e7a1b3c5d9f0`). Pooled `DATABASE_URL` (`QueuePool`) for runtime; unpooled `DIRECT_DATABASE_URL` (`NullPool`) for Alembic.
- **Research Orchestration:** LangGraph (`backend/app/services/orchestrator/graph.py:_build_langgraph`, 19 nodes) coordinating deterministic entity resolution, planning, 8 domain agents (`a1_website`..`a8_regulatory`), curation, cross-verification, claim verification, bounded re-research (`quality_gate.py`), deterministic scoring/triage (`scoring.py`, `triage.py`), report generation & fact-checking (`report_content.py`, `reports.py`, `fact_checker.py`).
- **LLM Gateway:** `LLMManager` (`backend/app/services/llm.py`) configured for Groq-only structured JSON output (`openai/gpt-oss-120b` default; `backend/.env` overrides to `openai/gpt-oss-20b`), with deterministic fallbacks when Groq is unavailable. Legacy Ollama code remains inactive.
- **Provider Gateway:** `ProviderManager` (`backend/app/services/providers/manager.py`, 22 registered providers in `PROVIDER_REGISTRY`) with Postgres advisory-lock quota reservations (`QuotaReservation`, `ProviderUsageLog`), response caching (`SourceFetch`), circuit breakers, and `FREE_ONLY_MODE=true` policy guards.
- **Frontend:** React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + TanStack React Query (`frontend/src/`). Currently 5 active pages (`DashboardPage`, `LeadsPage`, `CompanyIntelligencePage`, `EvidenceExplorerPage`, `ReportsPage`) and 8 active components after commit `d15b5db` removed 5 pages (`ReviewQueuePage`, `ConflictResolutionPage`, `SalesOpportunitiesPage`, `ProvidersAdminPage`, `SettingsPage`).
- **Deployment Configs:** `docker-compose.yml` (Redis, API, Worker, Frontend), `render.yaml` (Render API + Worker + Redis), `frontend/vercel.json` (Vercel SPA).

---

## 2. Current Execution Workflow (Lead/Company Input -> Final Report)

1. **Intake (`backend/app/services/orchestrator/intake.py`):**
   - Entry points: `POST /api/v1/leads`, `POST /api/v1/leads/import`, `POST /api/v1/webhooks/leads`, `POST /api/v1/integrations/crm/leads`, `POST /api/v1/research`, `POST /api/v1/research/{job_id}/retry`, and MCP `research_company`.
   - `intake_lead` acquires `pg_advisory_xact_lock` on `ve-lead:{idem_key}` and `ve-company:{norm_name}:{country}`, deduplicates `Lead` and `Company`, creates `Lead(status="RESEARCHING")`, `ResearchJob(status="QUEUED")`, `OutboxEvent(event_type="RESEARCH_JOB_CREATED", delivery_status="PENDING")`, and `AuditLog`.
2. **Dispatch (`backend/app/services/orchestrator/outbox.py`):**
   - `dispatch_outbox_events` locks `PENDING` `OutboxEvent` rows (`FOR UPDATE SKIP LOCKED`).
   - In eager mode (`CELERY_TASK_ALWAYS_EAGER=true`), invokes `execute_research_workflow` synchronously inside the request thread.
   - In non-eager mode, pings Redis (`0.8s` timeout), marks `ResearchJob(status="DISPATCHED")`, commits, and publishes `ve.run_research_job` (`run_research_job_task`) to Celery. `_outbox_sweeper` (`main.py`, every 15s) reaps stalled `RUNNING`/`RETRYING` jobs (>540s), abandoned `DISPATCHED` jobs (>120s), and orphaned `QUEUED` jobs (>60s).
3. **LangGraph Execution (`backend/app/services/orchestrator/graph.py:execute_research_workflow` -> `_build_langgraph`):**
   - Claims job atomically (`UPDATE ... WHERE execution_id = ...`), sets `status="RUNNING"`, `started_at=now`.
   - Node flow:
     1. `privacy_filter` -> `apply_privacy_filter` (`quality_gate.py:45`) scrubs private lead PII/CRM fields.
     2. `entity_resolution` -> `resolve_company_entity` (`entity_resolver.py:295`) queries registries (`lookup_company_registry`), Wikidata/Wikipedia (`knowledge.py`), public search (`search.py`), and validates up to `ENTITY_MAX_WEBSITE_VALIDATIONS=3` sites (`crawl.py`). Builds `research_identity` only if `status == "RESOLVED"`.
     3. `research_planner` -> `create_research_plan` (`research_planner.py:38`) produces task list + query templates + soft `SharedResearchBudget`.
     4. `a1_website` -> `run_a1_website_investigator` (`a1_website.py:156`) runs `inspect_domain_network` (RDAP/DNS/TLS) + `crawl_company_site` (HTTP/Crawl4AI/Playwright/Firecrawl), authenticity checks (`curator.py`), optional archive check (`archive.py`), persists `WebsiteSnapshot` + `Evidence`.
     5. Parallel fan-out:
        - `a3_reputation` -> `run_a3_reputation_investigator` (`a3_reputation.py:101`) verifies official social links from A1 and searches public mentions/profiles.
        - `a2_legal` -> `run_a2_legal_investigator` (`a2_legal.py:13`) runs `lookup_company_registry` (Companies House, SEC EDGAR, AU ABR, CA OrgBook, IN MCA, GLEIF) and persists `RegistryRecord` + `Officer`.
     6. `collector` -> `collect_and_curate_job_evidence` (`curator.py:423`) deduplicates & scores relevance/authority/staleness of current-run `Evidence`.
     7. `curator` -> `curate_sources` + `enrich_curated_sources` (`curator.py:268, 390`).
     8. `a4_business` -> `run_a4_business_investigator` (`a4_business.py:252`) extracts deterministic business intel + optional Groq structured refinement.
     9. `a7_a8` -> runs `run_a7_financial_investigator` (SEC XBRL, CH accounts, search + Groq) then `run_a8_regulatory_investigator` (GDELT + regulatory search + Groq).
     10. `cross_verifier` -> `run_cross_verification` (`cross_verifier.py:20`) writes `Conflict` rows.
     11. `claim_verification` -> `verify_and_extract_claims` + `persist_claims_and_links` (`claim_verifier.py:192, 578`) writes `Claim` and `ClaimEvidence`.
     12. `quality_gate` -> `evaluate_research_quality_gate` (`quality_gate.py:50`); `_route_quality_gate` loops up to `MAX_RE_RESEARCH_ROUNDS=2` via `targeted_re_research` back to `collector`, or proceeds.
     13. `a5_a6` -> runs `run_a6_with_session` (`ThreadPoolExecutor(1)`) alongside `run_a5_risk_investigator`, persisting `RiskFlag` rows.
     14. `scoring_triage` & `report_generation` -> progress-only no-op stubs (94%, 96%).
     15. `final_fact_check` -> verifies cited UUIDs exist in `Evidence`.
     16. `finalize` -> runs `compute_deterministic_scores` (`scoring.py`), `evaluate_triage` (`triage.py`) + entity/PARTIAL overrides, `fact_check_and_repair_report(build_company_report)` (`fact_checker.py`, `report_content.py`), persists `Scorecard`/`ScoreFactor`/`TriageDecision`/`Report` (`json`, `markdown`, `pdf`), updates `Lead.status`, optionally queues `CRM_DELIVERY`.
4. **Delivery & Viewing:** Frontend polls `GET /api/v1/research/{job_id}` every 2s (`ResearchProgressPanel.tsx`) and loads `CompanyIntelligencePage`, `EvidenceExplorerPage`, and `ReportsPage` (`CompanyReport.tsx` + JSON/MD/PDF downloads).

---

## 3. Existing Implemented Features

- **[CONFIRMED] Lead & Research Intake:** Single lead creation, CSV bulk import, HMAC-signed inbound webhook (`/webhooks/leads`), service-token CRM intake (`/integrations/crm/leads`), manual job creation, job retry with `execution_id` isolation, job cancellation, and MCP tool integration (`/mcp` HTTP + stdio).
- **[CONFIRMED] Auth, RBAC & Audit Logging:** Argon2id password hashing, DB-backed PAT tokens (`ve_pat_...`), 5 roles (`admin`, `manager`, `analyst`, `viewer`, `service`), `AuditLog` persistence, rate limiting (`RateLimiter`), and login brute-force lockout (`LoginBruteForceGuard`).
- **[CONFIRMED] Entity Resolution & Multi-Agent Pipeline:** Multi-source entity resolution (Wikidata, Wikipedia, registries, website validation), 8 domain investigators (A1–A8), source curation, cross-verification, deterministic claim verification, quality gate re-research loop, deterministic 5-axis scoring (`identity_confidence`, `credibility`, `risk`, `opportunity`, `research_coverage`), deterministic triage (`LOW/PROCEED`, `MEDIUM/REVIEW`, `HIGH/ESCALATE`), and multi-format reports (JSON, Markdown, Unicode ReportLab PDF).
- **[CONFIRMED] Provider Governance:** `FREE_ONLY_MODE` config & gateway enforcement, Postgres advisory-locked `QuotaReservation`, `ProviderUsageLog`, `ProviderHealth` circuit breakers, `SourceFetch` Neon caching, SSRF IP-pinning redirect guard (`_safe_fetch_with_redirects`), and Playwright subresource interception.
- **[CONFIRMED] Frontend Core Workflows:** Login screen (DB login + demo mode + PAT fallback), Dashboard stats/queue status, Leads & Research intake/filtering/deletion with live progress panel, Company Intelligence view, Evidence Explorer (claims + evidence), and Reports viewer/exporter.

---

## 4. Partially Implemented Features

1. **[CONFIRMED] Human Review, Conflict Resolution, Provider Admin & Token Management:** Full backend API endpoints (`/review-queue`, `POST /research/{id}/review`, `GET /research/{id}/conflicts`, `GET /providers*`, `POST /research/outbox/recover`, `/auth/tokens*`) and `frontend/src/lib/api.ts` methods exist, **but all corresponding UI pages were removed in commit `d15b5db`**, leaving human triage overrides (`APPROVED`/`REJECTED`), conflict triage, provider diagnostics, and token management unreachable in the UI.
2. **[CONFIRMED] Real-Time SSE Progress Streaming:** Backend implements `GET /api/v1/research/{job_id}/events` (`research.py:314-390`) and `JobEventBus` (`events.py`), while the frontend uses 2s HTTP polling (`ResearchProgressPanel.tsx:66-75`).
3. **[CONFIRMED] Data Retention Policy:** `cleanup_retention_task` (`tasks.py:97-130`) implements deletion for `SourceFetch`, `WebhookReplay`, `AccessToken`, and terminal `ResearchJob`, and migration `a2c4e8f19b03` is named `neon_indexes_and_retention`, **but no Celery Beat schedule or cron job triggers it**, and `AuditLog`, `ProviderUsageLog`, `QuotaReservation` are never cleaned.
4. **[CONFIRMED] Shared Per-Job Budget Propagation:** `SharedResearchBudget` (`budget_manager.py`) is created in `research_planner.py` and re-created from scratch in `node_a7_a8` (`graph.py:766`), **but is not passed to `a1_website`, `a2_legal`, `a3_reputation`, `a4_business`, or `a5_a6`**, nor persisted across LangGraph nodes.
5. **[CONFIRMED] Graph-Stage Execution Separation:** `node_scoring_triage` and `node_report_generation` (`graph.py:1235-1257`) are progress-only stubs; actual scoring, triage, fact-checking repair, and report generation all execute inside `node_finalize`.

---

## 5. Missing Requirements (vs `mds/improvement.md` & Existing Specs)

1. **[CONFIRMED] Optional Country / Optional Contact Email (`mds/refine.md`, `Phase11.md`, `improvement.md`):** `LeadCreate.country`, `LeadWebhookPayload.country`, DB columns `leads.country`/`companies.country`/`leads.contact_email` (non-null), and `LeadsPage.tsx` `<select required>` still require `country`.
2. **[CONFIRMED] "Research Sources & Evidence" Report Section (`improvement.md` Phase 13):** `CompanyReport.tsx:219-250` renders only a collapsed `<details>` labeled `"Source details (N)"`. It lacks:
   - The `"Research Sources & Evidence"` heading,
   - Attempted/successful/partial/restricted/failed/unique-verified summary counters,
   - Search and category/status filters,
   - Source favicons, `provider` (discovery provider), `source_role` (category), and inline `excerpt` / collection method / failure reason.
3. **[CONFIRMED] Missing Report Sections & Rendered Fields (`improvement.md` Phase 12 & `CompanyReport.tsx`):** `CompanyReport.tsx` omits `validated_claims`, `fact_check_issues`/`fact_check_retries`, and `regulatory_news_intelligence.{items, unresolved_allegations, resolved_matters}` even though the backend already includes them in `CompanyReportData`. Dedicated report sections for Leadership, Official business contacts, Hiring intelligence, Technology intelligence, Historical intelligence, Customer vs Employee reputation split, and Missing information are absent or collapsed into generic bullet lists.
4. **[CONFIRMED] Missing `ResearchJob` / `Evidence` Transparency Fields (`improvement.md` Phase 9):** `Evidence` model (`models.py:152-190`) lacks explicit `collection_method` and `discovery_provider` (distinct from `provider` / evidence source) fields and fails to track per-attempted-source outcomes (`NOT_FOUND`, `NOT_CONFIGURED`, `DISABLED`, `QUOTA_EXCEEDED`, `RESTRICTED`, `PARTIAL`, `FAILED`, `SUCCESS`) uniformly across every source attempt in `ReportSource`.
5. **[CONFIRMED] Broken E2E Suite & Live Audit Script (`frontend/e2e/ui.spec.ts`, `frontend/e2e/live-audit.mjs`):** Not updated after commit `d15b5db` and `LoginScreen` label changes.

---

## 6. Broken Functionality

1. **[CONFIRMED] `enrich_curated_sources()` Always Fails Silently (`curator.py:412-415`):** Calls `fetch_page(src.url, respect_robots=True)` whereas `crawl.fetch_page(db, url, ...)` (`crawl.py:222`) requires `db: Session` as its first positional arg and accepts no `respect_robots` kwarg. Also accesses `page.status_code` without a `None` check. Every non-`quick` run swallows `TypeError` at `curator.py:413-414`.
2. **[CONFIRMED] `research_planner.py` LLM Query Refinement Always Disabled (`research_planner.py:242-259`):** Spends 1 `"llm"` unit on `SharedResearchBudget`, then calls `llm_manager.generate_structured(...)` without `db` or `job_id`, hitting the hard guard at `llm.py:246-248` (`"disabled"`).
3. **[CONFIRMED] `ensure_bootstrap_admin` Crashes on Empty Hash (`bootstrap.py:24, 41` vs `L92`):** `hash_password` is only imported inside `if __name__ == "__main__":`, causing `NameError` at runtime whenever `DEMO_ADMIN_PASSWORD_HASH` is blank (including `APP_ENV=production` + `DEMO_MODE=true`).
4. **[CONFIRMED] Groq Silently Disabled by Default / `backend/.env` / `render.yaml` (`config.py:73`, `manager.py:366`, `render.yaml:62,138`):** `GROQ_FREE_ALLOWANCE_CONFIRMED` defaults to `False`, is unset in `backend/.env`, and is `"false"` in `render.yaml`. `provider_manager.has_credentials("groq")` returns `False`, causing `LLMManager._build_chain()` to return `[]`, while `llm.status_summary()` (`llm.py:116`) falsely reports `groq_configured: true`.
5. **[CONFIRMED] `fact_checker.py:232-240` Drops `research_outcome` & `provider_failures`:** Rebuilds `ReportMetadata(...)` copying only 4 fields, resetting `research_outcome` (e.g. `"SUPPORTED"` -> `"LIMITED"`) and discarding `provider_failures`.
6. **[CONFIRMED] `search_web_public` Treats Valid Empty DDG Results as Failure (`search.py:145, 164`):** When DuckDuckGo succeeds with 0 hits (`hits == []`), `if hits:` is `False`, falling through to `raise SearchUnavailable(...)`, causing A3 and A8 to falsely report `search_available=False` / `news_available=False`.
7. **[CONFIRMED] A1 vs A5/Scoring `TECHNICAL_FAILURE` Mismatch (`a1_website.py:411,415,425` vs `a5_risk.py:99`, `scoring.py:372`):** A1 emits `failure_classification="TECHNICAL_FAILURE"`, whereas A5 and scoring check `("ACCESS_RESTRICTED", "TECHNICAL_ERROR", "TRANSIENT_FAILURE")`, misclassifying unreachable/timeout/5xx/`JS_REQUIRED` sites as `NEGATIVE_EVIDENCE`.
8. **[CONFIRMED] `scoring.py:599-602` Unconditionally Awards Reputation Coverage (`a3_reputation.py:367-381`):** A3 always sets non-empty `public_reviews_summary`, so `scoring.py:599` always awards `+15.0` coverage and `elif not reputation_report.search_available:` (`L601`) is unreachable.
9. **[CONFIRMED] `CompanyReport.tsx:112, 151` Rendering Defect & Null-Crash Risk:** Renders literal `?` separators (`? Period ended ... ? Filed ...`), lacks a space in `Research outcome:LIMITED`, and calls `metric.value.toLocaleString()` without null-checking `metric?.value`.
10. **[CONFIRMED] `EvidenceExplorerPage.tsx:9-21,41,60` Broken Job Dropdown & Error Masking:** `routeJobId || selectedJobId` ignores dropdown changes on `/evidence/:jobId`; `stats.isError` falls through to `"No research jobs available yet"`; status filter omits `CONFLICTING`/`OUTDATED`.
11. **[CONFIRMED] Docker Frontend Preview Lacks API Proxy (`frontend/Dockerfile:9`, `vite.config.ts`, `docker-compose.yml`):** `vite preview` does not apply `server.proxy` and `docker-compose.yml` passes no `VITE_API_BASE`, breaking API calls in containerized frontend runs.
12. **[CONFIRMED] `frontend/e2e/ui.spec.ts` & `live-audit.mjs` Broken:** Reference deleted routes/links (`Leads Intake`, `Review Queue`, `Conflicts`, etc.) and old button labels (`Fill credentials`).
13. **[CONFIRMED] `archive.py:173-174` Never Caches CommonCrawl `collinfo.json`:** Calls `get_cached(db, "commoncrawl", "__collinfo__")` without ever calling `put_cached`, and caches combined `HistoricalArchiveResult` solely under `"wayback"`.
14. **[CONFIRMED] `cross_verifier.py:114-124` Country Alias Gap:** `country_aliases` covers only `US/USA/GB/UK/IN`, causing false-positive `MEDIUM` `country` conflicts for `DE`/`Germany`, `SG`/`Singapore`, etc.
15. **[CONFIRMED] `manager.py:751` Quota Finalization Mismatch:** Consumes `"tavily"`/`"groq"` reservation units on `success=False`, breaking `test_atomic_neon_quota_reservation_and_reconciliation` (`tests/test_provider_gateway_and_llm.py:285-294`) expectations for failed Tavily reservations.
16. **[SUSPECTED] Groq HTTP 400 on Live Calls (`docs/RESEARCH_BUG_AUDIT.md:26`):** Reported in historical live run against `openai/gpt-oss-120b`; suspected payload size (`24000` chars), `response_format`, or `max_completion_tokens` incompatibility requiring live verification.

---

## 7. Duplicate Functionality

1. **[CONFIRMED] Duplicate Redis Client + Cooldown Logic:** `RateLimiter._get_redis()` (`security.py:291-310`) and `JobEventBus._get_redis()` (`events.py:22-41`) implement nearly identical Redis connection and 15s failure cooldown logic (both with thread-safety gaps outside their locks).
2. **[CONFIRMED] Duplicate Non-Official Domain Exclusion Lists:** `a1_website._NON_OFFICIAL_HOSTS` (`a1_website.py:46-72`, 24 hosts) and `entity_resolver._NON_OFFICIAL_HOSTS` (`entity_resolver.py:37-51`, 14 hosts) overlap `source_roles.REGISTRIES` (`source_roles.py:6-7`), with inconsistent membership across files.
3. **[CONFIRMED] Duplicate Email Shape Validation (`schemas/leads.py`):** `validate_email_shape` is duplicated across `LeadCreate` (`L21-31`) and `LeadWebhookPayload` (`L60-70`), while `strip_required` (`L33-39`) is missing on `LeadWebhookPayload`.
4. **[CONFIRMED] Overlapping Health, Report, and Intake Endpoints:**
   - `GET /health/ready` and `GET /health/queue` (`health.py:213, 221`) run identical `_collect_queue_diagnostics(db)`.
   - `GET /companies/{id}` and `GET /research/{job_id}` both build full `CompanyReport` JSON inline, duplicating `GET /reports/{job_id}/json`.
   - `POST /webhooks/leads` and `POST /integrations/crm/leads` (`webhooks.py:44, 100`) duplicate intake plumbing.
5. **[CONFIRMED] Duplicate Curate/Collect Pass in Graph:** `node_collector` (`graph.py:634`) runs `collect_and_curate_job_evidence`, then `node_claim_verification` (`graph.py:926`) runs `collect_and_curate_job_evidence` again even when no new evidence was collected.
6. **[CONFIRMED] Duplicate `Report` Rows:** `node_finalize` (`graph.py:1504-1528`) inserts 3 `Report` DB rows (`json`, `markdown`, `pdf`) where `markdown` and `pdf` rows are empty placeholders (`content_text=None`, `storage_reference="generated-on-demand"`).

---

## 8. Unused Files and Functions

### Unused / Orphaned Files
- **[CONFIRMED]** `frontend/src/assets/ve-noida-headquarters.jpg` — unreferenced across `frontend/`.
- **[CONFIRMED]** Legacy planning docs in `mds/` (`Phase6D.md`..`Phase13.md`, `refine.md`, `AutoRepair.md`) — historical specs, not runtime code (keep as docs or archive as needed; do not delete user docs without approval).

### Unused Functions, Classes & Constants (Backend)
- `backend/app/services/providers/manager.py:534-580`: `ProviderManager.run_singleflight` (test-only).
- `backend/app/services/providers/manager.py:983-992, 1018-1020`: `_live_probe` `ollama` and `searxng` branches (unreachable after early `return "DISABLED"` at `L979-980`).
- `backend/app/services/llm.py:145-177, 393-415`: `LLMManager.verify_groq_catalogue` (0 callers) and `_call_provider` `"ollama"` branch (unreachable via `_build_chain`).
- `backend/app/services/providers/registry.py:800-812`: `_query_companies_house`, `_query_sec_edgar`, `_query_gleif` (0 callers).
- `backend/app/services/providers/source_roles.py:4-5`: `ROLES` constant (0 callers).
- `backend/app/services/pipeline/claim_verifier.py:29-61, 160-179`: `CLAIM_VERIFIER_PROMPT`, `LLMClaimVerificationOutput`, `verify_claim_with_llm` (0 callers; `build_safe_verification_prompt_context` `L147-157` is test-only).
- `backend/app/services/pipeline/normalization.py:13-32`: `_LEGAL_SUFFIXES` (unused; `normalize_company_name` uses inline set at `L79`).
- `backend/app/services/pipeline/scoring.py:369-373`: `is_access_restricted` local variable (computed, unused).
- `backend/app/services/pipeline/fact_checker.py:174-181`: `dates_by_type` local variable (populated, unused).
- `backend/app/services/agents/a7_financial.py:35`: `_fetch_sec_company_facts` params `user_agent`, `timeout` (unused).
- `backend/app/services/orchestrator/graph.py:47, 121-122, 1235-1257`: unused import `run_a6_opportunity_investigator`, unused `ResearchState` keys `scorecard_draft`/`triage_draft`, no-op nodes `node_scoring_triage`/`node_report_generation`.
- `backend/app/workers/tasks.py:13, 79-82, 97-130`: unused import `dispatch_outbox_events`, unscheduled `dispatch_outbox_task` and `cleanup_retention_task`.
- `backend/app/core/bootstrap.py:68-85`: `create_cli_user_token` (0 callers).
- `backend/app/schemas/common.py:10-21` (`ApiError`, `ApiResponse`) and `backend/app/schemas/research.py:202-253, 276-319` (`EvidenceOut`, `ConflictOut`, `ScoreFactorOut`, `ScorecardOut`, `TriageOut`, `AgentRunOut`, `ResearchJobDetail`): unused by routes.

### Unused Exports & Cache Keys (Frontend)
- **[CONFIRMED]** `frontend/src/lib/api.ts`: unused methods `triggerOutboxRecover`, `getJobConflicts` (test-only), `getReviewQueue`, `reviewTriage`, `getProviders`, `probeProvidersHealth`, `getProvidersUsage`; 19 unused exported types/constants orphaned after `d15b5db`.
- **[CONFIRMED]** `frontend/src/pages/LeadsPage.tsx:185`: `qc.invalidateQueries({ queryKey: ["review-queue"] })` (no active query uses `"review-queue"`).

---

## 9. Unused / Misplaced Dependencies

- **[CONFIRMED] Backend `requirements.txt` (`L1-23`):**
  - `sse-starlette>=2.1.3` (`L18`): imported in `research.py` (`EventSourceResponse`) for the SSE endpoint, though the frontend currently uses 2s polling instead of SSE.
  - `pytest>=8.3.0` & `pytest-asyncio>=0.24.0` (`L22-23`): test-only dependencies installed into production Docker/Render images.
  - `backend/pyproject.toml` (`L1-4`) lacks `[project]` metadata/dependency groups even though `backend/uv.lock` is checked in.
  - Installed in local `.venv` (`crawl4ai 0.9.6`, `playwright 1.66.0`) while `backend/Dockerfile` leaves `INSTALL_BROWSER=false` by default (creating local vs container parity drift).
- **[CONFIRMED] Frontend `package.json`:** All runtime dependencies (`@tanstack/react-query`, `lucide-react`, `react`, `react-dom`, `react-router-dom`) and test/build devDependencies are actively referenced.

---

## 10. Configuration Conflicts

1. **[CONFIRMED] Missing root `.env.example`:** Only `backend/.env.example` and `frontend/.env.example` exist.
2. **[CONFIRMED] `DEMO_MODE` & Password Hash Conflict:** `config.py:55` defaults `demo_mode=True` (and embeds public Argon2id `dev_demo_hash` at `L57-59`), `backend/.env` has `demo_mode=True`, `backend/.env.example:41` sets `DEMO_MODE=false`, and `render.yaml` leaves `DEMO_MODE` unset (inheriting `True` unless overridden!).
3. **[CONFIRMED] `render.yaml` vs `README.md` / `config.py` Provider Limits:** `render.yaml:75,79,151,155` enables `TAVILY_MONTHLY_LIMIT=1000` and `FIRECRAWL_MONTHLY_LIMIT=500`, contradicting `config.py` / `backend/.env.example` (`0`) and `docs/REFINE_IMPLEMENTATION.md` (keep Tavily disabled until quota/billing verified).
4. **[CONFIRMED] `backend/.env` Local Overrides vs `improvement.md` Policy:** `backend/.env` currently has `TAVILY_MONTHLY_LIMIT=1000`, `ENABLE_DUCKDUCKGO_FALLBACK=True`, `ENABLE_CRAWL4AI=True`, `ENABLE_PLAYWRIGHT=True`, `GROQ_PRIMARY_MODEL=openai/gpt-oss-20b`, and `GROQ_FREE_ALLOWANCE_CONFIRMED` unset (`False`), while `TEST_DATABASE_URL` is unset (causing all Neon DB integration tests to skip!).
5. **[CONFIRMED] Dead Config Flags:** `debug`, `enable_ollama`, `ollama_base_url`, `ollama_model`, `ollama_rpm_limit`, `groq_secondary_model`, `max_crawl_depth` are dead or ignored at runtime (`config.py`, `backend/.env.example`, `render.yaml`).
6. **[CONFIRMED] CORS Origins Conflict:** `config.py:49-50` & `render.yaml:39-41` default to `https://frontend-seven-taupe-49.vercel.app` + regex `^https://[a-z0-9-]+\.vercel\.app$`; `backend/.env.example:33-35` uses localhost only.
7. **[CONFIRMED] Relative `env_file=".env"` (`config.py:15`):** Fails to load `.env` if Celery or FastAPI is started from repo root instead of `backend/`.
8. **[CONFIRMED] Concurrent Migration on Boot:** `Dockerfile:14`, `docker-compose.yml:38`, and `render.yaml:8` all run `alembic upgrade head` inside the API startup command.

---

## 11. Performance Bottlenecks

1. **[CONFIRMED] Uncached, Un-Rate-Limited Tavily `/usage` Pre-Flight (`search.py:99, 263-278`):** Every uncached `search_web_public` call makes a synchronous external `GET https://api.tavily.com/usage` without caching or circuit breaking.
2. **[CONFIRMED] Synchronous Blocking I/O in Async SSE Generator (`research.py:315-390`):** `async def _gen()` runs synchronous Redis `ping`/`get_message` and synchronous `SessionLocal()` SQL queries every `0.5s` directly on FastAPI's asyncio event loop.
3. **[CONFIRMED] Re-Research Loop Re-Runs Full Downstream Pipeline (`graph.py:1055-1107`, `quality_gate.py:92-94, 219-237`):** When search is unavailable, A3 triggers `stages_to_retry.append("a3_reputation")`, looping up to 2 times through `collector -> curator -> a4_business -> a7_a8 -> cross_verifier -> claim_verification -> quality_gate`, duplicating `Conflict` and `Claim` rows and repeating A4/A7/A8 work.
4. **[CONFIRMED] `node_a5_a6` Lock Contention Over Remote LLM Calls (`graph.py:1134-1161`, `manager.py:691`):** A5 and A6 run concurrently in 2 threads and hold `pg_advisory_xact_lock(hashtext('ve-quota:groq:...'))` across transactions while remote Groq HTTP calls execute if not committed before the HTTP call.
5. **[CONFIRMED] `N+1` DB Queries & Double Collection:** `companies.py:164-165` queries `Officer` per `RegistryRecord`; `mcp_server/server.py:234-235` queries `Company` per `TriageDecision`; `node_claim_verification` re-runs `collect_and_curate_job_evidence` after `node_collector`; `deps.py:52-53` executes a `db.commit()` to update `last_used_at` on every authenticated GET request.
6. **[CONFIRMED] Missing DB Indexes (`models.py`):** Missing indexes on `research_jobs.created_at`, `source_fetches.created_at`, `audit_logs.(created_at, user_id, target_type, target_id)`, `claims.(job_id, created_at)`, `agent_runs.(job_id, created_at)`, `reports.(job_id, format, created_at)`, and `quota_reservations.(job_id, provider, month_key, status)`.
7. **[CONFIRMED] Inline Report Building & Large JSON Responses:** `GET /companies/{id}` and `GET /research/{job_id}` (when `include_details=true`) rebuild `CompanyReport` inline; `logging.py:39` calls `get_settings()` on every formatted log record.
8. **[CONFIRMED] `run_with_db_retry` Pool Disposal (`session.py:203`):** Calls `dispose_engine(close=True)` on transient DB errors, tearing down pooled connections for all concurrent threads.

---

## 12. Security Issues

1. **[CONFIRMED - CRITICAL] Hardcoded Dev Admin Password Active in Production (`config.py:57-59, 270-273`, `bootstrap.py:24, 41`, `LoginScreen.tsx:183-195`):** When `DEMO_MODE=false` in production, `config.py:270-273` does NOT clear `demo_admin_password_hash`, so `ensure_bootstrap_admin` seeds `admin@virtualemployee.local` (`username="admin"`) with the hardcoded `admin123` Argon2id hash. Simultaneously, `LoginScreen.tsx:183-195` unconditionally displays `"Autofill Admin Credentials"` (`"admin"` / `"admin123"`) even when `demo_mode === false`.
2. **[CONFIRMED - HIGH] Credentialed Wildcard Vercel CORS (`main.py:80-87`, `config.py:50`, `render.yaml:41`):** `allow_credentials=True` combined with `allow_origin_regex=r"^https://[a-z0-9-]+\.vercel\.app$"` allows any third-party `*.vercel.app` site to issue credentialed API requests.
3. **[CONFIRMED - HIGH] Unenforced `AccessToken.scopes` & Unrestricted Scope Minting (`auth.py:228-243`, `deps.py:19-67`, `mcp_server/server.py:251-321`):** Token scopes are never checked on API or MCP routes, and any `analyst` can mint tokens with `["admin", "mcp:write"]` scopes.
4. **[CONFIRMED - HIGH] Brute-Force Lockout Bypass & Proxy IP Collapse (`auth.py:54-58`, `deps.py:70-79`, `security.py:358-392`):** `login_user` keys `LoginBruteForceGuard` on spoofable `X-Forwarded-For` and uses process-local memory only; `enforce_rate_limit` uses `request.client.host` (throttling all users behind one reverse proxy together).
5. **[CONFIRMED - MEDIUM] Stdio MCP Skips Expiry & `is_active` (`mcp_server/server.py:309-311`):** Only checks `revoked_at.is_(None)`.
6. **[CONFIRMED - MEDIUM] Analyst Can Cascade-Delete Companies via `DELETE /leads/{id}` (`leads.py:178-203` vs `companies.py:357`):** Bypasses admin-only `DELETE /companies/{id}`.
7. **[CONFIRMED - MEDIUM] Outbound CRM Webhook Missing SSRF & Redirect Guards (`outbox.py:254-256`):** Calls `httpx.Client` without `validate_url_ssrf` or `follow_redirects=False` and signs without timestamp.
8. **[CONFIRMED - MEDIUM] SSRF TOCTOU & Unresolved DNS Fallthrough (`security.py:168-206`):** `validate_url_ssrf` discards resolved IPs (`resolve_public_addresses`) and silently passes `socket.gaierror` (`L203-205`). Callers using `fetch_page` pin IPs properly, but `validate_url_ssrf` callers outside `crawl.py` do not.
9. **[CONFIRMED - MEDIUM] Public Info Disclosure on `/health/ready` & `/health/queue` (`health.py:167-226`):** Unauthenticated endpoints expose worker hostnames, DB diagnostics, and secret configuration warnings.
10. **[CONFIRMED - MEDIUM] Missing Secret Redaction & Worker Logging (`config.py:310-337`, `celery_app.py`):** `abr_guid` and `data_gov_in_api_key` missing from `sensitive_values()`; Celery workers never call `configure_logging()`; `RateLimiter._get_redis` and `JobEventBus._get_redis` mutate client state outside `_lock`; `Content-Disposition` headers in `reports.py:77-81,106-110` don't strip quotes/control chars.
11. **[CONFIRMED - LOW] Unauthenticated/Unthrottled Live Provider Probe (`providers.py:43`) & `enforce_legal_safe_language` Quote Bypass (`security.py:270-275`).**

---

## 13. Data Accuracy Issues

1. **[CONFIRMED] Stale Pre-Retry Evidence/Conflicts/Triage Leakage:** On retried jobs (`retry_research_job` leaves old rows in DB and sets `started_at=None`), `GET /research/{id}/evidence`, `/conflicts`, `/triage`, `POST /feedback`, `GET /research/{id}` `agent_runs`, `node_final_fact_check`, `a3_reputation` `reused_urls`, and MCP tools omit `>= job.started_at` filtering, mixing or reusing pre-retry records.
2. **[CONFIRMED] `node_finalize` Drops Entity Resolver / Re-Research / A4 Evidence (`graph.py:1317-1318`):** Loads `ev_rows` only from IDs cited in `(w_rep, l_rep, r_rep, f_rep, rn_rep)`, omitting `b_rep`, `ENTITY_RESOLVER`, and `RE_RESEARCH` evidence unless re-cited in those 5 reports.
3. **[CONFIRMED] `a8_regulatory.py:433-441` Un-locked LLM Regulatory Fields:** Unlike `a7_financial.py:374-382`, A8 LLM synthesis does not lock `material_regulatory_actions`, `unresolved_allegations`, or `verification_status`, allowing LLM promotion of allegations to confirmed regulatory notices.
4. **[CONFIRMED] `a8_regulatory.py:381-383` Cross-Agent Citation Gap:** Appending `legal_report.official_warnings` to `material_regulatory_actions` without merging `legal_report.evidence_ids` causes `claim_verifier` to mark the claim `UNVERIFIED`.
5. **[CONFIRMED] `a3_reputation.py:22, 58-61, 92-93` False-Positive Conflict & Regulatory Labeling:** `_DOMAIN_IN_TEXT_RE` matches `.co` while `_SOCIAL_AND_DIR_HOSTS` omits `t.co` shortlinks, triggering false `INCONSISTENT` social flags; `_classify_mention` can mark search snippets `CONFIRMED_REGULATORY_FINDING` without verifying the target page.
6. **[CONFIRMED] `a4_business.py:87-97, 112-117` Truncated Inputs & Loose Term Filter:** Reads 600-char source excerpts instead of full crawled `pages` when `primary_sources` exist; `_filter_grounded_terms` accepts any item with a single common word match (e.g., `"Solutions"`).
7. **[CONFIRMED] `crawl.py:34, 592` Asset Filenames Matched as Emails:** `_EMAIL_RE` runs over raw HTML, capturing `@2x` asset filenames (e.g., `logo@2x.png`).
8. **[CONFIRMED] `a1_website.py:307` & `entity_resolver.py:543, 608` Hyphenated Name Truncation:** `title.split("|")[0].split("-")[0]` truncates hyphenated names (e.g. `"Rolls-Royce"` -> `"Rolls"`).
9. **[CONFIRMED] `report_content.py:351-353, 375-386` Dropped Conflicts & Mismatched Opportunity Findings:** `social_profiles` conflicts (`CONFLICTING`) never pass the `VERIFIED` filter; opportunity bullets re-scan `page.text[:600]` only, dropping valid opportunities while keeping `scores.opportunity`.
10. **[CONFIRMED] `scoring.py:432-479` Email Double Penalty & `graph.py:1396` Partial Triage Downgrade:** Free-mail/mismatch risks are counted twice (directly + via `CrossVerifier`); `PARTIAL` override can downgrade `HIGH/ESCALATE` to `MEDIUM/REVIEW`.
11. **[CONFIRMED] Unimplemented `registry.py` Policy Checks & Unchecked `EntityCandidate`: ** `lookup_company_registry` never calls `adapter.is_available()`, `CanadaOrgBookAdapter` ignores `ENABLE_CA_ORGBOOK=false`, and `registry`/`crawl`/`domain` adapters bypass `reserve_quota`/`execute_with_policy`.
12. **[CONFIRMED] Unenforced `FINALIZED` Check in MCP & Non-Atomic Lead Status (`mcp_server/server.py:177-191`, `research.py:449-477`):** MCP serves unfinalized reports; cancelling a job leaves `Lead.status = "RESEARCHING"`.

---

## 14. Root Causes Summary (File Paths & Function Names)

| Issue Area | Root Cause Location (`file:function`) |
|---|---|
| Broken source enrichment | `backend/app/services/pipeline/curator.py:enrich_curated_sources` (wrong `fetch_page` signature) |
| Silent Groq disabling | `backend/app/core/config.py:Settings` (`groq_free_allowance_confirmed=False`) + `backend/app/services/providers/manager.py:ProviderManager.has_credentials` + `backend/app/services/llm.py:LLMManager.status_summary` |
| Dead planner LLM refinement | `backend/app/services/orchestrator/research_planner.py:create_research_plan` (omits `db`/`job_id`) |
| Dropped report outcome/failures | `backend/app/services/pipeline/fact_checker.py:fact_check_and_repair_report` |
| Empty DDG search treated as error | `backend/app/services/providers/search.py:search_web_public` |
| Wrong technical risk classification | `backend/app/services/agents/a5_risk.py:run_a5_risk_investigator` & `scoring.py:compute_deterministic_scores` vs `a1_website.py:run_a1_website_investigator` |
| Always-true reputation coverage | `backend/app/services/pipeline/scoring.py:compute_deterministic_scores` vs `a3_reputation.py:run_a3_reputation_investigator` |
| Re-research loop waste & duplicates | `backend/app/services/orchestrator/graph.py:node_quality_gate`, `backend/app/services/orchestrator/quality_gate.py:evaluate_research_quality_gate` & `run_targeted_re_research` |
| Disconnected per-job budget | `backend/app/services/orchestrator/graph.py:node_research_planner`, `node_a1`, `node_a7_a8` |
| Pre-retry stale data leakage | `backend/app/api/v1/research.py:get_job_evidence`, `get_job_conflicts`, `get_job_triage`, `submit_research_feedback`; `graph.py:node_final_fact_check`; `a3_reputation.py:run_a3_reputation_investigator` |
| Registry quota/policy bypass | `backend/app/services/providers/registry.py:lookup_company_registry` & adapter `lookup()` methods |
| Admin default password exposure | `backend/app/core/config.py:enforce_production_and_db_safety`, `backend/app/core/bootstrap.py:ensure_bootstrap_admin`, `frontend/src/components/LoginScreen.tsx` |
| Broken report UI & missing Sources section | `frontend/src/components/CompanyReport.tsx`, `frontend/src/pages/EvidenceExplorerPage.tsx` |
| Outbox `RETRYING` gap | `backend/app/services/orchestrator/outbox.py:dispatch_outbox_events` |

---

## 15. Recommended Fixes (Prioritized Sequence Across Phases 2–15)

1. **Phase 2 (Root-Cause & Critical Bug Fixes):**
   - Fix `curator.py:enrich_curated_sources` signature & `None` check; pass `db`/`job_id` or remove dead planner LLM spend; fix `fact_checker.py` metadata preservation; fix `search.py` empty-DDG handling; align `TECHNICAL_FAILURE` across A1/A5/scoring; fix `scoring.py` reputation coverage check; fix `cross_verifier.py` ISO-2 country aliases; fix `archive.py` CommonCrawl `put_cached`; fix `manager.py` quota finalization & `total_job_live_calls` & `get_per_job_limit`; enforce `>= job.started_at` across all retry readers & A3/final_fact_check; fix `outbox.py` `RETRYING` handling; fix `bootstrap.py` `hash_password` import & `DEMO_MODE=false` password seeding; fix `CompanyReport.tsx` encoding/`toLocaleString` guard and `EvidenceExplorerPage.tsx` dropdown/error handling; fix `LeadsPage.tsx` & `research.py` `Lead.status` on cancel/retry.
2. **Phase 3–4 (Safe Cleanup & Architecture Enforcement):**
   - Remove dead Ollama/SearXNG branches, unused `registry.py` wrappers, unused `claim_verifier` LLM stub, `node_scoring_triage`/`node_report_generation` stubs or wire them properly, orphaned `api.ts` exports, unused `ve-noida-headquarters.jpg`, and stale `e2e` selectors. Keep Tavily disabled (`limit=0`) until verified; enforce Groq-only policy consistently in `llm.status_summary()`.
3. **Phase 5–9 (Provider Evaluation, Identity, Collection, Agents & Evidence Transparency):**
   - Evaluate candidate OSS tools (`docs/PROVIDER_EVALUATION.md`), unify `SharedResearchBudget` across nodes, unify registry `is_available()` & `provider_manager` quota/policy wrapping, stop passing `evidence_rows=[]` to quality gate, upgrade `Evidence`/`ReportSource` schemas for full discovery-vs-evidence transparency and attempt status tracking.
4. **Phase 10–13 (Groq Accuracy, Scoring, Report & Sources UI):**
   - Investigate & fix Groq structured JSON compatibility (payload size / schema / model config), lock A8 LLM output fields, fix `a4_business`/`a3_reputation`/`crawl.py` accuracy bugs, add missing report sections and the `"Research Sources & Evidence"` UI with counters, filters, favicons, and field-level citations.
5. **Phase 14–15 (Performance & Security Hardening):**
   - Cache Tavily `/usage` check, make SSE async-safe, add missing DB indexes, centralize Redis client helper with lock safety, fix `AccessToken.scopes` enforcement, fix `CORS` regex, fix `LoginBruteForceGuard` IP handling, add SSRF protection on CRM webhook, schedule retention cleanup, and fix Docker frontend proxy/runtime parity.

---

## 16. Risks Associated with Proposed Changes

1. **Test Suite Coupling to Mocked Signatures:** Several unit tests (`test_integration_workflow.py`, `test_research_followup_regression.py`, `test_provider_gateway_and_llm.py`) use `monkeypatch` or `create_autospec` against exact internal function signatures and `finalize_reservation` behavior. Signature refactors must update or preserve compatible wrappers alongside tests.
2. **Database Schema & Migration Safety:** Adding `Evidence` transparency columns or missing indexes requires additive Alembic migrations (`alembic upgrade head` via `DIRECT_DATABASE_URL`) without altering historical migrations or dropping production data.
3. **Scoring & Triage Threshold Sensitivity:** Fixing the `scoring.py` reputation coverage bug and email double-penalty will shift numeric scores on golden dataset cases (`test_golden_dataset.py`, `test_phase12_benchmark.py`); all threshold impacts must be measured before/after against the Phase 1 baseline.
4. **Free-Tier Quota Exhaustion During Live Benchmarking:** Enabling Groq or Tavily in live runs without strict per-run caps could exhaust free allowances. Keep `FREE_ONLY_MODE=true`, `ALLOW_PAID_PROVIDERS=false`, `MAX_PAID_API_COST_USD=0`, and test live providers incrementally with explicit confirmation.
