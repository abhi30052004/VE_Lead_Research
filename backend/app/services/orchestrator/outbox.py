from __future__ import annotations

import hashlib
import hmac
import json
import random
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import Lead, OutboxEvent, ResearchJob
from app.db.session import session_scope
from app.services.orchestrator.events import job_event_bus

logger = get_logger(__name__)


def _merge_lifecycle(job: ResearchJob, **fields: Any) -> None:
    partial = dict(job.partial_results or {})
    lifecycle = dict(partial.get("_lifecycle") or {})
    lifecycle.update(fields)
    partial["_lifecycle"] = lifecycle
    job.partial_results = partial


def create_redis_client(url: str, *, timeout: float = 0.5) -> Any:
    """Create a Redis client supporting both redis:// and rediss:// (TLS)."""
    import redis

    kwargs: dict[str, Any] = {"socket_connect_timeout": timeout, "socket_timeout": timeout}
    if url.strip().startswith("rediss://"):
        kwargs["ssl_cert_reqs"] = ssl.CERT_REQUIRED
    return redis.Redis.from_url(url.strip(), **kwargs)


def check_redis_endpoint(url: str, *, timeout: float = 0.5) -> tuple[bool, str]:
    """Check whether a Redis URL responds to PING within a short timeout."""
    if not url or not url.strip():
        return False, "Not configured"
    client = None
    try:
        client = create_redis_client(url, timeout=timeout)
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


def _publish_research_task(job_id: str, *, execution_id: str | None = None) -> None:
    from app.workers.tasks import run_research_job_task

    _reset_celery_backend_if_broken()
    task_id = f"research:{job_id}:{execution_id}" if execution_id else f"research:{job_id}"
    run_research_job_task.apply_async(
        args=[job_id],
        kwargs={"execution_id": execution_id},
        task_id=task_id,
        retry=False,
        ignore_result=True,
    )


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

    _publish_research_task(job_id, execution_id=execution_id)


def _record_dispatch_failure(ev: OutboxEvent, job: ResearchJob | None, exc: Exception) -> None:
    # A worker may already have accepted (and even finished) the task. Execution
    # failures must not be reclassified as broker failures or queued for delivery.
    if job is not None and job.status in ("RUNNING", "RETRYING", "COMPLETED", "PARTIAL", "CANCELLED", "FAILED"):
        ev.delivery_status = "DELIVERED"
        ev.last_error = None
        return
    err_text = str(exc)[:500]
    ev.last_error = err_text
    delay = min(60.0, 5.0 * (2 ** max(0, ev.attempts - 1))) + random.uniform(0.0, 3.0)
    payload_copy = dict(ev.payload or {})
    payload_copy["_next_retry_at"] = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
    ev.payload = payload_copy
    ev.delivery_status = "FAILED" if ev.attempts >= 5 else "PENDING"
    if job is not None and job.status in ("QUEUED", "DISPATCHED"):
        job.status = "QUEUED"
        job.current_stage = "WAITING_FOR_WORKER"
        job.progress_pct = 0
        job.error_message = f"Queue dispatch delayed ({err_text[:200]}). Retained safely for automatic retry."


def dispatch_after_response(background: BackgroundTasks, db: Session) -> None:
    """
    Queue committed outbox events once the user has their answer.

    The events are already saved, so if this is lost the 15-second sweeper delivers them.
    Only test-mode eager execution runs inline so TestClient assertions see the finished job;
    in live dev/prod servers, even eager mode runs in BackgroundTasks after returning 202.
    """
    settings = get_settings()
    if settings.celery_task_always_eager and settings.app_env == "test":
        dispatch_outbox_events(db)
        db.commit()
    else:
        background.add_task(_dispatch_in_own_session)


def _dispatch_in_own_session() -> None:
    try:
        with session_scope() as db:
            dispatch_outbox_events(db)
    except Exception as exc:
        logger.warning("Dispatch after response failed; the sweeper will retry: %s", exc)


def dispatch_outbox_events(db: Session, *, limit: int = 20, respect_backoff: bool = False) -> int:
    """Publish pending transactional outbox events to Celery or outbound CRM webhook."""
    settings = get_settings()
    candidate_ids = list(
        db.scalars(
            select(OutboxEvent.id)
            .where(OutboxEvent.delivery_status == "PENDING")
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
        ).all()
    )
    dispatched = 0
    now = datetime.now(timezone.utc)

    for ev_id in candidate_ids:
        ev_stmt = (
            select(OutboxEvent)
            .where(OutboxEvent.id == ev_id, OutboxEvent.delivery_status == "PENDING")
            .with_for_update(skip_locked=True)
        )
        ev = db.scalar(ev_stmt)
        if ev is None:
            continue

        if respect_backoff and isinstance(ev.payload, dict):
            next_retry = ev.payload.get("_next_retry_at")
            if isinstance(next_retry, str):
                try:
                    if datetime.fromisoformat(next_retry) > now:
                        continue
                except ValueError:
                    pass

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
                    db.flush()
                    continue

                job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid).with_for_update())
                if job is None:
                    ev.delivery_status = "FAILED"
                    ev.last_error = "Associated ResearchJob not found"
                    db.flush()
                    continue

                # Idempotency & stale-event guard: never duplicate terminal, running, dispatched, or superseded executions.
                if job.status in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED") or (ev_exec_id and ev_exec_id != job.execution_id):
                    ev.delivery_status = "DELIVERED"
                    ev.last_error = f"Skipped dispatch (job status={job.status})"
                    ev.dispatched_at = datetime.now(timezone.utc)
                    db.flush()
                    continue
                if job.status in ("DISPATCHED", "RUNNING"):
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = ev.dispatched_at or datetime.now(timezone.utc)
                    db.flush()
                    continue

                now = datetime.now(timezone.utc)
                target_exec_id = ev_exec_id or job.execution_id
                if settings.celery_task_always_eager:
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = now
                    _merge_lifecycle(job, dispatched_at=now.isoformat())
                    db.commit()
                    enqueue_research_job(job_id, execution_id=target_exec_id)
                    # Eager execution uses a separate session. Return its actual
                    # status to the API instead of the cached pre-run QUEUED state.
                    db.refresh(job)
                    if job.status in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED"):
                        ev.delivery_status = "DELIVERED"
                else:
                    ok, detail = check_redis_endpoint(settings.celery_broker_url, timeout=0.8)
                    if not ok:
                        raise ConnectionError(f"Celery broker unreachable ({detail})")

                    # Commit DISPATCHED before broker publish so a fast worker transition to RUNNING is never overwritten.
                    ev.delivery_status = "DISPATCHED"
                    ev.last_error = None
                    ev.dispatched_at = now
                    job.status = "DISPATCHED"
                    job.current_stage = "DISPATCHED"
                    job.progress_pct = max(job.progress_pct or 0, 2)
                    job.error_message = None
                    _merge_lifecycle(job, dispatched_at=now.isoformat())
                    db.commit()

                    try:
                        _publish_research_task(job_id, execution_id=target_exec_id)
                    except Exception as pub_exc:
                        ev_recheck = db.scalar(select(OutboxEvent).where(OutboxEvent.id == ev_id))
                        job_recheck = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
                        if job_recheck is not None:
                            db.refresh(job_recheck, with_for_update=True)
                        if ev_recheck is not None:
                            _record_dispatch_failure(ev_recheck, job_recheck, pub_exc)
                            db.commit()
                        logger.warning("Outbox event %s publish failed after check (attempt %d): %s", ev_id, ev.attempts, pub_exc)
                        continue

                    job_event_bus.publish(
                        job_id,
                        "dispatched",
                        {"status": "DISPATCHED", "stage": "DISPATCHED", "progress_pct": job.progress_pct},
                    )
                dispatched += 1

            elif ev.event_type == "CRM_DELIVERY":
                crm_job = db.scalar(select(ResearchJob).where(ResearchJob.id == ev.job_id)) if ev.job_id is not None else None
                if crm_job is not None and crm_job.status != "COMPLETED":
                    ev.delivery_status = "DEAD_LETTER"
                    ev.last_error = f"CRM delivery blocked: job status is {crm_job.status} (requires COMPLETED)"
                    db.flush()
                    continue
                if not settings.crm_webhook_url:
                    ev.delivery_status = "DELIVERED"
                    ev.last_error = "CRM_WEBHOOK_URL not configured; logged only"
                    ev.dispatched_at = datetime.now(timezone.utc)
                    dispatched += 1
                    db.flush()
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
            queued_job = db.scalar(select(ResearchJob).where(ResearchJob.id == ev.job_id)) if ev.event_type == "RESEARCH_JOB_CREATED" and ev.job_id is not None else None
            if queued_job is not None:
                # expire_on_commit=False otherwise retains the pre-execution QUEUED
                # snapshot after eager execution updates this job in another session.
                db.refresh(queued_job, with_for_update=True)
            _record_dispatch_failure(ev, queued_job, exc)
            logger.warning("Outbox event %s failed (attempt %d): %s", ev.id, ev.attempts, exc)
    db.flush()
    return dispatched


def recover_outbox_events(db: Session, *, limit: int = 20, respect_backoff: bool = False) -> int:
    """
    Reconcile stalled RUNNING/RETRYING or abandoned DISPATCHED jobs, re-queue failed
    RESEARCH_JOB_CREATED outbox events whose ResearchJob is still QUEUED once Celery
    broker connectivity is healthy, then dispatch pending outbox events.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=settings.research_job_budget_seconds + 60)
    stalled = (
        select(ResearchJob)
        .where(
            ResearchJob.status.in_(["RUNNING", "RETRYING"]),
            (ResearchJob.started_at < cutoff) | (ResearchJob.started_at.is_(None) & (ResearchJob.updated_at < cutoff)),
        )
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    for job in db.scalars(stalled):
        job.status = "FAILED"
        job.current_stage = "FAILED"
        job.completed_at = now
        job.error_message = "The research worker exceeded the job deadline. Retry to start a fresh execution."
        if job.lead_id:
            lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
            if lead and lead.status == "RESEARCHING":
                lead.status = "FAILED"
        job_event_bus.publish(str(job.id), "failed", {"status": "FAILED", "stage": "FAILED"})

    # Detect DISPATCHED jobs that were never picked up by a worker within 120s
    dispatch_cutoff = now - timedelta(seconds=120)
    abandoned_dispatched = (
        select(ResearchJob)
        .where(
            ResearchJob.status == "DISPATCHED",
            ResearchJob.started_at.is_(None),
            ResearchJob.updated_at < dispatch_cutoff,
        )
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    for job in db.scalars(abandoned_dispatched):
        partial = dict(job.partial_results or {})
        lifecycle = dict(partial.get("_lifecycle") or {})
        recoveries = int(lifecycle.get("dispatch_recoveries") or 0)
        if recoveries >= 3:
            job.status = "FAILED"
            job.current_stage = "FAILED"
            job.completed_at = now
            job.error_message = "No Celery worker accepted the dispatched job after repeated attempts. Verify worker availability and retry."
            if job.lead_id:
                lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
                if lead and lead.status == "RESEARCHING":
                    lead.status = "FAILED"
            job_event_bus.publish(str(job.id), "failed", {"status": "FAILED", "stage": "FAILED"})
            continue
        lifecycle["dispatch_recoveries"] = recoveries + 1
        partial["_lifecycle"] = lifecycle
        job.partial_results = partial
        job.status = "QUEUED"
        job.current_stage = "QUEUED"
        job.progress_pct = 0
        job.execution_id = uuid.uuid4().hex
        job.error_message = "Dispatched job was not claimed by an active worker; re-queued automatically."
        db.add(
            OutboxEvent(
                job_id=job.id,
                event_type="RESEARCH_JOB_CREATED",
                payload={"job_id": str(job.id), "company_id": str(job.company_id), "execution_id": job.execution_id, "recovery": True},
                delivery_status="PENDING",
            )
        )
    db.flush()

    if not settings.celery_task_always_eager:
        ok, detail = check_redis_endpoint(settings.celery_broker_url, timeout=0.5)
        if not ok:
            queued_jobs = db.scalars(
                select(ResearchJob).where(ResearchJob.status == "QUEUED").limit(limit)
            )
            for qjob in queued_jobs:
                qjob.current_stage = "WAITING_FOR_WORKER"
                if not qjob.error_message:
                    qjob.error_message = f"Queue broker unreachable ({detail}); retained safely for automatic dispatch."
            db.flush()
            return 0

    failed_stmt = (
        select(OutboxEvent)
        .where(
            OutboxEvent.delivery_status == "FAILED",
            OutboxEvent.event_type == "RESEARCH_JOB_CREATED",
        )
        .order_by(OutboxEvent.created_at.asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    failed_events = list(db.scalars(failed_stmt).all())
    for ev in failed_events:
        if ev.job_id is None:
            continue
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == ev.job_id))
        if job is not None and job.status == "QUEUED":
            ev.delivery_status = "PENDING"
            ev.attempts = 0
            ev.last_error = None
            if isinstance(ev.payload, dict) and "_next_retry_at" in ev.payload:
                p = dict(ev.payload)
                p.pop("_next_retry_at", None)
                ev.payload = p

    # Ensure orphaned QUEUED jobs without any active PENDING outbox row are re-queued safely
    orphan_cutoff = now - timedelta(seconds=60)
    queued_orphan_stmt = (
        select(ResearchJob)
        .where(
            ResearchJob.status == "QUEUED",
            ResearchJob.updated_at < orphan_cutoff,
        )
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    for qjob in db.scalars(queued_orphan_stmt):
        has_pending = db.scalar(
            select(OutboxEvent.id).where(
                OutboxEvent.job_id == qjob.id,
                OutboxEvent.event_type == "RESEARCH_JOB_CREATED",
                OutboxEvent.delivery_status == "PENDING",
            )
        )
        if has_pending is None:
            db.add(
                OutboxEvent(
                    job_id=qjob.id,
                    event_type="RESEARCH_JOB_CREATED",
                    payload={"job_id": str(qjob.id), "company_id": str(qjob.company_id), "execution_id": qjob.execution_id, "recovery": True},
                    delivery_status="PENDING",
                )
            )
    db.flush()
    return dispatch_outbox_events(db, limit=limit, respect_backoff=respect_backoff)
