from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import OutboxEvent, ResearchJob

logger = get_logger(__name__)


def check_redis_endpoint(url: str, *, timeout: float = 0.8) -> tuple[bool, str]:
    """Check whether a Redis URL responds to PING within a short timeout."""
    if not url or not url.strip():
        return False, "Not configured"
    client = None
    try:
        import redis

        client = redis.Redis.from_url(url.strip(), socket_connect_timeout=timeout, socket_timeout=timeout)
        client.ping()
        return True, "PONG"
    except Exception as exc:
        return False, type(exc).__name__
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _reset_celery_backend_if_broken() -> None:
    """Clear cached Redis backend error state so dispatch is never bricked after a Redis outage."""
    try:
        from app.workers.celery_app import celery_app

        backend = getattr(celery_app, "backend", None)
        if backend is not None and hasattr(backend, "_connection_error"):
            backend._connection_error = None
    except Exception:
        pass


def enqueue_research_job(job_id: str, *, execution_id: str | None = None) -> None:
    """Publish a research job to Celery with result publishing disabled and duplicate-safe task_id."""
    settings = get_settings()
    from app.workers.tasks import run_research_job_task

    if settings.celery_task_always_eager:
        run_research_job_task(job_id, execution_id=execution_id)
        return

    ok, detail = check_redis_endpoint(settings.celery_broker_url, timeout=0.8)
    if not ok:
        raise ConnectionError(f"Celery broker unreachable ({detail})")

    _reset_celery_backend_if_broken()
    task_id = f"research:{job_id}:{execution_id}" if execution_id else f"research:{job_id}"
    run_research_job_task.apply_async(
        args=[job_id],
        kwargs={"execution_id": execution_id},
        task_id=task_id,
        retry=False,
        ignore_result=True,
    )


def dispatch_outbox_events(db: Session, *, limit: int = 20) -> int:
    """Publish pending transactional outbox events to Celery or outbound CRM webhook."""
    settings = get_settings()
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.delivery_status == "PENDING")
        .order_by(OutboxEvent.created_at.asc())
        .limit(limit)
    )
    if not settings.is_sqlite:
        stmt = stmt.with_for_update(skip_locked=True)

    pending = list(db.scalars(stmt).all())
    dispatched = 0

    for ev in pending:
        ev.attempts += 1
        try:
            if ev.event_type == "RESEARCH_JOB_CREATED":
                job_id = str(ev.payload["job_id"])
                ev_exec_id = ev.payload.get("execution_id")
                try:
                    job_uuid = uuid.UUID(job_id)
                except ValueError:
                    ev.delivery_status = "FAILED"
                    ev.last_error = "Invalid job_id in outbox payload"
                    continue

                job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
                if job is None:
                    ev.delivery_status = "FAILED"
                    ev.last_error = "Associated ResearchJob not found"
                    continue

                # Idempotency & stale-event guard: never duplicate terminal, running, or superseded executions.
                if job.status in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED") or (ev_exec_id and ev_exec_id != job.execution_id):
                    ev.delivery_status = "DELIVERED"
                    ev.last_error = f"Skipped dispatch (job status={job.status})"
                    ev.dispatched_at = datetime.now(timezone.utc)
                    continue
                if job.status == "RUNNING":
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = datetime.now(timezone.utc)
                    continue

                if settings.celery_task_always_eager:
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = datetime.now(timezone.utc)
                    db.commit()
                    enqueue_research_job(job_id, execution_id=ev_exec_id or job.execution_id)
                else:
                    enqueue_research_job(job_id, execution_id=ev_exec_id or job.execution_id)
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = datetime.now(timezone.utc)
                dispatched += 1

            elif ev.event_type == "CRM_DELIVERY":
                if not settings.crm_webhook_url:
                    ev.delivery_status = "DELIVERED"
                    ev.last_error = "CRM_WEBHOOK_URL not configured; logged only"
                    ev.dispatched_at = datetime.now(timezone.utc)
                    dispatched += 1
                    continue
                body = json.dumps(ev.payload).encode("utf-8")
                headers = {"Content-Type": "application/json"}
                if settings.crm_webhook_secret:
                    sig = hmac.new(settings.crm_webhook_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
                    headers["X-VE-Signature"] = f"sha256={sig}"
                with httpx.Client(timeout=10.0) as client:
                    resp = client.post(settings.crm_webhook_url, content=body, headers=headers)
                    resp.raise_for_status()
                ev.delivery_status = "DELIVERED"
                ev.last_error = None
                ev.dispatched_at = datetime.now(timezone.utc)
                dispatched += 1
        except Exception as exc:
            ev.last_error = str(exc)[:500]
            if ev.attempts >= 5:
                ev.delivery_status = "FAILED"
            logger.warning("Outbox event %s failed (attempt %d): %s", ev.id, ev.attempts, exc)
    db.flush()
    return dispatched


def recover_outbox_events(db: Session, *, limit: int = 20) -> int:
    """
    Re-queue failed RESEARCH_JOB_CREATED outbox events whose ResearchJob is still QUEUED
    once Celery broker connectivity is healthy, then dispatch pending outbox events.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=settings.research_job_budget_seconds + 60)
    stalled = select(ResearchJob).where(ResearchJob.status == "RUNNING", ResearchJob.started_at < cutoff).limit(limit)
    if not settings.is_sqlite:
        stalled = stalled.with_for_update(skip_locked=True)
    for job in db.scalars(stalled):
        job.status = "FAILED"
        job.current_stage = "FAILED"
        job.completed_at = now
        job.error_message = "The research worker exceeded the job deadline. Retry to start a fresh execution."
    db.flush()
    if not settings.celery_task_always_eager:
        ok, _ = check_redis_endpoint(settings.celery_broker_url, timeout=0.8)
        if not ok:
            return 0

    failed_events = list(
        db.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.delivery_status == "FAILED",
                OutboxEvent.event_type == "RESEARCH_JOB_CREATED",
            )
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
        ).all()
    )
    for ev in failed_events:
        if ev.job_id is None:
            continue
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == ev.job_id))
        if job is not None and job.status == "QUEUED":
            ev.delivery_status = "PENDING"
            ev.attempts = 0
            ev.last_error = None
    db.flush()
    return dispatch_outbox_events(db, limit=limit)
