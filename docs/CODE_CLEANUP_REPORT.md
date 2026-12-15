# Code cleanup report

Last updated: 2026-12-15. Analysed commit: `b75f722`. **Status: Group A, B1 and C1 are done (batch 6). C2 was withdrawn. B2 to B4, C3 and C4 are still waiting for a decision.**

Tools: Ruff (unused imports and arguments), Vulture, deptry, Knip and the TypeScript unused checks, run from outside the project so no dependency was added. Each candidate was then searched for by name across backend, frontend, tests, migrations, deploy files and the main docs. FastAPI routes, Celery tasks, Pydantic fields, SQLAlchemy columns and LangGraph state that Vulture reported are in use and are not listed.

## Group A: REMOVED, no behaviour change

| # | Item | Where | Evidence |
|---|---|---|---|
| A1 | Unused imports | `app`, `scripts`, `tests` | Ruff F401; 40 fixed in the trial, including those orphaned by the other removals |
| A2 | `verify_groq_catalogue` | `services/llm.py` | No callers |
| A3 | `_query_companies_house`, `_query_sec_edgar`, `_query_gleif` | `providers/registry.py` | No callers; the adapters are called directly |
| A4 | `ROLES`, `_LEGAL_SUFFIXES`, `VALID_ROLES` | `source_roles.py`, `normalization.py`, `core/security.py` | Never read. Role checks do not use `VALID_ROLES` |
| A5 | `completed_tasks`, `scorecard_draft`, `triage_draft` (state keys) | `budget_manager.py`, `graph.py` | Never read or written. The local variable `triage_draft` in finalisation stays |
| A6 | `ApiResponse`, `ApiError`, `EvidenceOut`, `ConflictOut`, `ScoreFactorOut`, `ScorecardOut`, `TriageOut`, `AgentRunOut`, `ResearchJobDetail` | `schemas/common.py`, `schemas/research.py` | No route uses them. The frontend types with similar names are separate |
| A7 | `max_crawl_depth` setting | `core/config.py`, `.env.example` | Never read. An existing `.env` line is ignored safely |
| A8 | Provider admin API methods and their types, `triggerOutboxRecover`, `review-queue` cache refresh | `frontend/src/lib/api.ts`, `LeadsPage.tsx` | Left over from pages deleted in `d15b5db`. Backend routes stay |
| A9 | `dates_by_type`; unused `user_agent` and `timeout` arguments | `fact_checker.py`, `a7_financial.py` | Assigned or passed, never read |

**Trial:** A1 to A7 were applied in a throwaway copy: 28 files, 231 lines removed and 10 added. Backend tests: 297 passed, 27 skipped, the same as without the removals. The API, worker and MCP modules import, and the route count is unchanged (48).

**Applied in batch 6:** A1 to A9, including the `.env.example` line. Results are in `IMPLEMENTATION_PROGRESS.md`.

## Group B: REMOVE, needs a decision

| # | Item | Impact |
|---|---|---|
| B1 | Ollama and SearXNG runtime code, settings, `render.yaml` keys and diagnostics | **Removed in batch 6.** Tests now check that old settings cannot bring them back. The two names remain only in filters for older stored rows (`report_content.py`, `source_roles.py`). `LLM_PROVIDER=ollama` now stops startup; other leftover keys are ignored |
| B2 | `verify_claim_with_llm` with its prompt and output class | Never called. Its prompt helper is used only by an injection-safety test, which would go too. Keep it if LLM claim checking is still planned |
| B3 | `run_singleflight` | Used only by a test |
| B4 | `frontend/src/assets/ve-noida-headquarters.jpg` (89 KB) | Not referenced. User-supplied file |

## Group C: MERGE or MODIFY

| # | Item | Recommendation |
|---|---|---|
| C1 | Two lists of non-official websites (`a1_website.py`, `entity_resolver.py`) | **Fixed in batch 6.** A1 accepted Trustpilot, BBB, G2, Capterra, Clutch and GoodFirms pages as a company's official website. Social and review hosts are now one shared list. Registries and data brokers are refused only as search guesses, because a lead may supply its own gov.uk site |
| C2 | Website names passed to the registry lookup as `candidate_names` | **Withdrawn: this is not a bug.** They are ignored on purpose. A comment added in `c9d7037` says self-reported website names cannot replace the submitted identity for a registry match. No code changed |
| C3 | `pytest` and `pytest-asyncio` in `requirements.txt` | Move to `requirements-dev.txt`; production images currently install them |
| C4 | Email check duplicated in `schemas/leads.py`; Redis client logic duplicated in `security.py` and `events.py` | Merge later; low value, some risk |

## Group D: KEEP

| Item | Reason |
|---|---|
| `getReviewQueue`, `reviewTriage`, `getJobConflicts` and their backend routes | The owner confirmed the page stays removed. The backend is kept; the frontend methods are now unused and can go in a later cleanup |
| `create_cli_user_token` | README tells operators to use it |
| `scoring_triage` and `report_generation` graph nodes | They only report progress, but the workflow tests and progress stages rely on them |
| `PortableJSON` | Used by the first migration |
| `groq_secondary_model`, `debug` | Appear in status output or existing env files |
| `live-audit.mjs`, `check_worker_runtime.py`, `diagnose_providers.py` | Run by hand |
| `uvicorn`, `psycopg`, `python-multipart` | Used at run time without a direct import |
| Migrations, `mds/`, older root and `docs/` files | History or user documents |

## Questions for the owner

1. **Human review page.** Commit `d15b5db` deleted the review queue page, so no one can confirm or override a triage decision in the UI. The API still works. `improvement.md` lists human review as something to preserve. **Answered 2026-12-15: the removal was intended.**
2. **Data retention.** The `ve.cleanup_retention` task exists, but nothing in the repository schedules it. Unless it is run elsewhere, cached pages (30 days) and finished research (365 days) are never deleted. Scheduling it would permanently delete research older than a year, so it needs an explicit decision.
