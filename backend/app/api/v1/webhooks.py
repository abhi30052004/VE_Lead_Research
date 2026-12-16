from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.deps import enforce_rate_limit, get_request_id, require_role
from app.core.config import get_settings
from app.core.security import verify_webhook_hmac
from app.db.models import User, WebhookReplay
from app.db.session import get_db
from app.schemas.common import ok_response
from app.schemas.leads import LeadWebhookPayload
from app.services.orchestrator.intake import intake_lead
from app.services.orchestrator.outbox import dispatch_after_response

router = APIRouter(tags=["webhooks"])


def _check_and_record_replay(db: Session, timestamp: str, body: bytes, tolerance: int) -> None:
    nonce = hashlib.sha256(f"{int(timestamp)}.".encode("utf-8") + body).hexdigest()
    now = datetime.now(timezone.utc)
    existing = db.scalar(select(WebhookReplay).where(WebhookReplay.nonce_hash == nonce))
    if existing is not None:
        exp = existing.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp >= now:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Replay detected for webhook delivery")
    expires_at = datetime.fromtimestamp(int(timestamp) + tolerance, tz=timezone.utc)
    try:
        with db.begin_nested():
            db.add(WebhookReplay(nonce_hash=nonce, expires_at=expires_at))
            db.flush()
    except IntegrityError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Replay detected for webhook delivery") from exc


@router.post("/webhooks/leads", status_code=status.HTTP_202_ACCEPTED)
async def webhook_lead_intake(
    request: Request,
    background: BackgroundTasks,
    x_ve_signature: str | None = Header(default=None),
    x_ve_timestamp: str | None = Header(default=None),
    _rl: None = Depends(enforce_rate_limit("webhook", get_settings().rate_limit_webhook_per_min)),
    db: Session = Depends(get_db),
):
    """HMAC-authenticated, replay-protected webhook auto-intake endpoint."""
    settings = get_settings()
    raw_body = await request.body()
    valid, reason = verify_webhook_hmac(
        raw_body,
        x_ve_signature,
        x_ve_timestamp,
        settings.webhook_hmac_secret,
        settings.webhook_timestamp_tolerance_seconds,
    )
    if not valid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=reason)

    try:
        payload = LeadWebhookPayload.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Webhook payload is invalid") from exc
    _check_and_record_replay(db, x_ve_timestamp or "", raw_body, settings.webhook_timestamp_tolerance_seconds)
    req_id = get_request_id(request)
    outcome = intake_lead(
        db,
        company_name=payload.company_name,
        website=payload.website,
        business_email=payload.business_email,
        country=payload.country,
        industry=payload.industry,
        notes=payload.notes,
        source=payload.source or "webhook",
        idempotency_key=payload.external_event_id,
        request_id=req_id,
    )
    db.commit()
    if not outcome.deduplicated:
        dispatch_after_response(background, db)

    return ok_response(
        {
            "lead_id": str(outcome.lead.id),
            "company_id": str(outcome.company.id),
            "job_id": str(outcome.job.id),
            "job_status": outcome.job.status,
            "deduplicated": outcome.deduplicated,
        },
        request_id=req_id,
    )


@router.post("/integrations/crm/leads", status_code=status.HTTP_202_ACCEPTED)
def crm_lead_intake(
    payload: LeadWebhookPayload,
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(require_role("service")),
    _rl: None = Depends(enforce_rate_limit("crm_intake", get_settings().rate_limit_webhook_per_min)),
    db: Session = Depends(get_db),
):
    """Authorized CRM intake endpoint accepting service or admin tokens."""
    req_id = get_request_id(request)
    outcome = intake_lead(
        db,
        company_name=payload.company_name,
        website=payload.website,
        business_email=payload.business_email,
        country=payload.country,
        industry=payload.industry,
        notes=payload.notes,
        source="crm",
        idempotency_key=payload.external_event_id,
        created_by_user_id=user.id,
        request_id=req_id,
    )
    db.commit()
    if not outcome.deduplicated:
        dispatch_after_response(background, db)

    return ok_response(
        {
            "lead_id": str(outcome.lead.id),
            "company_id": str(outcome.company.id),
            "job_id": str(outcome.job.id),
            "job_status": outcome.job.status,
            "deduplicated": outcome.deduplicated,
        },
        request_id=req_id,
    )
