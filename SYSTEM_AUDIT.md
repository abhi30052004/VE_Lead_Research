# VE Lead Research system audit

**11 December 2026 · Partially functional · Not production-ready**

An authenticated lead submission ran through a separate local Celery worker using public IBM sources and produced an evidence-backed report with a **Review** recommendation. The configured PostgreSQL database answered read-only queries and matched the repository’s Alembic head. The configured Redis endpoints failed connectivity checks, including a retry outside the execution sandbox. Production queue delivery and writes to Neon remain unverified.

The two workflow descriptions in the supplied request were used as the architectural references. The attachment contained the descriptions. The system retains FastAPI, React, LangGraph, Celery, Redis, PostgreSQL and the existing provider stack.

## Requirements compliance matrix

| Requirement | Status | Evidence / Problem | Action Taken |
|---|---|---|---|
| Website Verification | PARTIAL | The final public IBM run produced 12 website citations and a DNS/TLS/RDAP record. A reachable page establishes access to content. Identity, postal address extraction, copy detection across sites and redirect coverage remain limited. | Pin direct crawler and TLS connections to validated public addresses. Check robots before fetching, bound downloads, discover relevant links and separate access restrictions from usable page content. |
| Company Registry | PARTIAL | The first IBM run persisted a GLEIF record. The final run produced no verified registry citation. US coverage is SEC-reporting entities plus GLEIF. UK Companies House needs credentials. GLEIF covers LEI holders. There is no automated FCA lookup. | Reject ambiguous or unrelated registry matches, expose Companies House incorporation dates when returned, stop creating evidence links for a missing match and distinguish credential gaps. |
| Online Presence | PARTIAL | The IBM run persisted website social links, search results and reputation snippets. Public search can surface the wrong entity, and profiles and reviews behind access restrictions remain unverified. | Distinguish website-published links from search candidates, remove missing back-links as adverse signals, query for public maps results and record search unavailability separately from sparse results. |
| Business Activity | PARTIAL | The local workflow runs the enrichment stage and persists structured output. Self-published services and search excerpts leave client, project and partnership assertions weak without independent sources. | Give the model its actual evidence text paired with citation IDs, reject outputs with no valid citation, and derive fallback industry and services from website evidence rather than the submitted industry. |
| Risk Indicators | PARTIAL | Deterministic threshold tests cover 34.99, 35, 64.99 and 65 and the expected triage mapping. A registry warning, newly registered or parked domain, template content and lead/site conflicts are represented. Unavailable sources and public complaints still need human interpretation. | Prevent AI-derived industry differences from increasing risk. Route evidence-free runs to Review and retain an audit reason for changes to triage. |
| Business Potential | PARTIAL | The opportunity stage ran with real inputs. Public sources cannot establish headcount, actual outsourcing plans or willingness to enter a long-term engagement. | Require cited recommendations, remove headcount bands inferred from crawl size alone, and identify opportunity estimates as inferences in exports. |
| AI Research Pipeline | PARTIAL | LangGraph ran nine recorded stages in the controlled worker check. Agent branches, curation, enrichment, cross-verification, scoring and finalization execute. Groq returned both configured model IDs from its catalog. Structured inference and paid-plan ceilings were not exercised live. | Run registry and reputation branches concurrently after website context, synchronize progress, limit model output, validate citations and replace process-memory checkpoint reuse with fresh executions and persisted stage output. |
| Backend APIs | PASS | FastAPI startup, authenticated lead intake, webhook replay protection, duplicate delivery handling, status and export routes are exercised by the backend suite. The worker check returned lead HTTP 202 and authenticated terminal SSE. | Reject stale execution IDs and inconsistent review decisions. Expose queue readiness separately from the API’s database readiness. Serve finalized reports from the evidence snapshot. |
| Frontend UI | PARTIAL | Five React interaction tests and the production build passed. Edge rendered the login route at 1440×900 and 390×844 with no horizontal overflow. Full browser interaction across every route remains unverified. | Poll persisted progress with authenticated requests, retain the selected job in the URL, report download and retry failures, and derive review action from the selected risk tier. |
| Database | PARTIAL | PostgreSQL `SELECT 1` succeeded. Alembic current and head are both `f7f911314296`. All 25 model tables and their model columns exist. Persistence and retry were exercised on isolated SQLite. | Serialize competing PostgreSQL lead and provider quota reservations with transaction locks and associate the report snapshot with an execution. No migration or database write was performed on the configured PostgreSQL database. |
| Provider Integrations | PARTIAL | Website crawling, domain checks, DuckDuckGo and GLEIF yielded public data in the controlled worker run. Tavily and Firecrawl quota/authentication endpoints responded, which confirms account connectivity. Companies House and SearXNG were unconfigured. SEC search remains unverified end to end. | Distinguish unchecked and cached providers from live availability, respect zero limits, improve fallback on blocked search results, and cool down capped providers after upstream quota errors. |
| End-to-End Workflow | PARTIAL | One public-company lead traversed the API, a broker-backed local worker, persistence, scoring, three exports and terminal SSE. The worker used a memory broker and SQLite. The configured Redis and Neon write path was not exercised. | Reject stale task messages, reconcile stale running jobs to Failed and require evidence for a completed report. |
| Security | PARTIAL | Backend tests exercise RBAC, token revocation, HMAC replay, URL validation and private-data filtering. Remaining concerns include browser-accessible PAT storage, process-local rate limiting, full crawler egress policy, and previously published demo credentials. | Remove query-string PAT authentication and bundled demo credentials. Require timestamp-bound webhook signatures. Pin direct outbound crawler addresses, escape PDF markup and remove raw input from selected error paths. |

## Workflow comparison

Grounding loads the submitted lead and company from the database. Website evidence supplies context for the parallel registry and reputation agents. The curator normalizes and ranks website and search sources. Business enrichment reads their persisted evidence, cross-verification records conflicts, and the risk and opportunity agents analyze the resulting context. Deterministic scoring and triage feed the stored report, with JSON, Markdown and PDF generated from a common set of findings. Collection is implemented inside the specialists and curator. The final briefing and editing are implemented in code rather than as independent graph stages. The dependent stages remain sequenced, and the graph has no distributed resume-from-node checkpoint.

## Verification

| Check | Result |
|---|---|
| Backend test suite | 51 passed, 0 failed. Tests use temporary SQLite. Provider fallback and broker recovery tests use controlled responses. |
| Frontend test suite | 5 passed. The React suite covers authenticated entry, lead/CSV submission, partial results and retry errors, the review error state and provider health UI. |
| Frontend production build | Passed TypeScript and Vite. |
| Desktop and mobile browser smoke | Edge login view passed at 1440×900 and 390×844. Full browser workflows and the deployed frontend origin were not exercised. |
| Public-company workflow | IBM lead HTTP 202. Across two runs, observed Queued, Running and Completed at 100% with Review. The final temporary database contained 19 evidence rows, 9 agent runs, 3 report records and 1 outbox event. A duplicate submission reused the job. JSON, Markdown and PDF returned HTTP 200 and authenticated SSE emitted a terminal event. The first run had 14 evidence rows including GLEIF and reputation citations. |
| PostgreSQL / Neon | Read-only connection, schema table and column inventory, and Alembic revision confirmed. Database migrations, write transactions and production end-to-end persistence were not run. |
| Redis and worker | All three configured Redis endpoints were unreachable from this environment. Mocked outage/recovery tests passed, and actual local Celery message handling was exercised with the memory transport. |
| Groq | Authenticated model catalog lookup confirmed both configured model IDs. Existing integration tests use mocked fallback and malformed-response handling. Live generation was skipped because account billing eligibility was not established. |
| Tavily and Firecrawl | Read-only usage/credit authentication checks responded. Research calls on these accounts were skipped because free-plan billing limits were not established. Both caps were set to zero for the public-company worker test. |

## Changes by area

- Intake and worker lifecycle. `api/v1/health.py`, `api/v1/research.py`, `services/orchestrator/graph.py`, `services/orchestrator/intake.py`, `services/orchestrator/outbox.py`, `workers/tasks.py` under `backend/app`.
- Evidence, provider fallback and scoring. `schemas/research.py`, `services/agents/a1_website.py`, `services/agents/a2_legal.py`, `services/agents/a3_reputation.py`, `services/agents/a4_business.py`, `services/agents/a6_opportunity.py`, `services/llm.py`, `services/pipeline/cross_verifier.py`, `services/pipeline/scoring.py`, `services/providers/crawl.py`, `services/providers/domain.py`, `services/providers/manager.py`, `services/providers/registry.py`, `services/providers/search.py` under `backend/app`.
- API security and report generation. `api/v1/companies.py`, `api/v1/deps.py`, `api/v1/reports.py`, `api/v1/review_queue.py`, `api/v1/webhooks.py`, `core/security.py`, `services/pipeline/reports.py` under `backend/app`.
- Frontend. `components/LoginScreen.tsx`, `lib/api.ts`, `pages/CompanyIntelligencePage.tsx`, `pages/ReportsPage.tsx`, `pages/ResearchProgressPage.tsx`, `pages/ReviewQueuePage.tsx`, `__tests__/app.test.tsx` under `frontend/src`.
- Backend regression coverage. `backend/tests/test_api_and_mcp.py`, `backend/tests/test_integration_workflow.py`, `backend/tests/test_unit_core.py`.
- Documentation. `API.md`, `OPERATIONS.md`, `SYSTEM_AUDIT.md`.

## Remaining work before production

1. Verify broker, results Redis and worker connectivity from the intended deployment network. Run an isolated PostgreSQL and Redis workflow with duplicate delivery, worker interruption, retry, review and export. Verify the production worker’s hard-time-limit support and alert on stale queued jobs and outbox backlog.
2. Verify external source plans against account billing settings before enabling research calls. Keep Tavily and Firecrawl disabled with a monthly limit of zero when a free-only ceiling cannot be established. Test quota concurrency and upstream 402/429 behavior against staging conditions.
3. Add jurisdiction-specific registry and regulatory coverage where mandated. Validate SEC queries against known public filers, configure and test Companies House if required, and involve manual review for countries outside coverage, uncertain company matches and unresolved warnings.
4. Calibrate score factors against reviewed leads. The weights and thresholds are configured business rules, and some website factors can count correlated signals. Expand claim-level corroboration, website address extraction, independent project and partnership evidence and calibrated opportunity estimates.
5. Verify production auth and rate limiting, disable demo mode or rotate any credential previously included in a deployed bundle, and ensure webhook senders use HMAC over `timestamp.body`. Use Authorization or `X-API-Key` for SSE and other authenticated calls. Verify egress controls, data retention and browser session storage policy in deployment.
6. Exercise full React workflows against staging at desktop and mobile widths, including manual review, history during retry and downloads. The workspace has no browser end-to-end suite for these scenarios.
7. Wire research depth and configured crawl/search limits to their runtime behavior. The worker has a wall-time limit and the crawler has a page cap. `quick`, `standard` and `deep` still use the same stage topology, and `MAX_CRAWL_DEPTH`, `MAX_SEARCH_CALLS_PER_JOB` and research-history retention are not enforced by the worker.

## Direct conclusions

1. **Does it meet the original requirements?** Partially. Source coverage, claim verification and production infrastructure verification remain open.
2. **Does every new lead trigger research?** Accepted leads on the supported intake paths create or reuse a research job and outbox entry. Actual execution requires a healthy broker and worker. External CRM delivery into these endpoints was not tested.
3. **Are all six categories investigated?** Yes, all six specialists ran. Registry, social and business-intent coverage varies by the available evidence.
4. **Does the complete pipeline work?** It worked in the isolated Celery run. The deployed Redis-to-Neon path remains unverified.
5. **Are backend and frontend integrated?** The tested API contracts and React flows align. Full deployed browser integration remains unverified.
6. **Is research trustworthy?** It is traceable to persisted public observations, with model interpretations and weak sources requiring review.
7. **Is scoring deterministic and correct?** Identical scoring inputs give the same result, and tests confirm the tier boundaries. Business validation of the weights remains open.
8. **Does the report reflect collected evidence?** Finalized exports use the job’s persisted snapshot, show limitations and include the current recorded triage decision.
9. **Is it production-ready?** No.
10. **What remains before deployment?** Verify the staging broker/worker/Neon path, provider plans, score calibration, operational security and full browser workflows described above.

Crawler controls follow the validation and outbound restriction principles described by OWASP. Groq rate limiting and completion options were checked against its documentation. [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html) · [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Groq API reference](https://console.groq.com/docs/api-reference)
