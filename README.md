# VE – AI-Powered Free Lead Research & Company Verification System

Production-oriented automated company research, verification, deterministic scoring, and human-in-the-loop triage platform for Virtual Employee.

> **Disclaimer:** This platform is a sales research and decision-support tool, not a legal, credit, or KYC decision system. Automated reports use cautious language ("risk indicators", "unverified", "insufficient evidence") and classify missing/uncovered data as `UNKNOWN` / `NOT_COVERED`.

## Overview

When a lead arrives via the UI, CSV import, HMAC-authenticated webhook, or authorized CRM integration, the system:
1. Normalizes and deduplicates the lead and company record.
2. Creates an idempotent `ResearchJob` and publishes a `RESEARCH_JOB_CREATED` transactional outbox event.
3. Dispatches the job via Redis/Celery into a LangGraph workflow running all six specialized agents (`A1`–`A6`), Curator/Enricher, Cross-Verifier, deterministic Python Scoring (5 separate 0–100 dimensions), Triage rules (`Low/Proceed`, `Medium/Review`, `High/Escalate`), and report generation (`JSON`, `Markdown`, `PDF`).

## Prerequisites

- Python 3.12+
- Node.js 22+ & npm
- **Neon PostgreSQL** (sole persistent application database; both pooled `DATABASE_URL` and direct `DIRECT_DATABASE_URL` required)
- Redis 7+ (transient caching, rate limiting, Celery broker/backend, and SSE Pub/Sub)

## Quick Start (Local)

```bash
cp backend/.env.example backend/.env     # Configure Neon DATABASE_URL, DIRECT_DATABASE_URL, keys/secrets; never commit
cp frontend/.env.example frontend/.env  # Configure frontend API base; never commit

# Option A: Start Redis via Docker Compose (Neon PostgreSQL is cloud-hosted)
docker compose up -d redis

# Backend
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload

# Celery Worker (when CELERY_TASK_ALWAYS_EAGER=false)
celery -A app.workers.celery_app worker -l info -c 2

# Frontend
cd ../frontend
npm install
npm run dev
```

To enable demo username/password login locally, set `DEMO_MODE=true` and `DEMO_ADMIN_USERNAME=admin`, then generate an Argon2id hash for `DEMO_ADMIN_PASSWORD_HASH`:
```bash
cd backend
python -m app.core.bootstrap --hash-password
```
Or bootstrap a local admin PAT directly by setting `BOOTSTRAP_ADMIN_TOKEN=<your-token>` in `backend/.env` before starting FastAPI.

## Free-First Provider Strategy

| Capability | Primary | Free Fallback |
|---|---|---|
| Search | Tavily (when key set & `TAVILY_MONTHLY_LIMIT != 0`) | DuckDuckGo HTML (explicit opt-in; disabled by default) |
| Crawling | Firecrawl (when key set & `FIRECRAWL_MONTHLY_LIMIT != 0`) | `httpx` + `trafilatura` + `robots.txt` + SSRF guard |
| LLM | Groq (configured `GROQ_PRIMARY_MODEL` only) | Limited deterministic analysis; no LLM fallback |
| Legal Registry | Companies House (GB), SEC EDGAR (US), GLEIF (Global) | Explicit `NOT_COVERED` status + public search |
| Domain | RDAP + DNS + TLS inspection | Cached `SourceFetch` records |

**Quota Policy:** `TAVILY_MONTHLY_LIMIT=0` and `FIRECRAWL_MONTHLY_LIMIT=0` mean **DISABLED** (zero requests permitted). Set a positive integer for a strict monthly cap, or `-1` for unlimited.

## Production Deployment Procedure

1. **Provision isolated Neon database & Redis:**
   - Provision a dedicated Neon PostgreSQL database/branch and configure both the pooled `DATABASE_URL` (`-pooler` endpoint) and direct `DIRECT_DATABASE_URL` (unpooled endpoint for Alembic). Do **not** run `alembic upgrade head` against a database carrying an unrelated `alembic_version`.
   - Ensure Redis 7+ is reachable via `REDIS_URL`, `CELERY_BROKER_URL`, and `CELERY_RESULT_BACKEND` (used only for transient caching, messaging, and Celery coordination).
2. **Configure `backend/.env` and `frontend/.env`:**
   - Set `APP_ENV=production`, `DEBUG=false`, `CELERY_TASK_ALWAYS_EAGER=false`.
   - Replace `WEBHOOK_HMAC_SECRET` with a strong random secret and set `BOOTSTRAP_ADMIN_TOKEN` (or provision tokens via `app.core.bootstrap.create_cli_user_token`).
   - Set `CORS_ALLOWED_ORIGINS` to your production frontend origin(s) and `VITE_API_BASE` in `frontend/.env`.
   - Keep `TAVILY_MONTHLY_LIMIT=0` and `FIRECRAWL_MONTHLY_LIMIT=0` unless paid/free-tier quotas are intentionally enabled.
3. **Run migrations & start services:**
   ```bash
   cd backend
   alembic upgrade head
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   # Separate terminal / process (on Windows add --pool=solo):
   celery -A app.workers.celery_app worker -l info -c 2

   cd ../frontend
   npm ci
   npm run build   # Serve frontend/dist behind Nginx/CDN proxying /api -> backend:8000
   ```
   > Note: `docker-compose.yml` runs Redis, API, Worker, and Frontend against your configured Neon PostgreSQL `DATABASE_URL` / `DIRECT_DATABASE_URL` in `backend/.env` (no local PostgreSQL container is provisioned).

### Deploying Backend on Render & Frontend on Vercel

1. **Backend on Render (uses root `render.yaml`):**
   - Connect the repository on Render via **New -> Blueprint** (provisions `ve-lead-research-api`, `ve-lead-research-worker`, and `ve-lead-research-redis`).
   - Supply your Neon pooled `DATABASE_URL` and unpooled `DIRECT_DATABASE_URL`, `GROQ_API_KEY` (plus optional `TAVILY_API_KEY` / `FIRECRAWL_API_KEY` and limits), `BOOTSTRAP_ADMIN_TOKEN`, and `CORS_ALLOWED_ORIGINS` (your Vercel origin, e.g. `https://your-app.vercel.app`, and optionally a `CORS_ORIGIN_REGEX` limited to your own project, e.g. `^https://your-app-[a-z0-9-]+-your-team\.vercel\.app$`; never allow all of `*.vercel.app`).
   - Health check path is `/api/v1/health/ready`, and startup automatically runs `alembic upgrade head`.
   - If deploying only the web service on Render Free tier without a separate background worker, set `CELERY_TASK_ALWAYS_EAGER=true`.
   - Demo sign-in is off in production. No default password is ever seeded there: sign in with `BOOTSTRAP_ADMIN_TOKEN`, or set `DEMO_ADMIN_PASSWORD_HASH` (generate it from `backend/` with `python -m app.core.bootstrap --hash-password`) to give the admin account a password. An existing admin account is not changed automatically; if it was created with the old default password, rotate it and revoke its tokens.

2. **Frontend on Vercel (uses `frontend/vercel.json`):**
   - Create a Vercel project with **Root Directory** set to `frontend` (Framework Preset: `Vite`, Build Command: `npm run build`, Output Directory: `dist`).
   - Set `VITE_API_BASE=https://<your-render-api-service>.onrender.com/api/v1`, then redeploy. The frontend reads demo availability from the backend `/api/v1/auth/config` endpoint and enables one-click demo login whenever `DEMO_MODE=true`.
   - `frontend/vercel.json` includes SPA fallback rewrites so client routes (`/leads`, `/companies/:id`, `/progress/:id`, etc.) work on direct refresh.

## Dev vs Production Environment Separation (Neon & Git)

1. **Database Isolation (Neon Branches):**
   - Keep separate Neon branches for **production** (`production`) and **local development** (`Dev`, with Auto-delete set to **Never**).
   - In Neon, `-pooler` (`DATABASE_URL`) and non-`-pooler` (`DIRECT_DATABASE_URL`) are **not** Dev vs Prod — both must belong to the **same** Neon branch for each environment:
     - **Local (`backend/.env`):** set both `DATABASE_URL` and `DIRECT_DATABASE_URL` to the `Dev` branch endpoint, keep `APP_ENV=development`, and set `PRODUCTION_DATABASE_HOST=<prod-endpoint-prefix>` (e.g. `ep-crimson-dawn-bd35xj78`) so local dev refuses to boot against the production database.
     - **Render (Production):** set both `DATABASE_URL` and `DIRECT_DATABASE_URL` in Render's Environment settings to the `production` branch endpoint with `APP_ENV=production`.
2. **Code Isolation (Git Branches):**
   - Keep `main` as your production/deployable branch (Render & Vercel deploy from `main`).
   - Develop and test new changes on a `dev` or feature branch (e.g. `git checkout -b dev`), then merge or open a PR into `main` when ready to deploy.

## Running Tests

```bash
# Backend unit, integration, API, MCP, security & 30-company golden dataset
cd backend
pytest -v

# Frontend tests & production build
cd ../frontend
npm test
npm run build
```

## Documentation Index

- [ARCHITECTURE.md](ARCHITECTURE.md) — Pipeline, agents, LLM manager, guardrails, and MCP server
- [API.md](API.md) — `/api/v1` endpoints, auth, webhooks, SSE, and MCP tools
- [DATABASE.md](DATABASE.md) — Schema entities, migrations, and evidence immutability
- [OPERATIONS.md](OPERATIONS.md) — Deployment, retention, troubleshooting runbook, and security notes
