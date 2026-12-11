# Database Schema & Migrations

Primary database: PostgreSQL / Neon (with SQLite compatibility via `PortableJSON` for local testing).

## Key Tables

- `users`, `access_tokens`: RBAC roles and SHA-256 hashed PATs with expiry, revocation, and `last_used_at`.
- `companies`, `leads`: Normalized company records (deduplicated by domain or `normalized_name + country`) and lead intake records with unique `idempotency_key`.
- `research_jobs`, `agent_runs`: Job lifecycle (`QUEUED`, `RUNNING`, `PARTIAL`, `COMPLETED`, `FAILED`, `CANCELLED`), `execution_id` per attempt, and per-agent outputs/latencies/models.
- `evidence`: Immutable, job-versioned evidence items with source URL, retrieved timestamp, verification status (`VERIFIED`, `PARTIALLY_VERIFIED`, `UNVERIFIED`, `CONFLICTING`, `OUTDATED`), confidence, and content hash.
- `registry_records`, `officers`: Corporate registry matches with `COVERED`/`NOT_COVERED` status and officer appointments.
- `website_snapshots`, `social_profiles`: Crawled website metadata/authenticity flags and discovered social profiles.
- `conflicts`, `risk_flags`: Cross-verifier discrepancies and evidence-linked risk indicators.
- `scorecards`, `score_factors`, `triage_decisions`, `review_actions`: Deterministic 5-dimension scorecards, factor contributions, rule-fired triage decisions, overrides, and sales feedback.
- `reports`, `outbox_events`: Generated report records and transactional outbox for Celery & CRM delivery.
- `provider_usage_logs`, `quota_reservations`, `provider_health`, `source_fetches`: Quota accounting, health probes, and TTL response cache.
- `audit_logs`, `webhook_replays`: Compliance audit trail and HMAC replay nonce protection.

## Migrations

```bash
cd backend
alembic upgrade head
```
