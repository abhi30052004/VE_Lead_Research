# VE – AI-Powered Free Lead Research & Company Verification System
## Final Production Deployment-Readiness Audit

**Audit Date:** 2026-12-11
**Deployment Verdict:** **NO-GO FOR IMMEDIATE LIVE DEPLOYMENT (4 Deployment Configuration Blockers); APPLICATION CODE & TESTS ARE VERIFIED READY**

---

### 1. Deployment-Readiness Audit Checklist (1–15)
1. **Git status & diff:** Untracked greenfield repository ready for initial commit (`git diff --check` clean, exit 0).
2. **`.env` ignore rules:** Verified via `git check-ignore -v backend/.env frontend/.env` (both ignored by `backend/.gitignore`, `frontend/.gitignore`, and root `.gitignore`).
3. **Credential hygiene:** Repo-wide secret scan across non-ignored files found zero live credentials (`test_unit_core.py` and `test_integration_workflow.py` contain mock strings only).
4. **`.env.example` files:** Verified `backend/.env.example` and `frontend/.env.example` contain placeholders/defaults only.
5. **Neon PostgreSQL verification:** Isolated the legacy `neondb` database (preserving its 37 existing tables) by creating a dedicated Neon database `ve_lead_research` on the same project and pointing `backend/.env` `DATABASE_URL` to it. `alembic upgrade head` (`-> f7f911314296, initial schema`), `create_app()` startup, `GET /api/v1/health/ready` (`database: True`), and live `POST /api/v1/auth/login` → `GET /api/v1/auth/me` → `POST /api/v1/auth/logout` (`401` afterwards) all succeeded against Neon `ve_lead_research`.
6. **Production Redis configuration:** `backend/.env` points to `redis://localhost:6379/0`; Redis is not running continuously as a host service on Windows (must point to production Redis / Docker Redis).
7. **Groq model configuration:** Verified live against `/openai/v1/models` (`openai/gpt-oss-120b` primary, `openai/gpt-oss-20b` secondary) with live structured JSON inference (`200`).
8. **Celery worker configuration:** `celery_app.conf` confirmed `broker=redis://...`, `task_always_eager=False`, tasks `['ve.cleanup_retention', 've.dispatch_outbox', 've.run_research_job']`.
9. **FastAPI startup & liveness:** `create_app()` + `GET /api/v1/health/live` returned `200` (`{'status': 'alive'}`).
10. **Frontend production API config:** `frontend/.env` sets `VITE_API_BASE=/api/v1` (expects same-origin `/api` reverse proxy in production, or explicit API origin URL + matching CORS).
11. **CORS & Auth settings:** **BLOCKER:** `backend/.env` still has `CORS_ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173`, `WEBHOOK_HMAC_SECRET` set to placeholder `change-me-...`, and `BOOTSTRAP_ADMIN_TOKEN` empty.
12. **Alembic migrations:** Initial revision `f7f911314296` verified on clean PostgreSQL 19 (`upgrade head` → `downgrade base` → `upgrade head`) and `alembic check` (`No new upgrade operations detected.`).
13. **Docker Compose & Docs:** `docker-compose.yml` sets `env_file: ./backend/.env` and local Postgres/Redis healthchecks. Note: `docker-compose.yml` overrides `DATABASE_URL` to local `postgres:5432` and `frontend/Dockerfile` runs `vite dev` rather than static `dist/` serving.
14. **Development-only settings check:** **BLOCKER:** `backend/.env` currently has `APP_ENV=development` (must be `production`), `DEBUG=False`, `CELERY_TASK_ALWAYS_EAGER=False`.
15. **Regression tests & build (after final edits):**
    - Backend `pytest -v`: **46 passed, 0 failed** (`73.11s`) — includes `test_demo_username_password_login_logout_and_brute_force` (Argon2id demo login, admin role, Dashboard access, PAT compatibility, logout revocation, and brute-force `429` lockout).
    - Frontend `npm test`: **4 passed, 0 failed** (`2.39s`) — includes Virtual Employee Login UI, one-click `"Login as Demo Admin"` button, `"Fill Only"` button (no auto-submit), show/hide password toggle, Dashboard redirect, and Logout.
    - Frontend `npm run build`: **succeeded** (`3.94s`, `dist/assets/index-DyV4heox.js 378.43 kB`)
    - Live Neon Demo Auth check (`TestClient(create_app())` against `ve_lead_research`): `GET /api/v1/auth/config` (`200`, `demo_mode: True, demo_username: 'demo_admin'`), `POST /api/v1/auth/login` (`200`, `role: 'admin'`), `GET /api/v1/auth/me` (`200`), `POST /api/v1/auth/logout` (`200`, `me_after_logout: 401`).

---

### 2. Production Deployment Procedure
1. Provision a **fresh Neon database/branch** (or dedicated PostgreSQL 16+ database) and a managed/Docker **Redis 7+** instance.
2. Update `backend/.env` for production:
   - `APP_ENV=production`, `DEBUG=false`, `CELERY_TASK_ALWAYS_EAGER=false`
   - `DATABASE_URL=<fresh-neon-or-postgres-url>`
   - `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND=<production-redis-urls>`
   - `WEBHOOK_HMAC_SECRET=<strong-random-32+-byte-secret>`
   - `BOOTSTRAP_ADMIN_TOKEN=<initial-admin-pat>` (remove or rotate after initial setup)
   - `CORS_ALLOWED_ORIGINS=https://<your-production-frontend-domain>`
3. Apply migrations & start backend + worker:
   ```bash
   cd backend
   alembic upgrade head
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   celery -A app.workers.celery_app worker -l info -c 2
   ```
4. Build & serve frontend static bundle (`frontend/dist`) via Nginx/CDN proxying `/api` (including SSE `/api/v1/research/*/events` with buffering disabled) to `backend:8000`, or set `VITE_API_BASE=https://<api-domain>/api/v1` before `npm run build`.
5. Smoke-check deployed `/api/v1/health/ready` (`database: true, redis: true`).
