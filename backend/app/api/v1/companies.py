from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only

from app.api.v1.deps import can_access_all_records, get_request_id, require_role
from app.db.models import (
    AuditLog,
    Company,
    Conflict,
    Evidence,
    Lead,
    Officer,
    RegistryRecord,
    ResearchJob,
    RiskFlag,
    Scorecard,
    ScoreFactor,
    SocialProfile,
    TriageDecision,
    User,
    WebsiteSnapshot,
)
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.pipeline.report_content import load_company_report
from app.services.pipeline.run_scope import current_run_cutoff

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("")
def list_companies(
    request: Request,
    q: str | None = Query(default=None),
    country: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    unrestricted = can_access_all_records(user)
    latest_job_stmt = select(ResearchJob.id).where(ResearchJob.company_id == Company.id)
    if not unrestricted:
        latest_job_stmt = latest_job_stmt.where(ResearchJob.created_by_user_id == user.id)
    latest_job_id = (
        latest_job_stmt
        .order_by(ResearchJob.created_at.desc(), ResearchJob.id.desc())
        .limit(1)
        .correlate(Company)
        .scalar_subquery()
    )
    stmt = (
        select(
            Company,
            ResearchJob.id,
            ResearchJob.status,
            TriageDecision.tier,
            TriageDecision.action,
            Scorecard.risk,
            Scorecard.opportunity,
        )
        .outerjoin(ResearchJob, ResearchJob.id == latest_job_id)
        .outerjoin(TriageDecision, TriageDecision.job_id == ResearchJob.id)
        .outerjoin(Scorecard, Scorecard.job_id == ResearchJob.id)
        .order_by(Company.updated_at.desc(), Company.id.desc())
    )
    if not unrestricted:
        owned_via_job = select(ResearchJob.id).where(
            ResearchJob.company_id == Company.id,
            ResearchJob.created_by_user_id == user.id,
        ).exists()
        owned_via_lead = select(Lead.id).where(
            Lead.company_id == Company.id,
            Lead.created_by_user_id == user.id,
        ).exists()
        stmt = stmt.where(or_(owned_via_job, owned_via_lead))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if country:
        stmt = stmt.where(Company.country == country.upper())
    rows = db.execute(stmt.offset(offset).limit(limit)).all()
    items = [
        {
            "id": str(c.id),
            "name": c.name,
            "domain": c.domain,
            "country": c.country,
            "industry": c.industry,
            "latest_job_id": str(job_id) if job_id else None,
            "latest_job_status": job_status,
            "triage_tier": tier,
            "triage_action": action,
            "risk_score": risk,
            "opportunity_score": opportunity,
            "updated_at": c.updated_at.isoformat(),
        }
        for c, job_id, job_status, tier, action, risk, opportunity in rows
    ]
    return ok_response(
        items,
        request_id=get_request_id(request),
        meta={"count": len(items), "limit": limit, "offset": offset},
    )


@router.get("/{company_id}")
def get_company_intelligence(
    company_id: uuid.UUID,
    request: Request,
    job_id: uuid.UUID | None = Query(default=None),
    include_details: bool = Query(default=True),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    unrestricted = can_access_all_records(user)
    wanted_job = ResearchJob.company_id == company_id
    if not unrestricted:
        wanted_job = and_(wanted_job, ResearchJob.created_by_user_id == user.id)
    if job_id:
        wanted_job = and_(wanted_job, ResearchJob.id == job_id)
    row = db.execute(
        select(Company, ResearchJob)
        .outerjoin(ResearchJob, wanted_job)
        .where(Company.id == company_id)
        .order_by(ResearchJob.created_at.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    company, job = row
    if not unrestricted and job is None:
        has_lead = db.scalar(select(Lead.id).where(Lead.company_id == company_id, Lead.created_by_user_id == user.id).limit(1))
        if has_lead is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    company_data = {
        "id": str(company.id),
        "name": company.name,
        "domain": company.domain,
        "country": company.country,
        "industry": company.industry,
    }

    if job is None:
        if job_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found for this company")
        return ok_response(
            {
                "company": company_data,
                "job": None,
                "report": None,
            },
            request_id=get_request_id(request),
        )

    job_data = {
        "id": str(job.id),
        "status": job.status,
        "depth": job.depth,
        "progress_pct": job.progress_pct,
        "current_stage": job.current_stage,
        "retry_count": job.retry_count,
        "execution_id": job.execution_id,
        "created_at": job.created_at.isoformat(),
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }
    report = load_company_report(db, job, company).model_dump(mode="json")
    if not include_details:
        return ok_response({"company": company_data, "job": job_data, "report": report}, request_id=get_request_id(request))

    snapshots = list(db.scalars(select(WebsiteSnapshot).where(WebsiteSnapshot.job_id == job.id, WebsiteSnapshot.fetched_at >= current_run_cutoff(job))).all())
    reg_records = list(db.scalars(select(RegistryRecord).where(RegistryRecord.job_id == job.id, RegistryRecord.created_at >= current_run_cutoff(job))).all())
    socials = list(db.scalars(select(SocialProfile).where(SocialProfile.job_id == job.id, SocialProfile.created_at >= current_run_cutoff(job))).all())
    conflicts = list(db.scalars(select(Conflict).where(Conflict.job_id == job.id, Conflict.created_at >= current_run_cutoff(job))).all())
    risk_flags = list(db.scalars(select(RiskFlag).where(RiskFlag.job_id == job.id, RiskFlag.created_at >= current_run_cutoff(job))).all())
    evidence = list(db.scalars(select(Evidence).where(Evidence.job_id == job.id, Evidence.retrieved_at >= current_run_cutoff(job)).order_by(Evidence.retrieved_at.asc())).all())
    if job.status == "QUEUED" and not job.started_at:
        snapshots, reg_records, socials, conflicts, risk_flags, evidence = [], [], [], [], [], []
    finalized = job.status in {"COMPLETED", "PARTIAL"}
    scorecard = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id)) if finalized else None
    factors = list(db.scalars(select(ScoreFactor).where(ScoreFactor.scorecard_id == scorecard.id)).all()) if scorecard else []
    triage = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id)) if finalized else None

    officers_by_record: dict[uuid.UUID, list[Officer]] = {}
    if reg_records:
        for officer in db.scalars(select(Officer).where(Officer.registry_record_id.in_([rr.id for rr in reg_records]))):
            officers_by_record.setdefault(officer.registry_record_id, []).append(officer)

    reg_payload = []
    for rr in reg_records:
        offs = officers_by_record.get(rr.id, [])
        reg_payload.append(
            {
                "id": str(rr.id),
                "registry": rr.registry_name,
                "country": rr.country,
                "coverage_status": rr.coverage_status,
                "registration_number": rr.registration_number,
                "legal_name": rr.legal_name,
                "legal_status": rr.legal_status,
                "registered_address": rr.registered_address,
                "incorporation_date": rr.record.get("date_of_creation"),
                "match_confidence": rr.match_confidence,
                "match_reasoning": rr.match_reasoning,
                "officers": [
                    {"name": o.name, "role": o.role, "appointed_on": o.appointed_on, "resigned_on": o.resigned_on}
                    for o in offs
                ],
            }
        )

    return ok_response(
        {
            "report": report,
            "company": company_data,
            "job": {**job_data, "partial_results": job.partial_results},
            "website_snapshots": [
                {
                    "url": s.url,
                    "final_url": s.final_url,
                    "http_status": s.http_status,
                    "tls_valid": s.tls_valid,
                    "dns_resolved": s.dns_resolved,
                    "domain_age_days": s.domain_age_days,
                    "authenticity_flags": s.authenticity_flags,
                    "metadata": s.metadata_json,
                }
                for s in snapshots
            ],
            "registry_records": reg_payload,
            "social_profiles": [
                {
                    "platform": sp.platform,
                    "url": sp.url,
                    "links_to_official_domain": sp.links_to_official_domain,
                    "verified": sp.verified,
                    "employee_signal": sp.employee_signal,
                }
                for sp in socials
            ],
            "conflicts": [
                {
                    "id": str(c.id),
                    "field": c.field,
                    "values": c.values,
                    "evidence_ids": c.evidence_ids,
                    "confidence": c.confidence,
                    "severity": c.severity,
                    "description": c.description,
                }
                for c in conflicts
            ],
            "risk_flags": [
                {
                    "id": str(rf.id),
                    "category": rf.category,
                    "severity": rf.severity,
                    "status": rf.status,
                    "title": rf.title,
                    "description": rf.description,
                    "evidence_ids": rf.evidence_ids,
                    "confidence": rf.confidence,
                }
                for rf in risk_flags
            ],
            "scorecard": (
                {
                    "identity_confidence": scorecard.identity_confidence,
                    "credibility": scorecard.credibility,
                    "risk": scorecard.risk,
                    "opportunity": scorecard.opportunity,
                    "research_coverage": scorecard.research_coverage,
                    "rationale": scorecard.rationale,
                    "missing_information": scorecard.missing_information,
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
                if scorecard
                else None
            ),
            "triage": (
                {
                    "tier": triage.tier,
                    "action": triage.action,
                    "insufficient_data": triage.insufficient_data,
                    "rule_fired": triage.rule_fired,
                    "decided_by": triage.decided_by,
                    "is_override": triage.is_override,
                    "override_reason": triage.override_reason,
                    "updated_at": triage.updated_at.isoformat(),
                }
                if triage
                else None
            ),
            "evidence": [
                {
                    "id": str(e.id),
                    "agent": e.agent,
                    "title": e.title,
                    "summary": e.summary,
                    "url": e.url,
                    "source_type": e.source_type,
                    "excerpt": e.excerpt,
                    "verification_status": e.verification_status,
                    "confidence": e.confidence,
                    "is_primary_source": e.is_primary_source,
                    "retrieved_at": e.retrieved_at.isoformat(),
                }
                for e in evidence
            ],
        },
        request_id=get_request_id(request),
    )


@router.get("/{company_id}/research")
def get_company_research_history(
    company_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company = db.scalar(select(Company).where(Company.id == company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    unrestricted = can_access_all_records(user)
    if not unrestricted:
        owns_any = db.scalar(
            select(ResearchJob.id).where(ResearchJob.company_id == company_id, ResearchJob.created_by_user_id == user.id).limit(1)
        ) or db.scalar(
            select(Lead.id).where(Lead.company_id == company_id, Lead.created_by_user_id == user.id).limit(1)
        )
        if owns_any is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")

    evidence_count = (
        select(func.count(Evidence.id)).where(Evidence.job_id == ResearchJob.id).correlate(ResearchJob).scalar_subquery()
    )
    jobs_stmt = (
        select(ResearchJob, TriageDecision.tier, TriageDecision.action, Scorecard.risk, Scorecard.opportunity, evidence_count)
        .options(load_only(ResearchJob.id, ResearchJob.status, ResearchJob.depth, ResearchJob.retry_count,
                           ResearchJob.execution_id, ResearchJob.created_at, ResearchJob.completed_at))
        .outerjoin(TriageDecision, TriageDecision.job_id == ResearchJob.id)
        .outerjoin(Scorecard, Scorecard.job_id == ResearchJob.id)
        .where(ResearchJob.company_id == company_id)
    )
    if not unrestricted:
        jobs_stmt = jobs_stmt.where(ResearchJob.created_by_user_id == user.id)
    jobs = db.execute(
        jobs_stmt
        .order_by(ResearchJob.created_at.desc(), ResearchJob.id.desc())
        .offset(offset)
        .limit(limit)
    )
    history = []
    for j, tier, action, risk, opportunity, ev_count in jobs:
        history.append(
            {
                "job_id": str(j.id),
                "status": j.status,
                "depth": j.depth,
                "retry_count": j.retry_count,
                "execution_id": j.execution_id,
                "evidence_count": ev_count,
                "triage_tier": tier,
                "triage_action": action,
                "risk": risk,
                "opportunity": opportunity,
                "created_at": j.created_at.isoformat(),
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
            }
        )
    return ok_response(
        history,
        request_id=get_request_id(request),
        meta={"count": len(history), "limit": limit, "offset": offset},
    )


@router.delete("/{company_id}")
def delete_company_data(
    company_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """DPDP/GDPR data deletion endpoint for authorized admins."""
    company = db.scalar(select(Company).where(Company.id == company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="COMPANY_DATA_DELETED",
            target_type="company",
            target_id=str(company.id),
            detail={"company_name": company.name},
            request_id=get_request_id(request),
        )
    )
    db.delete(company)
    db.commit()
    return ok_response({"deleted": True, "company_id": str(company_id)}, request_id=get_request_id(request))
