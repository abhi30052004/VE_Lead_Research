# System Architecture

## End-to-End Pipeline

```
React 19 + TypeScript + Vite (TanStack Query + SSE)
  -> FastAPI (/api/v1 & /mcp)
  -> Auth (SHA-256 PAT + RBAC) & Rate Limiting
  -> PostgreSQL / Neon (Source of Truth + Transactional Outbox)
  -> Redis + Celery Workers
  -> LangGraph StateGraph (execution_id-scoped checkpoints)
       1. Entity Resolver (PSL domain normalization, public discovery, RapidFuzz supporting similarity, RESOLVED/AMBIGUOUS/UNRESOLVED)
       2. Research Planner & SharedBudget (jurisdiction/registry routing, query templates, optional LLM refinement, follow-up reserve)
       3. A1 Website Investigator (discovery, DNS/MX/TLS + IANA-bootstrapped RDAP, HTTPX/Trafilatura/BS4 + optional Crawl4AI/Playwright, JSON-LD, identity alignment, technical/access/negative failure classification)
       4. A3 Reputation & Online Presence (website/JSON-LD backlinks, ownership & inconsistent profile detection, customer/allegation/regulatory mention classification, no login scraping)
       5. A2 Legal Investigator (`RegistryAdapter` jurisdiction interface: Companies House, SEC EDGAR, ABR Australia, OrgBook Canada, India MCA OGD, GLEIF; ambiguity/inactive/unavailability separation)
       6. Collector & Curator (URL normalization, deduplication, primary ranking, caps)
       7. A4 Business Activity Investigator (deterministic metadata + evidence-grounded LLM synthesis separating self-reported claims from corroborated facts)
       8. A7 Financial Intelligence (SEC EDGAR CompanyFacts XBRL, Companies House accounts metadata, public funding/maturity, explicit NOT_AVAILABLE without fabrication)
       9. A8 News & Regulatory Intelligence (GDELT Doc 2.0 + FCA/SEBI/FTC/SEC warning searches, strict entity matching, stale news flagging, allegation vs final decision distinction)
      10. Cross-Verifier (deterministic conflict records across all sources)
      11. A5 Risk Investigator & A6 Opportunity Investigator (A6 consumes real A4 output)
      12. Deterministic Python Scoring (5 scores) & Triage Rules (auto low-risk prohibited unless RESOLVED)
      13. Report Generator (JSON, Markdown, PDF) + Review Queue / CRM Outbox
```

## Centralized LLM Manager & Strict Free-Only Provider Gateway

`backend/app/services/providers/manager.py` enforces `FREE_ONLY_MODE=true`, `ALLOW_PAID_PROVIDERS=false`, `MAX_PAID_API_COST_USD=0`, disables unverified/unknown-cost providers, enforces per-job/daily/monthly budgets with atomic Neon reservations, rate limits, `Retry-After` backoff, circuit breakers, Neon response caching, and parallel-agent singleflight request deduplication.

`backend/app/services/llm.py` exposes one shared `LLMManager` for all agents:
1. Groq free tier (`GROQ_PRIMARY_MODEL`, when enabled and configured).
2. Limited deterministic Python analysis when Groq is unavailable; no alternative model or provider.

Ollama and SearXNG have been removed; their names are only filtered out of older stored runs. DuckDuckGo requires explicit opt-in.

Before every external LLM call, `filter_private_lead_data` strips `contact_email`, `phone`, `notes`, and CRM payloads, `wrap_untrusted_content` isolates scraped web text inside `<untrusted_data>` delimiters, and Pydantic post-validation rejects malformed JSON, invalid enums, unsupported `evidence_ids`, and fabricated source URLs.

## Report Content and Source Tracking

- **Country is optional.** A lead without one is researched as `WORLDWIDE`. National registers are only checked when a country is given.
- **Report sections** are built in `report_content.py` (risk, registry, website and similar) and `report_sections.py` (leadership, contacts, hiring, technology, news, reputation and similar). Every finding in the second group cites stored evidence. A section with nothing to show is listed under "Information not available" with the reason.
- **Open vacancies** come from `providers/job_boards.py`. A Greenhouse, Lever or Ashby board is read only when the company's own website links to it and the board name matches the company. Board names are never guessed.
- **Research Sources & Evidence** is built by `source_activity.py` from the existing `ProviderUsageLog` rows for the job, so it needs no extra table. LLM calls are left out, and failure reasons come from a fixed list so raw provider errors never reach a report.

## Guardrails

- **Evidence-linked claims:** Agent output evidence IDs are validated against persisted `Evidence` rows for that job.
- **No checkpoint collisions on retry:** Every retry generates a fresh `execution_id`, binding LangGraph `thread_id = f"{job_id}:{execution_id}"`.
- **High opportunity never reduces risk:** Deterministic scoring calculates each dimension independently.
- **Unknown is not negative:** Uncovered registries (`NOT_COVERED`) and missing RDAP dates reduce `research_coverage` or emit `UNKNOWN` flags without inflating risk.
