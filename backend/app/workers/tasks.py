from __future__ import annotations

from datetime import datetime, timedelta, timezone

from celery.signals import worker_ready
from sqlalchemy import delete

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import AccessToken, AccountToken, AuthRefreshToken, AuthSession, ResearchJob, SourceFetch, WebhookReplay
from app.db.session import session_scope
from app.services.orchestrator.graph import execute_research_workflow
from app.services.orchestrator.outbox import recover_outbox_events
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(
    name="ve.run_research_job", bind=True, max_retries=2, ignore_result=True,
    time_limit=get_settings().research_job_budget_seconds,
)
def run_research_job_task(self, job_id: str, execution_id: str | None = None) -> str:  # type: ignore[no-untyped-def]
    """Celery task executing the LangGraph research workflow for a job."""
    import uuid
    from sqlalchemy import select
    from app.db.models import Lead, ResearchJob
    from app.services.orchestrator.events import job_event_bus

    retries_done = int(getattr(self.request, "retries", 0) or 0)
    try:
        return execute_research_workflow(job_id, allow_running_retry=retries_done > 0, execution_id=execution_id)
    except Exception as exc:
        logger.exception("Research task error for %s: %s", job_id, exc)
        eager = getattr(self.request, "called_directly", False) or get_settings().celery_task_always_eager
        non_recoverable = isinstance(exc, (ValueError, TypeError))
        try:
            job_uuid = uuid.UUID(job_id)
        except ValueError:
            return "FAILED"

        if not eager and not non_recoverable and retries_done < self.max_retries:
            countdown = min(60, 5 * (2 ** retries_done))
            with session_scope() as db:
                job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid).with_for_update())
                if job is not None and (not execution_id or job.execution_id == execution_id) and job.status not in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED"):
                    job.status = "RETRYING"
                    job.current_stage = "RETRYING"
                    job.retry_count = retries_done + 1
                    job.error_message = f"Transient worker error ({type(exc).__name__}); scheduling retry {retries_done + 1}/{self.max_retries} in {countdown}s."
            job_event_bus.publish(
                job_id,
                "retrying",
                {"status": "RETRYING", "stage": "RETRYING", "retry_count": retries_done + 1},
            )
            raise self.retry(exc=exc, countdown=countdown)

        # Mark job FAILED cleanly on terminal failure / retry exhaustion
        with session_scope() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid).with_for_update())
            if job is None or (execution_id and job.execution_id != execution_id):
                return "SKIPPED"
            if job.status in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED"):
                return job.status
            job.status = "FAILED"
            job.current_stage = "FAILED"
            job.completed_at = datetime.now(timezone.utc)
            job.error_message = f"Research failed ({type(exc).__name__}) before a report could be finalized."
            if job.lead_id:
                lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
                if lead and lead.status == "RESEARCHING":
                    lead.status = "FAILED"
        job_event_bus.publish(job_id, "failed", {"status": "FAILED", "stage": "FAILED"})
        if eager:
            raise
        return "FAILED"


@celery_app.task(name="ve.dispatch_outbox", ignore_result=True)
def dispatch_outbox_task() -> int:
    with session_scope() as db:
        return recover_outbox_events(db)


@celery_app.task(name="ve.ping")
def ping_worker_task() -> dict[str, object]:
    """Lightweight broker + worker + result-backend verification task."""
    import os

    return {
        "ok": True,
        "worker_pid": os.getpid(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@celery_app.task(name="ve.cleanup_retention", ignore_result=True)
def cleanup_retention_task() -> dict[str, int]:
    """Enforce DPDP/GDPR retention periods for cached fetches, nonces, tokens, and aged research history."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    raw_cutoff = now - timedelta(days=settings.raw_fetch_retention_days)
    history_cutoff = now - timedelta(days=settings.research_history_retention_days)
    with session_scope() as db:
        r1 = db.execute(delete(SourceFetch).where(SourceFetch.created_at < raw_cutoff)).rowcount or 0
        r2 = db.execute(delete(WebhookReplay).where(WebhookReplay.expires_at < now)).rowcount or 0
        r3 = (
            db.execute(
                delete(AccessToken).where(
                    ((AccessToken.expires_at.is_not(None)) & (AccessToken.expires_at < raw_cutoff))
                    | ((AccessToken.revoked_at.is_not(None)) & (AccessToken.revoked_at < raw_cutoff))
                )
            ).rowcount
            or 0
        )
        db.execute(
            delete(AuthRefreshToken).where(
                (AuthRefreshToken.expires_at < raw_cutoff)
                | ((AuthRefreshToken.revoked_at.is_not(None)) & (AuthRefreshToken.revoked_at < raw_cutoff))
            )
        )
        r3 += (
            db.execute(
                delete(AuthSession).where(
                    (AuthSession.expires_at < raw_cutoff)
                    | ((AuthSession.revoked_at.is_not(None)) & (AuthSession.revoked_at < raw_cutoff))
                )
            ).rowcount
            or 0
        )
        db.execute(
            delete(AccountToken).where(
                (AccountToken.expires_at < raw_cutoff)
                | ((AccountToken.used_at.is_not(None)) & (AccountToken.used_at < raw_cutoff))
            )
        )
        r4 = (
            db.execute(
                delete(ResearchJob).where(
                    ResearchJob.status.in_(["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"]),
                    ResearchJob.created_at < history_cutoff,
                )
            ).rowcount
            or 0
        )
    return {
        "deleted_source_fetches": r1,
        "deleted_webhook_replays": r2,
        "deleted_expired_tokens": r3,
        "deleted_expired_jobs": r4,
    }


@worker_ready.connect
def _on_worker_ready(**_kwargs) -> None:
    """Recover any queued outbox jobs as soon as the Celery worker connects."""
    try:
        with session_scope() as db:
            recovered = recover_outbox_events(db)
            if recovered:
                logger.info("Recovered %d pending outbox event(s) on worker startup.", recovered)
    except Exception as exc:
        logger.warning("Startup outbox recovery deferred: %s", exc)
