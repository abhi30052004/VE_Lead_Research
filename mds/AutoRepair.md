# VE Backend — Critical Defect Repair and Production Accuracy

## ROLE

Act as a senior Python debugging engineer, AI systems architect, data engineer and QA engineer.

Repair the existing VE Lead Research backend based on the following static source-code audit.

Do not perform another complete architectural redesign.

Do not merely create new documentation or implementation plans. Modify the actual code and execute tests.

## CONSTRAINTS

- Neon PostgreSQL only.
- Groq is the only active LLM provider.
- No automatic LLM or model fallback.
- Ollama integration remains disabled with blank configuration.
- No Ollama requests or startup probes.
- No SearXNG.
- DuckDuckGo remains disabled.
- Tavily remains disabled until actual free quota and billing configuration are confirmed.
- No paid APIs.
- No confidential Virtual Employee information.
- No fabricated company information.
- No access restriction bypass.
- No hardcoded Microsoft-specific production answers.

## FIX 1 — SEARCH PROVIDER AVAILABILITY

Inspect search.py around lines 75–161 and 260–275.

The application has no active general web search when Tavily and DuckDuckGo are disabled.

Implement explicit search capability states and graceful degradation.

Do not block structured research when general search is unavailable.

Keep Tavily integration available for activation after free account verification.

Cache successful account verification for a bounded period.

Enforce actual remaining free credits and local transactional quotas.

Version cached search results and revalidate historical evidence against current policy.

Inspect trust_env=False and determine whether authorized corporate proxy configuration is required.

Do not bypass network restrictions.

## FIX 2 — WIKIDATA CANDIDATE DISCOVERY

Inspect knowledge.py lines 62–106.

The discover_company function does not receive the requested country.

Candidate acceptance relies heavily on exact name or alias matching and does not validate jurisdiction.

Add requested country, normalized country identifiers, legal names, aliases, identifier matching and candidate ranking.

Support legitimate name variations.

Do not resolve ambiguous companies using fuzzy matching alone.

Preserve rejected candidate explanations.

Separate Wikidata discovery evidence from authoritative verification.

## FIX 3 — WEBSITE CANDIDATE SELECTION

Inspect entity_resolver.py lines 373–378.

Replace first-insertion dictionary selection:

top_site_candidate = next(iter(candidates_by_key.values()), None)

Rank website candidates before attempting retrieval.

Validate the top candidates within a shared budget.

If the first candidate fails, continue to the next eligible candidate.

Do not accept a website solely because its page contains the company name.

Require positive ownership evidence.

## FIX 4 — CANONICAL ENTITY CONSOLIDATION

Inspect entity_resolver.py lines 266–291, 405–425 and 480–527.

Currently, Wikidata, registry and website records are scored as separate candidates.

Implement evidence-supported entity consolidation.

Create a canonical entity containing:

- Legal name.
- Trading names.
- Confirmed official domain.
- Jurisdiction.
- Registered address.
- Registration authority and registration identifier.
- LEI.
- SEC CIK.
- Wikidata identifier.
- Supporting evidence IDs.
- Resolution status.
- Contradictions.

Merge only when identity is corroborated.

Do not compare different identifier schemes as though they were conflicting registration numbers.

Do not merge subsidiaries or similarly named companies.

Require independent corroboration before declaring RESOLVED.

## FIX 5 — GRAPH STATE PROPAGATION

Inspect graph.py lines 374–382 and all investigator call sites.

The entity resolution transition primarily propagates a website URL while downstream investigators continue using the original company_name.

Introduce a canonical resolved-entity state.

All investigators must receive the validated legal name, official domain, jurisdiction and available identifiers.

Preserve original user input separately.

Ensure the privacy filter executes before external discovery.

Do not permit unvalidated company domains to become authoritative downstream inputs.

## FIX 6 — SEC FINANCIAL STATUS

Inspect a7_financial.py lines 160–225 and 298–300.

Do not report NOT_AVAILABLE when the actual cause is missing configuration or provider failure.

Implement explicit disclosure states:

AVAILABLE
CONFIGURATION_MISSING
ACCESS_DENIED
PROVIDER_UNAVAILABLE
NO_MATCHING_ISSUER
NO_PUBLIC_DISCLOSURE
NOT_APPLICABLE

Inspect sec.py and use existing structured SEC endpoints.

Validate company-to-CIK matching.

Use an authorized User-Agent.

Support official annual reports and investor relations as permitted alternatives.

Preserve fiscal periods, units, currencies and source evidence.

## FIX 7 — QUALITY GATE

Inspect quality_gate.py lines 80–154.

Add completeness checks for:

- Canonical entity resolution.
- Official domain ownership.
- Website content.
- Legal registration.
- Online reputation.
- Business activity.
- Applicable financial disclosures.
- News and regulatory screening.

Schedule targeted entity-resolution retries when identity remains unresolved.

Schedule financial and regulatory retries when appropriate.

Use actual provider availability and remaining quota.

Do not substitute remaining execution time for provider quota.

Inspect graph.py line 973.

Replace hardcoded or disconnected retry limits with validated configuration.

Prevent repeated requests to permanently unavailable providers.

## FIX 8 — FINAL BUSINESS ACCEPTANCE GATE

The existing research quality gate executes before A5 Risk and A6 Opportunity.

Retain the research quality gate.

Add a final acceptance gate after risk, opportunity, scoring and fact-checking.

Evaluate all six business requirements independently.

For every requirement return:

SUPPORTED
PARTIALLY_SUPPORTED
INSUFFICIENT
NOT_APPLICABLE

Include evidence IDs, missing fields and reasons.

Do not mark research sufficient merely because the graph completed.

## FIX 9 — DETERMINISTIC RISK SCORING

Inspect scoring.py lines 368–535.

Separate:

- Technical website indicators.
- Identity uncertainty.
- Business maturity.
- Confirmed adverse evidence.

Do not classify missing information as adverse evidence.

Review penalties for new domains, free email, placeholder content and generic website templates.

Require supporting evidence for material risk penalties.

Avoid correlated-factor double counting.

Provide transparent score drivers and rule identifiers.

Use UNASSESSED when evidence is insufficient.

## FIX 10 — TRIAGE SAFETY

Inspect graph.py lines 1334–1342.

The unresolved-identity safeguard includes a condition requiring no legal registry match.

Remove this inappropriate dependency.

An unresolved or ambiguous identity must prevent automatic PROCEED even when an individual registry record exists.

Preserve evidence-supported escalation for confirmed material adverse findings.

## FIX 11 — FACT CHECKING

Inspect fact_checker.py lines 65–176.

Validate:

- Actual source entity.
- Target legal entity.
- Evidence category.
- Source-to-claim semantic support.
- Numerical values and periods.
- Official domain ownership.
- Material contradictions.
- Risk score consistency.
- Opportunity inference labels.

A matching company_id in the database is insufficient to prove real-world entity identity.

Every material validation failure must be recorded.

Ensure textual downgrades are recorded as affected findings.

Prevent material conflicting claims from silently passing.

Separate factual validity from research completeness.

## FIX 12 — VE BUSINESS OPPORTUNITIES

Use validated business activities, hiring, procurement, expansion, products and operational signals.

For every recommendation provide:

- Observed signal.
- Supporting evidence IDs.
- Relevant VE service.
- Potential business requirement.
- Discovery question.
- Engagement approach.
- Procurement barriers.
- Limitations.

Do not invent purchasing intent.

Do not generate arbitrary opportunity scores when business evidence is missing.

## FIX 13 — SECURITY AND RUNTIME

Inspect the uploaded repository structure and dependency declarations.

Ensure API and Celery workers use compatible dependencies.

Verify provider execution from the actual worker environment.

Check all graph node and agent signatures.

Never print credentials.

Remove .env, .env.local, debug logs and secrets from shared source archives.

Retain only sanitized .env.example files.

Do not run destructive tests against production Neon.

Use an isolated Neon test branch.

## IMPLEMENTATION ORDER

1. Entity candidate discovery and ranking.
2. Canonical identity consolidation.
3. Graph state propagation.
4. Provider and SEC configuration handling.
5. Evidence routing and cache validation.
6. Research quality gate.
7. Risk scoring and triage.
8. Fact-checker.
9. VE opportunity analysis.
10. Final business acceptance gate.
11. End-to-end regression testing.

## REQUIRED REGRESSION TESTS

- Microsoft official website discovery without hardcoding.
- Correct Microsoft legal entity and identifier matching.
- First website candidate invalid, second candidate valid.
- Same-name companies in different countries.
- Subsidiary and parent company separation.
- Multiple identifier schemes for the same entity.
- Registry match with unresolved overall identity.
- Tavily disabled.
- SEC User-Agent missing.
- SEC HTTP 403.
- Groq unavailable.
- Invalid cached evidence.
- Unsupported factual claim with a valid URL.
- Material conflicting claim.
- Missing financial data.
- Genuine startup with new domain and free email.
- Insufficient business evidence for opportunity analysis.

## ACCEPTANCE REQUIREMENTS

Run unit tests, integration tests and permitted live smoke tests.

First execute individual provider and agent tests.

Then execute the complete Microsoft research workflow.

Compare actual findings against independently verified reference facts.

Expand testing to private SMEs and similarly named companies.

Report:

- Root cause.
- Modified files.
- Actual code changes.
- Tests executed.
- Tests passed.
- Tests failed.
- Tests skipped.
- Actual provider usage.
- Before-and-after research output.
- Remaining blockers.
- Requirement-by-requirement acceptance results.

Do not claim production readiness without actual test evidence.

Start with Fix 2, Fix 3 and Fix 4 because entity resolution is the central dependency for downstream research.