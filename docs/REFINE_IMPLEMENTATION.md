# Provider refinement implementation record

Date: 2026-12-14 (Asia/Calcutta)
Specification: `mds/refine.md`. Work proceeds in phase order.

## Phase 1 ? implemented; targeted regression checks passed

Root causes: the LLM chain automatically selected Ollama and multiple Groq models;
SearXNG preceded Tavily; DuckDuckGo was enabled by default. Docker and deployment
instructions advertised retired services. Existing tests asserted the old behavior.

Changes:
- Groq is the only active LLM, using the explicitly configured primary model.
- Groq failure returns explicit unavailability for existing deterministic analysis.
- Legacy auto mode means Groq only; legacy ollama mode produces no LLM chain.
- Ollama implementation remains dormant; direct calls and health probes cannot send requests.
- SearXNG removed from active search and Docker. Old SearXNG search cache is ignored.
- Ollama Docker service removed. Both retained provider entries report disabled.
- DuckDuckGo defaults to disabled and remains an explicit opt-in.
- Local backend environment and deployment examples updated; credentials not changed.
- No database schema or persistence changes; existing Neon configuration preserved.

Validation in backend/.venv:
`python -m pytest tests/test_provider_gateway_and_llm.py tests/test_search_crawl_domain_phase5.py tests/test_phase13_deployment_and_intake.py tests/test_neon_database.py -q`

Result: 21 passed, 1 skipped. The skipped atomic quota integration test requires
TEST_DATABASE_URL targeting an isolated Neon branch. No production database test
was run. Existing dependency/deprecation warnings remain. `git diff --check` passed.
Tests cover same-model structured-output retries, citation/privacy validation,
unavailability on invalid AI output, no retired-provider probes or direct Ollama
requests even with stale configuration, search priority, deployment, and database
configuration restrictions. These are targeted tests, not end-to-end acceptance.
Running API and worker processes must be restarted to load these changes; no deployed
service was restarted or redeployed during this work.

Modified files:
- backend/app/core/config.py
- backend/app/services/llm.py
- backend/app/services/providers/manager.py
- backend/app/services/providers/search.py
- backend/.env (ignored local configuration; no secrets included here)
- backend/.env.example
- backend/tests/test_provider_gateway_and_llm.py
- backend/tests/test_search_crawl_domain_phase5.py
- backend/tests/test_phase13_deployment_and_intake.py
- docker-compose.yml
- render.yaml
- README.md
- ARCHITECTURE.md
- OPERATIONS.md
- docs/DEPLOYMENT.md
- docs/REFINE_IMPLEMENTATION.md

## Phase 2 ? blocked before activation

Consulted official usage documentation:
https://docs.tavily.com/documentation/api-reference/endpoint/usage

Attempted authenticated GET https://api.tavily.com/usage using the existing key.
Both the initial request and network-permission retry returned ConnectError before
an HTTP response. No search request was sent and no billing configuration changed.
The account plan, actual allowance, remaining credits, and pay-as-you-go settings
remain unverified. TAVILY_MONTHLY_LIMIT remains 0.

Required to resume: account current plan, plan limit, plan usage, API-key limit/usage,
and confirmation pay-as-you-go is disabled (or endpoint connectivity to verify them).
Do not infer the user's allowance from a published generic free-tier limit.
The specification explicitly says to stop for required confirmed free-quota
configuration. No Phase 2 implementation or Phase 3?15 completion is claimed.

Remaining known issues: GLEIF still participates in generic fallback until Phase 2;
quota accounting/retry safety, Wikidata identity resolution, SEC contact, worker
contracts, evidence routing and Microsoft acceptance need their subsequent phases.
No live Microsoft reproduction, Groq generation smoke test, worker integration test,
or full application acceptance run has yet been completed.

Pre-existing working tree changes (project_source.zip deletion, backend/debug.log,
backend/scripts and mds/refine.md) were left intact.
