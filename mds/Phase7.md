Implement Phase 7: Evidence Collector, Curator, Enricher and Claim Verification Engine.
Follow all PROJECT MASTER INSTRUCTIONS.
Extend the existing evidence models and curator rather than creating a competing evidence system.
Implement:
A collector that aggregates evidence from all research agents.
URL normalization and content-hash deduplication.
Near-duplicate and syndicated-source detection.
Claim-specific source authority ranking.
Entity relevance validation.
Publication-date and retrieval-date handling.
Full-page enrichment for permitted relevant sources.
Claim extraction into typed Pydantic models.
Claim-to-evidence relationships persisted in Neon.
Cross-source consistency checking.
Deterministic validation of registration numbers, dates, domains and numerical fields.
Semantic evidence-support checking for textual claims.
Contradiction detection and targeted follow-up research tasks.
Verification statuses:
VERIFIED
CORROBORATED
SELF_REPORTED
INFERRED
CONFLICTING
UNVERIFIED
NOT_AVAILABLE
A valid URL alone does not prove that a claim is supported.
An LLM agreement is not independent verification.
Multiple copied articles must not count as multiple independent sources.
A company website may establish what the company claims, but does not independently prove all those claims.
Add database migrations for claims and claim-evidence relationships where needed.
Extend existing evidence APIs and reports without breaking current clients.
Use PostgreSQL full-text search initially. Add pgvector only if benchmark results demonstrate a meaningful retrieval improvement.
Protect all AI prompts against untrusted webpage instructions.
Add tests for irrelevant sources, invented citations, duplicate articles, conflicting dates, stale information and unsupported claims.