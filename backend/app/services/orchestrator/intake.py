from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, case, literal, select, text
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import AuditLog, Company, Lead, OutboxEvent, ResearchJob
from app.services.pipeline.normalization import extract_domain, normalize_company_name, normalize_website_url

logger = get_logger(__name__)


@dataclass
class IntakeOutcome:
    company: Company
    lead: Lead
    job: ResearchJob
    outbox_event: OutboxEvent | None
    deduplicated: bool


def compute_lead_idempotency_key(
    *,
    company_name: str,
    business_email: str | None,
    website: str | None,
    country: str,
    explicit_key: str | None = None,
) -> str:
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()[:128]
    norm_name = normalize_company_name(company_name)
    domain = extract_domain(website) or ""
    norm_email = (business_email or "").strip().lower()
    raw = f"{norm_name}|{domain}|{norm_email}|{country.strip().upper()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def intake_lead(
    db: Session,
    *,
    company_name: str,
    website: str | None,
    business_email: str | None = None,
    country: str,
    industry: str | None = None,
    notes: str | None = None,
    source: str = "ui",
    idempotency_key: str | None = None,
    depth: str = "standard",
    created_by_user_id: uuid.UUID | None = None,
    request_id: str = "-",
) -> IntakeOutcome:
    """
    Validate/normalize lead, deduplicate company & lead, create idempotent ResearchJob,
    and record a Transactional Outbox event in the same DB transaction.
    """
    idem_key = compute_lead_idempotency_key(
        company_name=company_name,
        business_email=business_email,
        website=website,
        country=country,
        explicit_key=idempotency_key,
    )
    norm_name = normalize_company_name(company_name)
    norm_url = normalize_website_url(website)
    domain = extract_domain(norm_url)
    country = country.strip().upper()
    # Locks must be held before the lookup below starts, so they cannot be part of it.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lead)), pg_advisory_xact_lock(hashtext(:company))"),
            {"lead": f"ve-lead:{idem_key}", "company": f"ve-company:{norm_name}:{country}"},
        )

    # 1. Lead-level idempotency check and company lookup in one trip; a company with the same domain wins.
    one_row = select(literal(1).label("one")).subquery()
    existing_lead, company = db.execute(
        select(Lead, Company)
        .select_from(one_row)
        .outerjoin(Lead, Lead.idempotency_key == idem_key)
        .outerjoin(Company, and_(Company.normalized_name == norm_name, Company.country == country))
        .order_by(case((Company.domain == domain, 0), else_=1), Company.created_at)
        .limit(1)
    ).one()
    if existing_lead is not None:
        existing_job = db.scalar(
            select(ResearchJob)
            .where(ResearchJob.lead_id == existing_lead.id)
            .order_by(ResearchJob.created_at.desc())
            .limit(1)
        )
        if existing_job is not None:
            return IntakeOutcome(
                company=existing_lead.company,
                lead=existing_lead,
                job=existing_job,
                outbox_event=None,
                deduplicated=True,
            )

    # 2. Create the company if needed (an existing one is reused to preserve research history)
    if company is None:
        company = Company(
            name=company_name.strip(),
            normalized_name=norm_name,
            domain=domain,
            country=country,
            industry=industry.strip() if industry else None,
        )
        db.add(company)
        db.flush()
    else:
        if domain and not company.domain:
            company.domain = domain
        if industry and not company.industry:
            company.industry = industry.strip()

    # 3. Create Lead
    lead = Lead(
        company_id=company.id,
        source=source,
        company_name=company_name.strip(),
        website=norm_url,
        contact_email=(business_email or "").strip().lower(),
        country=country,
        industry=industry.strip() if industry else None,
        notes=notes,
        status="RESEARCHING",
        idempotency_key=idem_key,
        created_by_user_id=created_by_user_id,
    )
    db.add(lead)
    db.flush()

    # 4. Create idempotent ResearchJob + Transactional OutboxEvent
    now_iso = datetime.now(timezone.utc).isoformat()
    job_idem = f"job:{idem_key}"
    job = ResearchJob(
        company_id=company.id,
        lead_id=lead.id,
        status="QUEUED",
        depth=depth,
        progress_pct=0,
        current_stage="QUEUED",
        execution_id=uuid.uuid4().hex,
        request_id=request_id,
        idempotency_key=job_idem,
        partial_results={"_lifecycle": {"received_at": now_iso, "queued_at": now_iso}},
    )
    db.add(job)
    db.flush()

    outbox = OutboxEvent(
        job_id=job.id,
        event_type="RESEARCH_JOB_CREATED",
        payload={"job_id": str(job.id), "company_id": str(company.id), "execution_id": job.execution_id},
        delivery_status="PENDING",
    )
    db.add(outbox)
    db.add(
        AuditLog(
            user_id=created_by_user_id,
            actor=str(created_by_user_id or source),
            action="LEAD_INTAKE",
            target_type="lead",
            target_id=str(lead.id),
            detail={"company_id": str(company.id), "job_id": str(job.id), "source": source},
            request_id=request_id,
        )
    )
    db.flush()

    return IntakeOutcome(company=company, lead=lead, job=job, outbox_event=outbox, deduplicated=False)


def create_manual_research_job(
    db: Session,
    *,
    company: Company,
    lead_id: uuid.UUID | None = None,
    depth: str = "standard",
    idempotency_key: str | None = None,
    request_id: str = "-",
    user_id: uuid.UUID | None = None,
) -> tuple[ResearchJob, OutboxEvent | None, bool]:
    """Create a manual or re-research job while preserving prior research history."""
    if idempotency_key:
        existing = db.scalar(select(ResearchJob).where(ResearchJob.idempotency_key == idempotency_key))
        if existing is not None:
            return existing, None, True

    now_iso = datetime.now(timezone.utc).isoformat()
    job = ResearchJob(
        company_id=company.id,
        lead_id=lead_id,
        status="QUEUED",
        depth=depth,
        progress_pct=0,
        current_stage="QUEUED",
        execution_id=uuid.uuid4().hex,
        request_id=request_id,
        idempotency_key=idempotency_key or f"manual:{company.id}:{uuid.uuid4().hex}",
        partial_results={"_lifecycle": {"received_at": now_iso, "queued_at": now_iso}},
    )
    db.add(job)
    db.flush()

    outbox = OutboxEvent(
        job_id=job.id,
        event_type="RESEARCH_JOB_CREATED",
        payload={"job_id": str(job.id), "company_id": str(company.id), "execution_id": job.execution_id},
        delivery_status="PENDING",
    )
    db.add(outbox)
    db.add(
        AuditLog(
            user_id=user_id,
            actor=str(user_id or "system"),
            action="RESEARCH_STARTED",
            target_type="research_job",
            target_id=str(job.id),
            detail={"company_id": str(company.id), "depth": depth},
            request_id=request_id,
        )
    )
    db.flush()
    return job, outbox, False
