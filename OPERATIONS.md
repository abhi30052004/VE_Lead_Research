# Operations & Troubleshooting Runbook

## Deployment

1. Copy `backend/.env.example` to `backend/.env` (and `frontend/.env.example` to `frontend/.env`) and populate Neon `DATABASE_URL` (pooled), `DIRECT_DATABASE_URL` (direct), `REDIS_URL`, `WEBHOOK_HMAC_SECRET`, `CORS_ALLOWED_ORIGINS`, and optional provider keys (`GROQ_API_KEY`, `TAVILY_API_KEY`, `FIRECRAWL_API_KEY`, `COMPANIES_HOUSE_API_KEY`).
2. Keep `TAVILY_MONTHLY_LIMIT=0` and `FIRECRAWL_MONTHLY_LIMIT=0` unless you intentionally enable free-tier quota budgets.
3. Run `docker compose up -d` or start `uvicorn app.main:app` + `celery -A app.workers.celery_app worker -l info -c 2` after `alembic upgrade head` (which uses `DIRECT_DATABASE_URL`).
4. Schedule `ve.cleanup_retention` periodically via Celery Beat or cron to enforce `RAW_FETCH_RETENTION_DAYS` and `RESEARCH_HISTORY_RETENTION_DAYS`.

## Troubleshooting

| Symptom | Check / Resolution |
|---|---|
| Job stuck in `QUEUED` | Check `outbox_events` table for `PENDING`/`FAILED`, verify Redis connectivity, and confirm Celery worker is running. On the Windows development PC, run `backend/scripts/start-local-queue.ps1`. |
| Retry fails or repeats stale state | Verify `ResearchJob.execution_id` incremented on `/retry` (`thread_id = job_id:execution_id`). |
| Paid API not being called | Check `TAVILY_MONTHLY_LIMIT` / `FIRECRAWL_MONTHLY_LIMIT`. `0` explicitly disables the provider. |
| LLM disabled / fallback active | Inspect `/api/v1/providers` (`llm` and `policy` blocks). Groq is the only active LLM; unavailable Groq returns limited deterministic Python analysis; `last_fallback_reason` explains why. |
| Webhook returns `401` or `409` | For `401`, verify the `X-VE-Signature` HMAC over the timestamp, a dot and the raw request body, and check timestamp tolerance. For `409`, check for a replayed delivery or duplicate explicit idempotency key. |
| SSRF rejection on website crawl | Target URL resolved to private/loopback/metadata IP or used a non-HTTP(S) scheme. |

## Security & Compliance Notes

- Never commit `.env` or tokens.
- Personal Access Tokens are stored solely as SHA-256 digests.
- Lead email, phone, and internal notes are stripped by `filter_private_lead_data` before any external LLM request.
- Logs redact secret patterns (`gsk_`, `tvly-`, `fc-`, `ve_pat_`, Bearer tokens) via `mask_secrets`.
- Use `DELETE /api/v1/companies/{id}` (admin) for DPDP/GDPR erasure requests.
