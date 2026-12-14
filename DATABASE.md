# Database Schema & Migrations (Neon PostgreSQL Exclusive)

Primary and sole persistent application database: **Neon PostgreSQL** (`postgresql+psycopg://`, SSL required). SQLite, local PostgreSQL containers, and local database files are prohibited.

## Connection Architecture

- **`DATABASE_URL` (Neon Pooled `-pooler` endpoint):** Used by FastAPI (`QueuePool`, bounded `DB_POOL_SIZE`/`DB_MAX_OVERFLOW`, `pool_pre_ping=True`, `pool_recycle=300`) and Celery workers (`worker_process_init` disposes inherited parent pools across forks).
- **`DIRECT_DATABASE_URL` (Neon Direct endpoint):** Used by Alembic migrations (`NullPool`) and schema management.
- **Cold-Start & Transient Resilience:** `run_with_db_retry()` performs bounded exponential-backoff retries (`DB_CONNECT_MAX_RETRIES`, `DB_CONNECT_RETRY_BACKOFF_SECONDS`) on Neon compute wake-up / transient socket resets without ever falling back to a local database.
- **Readiness Diagnostics:** `GET /api/v1/health/ready` and `GET /api/v1/health/admin` expose credential-free `database_details` (`ok`, `pool_mode`, `pooled_configured`, `direct_configured`, `ssl_enabled`, `latency_ms`, `attempts`, `pool`).

## Key Tables (27)

- `users`, `access_tokens`: RBAC roles and SHA-256 hashed PATs with expiry, revocation, and `last_used_at`.
- `companies`, `leads`: Normalized company records (deduplicated by domain or `normalized_name + country`) and lead intake records with unique `idempotency_key`.
- `research_jobs`, `agent_runs`: Job lifecycle (`QUEUED`, `DISPATCHED`, `RUNNING`, `RETRYING`, `PARTIAL`, `COMPLETED`, `FAILED`, `CANCELLED`), `execution_id` per attempt, and per-agent outputs/latencies/models.
- `entity_candidates`, `research_plans`: Ranked entity resolution candidates (`RESOLVED`/`AMBIGUOUS`/`UNRESOLVED`, PSL domain, fuzzy supporting score, unmerged parent/subsidiary/unrelated flags) and priority-ordered research plans with shared budget allocations and LLM query refinements.
- `evidence`: Immutable, job-versioned evidence items with source URL, retrieved timestamp, verification status (`VERIFIED`, `PARTIALLY_VERIFIED`, `UNVERIFIED`, `CONFLICTING`, `OUTDATED`), confidence, and content hash.
- `registry_records`, `officers`: Corporate registry matches with `COVERED`/`NOT_COVERED` status and officer appointments.
- `website_snapshots`, `social_profiles`: Crawled website metadata/authenticity flags and discovered social profiles.
- `conflicts`, `risk_flags`: Cross-verifier discrepancies and evidence-linked risk indicators.
- `scorecards`, `score_factors`, `triage_decisions`, `review_actions`: Deterministic 5-dimension scorecards, factor contributions, rule-fired triage decisions, overrides, and sales feedback.
- `reports`, `outbox_events`: Generated report records and transactional outbox for Celery & CRM delivery.
- `provider_usage_logs`, `quota_reservations`, `provider_health`, `source_fetches`: Quota accounting, health probes, and TTL response cache.
- `audit_logs`, `webhook_replays`: Compliance audit trail and HMAC replay nonce protection.

## Migrations & Retention

- `f7f911314296_initial_schema.py`: Initial 25-table PostgreSQL JSONB/UUID schema.
- `a2c4e8f19b03_neon_indexes_and_retention.py`: Composite performance indexes for company/lead/job pagination, outbox polling, provider quota aggregation, triage queue sorting, evidence retrieval, and retention cleanup.
- `b4d7e2a18c09_entity_resolution_and_research_plans.py`: Adds `entity_candidates` and `research_plans` tables with job/domain/candidate/jurisdiction indexes for Phase 4.
- `ve.cleanup_retention`: Enforces `RAW_FETCH_RETENTION_DAYS` (`source_fetches`, `webhook_replays`, expired/revoked `access_tokens`) and `RESEARCH_HISTORY_RETENTION_DAYS` (aged terminal `research_jobs` and cascading `evidence`/`reports`).

```bash
cd backend
alembic upgrade head
```

## Isolated Neon Testing

Integration tests require an isolated Neon test project or test branch configured via `TEST_DATABASE_URL` and `TEST_DIRECT_DATABASE_URL`. Destructive fixtures refuse to run if `TEST_DATABASE_URL` points to `DATABASE_URL` or when `APP_ENV=production`.
