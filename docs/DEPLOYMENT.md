# Deployment, Monitoring & Operations Guide

## 1. Architecture & Persistence Policy

- **Sole Persistent Store:** **Neon PostgreSQL** (`DATABASE_URL` pooled for API/worker, `DIRECT_DATABASE_URL` unpooled for Alembic migrations). No local PostgreSQL container or SQLite database is provisioned.
- **Transient Message Broker & Cache:** **Redis 7** (or Valkey) is used solely for Celery task coordination, rate limiting, transient response caching, and SSE Pub/Sub (`--save "" --appendonly no`).
- **Network Isolation:** `docker-compose.yml` separates `backend_net` (`redis`, `api`, `worker`) from `frontend_net` (`api`, `frontend`).

---

## 2. Docker Compose Deployment (Local / Self-Hosted with Neon)

1. Copy environment templates and configure secrets (never commit `.env`):
   ```bash
   cp backend/.env.example backend/.env
   cp frontend/.env.example frontend/.env
   ```
2. Set required values in `backend/.env`:
   - `DATABASE_URL` (Neon `-pooler` URL with `?sslmode=require`)
   - `DIRECT_DATABASE_URL` (Neon direct URL with `?sslmode=require`)
   - `APP_ENV=production`, `DEBUG=false`
   - `ADMIN_USERNAME` and `ADMIN_PASSWORD_HASH` (generate via `python -m app.core.bootstrap --hash-password`)
   - `WEBHOOK_HMAC_SECRET` (strong random 32+ byte secret)
   - `BOOTSTRAP_ADMIN_TOKEN` (initial admin PAT)
   - `CORS_ALLOWED_ORIGINS=https://your-frontend-domain`
   - Optional `REDIS_PASSWORD` (if set, update `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` to `redis://:<password>@redis:6379/0` etc.)
3. Start core services:
   ```bash
   docker compose up -d --build
   ```
4. Configure Groq as the only LLM. Keep `ENABLE_DUCKDUCKGO_FALLBACK=false`. Old `OLLAMA_*` and `SEARXNG_*` variables are ignored and can be deleted; `LLM_PROVIDER=ollama` now stops startup. Restart API and worker after configuration changes.

---

## 3. Cloud Deployment (Render + Vercel)

- **Backend (Render Blueprint via `render.yaml`):** provisions `ve-lead-research-api`, `ve-lead-research-worker`, and `ve-lead-research-redis`. Configure `DATABASE_URL`, `DIRECT_DATABASE_URL`, `BOOTSTRAP_ADMIN_TOKEN`, `CORS_ALLOWED_ORIGINS`, and `GROQ_API_KEY`.
- **Frontend (Vercel via `frontend/vercel.json`):** set Root Directory to `frontend` and `VITE_API_BASE=https://<api-domain>/api/v1`.
- **HTTPS Guidance:** Always terminate TLS at Render/Vercel/Nginx reverse proxy; enable `sslmode=require` for Neon and `rediss://` for managed TLS Redis.

---

## 4. Database Migrations & Rollback

- **Apply migrations:**
  ```bash
  cd backend
  alembic upgrade head
  ```
- **Rollback last migration:**
  ```bash
  cd backend
  alembic downgrade -1
  ```
- **Verify current head:** `alembic current` (expected head: `c5e8f1a29d10` — claims & claim-evidence relationships).

---

## 5. Monitoring, Retention & Failure Recovery

- **Health & Queue Endpoints:**
  - `GET /api/v1/health/live` — liveness probe
  - `GET /api/v1/health/ready` — Neon DB, Redis, Celery worker, and outbox readiness
  - `GET /api/v1/health/queue` — outbox backlog & worker status
  - `GET /api/v1/health/db-usage` — Neon table row counts & retention configuration
  - `GET /api/v1/providers` & `GET /api/v1/providers/usage` — provider health, quota consumption, and `$0.00` paid expenditure verification
- **Retention Cleanup:** Run `ve.cleanup_retention` via Celery Beat or scheduled cron to enforce `RAW_FETCH_RETENTION_DAYS` and `RESEARCH_HISTORY_RETENTION_DAYS`.
- **Failure Recovery:**
  - Pending/failed `RESEARCH_JOB_CREATED` outbox events are automatically retried by `ve.dispatch_outbox` or recovered manually via `POST /api/v1/providers/outbox/recover` (admin).
  - Interrupted `RUNNING` jobs recover cleanly with a fresh `execution_id` on `POST /api/v1/research/{job_id}/retry`.

---

## 6. Automatic Lead Intake & Optional CRM Integration

Every valid new lead from **Manual UI (`POST /api/v1/leads`)**, **CSV Upload (`POST /api/v1/leads/import`)**, **REST API**, or **Signed Webhook (`POST /api/v1/webhooks/leads`)** atomically persists the `Lead`, `Company`, `ResearchJob`, and `RESEARCH_JOB_CREATED` `OutboxEvent` in Neon.
- External CRM delivery (`CRM_DELIVERY` outbox event) is **disabled by default** (`CRM_AUTO_PUSH_LOW_RISK=false`) and does not require CRM credentials during development.

---

## 7. Deployment Smoke-Test Status & Limitations

- **Verified in this environment:**
  - `docker-compose.yml` validated (no PostgreSQL container; Redis, API, Worker, Frontend, healthchecks, restart policies, network isolation).
  - FastAPI app startup, `/api/v1/health/*` routes (including `/db-usage`), Alembic migration chain (`f7f911314296` -> `a2c4e8f19b03` -> `b4d7e2a18c09` -> `c5e8f1a29d10`), backend `pytest` suite, and frontend `npm test` + `npm run build` all verified.
- **Limitations in current workspace:**
  - Live `docker compose up` container build/runtime and live Neon `alembic upgrade head` require Docker daemon + live Neon credentials in `backend/.env` (not executed in sandboxed test environment).
