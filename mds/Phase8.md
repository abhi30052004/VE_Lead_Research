Implement Phase 8: Self-Healing LangGraph Research Orchestration.
Follow all PROJECT MASTER INSTRUCTIONS.
Refactor the existing services/orchestrator/graph.py while preserving job lifecycle, cancellation, retry, progress tracking, execution IDs and transactional outbox behavior.
Implement workflow nodes:
Privacy filter.
Entity resolver.
Research planner.
Parallel specialist research agents A1, A2, A3, A4, A7 and A8.
Collector.
Curator and enricher.
Claim verification.
Cross-verification.
Research quality gate.
Conditional targeted re-research.
A5 Risk and A6 Opportunity analysis.
Deterministic scoring and triage.
Report generation.
Final fact-checking.
Finalization and delivery.
Use LangGraph conditional edges and safe fan-out/fan-in synchronization.
Implement explicit state reducers for parallel results.
Do not share mutable SQLAlchemy sessions between concurrent agents.
Persist recoverable execution state in Neon.
The quality gate must evaluate:
Entity resolution confidence.
Required research categories.
Missing critical claims.
Evidence authority and freshness.
Unresolved material contradictions.
Remaining research time and provider quota.
When quality is insufficient:
Generate targeted follow-up tasks.
Search alternative permitted sources.
Reformulate unsuccessful queries.
Retry only relevant failed research stages.
Reuse existing valid evidence.
Stop after a maximum of two additional research rounds.
Enforce a global wall-clock deadline, shared request budget, cancellation and provider quotas.
When research cannot be completed, return a PARTIAL report with explicit missing information.
Never enter infinite loops.
Never automatically mark incomplete or ambiguous research as low-risk approved.
Preserve SSE progress events and prevent progress from moving backwards during additional research.
Add tests for fan-out/fan-in correctness, duplicate execution, worker restart, cancellation, provider failure, Neon disconnection, exhausted quotas and bounded loops.
Reference:
https://docs.langchain.com/oss/python/langgraph/overview
LangGraph overview - Docs by LangChain
Low-level orchestration framework and runtime for long-running, stateful agents
 