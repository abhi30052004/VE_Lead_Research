# VE Lead Research — Provider Optimization and Evidence-First Integration

## ROLE

Act as a senior Python developer, AI engineer, data engineer and full-stack architect.

Inspect and upgrade my existing VE AI Lead Research application based on the completed provider diagnostics.

You have permission to modify existing code, provider integrations, settings, database migrations, research agents, LangGraph workflows and frontend components where necessary.

Do not unnecessarily rebuild the application.

## OBJECTIVE

Build an accurate, free-resource-based company verification and B2B sales intelligence system for Virtual Employee.

The system must fulfil:

1. Website and domain verification.
2. Legal and company registration verification.
3. Online presence and reputation research.
4. Business activity and credibility assessment.
5. Evidence-supported warning signs.
6. Potential business opportunities for Virtual Employee.

## MANDATORY CONSTRAINTS

- Neon PostgreSQL is the only persistent application database.
- No SQLite or local PostgreSQL.
- No paid APIs or automatic billing.
- No self-hosted SearXNG.
- No confidential Virtual Employee information required.
- No GST, PAN or internal company documents required.
- Company name is the only mandatory lead input.
- Use permitted public information.
- No CAPTCHA, authentication or access restriction bypass.
- No fabricated company information.
- No hardcoded company-specific answers.
- Preserve existing working application features.

## PHASE 1 — SIMPLIFY EXISTING PROVIDERS

Remove SearXNG from the active provider chain, startup requirements, Docker services and runtime dependencies where applicable.

Disable DuckDuckGo by default because diagnostic results were unreliable.

Keep existing Ollama integration code only for future optional use.

Set:

ENABLE_OLLAMA=false
OLLAMA_BASE_URL=
OLLAMA_MODEL=

Ollama must not receive requests, perform startup probes, generate connection errors or participate in automatic fallback.

Use Groq as the only active LLM provider.

Do not introduce another LLM fallback.

When Groq is unavailable, continue deterministic public-data collection and return explicitly limited analysis.

Preserve all persistent storage in Neon.

## PHASE 2 — ENABLE AND REPAIR TAVILY

The existing Tavily API key is configured, but TAVILY_MONTHLY_LIMIT=0 disables requests.

Inspect the actual free account allowance before enabling Tavily.

Implement:

- Basic search by default.
- Accurate credit accounting.
- Daily and monthly quota enforcement.
- Request caching in Neon.
- Search relevance validation.
- Category-specific queries.
- Safe retry handling.
- No paid overage.

Do not assume a fixed free quota without confirmation.

Tavily documentation:

https://docs.tavily.com/

Dashboard:

https://app.tavily.com/

Remove GLEIF from generic web search fallback.

Registry records must never be returned as ordinary website, reputation or news search results.

## PHASE 3 — INTEGRATE WIKIDATA

Create a structured Wikidata provider.

API:

https://www.wikidata.org/w/api.php

Implement:

- wbsearchentities.
- wbgetentities.
- Candidate entity matching.
- Official website property P856.
- Industry P452.
- Country P17.
- Headquarters P159.
- Inception P571.
- Legal Entity Identifier P1278.
- SEC CIK P5531.

Validate company identity and entity type.

Do not automatically select the first result.

Use Wikidata for discovery and supporting information, not authoritative legal verification.

Integrate the provider directly into entity resolution before downstream investigators.

Validate discovered official websites against company content and authoritative references.

Store candidate selection and rejection reasons in Neon.

The Microsoft regression case must discover microsoft.com through actual evidence.

## PHASE 4 — INTEGRATE WIKIPEDIA

Use MediaWiki API:

https://en.wikipedia.org/w/api.php

Collect relevant company descriptions, business activities and supporting references.

Resolve the correct article using the validated company identity and Wikidata identifier where available.

Do not use Wikipedia as the sole authority for financial, legal or adverse findings.

Follow relevant references to authoritative public sources.

Store source URL, excerpt and retrieval date.

## PHASE 5 — FIX GLEIF AND LEGAL REGISTRATION

Use:

https://api.gleif.org/api/v1/lei-records

Restrict GLEIF to legal identity and entity relationship research.

Extract:

- Legal name.
- LEI.
- Legal jurisdiction.
- Registered address.
- Entity status.
- Registration authority.
- Registration authority entity ID.
- Relevant registration dates.
- LEI record status.

Distinguish LEI registration status from company legal status.

Distinguish company incorporation dates from LEI issuance dates.

Do not mix parent companies, subsidiaries or similarly named entities.

Implement jurisdiction-specific registry routing.

Integrate Companies House for applicable UK companies:

https://developer.company-information.service.gov.uk/

Use other official jurisdiction-specific sources where permitted and available.

Do not assume a company is unregistered because no LEI exists.

## PHASE 6 — REPAIR SEC EDGAR

The diagnostic confirmed missing SEC request identification and HTTP 403.

Use a real authorized contact in SEC_EDGAR_USER_AGENT.

Do not hardcode a fake email address.

Prioritize structured SEC endpoints:

https://www.sec.gov/files/company_tickers.json

https://data.sec.gov/submissions/CIK{CIK_10_DIGITS}.json

https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK_10_DIGITS}.json

Implement dynamic CIK discovery.

Validate the legal company identity.

Extract available public financial metrics, annual reports, filing dates, revenue, net income, assets, reporting periods, currencies and employee counts where supported.

Respect SEC fair-access policies.

Distinguish provider failure from unavailable public disclosure.

Use official company investor relations and annual reports as permitted alternatives.

Do not bypass HTTP 403 restrictions.

## PHASE 7 — IMPROVE WEBSITE AND DOMAIN RESEARCH

Use the following extraction priority:

1. HTTPX.
2. BeautifulSoup.
3. Trafilatura.
4. Crawl4AI.
5. Playwright.

Use advanced rendering only when ordinary extraction is insufficient.

Crawl validated official company websites.

Discover relevant pages:

- About.
- Products.
- Services.
- Contact.
- Leadership.
- Careers.
- Portfolio.
- Case studies.
- Investor relations.
- Procurement.

Extract structured company information and supporting excerpts.

Implement RDAP using:

https://data.iana.org/rdap/dns.json

Integrate Google Public DNS as an optional DNS verification alternative:

https://dns.google/resolve

Verify DNS, MX, TLS and available domain registration information.

Implement Internet Archive historical website discovery:

https://archive.org/help/wayback_api.php

Treat archive absence as unknown, not suspicious.

Use SSRF protection, safe redirects, request budgets, rate limits and permitted crawling.

## PHASE 8 — IMPROVE NEWS AND REPUTATION

Use Tavily for targeted public profile, review, complaint and news discovery.

Retain GDELT as an optional provider with bounded timeouts and circuit breakers.

Documentation:

https://www.gdeltproject.org/

Add Google News RSS as an optional discovery source only after confirming permitted usage.

Do not treat RSS headlines as independently verified facts.

Validate article relevance, dates, publisher and entity identity.

Use actual official regulatory publications for confirmed enforcement findings.

Never count GLEIF or other registry records as news, reviews or social mentions.

Discover public company social profiles through official website links and targeted search.

Do not require social media credentials.

## PHASE 9 — REPAIR GROQ AI INTEGRATION

Groq is the only active LLM provider.

Documentation:

https://console.groq.com/docs/overview

Inspect actual available models and account limits.

Use openai/gpt-oss-120b if available and appropriate within the confirmed free allowance.

Allow explicit model configuration, but no automatic alternative LLM fallback.

Fix missing execution context in generate_structured calls.

Validate db, job_id and other required arguments against the actual function signature.

Implement:

- Structured JSON output.
- Pydantic validation.
- Evidence ID validation.
- Token budgets.
- Quota enforcement.
- Accurate provider logging.
- Distinct error reasons.
- Bounded retries.

Run a real structured-generation smoke test.

Model-list success is not sufficient.

Use Groq only for evidence interpretation, business intelligence, risk explanations, opportunity analysis and report synthesis.

Use deterministic Python for structured facts and numeric scoring.

Send only permitted public company information to Groq.

Never transmit confidential CRM information, credentials or internal VE documents.

## PHASE 10 — FIX WORKER ENVIRONMENT

Inspect FastAPI and Celery runtime configuration.

Ensure required dependencies are available in the actual worker environment.

Verify Crawl4AI and Playwright imports.

Verify Chromium installation.

Fix the previously observed unexpected budget keyword argument in run_a1_website_investigator.

Validate all agent invocation contracts.

Run worker-side integration tests.

Do not assume that successful execution in a diagnostic virtual environment proves worker compatibility.

## PHASE 11 — STRICT EVIDENCE ROUTING

Implement a centralized source-role classifier.

Supported categories:

OFFICIAL_WEBSITE
LEGAL_REGISTRY
FINANCIAL_FILING
SOCIAL_PROFILE
CUSTOMER_REVIEW
NEWS_ARTICLE
REGULATORY_NOTICE
CAREERS_PAGE
PROCUREMENT_PAGE
DOMAIN_RECORD
SUPPORTING_REFERENCE

Each evidence record must contain target entity, source entity, source type, URL, supporting excerpt, retrieval date, publication date where applicable, verification status and provider.

Reject evidence from unrelated legal entities.

Do not count copied or syndicated records as independent corroboration.

Invalidate contaminated historical evidence for new research while preserving audit history.

## PHASE 12 — SELF-HEALING QUALITY GATE

Evaluate all six business requirements independently.

When information is missing:

1. Identify the missing field.
2. Identify the failed provider or research stage.
3. Select an available permitted alternative source.
4. Generate a targeted research query.
5. Retry only the affected investigator.
6. Revalidate new evidence.

Allow a maximum of two additional research rounds.

Enforce time, request, page and token budgets.

Do not retry permanent access restrictions.

Do not fabricate missing information.

Return partial results with explicit reasons.

## PHASE 13 — RISK AND OPPORTUNITY SCORING

Separate identity confidence, credibility, business risk, opportunity and research coverage.

Missing information must reduce coverage rather than automatically increase risk.

Provider failures must not become adverse company evidence.

Unresolved identity normally requires REVIEW.

HIGH risk requires validated adverse evidence.

Use an unassessed state when meaningful risk or opportunity scoring is impossible.

Generate VE opportunities from actual business signals.

For every opportunity include:

- Observed business activity.
- Evidence references.
- Relevant VE service.
- Potential requirement.
- Sales discovery question.
- Suggested engagement approach.
- Procurement barriers.
- Limitations.

Do not invent outsourcing demand or confirmed purchasing intent.

## PHASE 14 — FRONTEND AND REPORTING

Improve the existing frontend.

Display:

- Confirmed company name and website.
- Company profile.
- Website and domain verification.
- Legal registration.
- Online reputation.
- Business activity.
- Financial intelligence.
- News and regulatory screening.
- Risk indicators.
- VE business opportunities.
- Score drivers.
- Research coverage.
- Missing information.
- Provider failures.
- Clickable evidence sources.
- Supporting excerpts.

Separate execution status from research outcome and fact-check status.

Display disabled providers as disabled, not failed.

Do not show Ollama or SearXNG as active providers.

Preserve PDF, JSON and Markdown exports.

## PHASE 15 — TESTING AND ACCEPTANCE

First reproduce the Microsoft failure.

Then execute independent provider and agent tests.

Microsoft acceptance requirements:

- Official domain resolves to microsoft.com.
- Correct legal entity is selected.
- RDAP and DNS verification execute.
- Website content is collected.
- Actual products and business activities are identified.
- SEC financial information is retrieved where accessible.
- Public profiles are correctly attributed.
- Related legal entities remain separate.
- Registry records do not contaminate news or reputation.
- Groq structured generation succeeds within confirmed quota.
- Risk assessment matches evidence.
- VE opportunities reference observed business signals.
- No Ollama requests.
- No SearXNG requests.
- No automatic LLM fallback.
- No paid API calls.
- Neon is the only persistent database.

Expand testing to public enterprises, private SMEs, startups, similarly named companies and companies with limited public information.

## EXECUTION INSTRUCTIONS

Implement sequentially.

For every phase:

- Inspect existing implementation.
- Identify actual root causes.
- Make targeted code changes.
- Run relevant tests.
- Report actual results.
- List modified files.
- Document remaining failures.
- Update configuration examples and documentation.

Do not merely provide another implementation plan.

Perform the actual modifications in the existing repository.

Do not claim success without testing.

Begin with Phase 1, then proceed through the remaining phases in order, stopping for any required credentials, permissions or confirmed free-quota configuration.