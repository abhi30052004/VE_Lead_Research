from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.db.models import Company, ResearchJob, Scorecard, TriageDecision, User
from app.db.session import get_db
from app.schemas.common import ok_response

router = APIRouter(prefix="/review-queue", tags=["review-queue"])


@router.get("")
def list_review_queue(
    request: Request,
    tier: str | None = Query(default=None),
    insufficient_data: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = (
        select(TriageDecision)
        .where(or_(TriageDecision.tier.in_(["MEDIUM", "HIGH"]), TriageDecision.insufficient_data.is_(True)))
        .order_by(TriageDecision.updated_at.desc())
    )
    if tier:
        stmt = stmt.where(TriageDecision.tier == tier.upper())
    if insufficient_data is not None:
        stmt = stmt.where(TriageDecision.insufficient_data.is_(insufficient_data))

    decisions = list(db.scalars(stmt.limit(limit)).all())
    items = []
    for td in decisions:
        comp = db.scalar(select(Company).where(Company.id == td.company_id))
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == td.job_id))
        sc = db.scalar(select(Scorecard).where(Scorecard.job_id == td.job_id))
        items.append(
            {
                "job_id": str(td.job_id),
                "company_id": str(td.company_id),
                "company_name": comp.name if comp else "Unknown",
                "domain": comp.domain if comp else None,
                "country": comp.country if comp else "",
                "job_status": job.status if job else None,
                "tier": td.tier,
                "action": td.action,
                "insufficient_data": td.insufficient_data,
                "rule_fired": td.rule_fired,
                "decided_by": td.decided_by,
                "is_override": td.is_override,
                "override_reason": td.override_reason,
                "risk": sc.risk if sc else None,
                "identity_confidence": sc.identity_confidence if sc else None,
                "research_coverage": sc.research_coverage if sc else None,
                "updated_at": td.updated_at.isoformat(),
            }
        )
    return ok_response(items, request_id=get_request_id(request))
