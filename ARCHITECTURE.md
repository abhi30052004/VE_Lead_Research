# System Architecture

## End-to-End Pipeline

```
React 19 + TypeScript + Vite (TanStack Query + SSE)
  -> FastAPI (/api/v1 & /mcp)
  -> Auth (SHA-256 PAT + RBAC) & Rate Limiting
  -> PostgreSQL / Neon (Source of Truth + Transactional Outbox)
  -> Redis + Celery Workers
  -> LangGraph StateGraph (execution_id-scoped checkpoints)
       1. A1 Website Investigator (discovery, DNS/TLS/RDAP, crawl, authenticity)
       2. A3 Reputation & Online Presence (official links + public snippets, no login)
       3. A2 Legal Investigator (uses A1 hints, COVERED vs NOT_COVERED, officers)
       4. Collector & Curator (URL normalization, deduplication, primary ranking, caps)
       5. A4 Business Activity Investigator (structured BusinessActivityReport)
       6. Cross-Verifier (deterministic conflict records across all sources)
       7. A5 Risk Investigator & A6 Opportunity Investigator (A6 consumes real A4 output)
       8. Deterministic Python Scoring (5 scores) & Triage Rules
       9. Report Generator (JSON, Markdown, PDF) + Review Queue / CRM Outbox
```

## Centralized LLM Manager

`backend/app/services/llm.py` exposes one shared `LLMManager` for all agents:
1. Groq primary (`GROQ_PRIMARY_MODEL`, default `openai/gpt-oss-120b`)
2. Groq secondary (`GROQ_SECONDARY_MODEL`, default `openai/gpt-oss-20b`)
3. Local Ollama (`OLLAMA_BASE_URL` / `OLLAMA_MODEL`)
4. `disabled` mode (deterministic rule fallback)

Before every external LLM call, `filter_private_lead_data` strips `contact_email`, `phone`, `notes`, and CRM payloads, and `wrap_untrusted_content` isolates scraped web text inside `<untrusted_data>` delimiters after stripping prompt-injection patterns.

## Guardrails

- **Evidence-linked claims:** Agent output evidence IDs are validated against persisted `Evidence` rows for that job.
- **No checkpoint collisions on retry:** Every retry generates a fresh `execution_id`, binding LangGraph `thread_id = f"{job_id}:{execution_id}"`.
- **High opportunity never reduces risk:** Deterministic scoring calculates each dimension independently.
- **Unknown is not negative:** Uncovered registries (`NOT_COVERED`) and missing RDAP dates reduce `research_coverage` or emit `UNKNOWN` flags without inflating risk.
