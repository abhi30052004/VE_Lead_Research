from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import distinct, func, or_, select, true
from sqlalchemy.orm import Session, defer, load_only, selectinload
from sse_starlette.sse import EventSourceResponse

from app.api.v1.deps import can_access_all_records, enforce_rate_limit, get_authorized_job, get_authorized_lead, get_request_id, require_role
from app.core.config import get_settings
from app.db.models import (
    AgentRun,
    AuditLog,
    Claim,
    ClaimEvidence,
    Company,
    Conflict,
    Evidence,
    Lead,
    OutboxEvent,
    ResearchJob,
    ReviewAction,
    Scorecard,
    TriageDecision,
    User,
)
from app.db.session import SessionLocal, get_db
from app.schemas.common import ok_response
from app.schemas.research import FeedbackRequest, ResearchStartRequest, ReviewOverrideRequest
from app.services.orchestrator.events import job_event_bus
from app.services.orchestrator.intake import IdempotencyConflictError, create_manual_research_job
from app.services.orchestrator.outbox import create_redis_client, dispatch_after_response, recover_outbox_events
from app.services.pipeline.report_content import load_company_report
from app.services.pipeline.run_scope import current_run_cutoff

router = APIRouter(prefix="/research", tags=["research"])

TERMINAL_STATES = {"COMPLETED", "PARTIAL", "FAILED", "CANCELLED"}


@router.get("/dashboard/stats")
def dashboard_stats(
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    # One trip for every total: each subquery returns exactly one row.
    unrestricted = can_access_all_records(user)
    statuses = ("COMPLETED", "PARTIAL", "QUEUED", "DISPATCHED", "RUNNING", "RETRYING", "FAILED")
    tiers = ("LOW", "MEDIUM", "HIGH")

    jobs_stmt = select(*(func.count().filter(ResearchJob.status == s).label(f"jobs_{s}") for s in statuses))
    triage_stmt = select(*(func.count().filter(TriageDecision.tier == t).label(f"tier_{t}") for t in tiers))
    score_stmt = select(
        func.avg(Scorecard.opportunity).label("avg_opportunity"),
        func.count().filter(Scorecard.opportunity >= 60.0).label("high_opportunity"),
    )
    leads_count_stmt = select(func.count(Lead.id))
    companies_count_stmt = select(func.count(Company.id))

    if not unrestricted:
        jobs_stmt = jobs_stmt.where(ResearchJob.created_by_user_id == user.id)
        triage_stmt = triage_stmt.join(ResearchJob, ResearchJob.id == TriageDecision.job_id).where(
            ResearchJob.created_by_user_id == user.id
        )
        score_stmt = score_stmt.join(ResearchJob, ResearchJob.id == Scorecard.job_id).where(
            ResearchJob.created_by_user_id == user.id
        )
        leads_count_stmt = leads_count_stmt.where(Lead.created_by_user_id == user.id)
        companies_count_stmt = select(func.count(distinct(ResearchJob.company_id))).where(
            ResearchJob.created_by_user_id == user.id
        )

    jobs_q = jobs_stmt.subquery()
    triage_q = triage_stmt.subquery()
    score_q = score_stmt.subquery()
    totals = db.execute(
        select(
            leads_count_stmt.scalar_subquery(),
            companies_count_stmt.scalar_subquery(),
            *jobs_q.c, *triage_q.c, *score_q.c,
        ).select_from(jobs_q.join(triage_q, true()).join(score_q, true()))
    ).one()
    total_leads, total_companies = totals[:2]
    completed_only_jobs, partial_jobs, queued_jobs, dispatched_jobs, active_running_jobs, retrying_jobs, failed_jobs = totals[2:9]
    distribution = dict(zip(tiers, totals[9:12]))
    avg_opp, high_opp_count = totals[12:]
    completed_jobs = int(completed_only_jobs) + int(partial_jobs)
    running_jobs = int(queued_jobs) + int(dispatched_jobs) + int(active_running_jobs) + int(retrying_jobs)
    recent_stmt = (
        select(ResearchJob, Company.name, Company.domain, Company.country, TriageDecision.tier,
               TriageDecision.action, Scorecard.risk, Scorecard.opportunity)
        .options(load_only(ResearchJob.id, ResearchJob.company_id, ResearchJob.status, ResearchJob.current_stage,
                           ResearchJob.progress_pct, ResearchJob.retry_count, ResearchJob.error_message,
                           ResearchJob.created_at, ResearchJob.started_at, ResearchJob.completed_at, ResearchJob.updated_at))
        .outerjoin(Company, Company.id == ResearchJob.company_id)
        .outerjoin(TriageDecision, TriageDecision.job_id == ResearchJob.id)
        .outerjoin(Scorecard, Scorecard.job_id == ResearchJob.id)
    )
    if not unrestricted:
        recent_stmt = recent_stmt.where(ResearchJob.created_by_user_id == user.id)
    recent_jobs = db.execute(
        recent_stmt
        .order_by(ResearchJob.created_at.desc(), ResearchJob.id.desc())
        .limit(25)
    )
    recent = []
    for j, name, domain, country, tier, action, risk, opportunity in recent_jobs:
        recent.append(
            {
                "job_id": str(j.id),
                "company_id": str(j.company_id),
                "company_name": name or "Unknown",
                "domain": domain,
                "country": country or "",
                "status": j.status,
                "current_stage": j.current_stage,
                "progress_pct": j.progress_pct,
                "retry_count": j.retry_count,
                "error_message": j.error_message,
                "triage_tier": tier,
                "triage_action": action,
                "risk": risk,
                "opportunity": opportunity,
                "created_at": j.created_at.isoformat(),
                "started_at": j.started_at.isoformat() if j.started_at else None,
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                "updated_at": j.updated_at.isoformat() if j.updated_at else None,
            }
        )

    return ok_response(
        {
            "total_leads": int(total_leads),
            "total_companies": int(total_companies),
            "research_completed": int(completed_jobs),
            "research_completed_only": int(completed_only_jobs),
            "research_partial": int(partial_jobs),
            "research_running": int(running_jobs),
            "research_queued": int(queued_jobs) + int(dispatched_jobs),
            "research_actively_running": int(active_running_jobs) + int(retrying_jobs),
            "research_failures": int(failed_jobs),
            "triage_distribution": distribution,
            "opportunity_overview": {
                "average_opportunity_score": round(float(avg_opp or 0), 1),
                "high_opportunity_count": int(high_opp_count),
            },
            "recent_research": recent,
        },
        request_id=get_request_id(request),
    )


@router.get("/capabilities")
def get_research_capabilities(
    request: Request,
    _user: User = Depends(require_role("viewer")),
):
    from app.services.providers.manager import provider_manager

    web_search = [p for p in ("tavily", "serper", "duckduckgo") if provider_manager.is_provider_configured(p)]
    crawlers = ["public_http", *[p for p in ("playwright", "firecrawl", "crawl4ai") if provider_manager.is_provider_configured(p)]]
    news = [p for p in ("gdelt", "google_news") if provider_manager.is_provider_configured(p)]
    registries = [
        p for p in ("gleif", "sec_edgar", "companies_house", "abr_au", "ca_orgbook", "mca_india")
        if provider_manager.is_provider_configured(p)
    ]
    synthesis = provider_manager.is_provider_configured("groq")
    limitations: list[str] = []
    if not web_search:
        limitations.append("Web search is disabled (no Tavily/Serper key or DuckDuckGo fallback); social discovery will be limited.")
    if not synthesis:
        limitations.append("LLM synthesis (Groq) is not configured or unverified; reports will use deterministic summaries.")
    if "companies_house" not in registries:
        limitations.append("UK Companies House API key is not configured.")
    if "mca_india" not in registries:
        limitations.append("India MCA open data key is not configured.")
    return ok_response(
        {
            "website_discovery": {"available": True, "providers": crawlers},
            "web_search": {"available": bool(web_search), "providers": web_search},
            "news": {"available": bool(news), "providers": news},
            "registries": {"available": bool(registries), "providers": registries},
            "synthesis": {"available": synthesis, "providers": ["groq"] if synthesis else []},
            "expected_limitations": limitations,
        },
        request_id=get_request_id(request),
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def start_manual_research(
    body: ResearchStartRequest,
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("research_start", get_settings().rate_limit_research_per_min)),
    db: Session = Depends(get_db),
):
    company: Company | None = None
    lead_id = body.lead_id
    if body.company_id:
        company = db.scalar(select(Company).where(Company.id == body.company_id))
        if company is not None and not can_access_all_records(user):
            owns_company = db.scalar(
                select(ResearchJob.id).where(ResearchJob.company_id == company.id, ResearchJob.created_by_user_id == user.id).limit(1)
            ) or db.scalar(
                select(Lead.id).where(Lead.company_id == company.id, Lead.created_by_user_id == user.id).limit(1)
            )
            if owns_company is None:
                company = None
    elif body.lead_id:
        lead = get_authorized_lead(db, body.lead_id, user)
        company = db.scalar(select(Company).where(Company.id == lead.company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target company or lead not found")

    req_id = get_request_id(request)
    try:
        job, _, deduplicated = create_manual_research_job(
            db,
            company=company,
            lead_id=lead_id,
            depth=body.depth,
            idempotency_key=body.idempotency_key,
            request_id=req_id,
            user_id=user.id,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if deduplicated:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": "Duplicate idempotency_key", "job_id": str(job.id)},
        )
    db.commit()
    dispatch_after_response(background, db)
    return ok_response({"job_id": str(job.id), "status": job.status, "execution_id": job.execution_id}, request_id=req_id)


@router.get("/{job_id}")
def get_research_status(
    job_id: uuid.UUID,
    request: Request,
    include_details: bool = Query(default=True),
    include_report: bool = Query(default=True, description="false leaves out the report until research ends, for fast progress checks"),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    latest_outbox_id = (
        select(OutboxEvent.id)
        .where(OutboxEvent.job_id == job_id, OutboxEvent.event_type == "RESEARCH_JOB_CREATED")
        .order_by(OutboxEvent.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    row = db.execute(
        select(ResearchJob, Company, OutboxEvent)
        .outerjoin(Company, Company.id == ResearchJob.company_id)
        .outerjoin(OutboxEvent, OutboxEvent.id == latest_outbox_id)
        .where(ResearchJob.id == job_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    job, company, latest_outbox = row
    if not can_access_all_records(user) and job.created_by_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    runs_stmt = select(AgentRun).where(AgentRun.job_id == job.id, AgentRun.created_at >= current_run_cutoff(job)).order_by(AgentRun.created_at.asc())
    if not include_details:
        runs_stmt = runs_stmt.options(defer(AgentRun.result))
    runs = list(db.scalars(runs_stmt))
    detailed_finalized = include_details and job.status in {"COMPLETED", "PARTIAL"}
    sc = (
        db.scalar(select(Scorecard).options(selectinload(Scorecard.factors)).where(Scorecard.job_id == job.id))
        if detailed_finalized
        else None
    )
    factors = list(sc.factors) if sc else []
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id)) if detailed_finalized else None
<<<<<<< HEAD
    should_include_report = bool(company) and include_details
=======
    should_include_report = bool(company) and (include_report or job.status in TERMINAL_STATES)
>>>>>>> ff0554aeb5ffc68d33b783502260c6db2a52bb7b
    lifecycle = dict((job.partial_results or {}).get("_lifecycle") or {})
    dispatched_at_iso = (
        latest_outbox.dispatched_at.isoformat()
        if latest_outbox and latest_outbox.dispatched_at
        else lifecycle.get("dispatched_at")
    )
    ref_start = job.started_at or job.created_at
    ref_end = job.completed_at or datetime.now(timezone.utc)
    if ref_start.tzinfo is None:
        ref_start = ref_start.replace(tzinfo=timezone.utc)
    if ref_end.tzinfo is None:
        ref_end = ref_end.replace(tzinfo=timezone.utc)
    elapsed_seconds = max(0.0, round((ref_end - ref_start).total_seconds(), 1))

    return ok_response(
        {
            "id": str(job.id),
            "company_id": str(job.company_id),
            "company_name": company.name if company else "Unknown",
            "report": load_company_report(db, job, company).model_dump(mode="json") if should_include_report else None,
            "company_domain": company.domain if company else None,
            "company_country": company.country if company else "",
            "lead_id": str(job.lead_id) if job.lead_id else None,
            "status": job.status,
            "queue_state": (
                "WAITING_FOR_WORKER"
                if job.status == "QUEUED" and (job.current_stage == "WAITING_FOR_WORKER" or (latest_outbox and latest_outbox.last_error))
                else job.status
            ),
            "depth": job.depth,
            "progress_pct": job.progress_pct,
            "current_stage": job.current_stage,
            "retry_count": job.retry_count,
            "execution_id": job.execution_id,
            "request_id": job.request_id,
            "error_message": job.error_message,
            "elapsed_seconds": elapsed_seconds,
            "dispatched_at": dispatched_at_iso,
            "lifecycle": lifecycle,
            "outbox": (
                {
                    "delivery_status": latest_outbox.delivery_status,
                    "attempts": latest_outbox.attempts,
                    "last_error": latest_outbox.last_error,
                    "dispatched_at": latest_outbox.dispatched_at.isoformat() if latest_outbox.dispatched_at else None,
                }
                if latest_outbox
                else None
            ),
            "partial_results": job.partial_results if include_details else {},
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
                    "result": r.result if include_details else None,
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
            "updated_at": job.updated_at.isoformat() if job.updated_at else job.created_at.isoformat(),
        },
        request_id=get_request_id(request),
    )


@router.get("/{job_id}/events")
async def stream_research_events(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Server-Sent Events (SSE) progress endpoint reading Redis Pub/Sub (cross-process) + DB snapshots."""
    get_authorized_job(db, job_id, user)
    jid = str(job_id)
    settings = get_settings()

    async def _gen():
        sent_idx = 0
        pubsub = None
        redis_client = None
        try:
            redis_client = create_redis_client(settings.redis_url, timeout=0.5)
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
    background: BackgroundTasks,
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("research_retry", get_settings().rate_limit_retry_per_min)),
    db: Session = Depends(get_db),
):
    """Retry a research job with a brand-new execution_id so LangGraph never reuses an earlier checkpoint."""
    job = get_authorized_job(db, job_id, user, for_update=True)
    if job.status not in TERMINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only terminal research jobs can be retried")

    old_exec = job.execution_id
    job.retry_count += 1
    job.execution_id = uuid.uuid4().hex
    job.status = "QUEUED"
    job.progress_pct = 0
    job.current_stage = "QUEUED"
    job.error_message = None
    job.started_at = None
    job.completed_at = None
    job.partial_results = {}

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
    dispatch_after_response(background, db)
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
    job = get_authorized_job(db, job_id, user, for_update=True)
    if job.status in TERMINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job already in terminal state {job.status}")
    job.status = "CANCELLED"
    job.current_stage = "CANCELLED"
    job.completed_at = datetime.now(timezone.utc)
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
    q: str | None = Query(default=None, max_length=200),
    exclude_duplicates: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    job = get_authorized_job(db, job_id, user)
    stmt = (select(Evidence).where(Evidence.job_id == job_id, Evidence.retrieved_at >= current_run_cutoff(job))
            .order_by(Evidence.retrieved_at.asc(), Evidence.id.asc()))
    if agent:
        stmt = stmt.where(Evidence.agent == agent)
    if verification_status:
        stmt = stmt.where(Evidence.verification_status == verification_status)
    if exclude_duplicates:
        stmt = stmt.where(Evidence.is_syndicated_duplicate.is_(False))
    if q and q.strip():
        term = q.strip()
        dialect_name = db.bind.dialect.name if db.bind is not None else ""
        if dialect_name == "postgresql":
            tsv = func.to_tsvector(
                "english",
                func.coalesce(Evidence.title, "") + " " + func.coalesce(Evidence.summary, "") + " " + func.coalesce(Evidence.excerpt, ""),
            )
            stmt = stmt.where(tsv.op("@@")(func.plainto_tsquery("english", term)))
        else:
            like_term = f"%{term}%"
            stmt = stmt.where(
                or_(
                    Evidence.title.ilike(like_term),
                    Evidence.summary.ilike(like_term),
                    Evidence.excerpt.ilike(like_term),
                )
            )
    rows = list(db.scalars(stmt.offset(offset).limit(limit)).all())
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
                "normalized_url": e.normalized_url,
                "source_type": e.source_type,
                "excerpt": e.excerpt,
                "verification_status": e.verification_status,
                "confidence": e.confidence,
                "related_score_factor": e.related_score_factor,
                "is_primary_source": e.is_primary_source,
                "dedup_group_id": e.dedup_group_id,
                "is_syndicated_duplicate": e.is_syndicated_duplicate,
                "entity_relevance_score": e.entity_relevance_score,
                "authority_rank": e.authority_rank,
                "is_stale": e.is_stale,
                "published_at": e.published_at.isoformat() if e.published_at else None,
                "retrieved_at": e.retrieved_at.isoformat(),
            }
            for e in rows
        ],
        request_id=get_request_id(request),
        meta={"count": len(rows), "limit": limit, "offset": offset},
    )


@router.get("/{job_id}/claims")
def get_job_claims(
    job_id: uuid.UUID,
    request: Request,
    claim_type: str | None = Query(default=None),
    verification_status: str | None = Query(default=None),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    job = get_authorized_job(db, job_id, user)
    # Current execution only; earlier retries' claims stay in the DB for audit.
    cutoff = current_run_cutoff(job)
    stmt = (select(Claim).where(Claim.job_id == job_id, Claim.created_at >= cutoff)
            .order_by(Claim.created_at.asc(), Claim.id.asc()))
    if claim_type:
        stmt = stmt.where(Claim.claim_type == claim_type)
    if verification_status:
        stmt = stmt.where(Claim.verification_status == verification_status)
    claims = list(db.scalars(stmt).all())
    claim_ids = [c.id for c in claims]
    links_by_claim: dict[uuid.UUID, list[ClaimEvidence]] = {}
    if claim_ids:
        for link in db.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id.in_(claim_ids))).all():
            links_by_claim.setdefault(link.claim_id, []).append(link)

    return ok_response(
        [
            {
                "id": str(c.id),
                "company_id": str(c.company_id),
                "job_id": str(c.job_id),
                "claim_type": c.claim_type,
                "subject": c.subject,
                "claim_text": c.claim_text,
                "normalized_value": c.normalized_value,
                "verification_status": c.verification_status,
                "confidence": c.confidence,
                "source_agent": c.source_agent,
                "independent_source_count": c.independent_source_count,
                "validation_notes": c.validation_notes,
                "evidence_links": [
                    {
                        "evidence_id": str(lk.evidence_id),
                        "relationship_type": lk.relationship_type,
                        "authority_score": lk.authority_score,
                        "support_score": lk.support_score,
                        "rationale": lk.rationale,
                    }
                    for lk in links_by_claim.get(c.id, [])
                ],
                "created_at": c.created_at.isoformat(),
            }
            for c in claims
        ],
        request_id=get_request_id(request),
        meta={"count": len(claims)},
    )


@router.get("/{job_id}/conflicts")
def get_job_conflicts(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    job = get_authorized_job(db, job_id, user)
    rows = list(db.scalars(select(Conflict).where(Conflict.job_id == job_id, Conflict.created_at >= current_run_cutoff(job))).all())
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
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    get_authorized_job(db, job_id, user)
    # A retried job keeps the previous run's decision until it finishes; do not present it as current.
    td = db.scalar(
        select(TriageDecision)
        .join(ResearchJob, ResearchJob.id == TriageDecision.job_id)
        .where(TriageDecision.job_id == job_id, ResearchJob.status.in_(["COMPLETED", "PARTIAL"]))
    )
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
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id).with_for_update())
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job_id))
    if job is None or td is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job or triage decision not found")
    if job.status not in {"COMPLETED", "PARTIAL"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Research is awaiting a current decision")

    prev_tier, prev_action = td.tier, td.action
    if body.decision == "OVERRIDE":
        if not body.tier or not body.action:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Override requires tier and action")
        if {"LOW": "PROCEED", "MEDIUM": "REVIEW", "HIGH": "ESCALATE"}[body.tier] != body.action:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Override action must match its risk tier")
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
    get_authorized_job(db, job_id, user)
    # A retried job keeps the previous run's decision until it finishes; do not present it as current.
    td = db.scalar(
        select(TriageDecision)
        .join(ResearchJob, ResearchJob.id == TriageDecision.job_id)
        .where(TriageDecision.job_id == job_id, ResearchJob.status.in_(["COMPLETED", "PARTIAL"]))
    )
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


@router.post("/outbox/recover")
def trigger_outbox_recovery(
    request: Request,
    _user: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Admin-only manual trigger to recover abandoned/failed outbox events once Redis is online."""
    recovered = recover_outbox_events(db, respect_backoff=False)
    db.commit()
    return ok_response({"recovered_count": recovered}, request_id=get_request_id(request))
