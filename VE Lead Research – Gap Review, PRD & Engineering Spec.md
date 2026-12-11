# VE – AI-Powered Free Lead Research & Company Verification

**Gap review, PRD and engineering spec** · Prepared for Abhijit · 11 Dec 2026

## 1. Verdict: is the proposal complete?

The proposal is **strong on engineering** (agents, evidence model, scoring, providers, API, security) and about **80% aligned** with the six-area requirement. It is weaker on **product fidelity**: several things the requirement and the workflow image explicitly ask for are missing or only implied.

### Requirement coverage

| Requirement area | Proposal coverage | Status |
| --- | --- | --- |
| 1. Website verification | Module C, agent A1 | Covered. Missing copied/plagiarised content and template detection |
| 2. Registration and legal | Module B, agent A2 | Partly. No directors/officers, no country-coverage strategy beyond 4 registries |
| 3. Online presence | Only "social links" | **Weak.** No LinkedIn/Facebook/X/Google Business logic, no employee presence |
| 4. Business activity | Module E, agent A4 | Covered. Missing "identifiable clients/projects" and consistency with stated business |
| 5. Warning signs | Module F, agent A5 | Partly. No newly-registered-domain rule, no contact-detail checks |
| 6. Business potential | Module G, agent A6 | Partly. No company size or maturity estimate |
| Automatic for every lead | User starts research manually | **Missing** |
| Low / Medium / High triage with Proceed / Review / Escalate | Scores only | **Missing** |
| AI cross-verification step | Implied in A5 | **Missing as a dedicated stage** |
| No paid tools | Tavily and Firecrawl used; monthly limit of 0 is ambiguous | **Needs a free-first design** |

### Gaps to fix (priority order)

1. **Auto-trigger on every new lead.** Add a lead-intake webhook and email/CRM trigger so research starts without anyone clicking. Include an SLA (for example, report ready within 10 minutes).
2. **Triage decision.** Convert scores into a risk tier and action: Low → Proceed, Medium → Review, High → Escalate. A human always confirms High and any "Insufficient data" result.
3. **Cross-verification stage.** A deterministic consistency checker that compares name, domain, address, country, phone, email and industry across website, registry, social and search evidence, and raises CONFLICTING flags.
4. **Lead input fields.** The requirement says company name, website, **email** and country. Add email checks: free-mail domain, email-domain versus website-domain match, role-based addresses.
5. **Online presence agent logic.** Define exactly what can be done legally. LinkedIn and Facebook restrict scraping, so use only public search snippets, official links on the company site and public pages without login. Never log in or bypass restrictions.
6. **Officers and directors.** Add to registry records and to the evidence model, with a note when the registry does not publish them.
7. **Content authenticity checks.** Detect stock text, duplicated About/Services text across other domains, template placeholders (lorem ipsum), missing contact details, and mismatched address/phone country.
8. **Free-first provider strategy.** Every paid-tier dependency needs a free or self-hosted fallback (Section 10), and a monthly limit of 0 must be defined as either unlimited or disabled.
9. **Company size and maturity estimate.** Add headcount band, years in operation, funding/clients signals, each with confidence, never a single invented number.
10. **Curator/dedupe stage.** Your reference pipeline has Collector → Curator → Enricher. The proposal lacks a step that deduplicates, normalises and ranks sources before the LLM sees them. It reduces cost and hallucination.
11. **Legal-safe wording.** Reports must say "risk indicators" and "unverified", never "fraud" or "scam", unless quoting an official source. Add a disclaimer and a dispute/feedback path.
12. **Feedback loop.** Let sales mark a verdict as right or wrong so thresholds can be calibrated against real outcomes.
13. **Compliance.** Add data-protection handling (India DPDP Act and GDPR for EU leads), retention periods, and a rule that no personal data beyond business contacts is stored.
14. **MCP, agent guardrails, runbook.** Not in the proposal; defined below.

## 2. Product requirements (PRD)

### Problem

Virtual Employee receives leads whose legitimacy and potential are unknown. Manual checking is slow, inconsistent and costly, so sales time is spent on fake, inactive or low-fit companies.

### Goals

- Automatically research every new lead with public information at zero paid-research cost.
- Produce an evidence-backed report with a clear triage decision within minutes.
- Surface outsourcing, AI, automation and dedicated-developer opportunities.
- Keep every claim traceable to a source.

### Non-goals

- Not a legal, credit or KYC decision. It supports sales triage only.
- No scraping behind logins, no private data, no purchased databases.
- No automatic rejection of a lead without human review for High risk.

### Users

| Persona | Need |
| --- | --- |
| Sales executive | Know quickly whether a lead is real and worth a call |
| Sales manager | Review Medium/High queue, override verdicts |
| Analyst | Inspect evidence, re-run research, fix wrong matches |
| Admin | Manage providers, quotas, users, health |

### Functional requirements

| ID | Requirement |
| --- | --- |
| FR-1 | Accept leads via UI, CSV import, webhook and CRM event with company name, website, email, country, optional industry and notes |
| FR-2 | Create one idempotent research job per lead and auto-start it |
| FR-3 | Discover and verify the official website when none is given |
| FR-4 | Verify website: availability, TLS, DNS, domain age (RDAP), About/Services/Contact/Team/Portfolio, authenticity checks |
| FR-5 | Verify registration where a registry is supported; mark unsupported countries "not covered" |
| FR-6 | Collect public online presence: LinkedIn, Facebook, X, Google business listing, reviews, complaints |
| FR-7 | Extract business activity, industry, offerings, clients/projects, regions |
| FR-8 | Detect warning signs with evidence, treating missing data as unknown |
| FR-9 | Run cross-verification and record conflicts |
| FR-10 | Estimate business potential: size band, maturity, outsourcing, technology, AI/automation, dedicated developer fit |
| FR-11 | Calculate separate scores with factors, evidence and confidence |
| FR-12 | Assign triage tier and action; route Medium/High to a review queue |
| FR-13 | Generate web, PDF, Markdown and JSON reports with limitations |
| FR-14 | Support retry, cancel, partial results and re-research with history preserved |
| FR-15 | Push results to an authorized CRM with audit trail |
| FR-16 | Expose research as MCP tools for internal AI clients |

### Non-functional requirements

- **Speed:** standard research completes in 10 minutes or less for 90% of leads.
- **Cost:** zero paid research cost; per-job caps enforced.
- **Accuracy:** identity confidence shown; no claim without evidence.
- **Reliability:** partial results on provider failure; no lost jobs.
- **Security:** token auth, RBAC, SSRF protection, audit logs.
- **Privacy:** no private lead data sent to external LLMs.
- **Explainability:** every score and tier shows its factors.

### Success metrics

| Metric | Target |
| --- | --- |
| Leads auto-researched | 95% or more |
| Report within SLA | 90% |
| Sales agreement with verdict | 80% after calibration |
| Manual research time saved | 70% or more |
| Claims with evidence | 100% of material claims |

## 3. Architecture

### Pipeline (maps to your workflow image)

1. **Intake:** validate, normalise, deduplicate, create job via transactional outbox.
2. **Orchestrator:** identify the company, create research tasks, decide depth.
3. **Parallel research:** A1 Website, A3 Reputation/Presence, A2 Legal (after A1 identity hints), A4 Business.
4. **Collector and Curator:** merge, deduplicate URLs, rank by relevance, keep the top N per category.
5. **Enricher:** extract full content only from curated sources.
6. **Cross-verifier:** consistency rules across all sources.
7. **A5 Risk and A6 Opportunity:** run after A4 and the verifier, using real outputs.
8. **Scoring and triage:** deterministic Python.
9. **Report generator:** web, PDF, Markdown, JSON.
10. **Delivery:** review queue, CRM outbox, notifications.

### Layers

React 19 dashboard → FastAPI `/api/v1` → PostgreSQL/Neon (source of truth) → Redis + Celery workers → LangGraph workflow → provider layer (search, crawl, registry, RDAP/DNS/TLS) → LLM manager (Groq → Groq fallback → Ollama → disabled). Keep SSE for progress; WebSockets are not needed.

### Design principles

- Collection is separate from interpretation. The LLM never fetches or decides scores.
- Scores and triage are deterministic code.
- Evidence is immutable and versioned.
- Unknown is not negative.

## 4. Agents and guardrails

| Agent | Inputs | Tools | Output |
| --- | --- | --- | --- |
| A1 Website | name, URL or discovered candidates | HTTP fetcher, crawler, RDAP, DNS, TLS | WebsiteReport with authenticity flags |
| A2 Legal | name, country, website-derived names, address | Registry providers | LegalReport with identity match reasoning, officers |
| A3 Reputation and Presence | name, domain | Search, public pages | ReputationReport, social profiles, reviews, complaints |
| A4 Business | website content, search results | LLM extraction | BusinessActivityReport |
| A5 Risk | all evidence, conflicts | Rules + LLM summary | RiskReport with evidence-linked flags |
| A6 Opportunity | real A4 output, hiring signals | LLM classification | OpportunityReport with services, reasons, confidence |

### Global guardrails

1. **Untrusted content isolation.** Web text is data, never instructions. Wrap it in delimiters and strip instruction-like text before prompting.
2. **Structured output only.** Pydantic validation; invalid JSON gets one bounded retry, then the step is marked unavailable.
3. **Evidence required.** An agent finding without an evidence ID is dropped or labelled UNVERIFIED.
4. **No invention.** Prompt rule and post-check: every name, number, date and URL in the output must appear in the evidence.
5. **Private data filter.** Lead email, phone, notes and CRM data never go to an external LLM. Send only company name, domain and public evidence.
6. **Tool allow-list.** Each agent can call only its own tools; crawlers obey robots.txt, depth and page caps.
7. **SSRF protection.** Block private IP ranges, metadata endpoints and unsafe redirects.
8. **Budget caps.** Max searches, pages, tokens and wall-clock time per agent and per job.
9. **Legal-safe language.** Ban the words fraud, scam and illegal unless an official source says so.
10. **No irreversible action.** Agents cannot send emails, change CRM or reject leads. A human or an authorized workflow does that.
11. **Identity gate.** If identity confidence is below the threshold, downstream agents label findings "possible match" and risk cannot be High from a weak match alone.
12. **Model attribution.** Record provider and model for every LLM output.

## 5. Scoring and triage

### Scores

Identity confidence, Credibility, Risk, Opportunity, Research coverage, each 0–100 with factors, evidence IDs, confidence, missing information and timestamp.

### Risk indicators (evidence-based)

- Domain younger than 6 months (configurable)
- Website down, parked or placeholder content
- Name, address or country conflict across sources
- Free-mail contact only, no business email
- No registry match where the country is covered
- Official regulatory warning or credible adverse reports
- Unverifiable claims (clients, awards, certifications)

### Triage rules (deterministic)

| Condition | Tier | Action |
| --- | --- | --- |
| Official warning with identity confidence of 80 or more | High | Escalate |
| Risk 65 or more | High | Escalate |
| Risk 35–64 or conflicts present | Medium | Review |
| Coverage below 50% or identity confidence below 60 | Medium, labelled Insufficient data | Review |
| Risk below 35 and identity confidence of 70 or more | Low | Proceed |

Thresholds are starting values stored in settings and tuned using sales feedback. High opportunity never lowers risk.

## 6. Database

PostgreSQL/Neon, UUID keys, UTC timestamps, JSONB validated by Pydantic. Reuse existing tables and migrate; add only what is missing.

| Table | Key columns | Notes |
| --- | --- | --- |
| users, access\_tokens | role, token\_hash, scopes, expires\_at | SHA-256 hashed tokens |
| leads | company\_id, source, contact\_email, country, status, idempotency\_key | Contact data stays internal |
| companies | name, normalized\_name, domain, country, industry | Indexed |
| research\_jobs | company\_id, status, depth, retry\_count, request\_id | QUEUED, RUNNING, PARTIAL, COMPLETED, FAILED, CANCELLED |
| agent\_runs | job\_id, agent, status, result, error, model, latency | One per agent attempt |
| evidence | job\_id, agent, title, summary, url, source\_type, published\_at, retrieved\_at, excerpt, verification\_status, confidence | Immutable |
| registry\_records | company\_id, registry, record, match\_confidence |  |
| officers | registry\_record\_id, name, role, appointed\_on | New |
| website\_snapshots | company\_id, url, metadata, content\_hash |  |
| social\_profiles | company\_id, platform, url, verified, evidence\_id | New |
| conflicts | job\_id, field, values, evidence\_ids | New, from cross-verifier |
| risk\_flags | job\_id, category, severity, evidence\_ids | New |
| scorecards, score\_factors | job\_id, scores, rationale, factor, contribution |  |
| triage\_decisions | job\_id, tier, action, rule\_fired, decided\_by | New |
| review\_actions | job\_id, user\_id, action, reason | Overrides, feedback |
| reports | job\_id, format, storage\_reference |  |
| outbox\_events | job\_id, event\_type, delivery\_status | Job and CRM delivery |
| provider\_usage\_logs, quota\_reservations, provider\_health, source\_fetches | existing | Wire into workflow |
| audit\_logs | user\_id, action, target, timestamp | New if missing |

Rules: unique idempotency keys, foreign keys, indexes on domain, normalised name, country and status, never overwrite old evidence, retention for raw provider responses, no secrets in research tables.

## 7. API (`/api/v1`)

Keep your existing groups and add the following.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/webhooks/leads` | Auto-intake from website forms or CRM; HMAC signed; returns 202 |
| POST | `/leads`, `/leads/import` | Manual and CSV intake |
| GET | `/research/{id}` | Status, progress, partial results |
| GET | `/research/{id}/events` | SSE progress |
| GET | `/research/{id}/conflicts` | Cross-verification conflicts |
| GET | `/research/{id}/triage` | Tier, action, rule fired |
| POST | `/research/{id}/review` | Confirm or override triage with reason |
| POST | `/research/{id}/feedback` | Verdict correct or wrong |
| GET | `/review-queue` | Medium and High leads awaiting review |
| POST | `/research/{id}/retry`, `/cancel` | Lifecycle |
| GET | `/companies/{id}/research` | History across runs |
| GET | `/reports/{id}/{pdf,json,markdown}` | Exports |
| GET | `/providers`, `/providers/health`, `/providers/usage` | Admin |
| GET | `/health/live`, `/health/ready` | Probes |

Use the standard success/error envelope with `request_id`, codes 202 for async jobs, 409 for idempotency conflicts, 422 for validation, 429 for rate limits. Never return secrets.

## 8. Authentication and authorization

- Personal access tokens, SHA-256 hashed, with expiry, revocation and last-used time. Do not add JWT settings unless JWT is deliberately introduced.
- Roles: **admin, manager, analyst, viewer, service**. Service tokens are scoped to webhook intake only.
- Webhooks: HMAC signature, timestamp tolerance and replay protection.
- Rate limits on research, retry, import and webhooks. CORS limited to configured origins.
- Audit log for logins, token changes, overrides, exports and CRM pushes.
- Manual verification and triage overrides record user, time and reason.

## 9. MCP integration

**Expose an MCP server** so internal AI clients can use the system.

| Tool | Access |
| --- | --- |
| `research_company` | Starts a job; analyst role; returns job ID |
| `get_research_status` | Read |
| `get_company_report` | Read; returns Markdown or JSON |
| `get_evidence` | Read |
| `list_review_queue` | Read; manager role |

Rules: authenticate every call with a scoped token, no tool returns secrets or raw lead contact data, write tools are rate-limited and audited, no tool can override triage or push to CRM.

**Consume MCP (optional)** for search or fetch providers behind the same provider interface, so a failing provider can be swapped without changing agents. Treat all MCP tool output as untrusted content.

## 10. Free-first provider strategy

| Need | Primary | Free fallback |
| --- | --- | --- |
| Search | Tavily free tier | Self-hosted SearXNG or another no-key search; cache aggressively |
| Crawl | Firecrawl free tier | Own fetcher with httpx, trafilatura and robots.txt respect |
| LLM | Groq | Second Groq model, Ollama local, then disabled mode |
| Registry | Companies House, SEC EDGAR, GLEIF, FCA | Country open-data registries; verify each one's terms and key requirements before adoption |
| Domain | RDAP, DNS, TLS | Cached results |

Every country must be classified COVERED or NOT COVERED. For India-origin and other uncovered leads, fall back to public search evidence and lower coverage, not to a negative verdict. Define `TAVILY_MONTHLY_LIMIT=0` explicitly in code and docs before deployment.

## 11. Frontend

Keep existing screens and add:

- **Review Queue** (Medium/High, filters, one-click confirm or override).
- **Triage badge and rule** on every lead and company page.
- **Conflicts panel** and **Online presence panel** in Company Intelligence.
- **Feedback buttons** (verdict correct or wrong).
- Live agent progress via SSE, partial results, empty/loading/error states, TanStack Query, centralised `api.ts`.

## 12. Setup and README outline

README sections: overview, architecture, prerequisites, quick start, configuration, running tests, deployment, troubleshooting, security notes, licence.

```
git clone <repo> && cd VE_INTERNAL_AI_LEAD_GEN
cp .env.example .env        # fill keys; never commit
docker compose up -d        # postgres, redis
cd backend && pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
celery -A app.workers worker -l info -c 2
cd ../frontend && npm install && npm run dev
```

Key environment groups: database and Redis URLs, `LLM_PROVIDER`, Groq key and two model IDs checked against the current Groq catalogue, optional Ollama, Tavily and Firecrawl keys, registry keys, per-job and monthly limits, cache TTLs, webhook secret, allowed origins, triage thresholds.

## 13. Implementation plan

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| 1 Foundation | Groq fallback chain, config, CORS, rate limits, secrets | Provider failover tests pass |
| 2 Research engine | Wire providers and quotas into LangGraph, website discovery, fix A2 and A6 dependencies, retry and hydration fixes | One real company researched end to end |
| 3 Verification and triage | Curator, cross-verifier, evidence states, scoring factors, triage rules, review queue | Golden set results stable |
| 4 Auto-intake and integrations | Webhook, CRM outbox, notifications, MCP server | New lead triggers research with no clicks |
| 5 Frontend | Review Queue, panels, partial results, CSV import | UAT by sales |
| 6 Hardening | Security, load, recovery, docs, calibration with sales feedback | Acceptance checklist signed |

Do not start a later phase while a critical issue in the current one is open.

## 14. Testing

- **Unit:** scoring, triage rules, normalisation, SSRF validator, cross-verifier, quota math.
- **Integration:** workflow with mocked providers, outbox, retry with new execution ID, cache reuse.
- **API:** auth, roles, envelopes, idempotency, rate limits, webhook signatures.
- **Golden set:** about 30 leads: real companies with known registry data, newly registered domains, parked sites, name conflicts, uncovered countries, and cloned sites. Verify the expected tier for each.
- **Agent evals:** hallucination check (every output fact present in evidence), JSON validity rate, injection tests.
- **Security:** prompt injection pages, SSRF payloads, token revocation, CORS, secret leakage in logs.
- **Resilience:** kill a worker mid-job, provider 429 and timeout, Redis restart, all LLMs down.
- **Frontend:** partial results, polling stops at terminal status, error states, a11y basics.
- **Acceptance:** run a real company twice; confirm history retained, evidence reused and new evidence added.

## 15. Debugging and operations runbook

| Symptom | Likely cause | Check or fix |
| --- | --- | --- |
| Job stuck in QUEUED | Outbox not dispatched, worker down | `outbox_events` status, worker health, Redis |
| A6 gives generic output | Empty A4 data passed | Inspect agent\_runs input for A6; fix dependency order |
| A2 finds no registry match | Website-derived name not passed, country uncovered | Check A1 output and coverage classification |
| Retry fails with checkpoint error | Reused LangGraph thread ID | Use a new execution ID per retry |
| Repeat research shows empty data | Hydration not loading prior company data | Verify company reuse path |
| Providers show "healthy" but fail | Config checked, not live health | Add real probe and `provider_health` writes |
| Quota exhausted early | Reservations not released | Reconcile `quota_reservations` against usage logs |
| Invalid JSON from LLM | Model drift | Check schema retry count, switch fallback |
| Everything High risk | Missing data scored as negative | Review factor weights and unknown handling |
| Frontend shows provider usage errors | Response shape mismatch | Compare API schema to `api.ts` types |

Observability: a single `job_id` / `request_id` through API, DB, queue, Celery, LangGraph, agents, providers, LLM events and reports. Structured JSON logs with secret masking, metrics for latency, errors, cache hits, retries, quota and per-agent success rate, and alerts on stuck jobs and fallback rates. Debug mode stores redacted prompts only, never keys or lead contact data.

## 16. Compliance and wording

Use public information only and respect robots.txt and site terms. Store business contacts only as needed, apply retention rules, and support deletion. Reports state that findings are indicative, list coverage gaps and are not legal or credit advice.

## 17. Add to the Antigravity master prompt

Append these requirements before running it:

- Add webhook auto-intake and a triage stage with Low/Medium/High tiers and Proceed/Review/Escalate actions.
- Add Curator and Cross-verifier stages between research and scoring.
- Add online presence, officers, authenticity and email-domain checks.
- Add the review queue, feedback endpoint and tables listed above.
- Add an MCP server with read-first tools.
- Implement the global guardrails as tested code, not just prompt text.
- Define free fallbacks for every paid-tier provider and the meaning of a zero monthly limit.
- Add the golden-set test suite and calibrate thresholds from it.

## 18. Decisions needed from you

1. Which CRM is used, and may the system write back to it?
2. Which countries do your leads come from most, so registry coverage can be prioritised?
3. Is the 10-minute SLA acceptable?
4. Who reviews High-risk leads, and within what time?
5. Should unverifiable leads be blocked from the sales queue or only flagged?
