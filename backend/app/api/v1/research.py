from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from app.api.v1.deps import enforce_rate_limit, get_request_id, require_role
from app.core.config import get_settings
from app.db.models import (
    AgentRun,
    AuditLog,
    Company,
    Conflict,
    Evidence,
    Lead,
    ResearchJob,
    ReviewAction,
    Scorecard,
    ScoreFactor,
    TriageDecision,
    User,
)
from app.db.session import SessionLocal, get_db
from app.schemas.common import ok_response
from app.schemas.research import FeedbackRequest, ResearchStartRequest, ReviewOverrideRequest
from app.services.orchestrator.events import job_event_bus
from app.services.orchestrator.intake import create_manual_research_job
from app.services.orchestrator.outbox import dispatch_outbox_events

router = APIRouter(prefix="/research", tags=["research"])

TERMINAL_STATES = {"COMPLETED", "PARTIAL", "FAILED", "CANCELLED"}


@router.get("/dashboard/stats")
def dashboard_stats(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    total_leads = db.scalar(select(func.count(Lead.id))) or 0
    total_companies = db.scalar(select(func.count(Company.id))) or 0
    completed_jobs = db.scalar(select(func.count(ResearchJob.id)).where(ResearchJob.status.in_(["COMPLETED", "PARTIAL"]))) or 0
    running_jobs = db.scalar(select(func.count(ResearchJob.id)).where(ResearchJob.status.in_(["QUEUED", "RUNNING"]))) or 0
    failed_jobs = db.scalar(select(func.count(ResearchJob.id)).where(ResearchJob.status == "FAILED")) or 0

    low_count = db.scalar(select(func.count(TriageDecision.id)).where(TriageDecision.tier == "LOW")) or 0
    med_count = db.scalar(select(func.count(TriageDecision.id)).where(TriageDecision.tier == "MEDIUM")) or 0
    high_count = db.scalar(select(func.count(TriageDecision.id)).where(TriageDecision.tier == "HIGH")) or 0

    avg_opp = db.scalar(select(func.avg(Scorecard.opportunity))) or 0.0
    high_opp_count = db.scalar(select(func.count(Scorecard.id)).where(Scorecard.opportunity >= 60.0)) or 0

    recent_jobs = list(db.scalars(select(ResearchJob).order_by(ResearchJob.created_at.desc()).limit(10)).all())
    recent = []
    for j in recent_jobs:
        comp = db.scalar(select(Company).where(Company.id == j.company_id))
        td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == j.id))
        sc = db.scalar(select(Scorecard).where(Scorecard.job_id == j.id))
        recent.append(
            {
                "job_id": str(j.id),
                "company_id": str(j.company_id),
                "company_name": comp.name if comp else "Unknown",
                "domain": comp.domain if comp else None,
                "country": comp.country if comp else "",
                "status": j.status,
                "progress_pct": j.progress_pct,
                "triage_tier": td.tier if td else None,
                "triage_action": td.action if td else None,
                "risk": sc.risk if sc else None,
                "opportunity": sc.opportunity if sc else None,
                "created_at": j.created_at.isoformat(),
            }
        )

    return ok_response(
        {
            "total_leads": int(total_leads),
            "total_companies": int(total_companies),
            "research_completed": int(completed_jobs),
            "research_running": int(running_jobs),
            "research_failures": int(failed_jobs),
            "triage_distribution": {"LOW": int(low_count), "MEDIUM": int(med_count), "HIGH": int(high_count)},
            "opportunity_overview": {
                "average_opportunity_score": round(float(avg_opp), 1),
                "high_opportunity_count": int(high_opp_count),
            },
            "recent_research": recent,
        },
        request_id=get_request_id(request),
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def start_manual_research(
    body: ResearchStartRequest,
    request: Request,
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("research_start", get_settings().rate_limit_research_per_min)),
    db: Session = Depends(get_db),
):
    company: Company | None = None
    lead_id = body.lead_id
    if body.company_id:
        company = db.scalar(select(Company).where(Company.id == body.company_id))
    elif body.lead_id:
        lead = db.scalar(select(Lead).where(Lead.id == body.lead_id))
        if lead:
            company = db.scalar(select(Company).where(Company.id == lead.company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target company or lead not found")

    req_id = get_request_id(request)
    job, _, deduplicated = create_manual_research_job(
        db,
        company=company,
        lead_id=lead_id,
        depth=body.depth,
        idempotency_key=body.idempotency_key,
        request_id=req_id,
        user_id=user.id,
    )
    if deduplicated:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "Duplicate idempotency_key", "job_id": str(job.id)},
        )
    db.commit()
    dispatch_outbox_events(db)
    db.commit()
    return ok_response({"job_id": str(job.id), "status": job.status, "execution_id": job.execution_id}, request_id=req_id)


@router.get("/{job_id}")
def get_research_status(
    job_id: uuid.UUID,
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    company = db.scalar(select(Company).where(Company.id == job.company_id))
    runs = list(db.scalars(select(AgentRun).where(AgentRun.job_id == job.id).order_by(AgentRun.created_at.asc())).all())
    sc = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id))
    factors = list(db.scalars(select(ScoreFactor).where(ScoreFactor.scorecard_id == sc.id)).all()) if sc else []
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id))

    return ok_response(
        {
            "id": str(job.id),
            "company_id": str(job.company_id),
            "company_name": company.name if company else "Unknown",
            "company_domain": company.domain if company else None,
            "company_country": company.country if company else "",
            "lead_id": str(job.lead_id) if job.lead_id else None,
            "status": job.status,
            "depth": job.depth,
            "progress_pct": job.progress_pct,
            "current_stage": job.current_stage,
            "retry_count": job.retry_count,
            "execution_id": job.execution_id,
            "request_id": job.request_id,
            "error_message": job.error_message,
            "partial_results": job.partial_results,
            "agent_runs": [
                {
                    "id": str(r.id),
                    "agent": r.agent,
                    "attempt": r.attempt,
                    "status": r.status,
                    "provider": r.provider,
                    "model": r.model,
                    "latency_ms": r.latency_ms,
                    "tokens_used": r.tokens_used,
                    "error": r.error,
                    "result": r.result,
                    "created_at": r.created_at.isoformat(),
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                }
                for r in runs
            ],
            "scorecard": (
                {
                    "identity_confidence": sc.identity_confidence,
                    "credibility": sc.credibility,
                    "risk": sc.risk,
                    "opportunity": sc.opportunity,
                    "research_coverage": sc.research_coverage,
                    "rationale": sc.rationale,
                    "missing_information": sc.missing_information,
                    "factors": [
                        {
                            "score_name": f.score_name,
                            "factor": f.factor,
                            "weight": f.weight,
                            "contribution": f.contribution,
                            "reasoning": f.reasoning,
                            "evidence_ids": f.evidence_ids,
                            "confidence": f.confidence,
                            "missing_info": f.missing_info,
                        }
                        for f in factors
                    ],
                }
                if sc
                else None
            ),
            "triage": (
                {
                    "tier": td.tier,
                    "action": td.action,
                    "insufficient_data": td.insufficient_data,
                    "rule_fired": td.rule_fired,
                    "decided_by": td.decided_by,
                    "is_override": td.is_override,
                    "override_reason": td.override_reason,
                    "updated_at": td.updated_at.isoformat(),
                }
                if td
                else None
            ),
            "started_at": job.started_at.isoformat() if job.started_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "created_at": job.created_at.isoformat(),
        },
        request_id=get_request_id(request),
    )


@router.get("/{job_id}/events")
async def stream_research_events(
    job_id: uuid.UUID,
    request: Request,
    _user: User = Depends(require_role("viewer")),
):
    """Server-Sent Events (SSE) progress endpoint reading Redis Pub/Sub (cross-process) + DB snapshots."""
    jid = str(job_id)
    settings = get_settings()

    async def _gen():
        sent_idx = 0
        pubsub = None
        redis_client = None
        try:
            import redis

            redis_client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
            redis_client.ping()
            pubsub = redis_client.pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe(f"job:{jid}:events")
        except Exception:
            pubsub = None

        try:
            while True:
                if await request.is_disconnected():
                    break

                if pubsub is not None:
                    for _ in range(10):
                        msg = pubsub.get_message(timeout=0.05)
                        if not msg:
                            break
                        raw_data = msg.get("data")
                        if isinstance(raw_data, bytes):
                            raw_data = raw_data.decode("utf-8", errors="replace")
                        if isinstance(raw_data, str):
                            try:
                                parsed = json.loads(raw_data)
                                yield {"event": parsed.get("event", "progress"), "data": raw_data}
                            except Exception:
                                pass

                hist = job_event_bus.get_history(jid)
                while sent_idx < len(hist):
                    ev = hist[sent_idx]
                    sent_idx += 1
                    yield {"event": ev.get("event", "progress"), "data": json.dumps(ev)}

                with SessionLocal() as db:
                    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
                    if job is None:
                        yield {"event": "error", "data": json.dumps({"error": "Job not found"})}
                        break
                    snapshot = {
                        "job_id": jid,
                        "status": job.status,
                        "stage": job.current_stage,
                        "progress_pct": job.progress_pct,
                    }
                    yield {"event": "snapshot", "data": json.dumps(snapshot)}
                    if job.status in TERMINAL_STATES:
                        yield {"event": "terminal", "data": json.dumps(snapshot)}
                        break
                await asyncio.sleep(0.5)
        finally:
            if pubsub is not None:
                try:
                    pubsub.close()
                except Exception:
                    pass
            if redis_client is not None:
                try:
                    redis_client.close()
                except Exception:
                    pass

    return EventSourceResponse(_gen())


@router.post("/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry_research_job(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("research_retry", get_settings().rate_limit_retry_per_min)),
    db: Session = Depends(get_db),
):
    """Retry a research job with a brand-new execution_id so LangGraph never reuses an earlier checkpoint."""
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    if job.status == "RUNNING":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job is currently running")

    old_exec = job.execution_id
    job.retry_count += 1
    job.execution_id = uuid.uuid4().hex
    job.status = "QUEUED"
    job.progress_pct = 0
    job.current_stage = "QUEUED"
    job.error_message = None

    from app.db.models import OutboxEvent

    db.add(
        OutboxEvent(
            job_id=job.id,
            event_type="RESEARCH_JOB_CREATED",
            payload={"job_id": str(job.id), "company_id": str(job.company_id), "execution_id": job.execution_id, "retry": True},
            delivery_status="PENDING",
        )
    )
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="RESEARCH_RETRIED",
            target_type="research_job",
            target_id=str(job.id),
            detail={"old_execution_id": old_exec, "new_execution_id": job.execution_id, "retry_count": job.retry_count},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    dispatch_outbox_events(db)
    db.commit()
    return ok_response(
        {"job_id": str(job.id), "status": job.status, "retry_count": job.retry_count, "execution_id": job.execution_id},
        request_id=get_request_id(request),
    )


@router.post("/{job_id}/cancel")
def cancel_research_job(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    if job.status in TERMINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job already in terminal state {job.status}")
    job.status = "CANCELLED"
    job.current_stage = "CANCELLED"
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="RESEARCH_CANCELLED",
            target_type="research_job",
            target_id=str(job.id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    job_event_bus.publish(str(job.id), "cancelled", {"status": "CANCELLED", "stage": "CANCELLED", "progress_pct": job.progress_pct})
    return ok_response({"job_id": str(job.id), "status": job.status}, request_id=get_request_id(request))


@router.get("/{job_id}/evidence")
def get_job_evidence(
    job_id: uuid.UUID,
    request: Request,
    agent: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = select(Evidence).where(Evidence.job_id == job_id).order_by(Evidence.retrieved_at.asc())
    if agent:
        stmt = stmt.where(Evidence.agent == agent)
    if verification_status:
        stmt = stmt.where(Evidence.verification_status == verification_status)
    rows = list(db.scalars(stmt).all())
    return ok_response(
        [
            {
                "id": str(e.id),
                "company_id": str(e.company_id),
                "job_id": str(e.job_id),
                "agent": e.agent,
                "title": e.title,
                "summary": e.summary,
                "url": e.url,
                "source_type": e.source_type,
                "excerpt": e.excerpt,
                "verification_status": e.verification_status,
                "confidence": e.confidence,
                "related_score_factor": e.related_score_factor,
                "is_primary_source": e.is_primary_source,
                "retrieved_at": e.retrieved_at.isoformat(),
            }
            for e in rows
        ],
        request_id=get_request_id(request),
    )


@router.get("/{job_id}/conflicts")
def get_job_conflicts(
    job_id: uuid.UUID,
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    rows = list(db.scalars(select(Conflict).where(Conflict.job_id == job_id)).all())
    return ok_response(
        [
            {
                "id": str(c.id),
                "field": c.field,
                "values": c.values,
                "evidence_ids": c.evidence_ids,
                "confidence": c.confidence,
                "severity": c.severity,
                "description": c.description,
                "resolved": c.resolved,
            }
            for c in rows
        ],
        request_id=get_request_id(request),
    )


@router.get("/{job_id}/triage")
def get_job_triage(
    job_id: uuid.UUID,
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job_id))
    if td is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Triage decision not found for job")
    return ok_response(
        {
            "job_id": str(td.job_id),
            "tier": td.tier,
            "action": td.action,
            "insufficient_data": td.insufficient_data,
            "rule_fired": td.rule_fired,
            "decided_by": td.decided_by,
            "is_override": td.is_override,
            "override_reason": td.override_reason,
            "updated_at": td.updated_at.isoformat(),
        },
        request_id=get_request_id(request),
    )


@router.post("/{job_id}/review")
def review_or_override_triage(
    job_id: uuid.UUID,
    body: ReviewOverrideRequest,
    request: Request,
    user: User = Depends(require_role("manager")),
    db: Session = Depends(get_db),
):
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job_id))
    if job is None or td is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job or triage decision not found")

    prev_tier, prev_action = td.tier, td.action
    if body.decision == "OVERRIDE":
        if not body.tier or not body.action:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Override requires tier and action")
        td.tier = body.tier
        td.action = body.action
        td.is_override = True
        td.override_reason = body.reason
        td.decided_by = user.email
    else:
        td.decided_by = user.email

    if job.lead_id:
        lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
        if lead:
            lead.status = "APPROVED" if td.action == "PROCEED" else ("REJECTED" if td.action == "ESCALATE" else "NEEDS_REVIEW")

    db.add(
        ReviewAction(
            job_id=job.id,
            user_id=user.id,
            action=body.decision,
            previous_tier=prev_tier,
            new_tier=td.tier,
            previous_action=prev_action,
            new_action=td.action,
            reason=body.reason,
        )
    )
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action=f"TRIAGE_{body.decision}",
            target_type="research_job",
            target_id=str(job.id),
            detail={"previous_tier": prev_tier, "new_tier": td.tier, "reason": body.reason},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response(
        {
            "job_id": str(job.id),
            "tier": td.tier,
            "action": td.action,
            "is_override": td.is_override,
            "override_reason": td.override_reason,
            "decided_by": td.decided_by,
        },
        request_id=get_request_id(request),
    )


@router.post("/{job_id}/feedback")
def submit_sales_feedback(
    job_id: uuid.UUID,
    body: FeedbackRequest,
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job_id))
    if td is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Triage decision not found")

    action_label = "FEEDBACK_CORRECT" if body.verdict_correct else "FEEDBACK_WRONG"
    db.add(
        ReviewAction(
            job_id=job_id,
            user_id=user.id,
            action=action_label,
            previous_tier=td.tier,
            new_tier=td.tier,
            previous_action=td.action,
            new_action=td.action,
            reason=body.reason,
        )
    )
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action=action_label,
            target_type="research_job",
            target_id=str(job_id),
            detail={"verdict_correct": body.verdict_correct, "reason": body.reason},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"job_id": str(job_id), "recorded": action_label}, request_id=get_request_id(request))
