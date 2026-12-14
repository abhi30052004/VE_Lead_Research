Implement Phase 13: Deployment, Monitoring and Automatic Lead Intake.
Follow all PROJECT MASTER INSTRUCTIONS.
Prepare the existing application for reliable deployment using Docker Compose.
Services:
React frontend.
FastAPI backend.
Celery worker.
Redis or Valkey transient message broker.
Optional Ollama service.
Optional SearXNG service.
Do not include a PostgreSQL container or persistent local application database.
All persistent application state must use Neon PostgreSQL.
Configure:
Environment-based secrets.
Container health checks.
Service restart policies.
Bounded worker concurrency.
Database migration command.
Network isolation.
Redis authentication where applicable.
Production authentication and RBAC.
HTTPS deployment guidance.
Restricted CORS.
Structured logs and secret redaction.
Provider health monitoring.
Database usage monitoring.
Cache and evidence retention policies.
Preserve automatic lead intake through:
Existing manual lead form.
CSV upload.
REST API.
Signed webhook.
Authorized CRM integration.
Every valid new lead must create an idempotent research job automatically.
Persist lead intake and job state atomically in Neon.
Recover pending jobs through the existing transactional outbox.
CRM integration must remain optional and must not require confidential CRM credentials during development.
Do not automatically send research data to an external CRM unless explicitly configured and authorized.
Create deployment documentation covering local services with Neon cloud storage, optional cloud deployment, failure recovery, database migrations, configuration and rollback.
Run deployment smoke tests where infrastructure is available.
Report actual deployment status and remaining limitations.
has context menu