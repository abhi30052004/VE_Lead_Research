from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.db.models import (
    AuditLog,
    Company,
    Conflict,
    Evidence,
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

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("")
def list_companies(
    request: Request,
    q: str | None = Query(default=None),
    country: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = select(Company).order_by(Company.updated_at.desc())
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Company.name.ilike(like), Company.domain.ilike(like)))
    if country:
        stmt = stmt.where(Company.country == country.upper())
    companies = list(db.scalars(stmt.limit(limit)).all())
    items = []
    for c in companies:
        latest_job = db.scalar(
            select(ResearchJob).where(ResearchJob.company_id == c.id).order_by(ResearchJob.created_at.desc())
        )
        triage = db.scalar(select(TriageDecision).where(TriageDecision.job_id == latest_job.id)) if latest_job else None
        scorecard = db.scalar(select(Scorecard).where(Scorecard.job_id == latest_job.id)) if latest_job else None
        items.append(
            {
                "id": str(c.id),
                "name": c.name,
                "domain": c.domain,
                "country": c.country,
                "industry": c.industry,
                "latest_job_id": str(latest_job.id) if latest_job else None,
                "latest_job_status": latest_job.status if latest_job else None,
                "triage_tier": triage.tier if triage else None,
                "triage_action": triage.action if triage else None,
                "risk_score": scorecard.risk if scorecard else None,
                "opportunity_score": scorecard.opportunity if scorecard else None,
                "updated_at": c.updated_at.isoformat(),
            }
        )
    return ok_response(items, request_id=get_request_id(request))


@router.get("/{company_id}")
def get_company_intelligence(
    company_id: uuid.UUID,
    request: Request,
    job_id: uuid.UUID | None = Query(default=None),
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company = db.scalar(select(Company).where(Company.id == company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")

    if job_id:
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id, ResearchJob.company_id == company_id))
    else:
        job = db.scalar(
            select(ResearchJob).where(ResearchJob.company_id == company_id).order_by(ResearchJob.created_at.desc())
        )

    if job is None:
        return ok_response(
            {
                "company": {
                    "id": str(company.id),
                    "name": company.name,
                    "domain": company.domain,
                    "country": company.country,
                    "industry": company.industry,
                },
                "latest_job": None,
            },
            request_id=get_request_id(request),
        )

    snapshots = list(db.scalars(select(WebsiteSnapshot).where(WebsiteSnapshot.job_id == job.id)).all())
    reg_records = list(db.scalars(select(RegistryRecord).where(RegistryRecord.job_id == job.id)).all())
    socials = list(db.scalars(select(SocialProfile).where(SocialProfile.job_id == job.id)).all())
    conflicts = list(db.scalars(select(Conflict).where(Conflict.job_id == job.id)).all())
    risk_flags = list(db.scalars(select(RiskFlag).where(RiskFlag.job_id == job.id)).all())
    evidence = list(db.scalars(select(Evidence).where(Evidence.job_id == job.id).order_by(Evidence.retrieved_at.asc())).all())
    scorecard = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id))
    factors = list(db.scalars(select(ScoreFactor).where(ScoreFactor.scorecard_id == scorecard.id)).all()) if scorecard else []
    triage = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id))

    reg_payload = []
    for rr in reg_records:
        offs = list(db.scalars(select(Officer).where(Officer.registry_record_id == rr.id)).all())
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
            "company": {
                "id": str(company.id),
                "name": company.name,
                "domain": company.domain,
                "country": company.country,
                "industry": company.industry,
            },
            "job": {
                "id": str(job.id),
                "status": job.status,
                "depth": job.depth,
                "progress_pct": job.progress_pct,
                "current_stage": job.current_stage,
                "retry_count": job.retry_count,
                "execution_id": job.execution_id,
                "partial_results": job.partial_results,
                "created_at": job.created_at.isoformat(),
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            },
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
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company = db.scalar(select(Company).where(Company.id == company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")

    jobs = list(
        db.scalars(
            select(ResearchJob)
            .where(ResearchJob.company_id == company_id)
            .order_by(ResearchJob.created_at.desc())
        ).all()
    )
    history = []
    for j in jobs:
        sc = db.scalar(select(Scorecard).where(Scorecard.job_id == j.id))
        td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == j.id))
        ev_count = db.query(Evidence).filter(Evidence.job_id == j.id).count()
        history.append(
            {
                "job_id": str(j.id),
                "status": j.status,
                "depth": j.depth,
                "retry_count": j.retry_count,
                "execution_id": j.execution_id,
                "evidence_count": ev_count,
                "triage_tier": td.tier if td else None,
                "triage_action": td.action if td else None,
                "risk": sc.risk if sc else None,
                "opportunity": sc.opportunity if sc else None,
                "created_at": j.created_at.isoformat(),
                "completed_at": j.completed_at.isoformat() if j.completed_at else None,
            }
        )
    return ok_response(history, request_id=get_request_id(request))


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
