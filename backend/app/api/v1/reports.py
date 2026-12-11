from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.db.models import AuditLog, Company, Conflict, Evidence, ResearchJob, RiskFlag, Scorecard, TriageDecision, User
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.pipeline.reports import build_report_payload, render_markdown_report, render_pdf_report

router = APIRouter(prefix="/reports", tags=["reports"])


def _load_report_payload(db: Session, job_id: uuid.UUID) -> tuple[Company, dict]:
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    company = db.scalar(select(Company).where(Company.id == job.company_id))
    if company is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Company not found")

    sc = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id))
    td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id))
    ev = list(db.scalars(select(Evidence).where(Evidence.job_id == job.id)).all())
    conflicts = list(db.scalars(select(Conflict).where(Conflict.job_id == job.id)).all())
    rfs = list(db.scalars(select(RiskFlag).where(RiskFlag.job_id == job.id)).all())
    payload = build_report_payload(
        company=company,
        job=job,
        scorecard=sc,
        triage=td,
        evidence_items=ev,
        conflicts=conflicts,
        risk_flags=rfs,
    )
    return company, payload


@router.get("/{job_id}/json")
def export_report_json(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    _, payload = _load_report_payload(db, job_id)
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
    return ok_response(payload, request_id=get_request_id(request))


@router.get("/{job_id}/markdown")
def export_report_markdown(
    job_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    company, payload = _load_report_payload(db, job_id)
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
    company, payload = _load_report_payload(db, job_id)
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
