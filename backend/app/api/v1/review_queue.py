from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.v1.deps import can_access_all_records, get_request_id, require_role
from app.db.models import Company, ResearchJob, Scorecard, TriageDecision, User
from app.db.session import get_db
from app.schemas.common import ok_response

router = APIRouter(prefix="/review-queue", tags=["review-queue"])


@router.get("")
def list_review_queue(
    request: Request,
    tier: str | None = Query(default=None),
    insufficient_data: bool | None = Query(default=None),
    job_status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = (
        select(TriageDecision, Company.name, Company.domain, Company.country, ResearchJob.status,
               Scorecard.risk, Scorecard.identity_confidence, Scorecard.research_coverage)
        .join(ResearchJob, ResearchJob.id == TriageDecision.job_id)
        .outerjoin(Company, Company.id == TriageDecision.company_id)
        .outerjoin(Scorecard, Scorecard.job_id == TriageDecision.job_id)
        .where(ResearchJob.status.in_(["COMPLETED", "PARTIAL"]))
        .where(or_(TriageDecision.tier.in_(["MEDIUM", "HIGH"]), TriageDecision.insufficient_data.is_(True)))
        .order_by(TriageDecision.updated_at.desc(), TriageDecision.id.desc())
    )
    if not can_access_all_records(user):
        stmt = stmt.where(ResearchJob.created_by_user_id == user.id)
    if tier:
        stmt = stmt.where(TriageDecision.tier == tier.upper())
    if insufficient_data is not None:
        stmt = stmt.where(TriageDecision.insufficient_data.is_(insufficient_data))
    if job_status:
        stmt = stmt.where(ResearchJob.status == job_status.upper())

    items = []
    for td, name, domain, country, job_status, risk, identity, coverage in db.execute(stmt.offset(offset).limit(limit)):
        items.append(
            {
                "job_id": str(td.job_id),
                "company_id": str(td.company_id),
                "company_name": name or "Unknown",
                "domain": domain,
                "country": country or "",
                "job_status": job_status,
                "tier": td.tier,
                "action": td.action,
                "insufficient_data": td.insufficient_data,
                "rule_fired": td.rule_fired,
                "decided_by": td.decided_by,
                "is_override": td.is_override,
                "override_reason": td.override_reason,
                "risk": risk,
                "identity_confidence": identity,
                "research_coverage": coverage,
                "updated_at": td.updated_at.isoformat(),
            }
        )
    return ok_response(
        items,
        request_id=get_request_id(request),
        meta={"count": len(items), "limit": limit, "offset": offset},
    )
