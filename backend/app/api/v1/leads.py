from __future__ import annotations

import csv
import io
import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.deps import can_access_all_records, enforce_rate_limit, get_authorized_lead, get_request_id, require_role
from app.core.config import get_settings
from app.db.models import AuditLog, Company, Lead, ResearchJob, TriageDecision, User
from app.db.session import get_db
from app.schemas.common import ok_response
from app.schemas.leads import CsvImportErrorItem, CsvImportResult, LeadCreate, LeadResponse, LeadUpdate
from app.services.orchestrator.intake import IdempotencyConflictError, intake_lead, intake_leads
from app.services.orchestrator.outbox import dispatch_after_response

router = APIRouter(prefix="/leads", tags=["leads"])

_FINISHED_JOB_STATUSES = ("COMPLETED", "PARTIAL")
_FAILED_JOB_STATUSES = ("FAILED", "CANCELLED")
_IMPORT_CHUNK = 200  # rows saved together
_IMPORT_MAX_ROWS = 2000  # each new row starts a research job
_IMPORT_MAX_BYTES = 5_000_000


def _leads_with_research(user: User):
    latest_job_stmt = (
        select(ResearchJob.id)
        .where(ResearchJob.company_id == Lead.company_id)
    )
    if not can_access_all_records(user):
        latest_job_stmt = latest_job_stmt.where(ResearchJob.created_by_user_id == user.id)
    latest_job = (
        latest_job_stmt
        .order_by(ResearchJob.created_at.desc(), ResearchJob.id.desc())
        .limit(1)
        .correlate(Lead)
        .scalar_subquery()
    )
    stmt = (
        select(Lead, ResearchJob.id, ResearchJob.status, TriageDecision.tier, TriageDecision.action, TriageDecision.rule_fired)
        .outerjoin(ResearchJob, ResearchJob.id == latest_job)
        .outerjoin(TriageDecision, TriageDecision.job_id == ResearchJob.id)
    )
    if not can_access_all_records(user):
        stmt = stmt.where(Lead.created_by_user_id == user.id)
    return stmt


def _serialize_lead(
    lead: Lead, job_id: uuid.UUID | None, job_status: str | None, tier: str | None, action: str | None,
    rule: str | None, *, include_contact: bool,
) -> dict:
    return LeadResponse(
        id=lead.id,
        company_id=lead.company_id,
        source=lead.source,
        company_name=lead.company_name,
        website=lead.website,
        contact_email=(lead.contact_email or None) if include_contact else None,
        country=lead.country,
        industry=lead.industry,
        status=lead.status,
        latest_job_id=job_id,
        latest_job_status=job_status,
        triage_tier=tier,
        triage_action=action,
        triage_rule=rule,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    ).model_dump(mode="json")


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_lead(
    body: LeadCreate,
    request: Request,
    background: BackgroundTasks,
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("lead_create", get_settings().rate_limit_research_per_min)),
    db: Session = Depends(get_db),
):
    req_id = get_request_id(request)
    try:
        outcome = intake_lead(
            db,
            company_name=body.company_name,
            website=body.website,
            business_email=body.business_email,
            country=body.country,
            industry=body.industry,
            notes=body.notes,
            source=body.source,
            idempotency_key=body.idempotency_key,
            depth=body.depth,
            created_by_user_id=user.id,
            request_id=req_id,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if outcome.deduplicated and body.idempotency_key:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Duplicate idempotency_key",
                "lead_id": str(outcome.lead.id),
                "job_id": str(outcome.job.id),
            },
        )
    db.commit()
    dispatch_after_response(background, db)
    settings = get_settings()
    if settings.celery_task_always_eager and settings.app_env == "test":
        db.expire_all()
        row = db.execute(_leads_with_research(user).where(Lead.id == outcome.lead.id)).one()
        db.commit()  # release the connection before returning
        payload = _serialize_lead(*row, include_contact=True)
    elif outcome.deduplicated:
        td = (
            db.scalar(select(TriageDecision).where(TriageDecision.job_id == outcome.job.id))
            if outcome.job.status in ("COMPLETED", "PARTIAL")
            else None
        )
        payload = _serialize_lead(
            outcome.lead,
            outcome.job.id,
            outcome.job.status,
            td.tier if td else None,
            td.action if td else None,
            td.rule_fired if td else None,
            include_contact=True,
        )
    else:
        payload = _serialize_lead(outcome.lead, outcome.job.id, outcome.job.status, None, None, None, include_contact=True)
    payload["deduplicated"] = outcome.deduplicated
    return ok_response(payload, request_id=req_id)


@router.get("")
def list_leads(
    request: Request,
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    country: str | None = Query(default=None),
    triage_tier: str | None = Query(default=None),
    research: Literal["active", "finished", "failed"] | None = Query(default=None, description="Split leads by how their latest research stands; active includes leads not researched yet"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    stmt = _leads_with_research(user).order_by(Lead.created_at.desc())
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Lead.company_name.ilike(like), Lead.website.ilike(like), Lead.industry.ilike(like)))
    if status_filter:
        stmt = stmt.where(Lead.status == status_filter)
    if country:
        stmt = stmt.where(Lead.country == country.upper())
    if triage_tier:
        stmt = stmt.where(TriageDecision.tier == triage_tier.upper())
    if research == "finished":
        stmt = stmt.where(ResearchJob.status.in_(_FINISHED_JOB_STATUSES))
    elif research == "failed":
        stmt = stmt.where(ResearchJob.status.in_(_FAILED_JOB_STATUSES))
    elif research == "active":
        stmt = stmt.where(or_(ResearchJob.status.is_(None), ResearchJob.status.notin_(_FINISHED_JOB_STATUSES + _FAILED_JOB_STATUSES)))

    rows = db.execute(stmt.offset(offset).limit(limit + 1)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    include_contact = user.role in ("admin", "manager", "analyst", "user")
    serialized = [_serialize_lead(*row, include_contact=include_contact) for row in rows]
    return ok_response(
        serialized,
        request_id=get_request_id(request),
        meta={"count": len(serialized), "has_more": has_more, "limit": limit, "offset": offset},
    )


@router.patch("/{lead_id}")
def update_lead(
    lead_id: uuid.UUID,
    body: LeadUpdate,
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    lead = get_authorized_lead(db, lead_id, user)
    if body.website is not None:
        lead.website = body.website
    if body.industry is not None:
        lead.industry = body.industry
    if body.notes is not None:
        lead.notes = body.notes
    if body.status is not None:
        lead.status = body.status
    db.commit()
    row = db.execute(_leads_with_research(user).where(Lead.id == lead.id)).one()
    return ok_response(_serialize_lead(*row, include_contact=True), request_id=get_request_id(request))


@router.delete("")
def delete_all_leads(
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    """Remove all leads visible to the user, their scoped research jobs, and orphaned companies."""
    unrestricted = can_access_all_records(user)
    leads_stmt = select(Lead.id, Lead.company_id)
    if not unrestricted:
        leads_stmt = leads_stmt.where(Lead.created_by_user_id == user.id)
    lead_rows = list(db.execute(leads_stmt).all())
    if not lead_rows:
        return ok_response(
            {"deleted": True, "deleted_lead_count": 0, "deleted_job_count": 0, "deleted_company_count": 0},
            request_id=get_request_id(request),
        )

    lead_ids = [lid for lid, _ in lead_rows]
    company_ids = list({cid for _, cid in lead_rows if cid is not None})

    jobs_stmt = select(ResearchJob.id).where(ResearchJob.lead_id.in_(lead_ids))
    if not unrestricted:
        jobs_stmt = jobs_stmt.where(ResearchJob.created_by_user_id == user.id)
    job_ids = list(db.scalars(jobs_stmt).all())
    if unrestricted and company_ids:
        company_job_ids = list(db.scalars(select(ResearchJob.id).where(ResearchJob.company_id.in_(company_ids))).all())
        job_ids = list({*job_ids, *company_job_ids})

    if job_ids:
        db.execute(delete(ResearchJob).where(ResearchJob.id.in_(job_ids)))
    db.execute(delete(Lead).where(Lead.id.in_(lead_ids)))

    orphan_company_ids: list[uuid.UUID] = []
    if company_ids:
        remaining_lead_cids = set(db.scalars(select(Lead.company_id).where(Lead.company_id.in_(company_ids))).all())
        remaining_job_cids = set(db.scalars(select(ResearchJob.company_id).where(ResearchJob.company_id.in_(company_ids))).all())
        orphan_company_ids = [cid for cid in company_ids if cid not in remaining_lead_cids and cid not in remaining_job_cids]
        if orphan_company_ids:
            db.execute(delete(Company).where(Company.id.in_(orphan_company_ids)))

    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="LEADS_BULK_DELETED",
            target_type="lead",
            target_id="all",
            detail={
                "deleted_lead_count": len(lead_ids),
                "deleted_job_count": len(job_ids),
                "deleted_company_count": len(orphan_company_ids),
            },
            request_id=get_request_id(request),
        )
    )
    db.commit()
    db.expire_all()
    return ok_response(
        {
            "deleted": True,
            "deleted_lead_count": len(lead_ids),
            "deleted_job_count": len(job_ids),
            "deleted_company_count": len(orphan_company_ids),
        },
        request_id=get_request_id(request),
    )


@router.delete("/{lead_id}")
def delete_lead(
    lead_id: uuid.UUID,
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    """Remove a lead, its lead-scoped research jobs, and its orphaned company if unreferenced."""
    lead = get_authorized_lead(db, lead_id, user)

    company_id = lead.company_id
    company_name = lead.company_name
    remaining_leads = (
        db.scalar(select(func.count(Lead.id)).where(Lead.company_id == company_id, Lead.id != lead.id)) or 0
    )

    jobs_stmt = select(ResearchJob.id).where(ResearchJob.lead_id == lead.id)
    if not can_access_all_records(user):
        jobs_stmt = jobs_stmt.where(ResearchJob.created_by_user_id == user.id)
    job_ids = list(db.scalars(jobs_stmt).all())
    if remaining_leads == 0 and can_access_all_records(user):
        company_job_ids = list(db.scalars(select(ResearchJob.id).where(ResearchJob.company_id == company_id)).all())
        job_ids = list({*job_ids, *company_job_ids})
    remaining_other_jobs = (
        db.scalar(
            select(func.count(ResearchJob.id)).where(
                ResearchJob.company_id == company_id,
                ResearchJob.id.notin_(job_ids) if job_ids else True,
            )
        )
        or 0
    )
    delete_company = remaining_leads == 0 and remaining_other_jobs == 0

    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="LEAD_DELETED",
            target_type="lead",
            target_id=str(lead.id),
            detail={
                "company_id": str(company_id),
                "company_name": company_name,
                "deleted_job_ids": [str(jid) for jid in job_ids],
                "company_deleted": delete_company,
            },
            request_id=get_request_id(request),
        )
    )

    if job_ids:
        db.execute(delete(ResearchJob).where(ResearchJob.id.in_(job_ids)))
    db.execute(delete(Lead).where(Lead.id == lead.id))
    if delete_company:
        db.execute(delete(Company).where(Company.id == company_id))
    db.commit()
    db.expire_all()

    return ok_response(
        {
            "deleted": True,
            "lead_id": str(lead_id),
            "company_id": str(company_id),
            "company_deleted": delete_company,
            "deleted_job_count": len(job_ids),
        },
        request_id=get_request_id(request),
    )


def _save_import_rows(
    db: Session, rows: list[tuple[int, LeadCreate]], errors: list[CsvImportErrorItem], *, user_id: uuid.UUID, request_id: str,
) -> list[tuple[uuid.UUID, uuid.UUID, bool]]:
    """(lead id, job id, already known) per saved row. Rows are saved and committed together. If the database refuses them, halve the list until only the bad rows are left out."""
    try:
        outcomes = intake_leads(db, [row for _, row in rows], source="csv", created_by_user_id=user_id, request_id=request_id)
        db.commit()
        return [(outcome.lead.id, outcome.job.id, outcome.deduplicated) for outcome in outcomes]
    except (DataError, IntegrityError):
        db.rollback()
    if len(rows) == 1:
        errors.append(CsvImportErrorItem(row=rows[0][0], error="The database could not save this row. Check for very long values or unusual characters."))
        return []
    middle = len(rows) // 2
    return [
        saved for part in (rows[:middle], rows[middle:])
        for saved in _save_import_rows(db, part, errors, user_id=user_id, request_id=request_id)
    ]


@router.post("/import", status_code=status.HTTP_202_ACCEPTED)
def import_leads_csv(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    user: User = Depends(require_role("analyst")),
    _rl: None = Depends(enforce_rate_limit("lead_import", get_settings().rate_limit_import_per_min)),
    db: Session = Depends(get_db),
):
    req_id = get_request_id(request)
    raw_bytes = file.file.read(_IMPORT_MAX_BYTES + 1)
    if len(raw_bytes) > _IMPORT_MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The CSV file is larger than 5 MB. Split it into smaller files.")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="CSV must be UTF-8 encoded")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="CSV file is empty or missing headers")

    errors: list[CsvImportErrorItem] = []
    valid: list[tuple[int, LeadCreate]] = []
    total_rows = 0
    for idx, row in enumerate(reader, start=2):
        total_rows += 1
        if total_rows > _IMPORT_MAX_ROWS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"The CSV file has more than {_IMPORT_MAX_ROWS} rows. Split it into smaller files. Nothing was imported.",
            )
        norm_row = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else "") for k, v in row.items() if k}
        try:
            valid.append((idx, LeadCreate(
                company_name=norm_row.get("company_name") or norm_row.get("company") or "",
                website=norm_row.get("website") or None,
                business_email=norm_row.get("business_email") or norm_row.get("email") or norm_row.get("contact_email") or None,
                country=norm_row.get("country") or "",
                industry=norm_row.get("industry") or None,
                notes=norm_row.get("notes") or None,
                source="csv",
            )))
        except ValidationError as exc:
            reasons = (f"{'.'.join(map(str, e['loc']))}: {e['msg'].removeprefix('Value error, ')}" for e in exc.errors())
            errors.append(CsvImportErrorItem(row=idx, error="; ".join(reasons)))

    user_id = user.id
    saved: list[tuple[uuid.UUID, uuid.UUID, bool]] = []
    for start in range(0, len(valid), _IMPORT_CHUNK):
        saved += _save_import_rows(db, valid[start:start + _IMPORT_CHUNK], errors, user_id=user_id, request_id=req_id)
    errors.sort(key=lambda item: item.row)
    lead_ids = [lead_id for lead_id, _, _ in saved]
    job_ids = [job_id for _, job_id, _ in saved]
    deduplicated_count = sum(known for _, _, known in saved)
    created_count = len(saved) - deduplicated_count
    dispatch_after_response(background, db)

    res = CsvImportResult(
        total_rows=total_rows,
        created_count=created_count,
        deduplicated_count=deduplicated_count,
        failed_count=len(errors),
        lead_ids=lead_ids,
        job_ids=job_ids,
        errors=errors,
    ).model_dump(mode="json")
    return ok_response(res, request_id=req_id)
