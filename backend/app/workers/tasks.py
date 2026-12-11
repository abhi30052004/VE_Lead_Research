from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import SourceFetch, WebhookReplay
from app.db.session import session_scope
from app.services.orchestrator.graph import execute_research_workflow
from app.services.orchestrator.outbox import dispatch_outbox_events
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="ve.run_research_job", bind=True, max_retries=2)
def run_research_job_task(self, job_id: str) -> str:  # type: ignore[no-untyped-def]
    """Celery task executing the LangGraph research workflow for a job."""
    try:
        return execute_research_workflow(job_id)
    except Exception as exc:
        logger.exception("Research task error for %s: %s", job_id, exc)
        eager = getattr(self.request, "called_directly", False) or get_settings().celery_task_always_eager
        retries_done = int(getattr(self.request, "retries", 0) or 0)
        if not eager and retries_done < self.max_retries:
            raise self.retry(exc=exc, countdown=5)

        # Mark job FAILED cleanly on terminal failure / retry exhaustion
        import uuid
        from sqlalchemy import select
        from app.db.models import ResearchJob
        from app.services.orchestrator.events import job_event_bus

        try:
            job_uuid = uuid.UUID(job_id)
        except ValueError:
            return "FAILED"

        with session_scope() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            if job is not None and job.status not in ("COMPLETED", "PARTIAL", "CANCELLED"):
                job.status = "FAILED"
                job.current_stage = "FAILED"
                job.error_message = str(exc)[:500]
        job_event_bus.publish(job_id, "failed", {"status": "FAILED", "stage": "FAILED", "error": str(exc)[:300]})
        if eager:
            raise
        return "FAILED"


@celery_app.task(name="ve.dispatch_outbox")
def dispatch_outbox_task() -> int:
    with session_scope() as db:
        return dispatch_outbox_events(db)


@celery_app.task(name="ve.cleanup_retention")
def cleanup_retention_task() -> dict[str, int]:
    """Enforce DPDP/GDPR retention periods for cached raw fetches & expired replay nonces."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    raw_cutoff = now - timedelta(days=settings.raw_fetch_retention_days)
    with session_scope() as db:
        r1 = db.execute(delete(SourceFetch).where(SourceFetch.created_at < raw_cutoff)).rowcount or 0
        r2 = db.execute(delete(WebhookReplay).where(WebhookReplay.expires_at < now)).rowcount or 0
    return {"deleted_source_fetches": r1, "deleted_webhook_replays": r2}
