from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import can_access_all_records, get_request_id, require_role
from app.db.models import AuditLog, Company, ResearchJob, User
from app.schemas.reports import CompanyReport
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.pipeline.report_content import FINALIZED, load_company_report
from app.services.pipeline.reports import render_markdown_report, render_pdf_report

router = APIRouter(prefix="/reports", tags=["reports"])


def load_finalized_report(db: Session, job_id: uuid.UUID, *, user: User | None = None) -> tuple[Company, CompanyReport]:
    row = db.execute(
        select(ResearchJob, Company).outerjoin(Company, Company.id == ResearchJob.company_id).where(ResearchJob.id == job_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    job, company = row
    if user is not None and not can_access_all_records(user) and job.created_by_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    if job.status not in FINALIZED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Research has no finalized report for the current execution")
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")

    return company, load_company_report(db, job, company)


@router.get("/{job_id}/json")
def export_report_json(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    _, payload = load_finalized_report(db, job_id, user=user)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="REPORT_EXPORT_JSON",
            target_type="research_job",
            target_id=str(job_id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response(payload.model_dump(mode="json"), request_id=get_request_id(request))


@router.get("/{job_id}/markdown")
def export_report_markdown(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company, payload = load_finalized_report(db, job_id, user=user)
    md = render_markdown_report(payload)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="REPORT_EXPORT_MARKDOWN",
            target_type="research_job",
            target_id=str(job_id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    filename = f"{company.normalized_name.replace(' ', '_')}_report.md"
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{job_id}/pdf")
def export_report_pdf(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company, payload = load_finalized_report(db, job_id, user=user)
    pdf_bytes = render_pdf_report(payload)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="REPORT_EXPORT_PDF",
            target_type="research_job",
            target_id=str(job_id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    filename = f"{company.normalized_name.replace(' ', '_')}_report.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
