from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import OutboxEvent

logger = get_logger(__name__)


def dispatch_outbox_events(db: Session, *, limit: int = 20) -> int:
    """Publish pending transactional outbox events to Celery or outbound CRM webhook."""
    pending = list(
        db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.delivery_status == "PENDING")
            .order_by(OutboxEvent.created_at.asc())
            .limit(limit)
        ).all()
    )
    dispatched = 0
    settings = get_settings()

    for ev in pending:
        ev.attempts += 1
        try:
            if ev.event_type == "RESEARCH_JOB_CREATED":
                from app.workers.tasks import run_research_job_task

                job_id = ev.payload["job_id"]
                if settings.celery_task_always_eager:
                    ev.delivery_status = "DISPATCHED"
                    ev.dispatched_at = datetime.now(timezone.utc)
                    db.commit()
                    run_research_job_task(job_id)
                else:
                    run_research_job_task.delay(job_id)
                    ev.delivery_status = "DISPATCHED"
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
                ev.dispatched_at = datetime.now(timezone.utc)
                dispatched += 1
        except Exception as exc:
            ev.last_error = str(exc)[:500]
            if ev.attempts >= 5:
                ev.delivery_status = "FAILED"
            logger.warning("Outbox event %s failed (attempt %d): %s", ev.id, ev.attempts, exc)
    db.flush()
    return dispatched
