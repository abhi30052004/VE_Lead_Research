from __future__ import annotations

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import can_access_all_records, get_request_id, require_role
from app.db.models import AuditLog, Company, ResearchJob, User
from app.schemas.reports import CompanyReport
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.pipeline.report_content import FINALIZED, load_company_report
from app.services.pipeline.reports import (
    build_export_filename,
    render_docx_report,
    render_markdown_report,
    render_pdf_report,
)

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


def _report_headers(company: Company, payload: CompanyReport, ext: str) -> dict[str, str]:
    research_dt = (
        payload.research_metadata.research_date
        if payload.research_metadata
        else (payload.job.completed_at or payload.generated_at)
    )
    filename = build_export_filename(company.name or company.normalized_name, research_dt, ext)
    ascii_fallback = filename.encode("ascii", "ignore").decode("ascii").strip("_") or f"Company_Intelligence_Report.{ext}"
    return {
        "Content-Disposition": f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(filename)}',
        "Cache-Control": "no-store",
    }


def _record_export_audit(db: Session, *, user: User, action: str, job_id: uuid.UUID, request: Request) -> None:
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action=action,
            target_type="research_job",
            target_id=str(job_id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()


@router.get("/{job_id}/markdown")
def export_report_markdown(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company, payload = load_finalized_report(db, job_id, user=user)
    md = render_markdown_report(payload)
    _record_export_audit(db, user=user, action="REPORT_EXPORT_MARKDOWN", job_id=job_id, request=request)
    return Response(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers=_report_headers(company, payload, "md"),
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
    _record_export_audit(db, user=user, action="REPORT_EXPORT_PDF", job_id=job_id, request=request)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers=_report_headers(company, payload, "pdf"),
    )


@router.get("/{job_id}/docx")
def export_report_docx(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company, payload = load_finalized_report(db, job_id, user=user)
    docx_bytes = render_docx_report(payload)
    _record_export_audit(db, user=user, action="REPORT_EXPORT_DOCX", job_id=job_id, request=request)
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers=_report_headers(company, payload, "docx"),
    )
