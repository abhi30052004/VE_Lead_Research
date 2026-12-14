# VE 2.0 Incremental Upgrade & Implementation Plan

This roadmap incrementally upgrades **VE – AI-Lead Research** into the VE 2.0 evidence-driven AI company verification and sales intelligence platform while preserving existing API contracts, RBAC, outbox reliability, and deterministic scoring principles.

---

## Phase Overview

| Phase | Title | Primary Objective | Exit Criteria |
|---|---|---|---|
| **Phase 1** *(Completed)* | Existing Repository Audit & Stabilization | Map architecture, run baseline tests, fix confirmed baseline bugs, remove SQLite/local-DB defaults and insecure production defaults, document audit & plan. | Baseline & regression tests pass; `docs/CODEBASE_AUDIT.md` and `docs/IMPLEMENTATION_PLAN.md` published; zero secrets exposed. |
| **Phase 2** | Entity Resolution, Optional Inputs & Free-Provider / Ollama-First Policy | Make `company_name` sole mandatory lead field (`website`, `country`, `industry`, `business_email` optional); introduce Entity Resolution Layer & Intelligent Research Planner; switch LLM chain to Ollama preferred -> Groq fallback -> deterministic Python; unify strict free-provider policy. | Alembic migration applied; entity resolution & dynamic planner tests pass; Ollama-first failover & quota exhaustion tests pass. |
| **Phase 3** | Eight Specialist Agents & Collector / Curator / Enricher Pipeline | Expand the 6 agents to 8 specialist agents and split Evidence Collector -> Curator -> Enricher so full enrichment targets curated primary sources within job budgets. | All 8 agents + Collector/Curator/Enricher persist structured `AgentRun` and `Evidence` records in Neon. |
| **Phase 4** | Claim-Level Verification, Cross-Source Contradiction & Bounded Self-Healing | Persist structured `Claim` records with epistemic tags (`VERIFIED_FACT`, `CORROBORATED`, `SELF_REPORTED`, `CONFLICTING`, `AI_INFERENCE`), generalize contradiction detection, and add bounded self-healing research loops. | Claim verification, contradiction detection, and bounded self-healing budget-cap tests pass. |
| **Phase 5** | Deterministic Scoring Alignment & Final Report Fact-Checking | Integrate claim epistemic states into deterministic scoring/triage and introduce a final report fact-checking gate across JSON, Markdown, and PDF outputs. | Golden dataset & fact-checker regression tests pass with zero unsupported claims. |
| **Phase 6** | Frontend VE 2.0 Intelligence UI & End-to-End Hardening | Surface entity resolution, research plan, claim epistemic badges, contradictions, self-healing trace, and fact-check results in React; run Neon/Redis/Celery staging E2E and security verification. | Frontend `vitest` + `vite build`, backend `pytest`, and staging E2E pass. |

---

## File-by-File Upgrade Plan (Phases 2–6)

### Phase 2: Entity Resolution, Optional Inputs & Ollama-First Free Policy
- `backend/app/db/models.py` & `backend/alembic/versions/`: Make `Lead.contact_email` and `Company.country` / `Lead.country` nullable (or normalized optional), and add `entity_resolutions` table/columns for canonical entity resolution confidence, aliases, and inferred attributes.
- `backend/app/schemas/leads.py` & `backend/app/api/v1/leads.py` & `backend/app/api/v1/webhooks.py`: Require only `company_name`; treat `website`, `country`, `industry`, `business_email` as optional across REST, CSV import, webhook, and CRM intake.
- `backend/app/services/orchestrator/intake.py`: Deduplicate safely when `country` or `website` is omitted.
- `backend/app/services/pipeline/entity_resolver.py` *(new)*: Deterministic + evidence-assisted canonical entity resolution (email domain extraction, name/alias matching, domain/country inference, resolution confidence).
- `backend/app/services/orchestrator/planner.py` *(new)*: Intelligent Research Planner choosing agent execution flags, search queries, registry targets, and crawl budgets from resolved entity state.
- `backend/app/core/config.py`, `backend/app/services/llm.py`, `backend/app/services/providers/manager.py`, `render.yaml`, `backend/.env.example`: Switch default LLM priority to **Ollama (if reachable) -> Groq free tier -> deterministic Python**, and enforce strict free-provider policy (`allow_paid_providers=False`).
- `frontend/src/pages/LeadsPage.tsx` & `frontend/src/lib/api.ts`: Make `country` optional in UI intake form.

### Phase 3: Eight Specialist Agents & Collector / Curator / Enricher
- `backend/app/services/agents/`: Retain and refine `A1`–`A6` (fixing `A2` `candidate_names` usage, `A3` `inconsistent_profiles`, `A4` industry mismatch detection, `A5` lightweight summary prompt) and introduce Specialist Agents 7 & 8 (Digital Footprint & Tech/Hiring Signal Specialist, and Compliance/Entity Corroboration Specialist) without duplicating provider clients.
- `backend/app/services/pipeline/collector.py` *(new)*, `curator.py`, `enricher.py` *(new)*: Separate evidence collection, deduplication/ranking, and targeted full-content enrichment.
- `backend/app/services/orchestrator/graph.py` & `backend/app/schemas/research.py`: Wire all 8 agents and Collector -> Curator -> Enricher into LangGraph state and progress events.

### Phase 4: Claim Verification, Contradictions & Bounded Self-Healing
- `backend/app/db/models.py` & Alembic migration: Add `claims` table (`epistemic_status`, `source_evidence_ids`, `confidence`, `verified_by`).
- `backend/app/services/pipeline/claim_verifier.py` *(new)*: Classify claims into verified facts, corroborated information, self-reported claims, conflicting information, and AI inferences.
- `backend/app/services/pipeline/cross_verifier.py`: Generalize from 6 fixed checks to claim-level cross-source contradiction detection.
- `backend/app/services/orchestrator/graph.py`: Add bounded conditional self-healing edge (capped by max healing iterations and `research_job_budget_seconds`) when low coverage or entity ambiguity is detected.

### Phase 5: Scoring Alignment & Final Report Fact-Checking
- `backend/app/services/pipeline/scoring.py` & `triage.py`: Weight verified/corroborated claims distinctly from self-reported/inferred claims while keeping missing data non-negative.
- `backend/app/services/pipeline/fact_checker.py` *(new)* & `report_content.py` & `reports.py`: Add final report fact-checking pass validating every claim, metric, citation, and epistemic tag before persisting `Report` JSON/Markdown/PDF.
- `backend/tests/test_golden_dataset.py`: Expand golden dataset assertions for optional inputs, epistemic labels, contradictions, and fact-checking.

### Phase 6: Frontend VE 2.0 UI & End-to-End Hardening
- `frontend/src/components/CompanyReport.tsx`, `CompanyIntelligencePage.tsx`, `ResearchProgressPage.tsx`, `ProvidersAdminPage.tsx`: Display entity resolution summary, research plan, 8-agent progress, epistemic claim badges, contradictions, self-healing attempts, and fact-check verification status; optionally upgrade live progress to authenticated `fetch` SSE streaming with polling fallback.
- `backend/app/core/security.py` & `backend/app/services/orchestrator/events.py`: Consolidate duplicated Redis circuit-breaker helper into one shared utility.
- `backend/app/main.py`: Replace unconditional `Base.metadata.create_all()` in non-test lifespan with Alembic migration verification.
- `README.md`, `ARCHITECTURE.md`, `API.md`, `DATABASE.md`, `OPERATIONS.md`: Synchronize all VE 2.0 documentation.
