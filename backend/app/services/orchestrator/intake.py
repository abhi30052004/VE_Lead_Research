from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import and_, bindparam, case, insert, inspect, literal, select, text
from sqlalchemy.orm import Session, make_transient_to_detached

from app.core.logging import get_logger
from app.db.base import Base
from app.db.models import AuditLog, Company, Lead, OutboxEvent, ResearchJob
from app.schemas.leads import LeadCreate
from app.services.pipeline.normalization import extract_domain, normalize_company_name, normalize_website_url

logger = get_logger(__name__)


@dataclass
class IntakeOutcome:
    company: Company
    lead: Lead
    job: ResearchJob
    outbox_event: OutboxEvent | None
    deduplicated: bool


class IdempotencyConflictError(ValueError):
    """Raised when an explicit idempotency key is reused by another actor or with a different payload."""


def _find_matching_company(same_name: Sequence[Company], domain: str | None) -> Company | None:
    """Match an existing same-name company only when domains match or no conflicting domain exists."""
    if not same_name:
        return None
    if domain:
        exact = next((c for c in same_name if c.domain == domain), None)
        if exact is not None:
            return exact
        return next((c for c in same_name if not c.domain), None)
    return same_name[0]


def compute_lead_idempotency_key(
    *,
    company_name: str,
    business_email: str | None,
    website: str | None,
    country: str,
    explicit_key: str | None = None,
    created_by_user_id: uuid.UUID | None = None,
) -> str:
    owner_scope = str(created_by_user_id) if created_by_user_id is not None else ""
    if explicit_key and explicit_key.strip():
        raw_explicit = f"lead|{owner_scope}|{explicit_key.strip()}"
        return hashlib.sha256(raw_explicit.encode("utf-8")).hexdigest()
    norm_name = normalize_company_name(company_name)
    domain = extract_domain(website) or ""
    norm_email = (business_email or "").strip().lower()
    raw = f"{owner_scope}|{norm_name}|{domain}|{norm_email}|{country.strip().upper()}" if owner_scope else f"{norm_name}|{domain}|{norm_email}|{country.strip().upper()}"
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
        created_by_user_id=created_by_user_id,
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

    # 1. Lead-level idempotency check and domain-safe same-name company lookup
    existing_lead = db.scalar(select(Lead).where(Lead.idempotency_key == idem_key).limit(1))
    if existing_lead is not None:
        if created_by_user_id is not None and existing_lead.created_by_user_id != created_by_user_id:
            raise IdempotencyConflictError("Idempotency key belongs to another user")
        if idempotency_key and idempotency_key.strip():
            existing_domain = extract_domain(existing_lead.website)
            if (
                normalize_company_name(existing_lead.company_name) != norm_name
                or existing_lead.country.strip().upper() != country
                or (domain or "") != (existing_domain or "")
            ):
                raise IdempotencyConflictError("Idempotency key cannot be reused with a different lead payload")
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

    same_name_companies = list(
        db.scalars(
            select(Company)
            .where(and_(Company.normalized_name == norm_name, Company.country == country))
            .order_by(case((Company.domain == domain, 0), else_=1), Company.created_at)
        )
    )
    company = _find_matching_company(same_name_companies, domain)

    # 2. Create the company if needed (an existing one is reused to preserve research history)
    new_records: list[Base] = []
    if company is None:
        company = Company(
            id=uuid.uuid4(),
            name=company_name.strip(),
            normalized_name=norm_name,
            domain=domain,
            country=country,
            industry=industry.strip() if industry else None,
        )
        new_records.append(company)
    else:
        if domain and not company.domain:
            company.domain = domain
        if industry and not company.industry:
            company.industry = industry.strip()

    # 3. Lead, job, outbox event and audit record, parents first
    outcome, audit = _new_intake(
        company, company_name=company_name, norm_url=norm_url, business_email=business_email, country=country, industry=industry,
        notes=notes, source=source, idem_key=idem_key, depth=depth, created_by_user_id=created_by_user_id, request_id=request_id,
    )
    _save_in_one_trip(db, [*new_records, outcome.lead, outcome.job, outcome.outbox_event, audit])
    return outcome


def _save_in_one_trip(db: Session, records: Sequence[Base]) -> None:
    """
    Insert records of different tables, parents first. PostgreSQL gets one statement, because each trip to Neon is slow.

    PostgreSQL checks foreign keys when the statement ends, so the parents may be part of it.
    """
    if db.get_bind().dialect.name != "postgresql":
        for record in records:
            db.add(record)
            db.flush()
        return

    db.flush()  # sends pending changes to an existing company; no trip when there are none
    inserts = []
    for n, record in enumerate(records):
        values = {}
        for attr in inspect(type(record)).column_attrs:
            column = attr.columns[0]
            if getattr(record, attr.key) is None and column.default is not None:
                setattr(record, attr.key, column.default.arg(None) if column.default.is_callable else column.default.arg)
            # Each table has an id, a created_at and so on, so the parameter names need a prefix.
            values[column] = bindparam(f"r{n}_{column.key}", getattr(record, attr.key), type_=column.type)
        inserts.append(insert(type(record).__table__).values(values))
    *parents, last = inserts
    db.execute(last.add_cte(*(stmt.cte(f"saved_{n}") for n, stmt in enumerate(parents))))
    for record in records:
        make_transient_to_detached(record)
        db.add(record)


def _new_intake(
    company: Company, *, company_name: str, norm_url: str | None, business_email: str | None, country: str, industry: str | None,
    notes: str | None, source: str, idem_key: str, depth: str, created_by_user_id: uuid.UUID | None, request_id: str,
) -> tuple[IntakeOutcome, AuditLog]:
    """Build the records of one new lead without touching the database. `company` must already have an id."""
    now_iso = datetime.now(timezone.utc).isoformat()
    lead = Lead(
        id=uuid.uuid4(),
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
    job = ResearchJob(
        id=uuid.uuid4(),
        company_id=company.id,
        lead_id=lead.id,
        created_by_user_id=created_by_user_id,
        status="QUEUED",
        depth=depth,
        progress_pct=0,
        current_stage="QUEUED",
        execution_id=uuid.uuid4().hex,
        request_id=request_id,
        idempotency_key=f"job:{idem_key}",
        partial_results={"_lifecycle": {"received_at": now_iso, "queued_at": now_iso}},
    )
    outbox = OutboxEvent(
        job_id=job.id,
        event_type="RESEARCH_JOB_CREATED",
        payload={"job_id": str(job.id), "company_id": str(company.id), "execution_id": job.execution_id},
        delivery_status="PENDING",
    )
    audit = AuditLog(
        user_id=created_by_user_id,
        actor=str(created_by_user_id or source),
        action="LEAD_INTAKE",
        target_type="lead",
        target_id=str(lead.id),
        detail={"company_id": str(company.id), "job_id": str(job.id), "source": source},
        request_id=request_id,
    )
    return IntakeOutcome(company=company, lead=lead, job=job, outbox_event=outbox, deduplicated=False), audit


def intake_leads(
    db: Session, rows: Sequence[LeadCreate], *, source: str, created_by_user_id: uuid.UUID | None = None, request_id: str = "-",
) -> list[IntakeOutcome]:
    """
    `intake_lead` for many rows, with the same matching rules but a fixed number of database trips.

    The caller commits. One refused row fails the whole call, so the caller decides how to split it.
    """
    keys = [compute_lead_idempotency_key(company_name=r.company_name, business_email=r.business_email, website=r.website,
                                         country=r.country, explicit_key=r.idempotency_key, created_by_user_id=created_by_user_id) for r in rows]
    names = [(normalize_company_name(r.company_name), r.country.strip().upper()) for r in rows]
    if db.get_bind().dialect.name == "postgresql":
        # Leads before companies, as intake_lead does, and each set in one fixed order, so two imports cannot block each other.
        for wanted in ({f"ve-lead:{key}" for key in keys}, {f"ve-company:{name}:{country}" for name, country in names}):
            db.execute(
                text("SELECT pg_advisory_xact_lock(k) FROM (SELECT DISTINCT hashtext(x) AS k FROM unnest(CAST(:wanted AS text[])) AS x ORDER BY k) AS ordered"),
                {"wanted": sorted(wanted)},
            )

    known: dict[str, IntakeOutcome] = {}
    for lead, job, company in db.execute(
        select(Lead, ResearchJob, Company)
        .join(ResearchJob, ResearchJob.lead_id == Lead.id)
        .join(Company, Company.id == Lead.company_id)
        .where(Lead.idempotency_key.in_(set(keys)))
        .order_by(ResearchJob.created_at.desc())
    ):
        known.setdefault(lead.idempotency_key, IntakeOutcome(company=company, lead=lead, job=job, outbox_event=None, deduplicated=True))
    companies: dict[tuple[str, str], list[Company]] = defaultdict(list)
    for company in db.scalars(
        select(Company).where(Company.normalized_name.in_({name for name, _ in names})).order_by(Company.created_at)
    ):
        companies[company.normalized_name, company.country].append(company)

    outcomes: list[IntakeOutcome] = []
    new_companies: list[Company] = []
    new: list[tuple[IntakeOutcome, AuditLog]] = []
    for row, key, name in zip(rows, keys, names):
        if key in known:
            outcomes.append(known[key])
            continue
        norm_url = normalize_website_url(row.website)
        domain = extract_domain(norm_url)
        same_name = companies[name]
        company = _find_matching_company(same_name, domain)
        if company is None:
            company = Company(id=uuid.uuid4(), name=row.company_name.strip(), normalized_name=name[0], domain=domain, country=name[1],
                              industry=row.industry.strip() if row.industry else None)
            same_name.append(company)
            new_companies.append(company)
        else:
            if domain and not company.domain:
                company.domain = domain
            if row.industry and not company.industry:
                company.industry = row.industry.strip()
        outcome, audit = _new_intake(
            company, company_name=row.company_name, norm_url=norm_url, business_email=row.business_email, country=name[1],
            industry=row.industry, notes=row.notes, source=source, idem_key=key, depth=row.depth,
            created_by_user_id=created_by_user_id, request_id=request_id,
        )
        new.append((outcome, audit))
        outcomes.append(outcome)
        known[key] = IntakeOutcome(outcome.company, outcome.lead, outcome.job, None, True)  # the same row again in this file

    for saved_together in (
        new_companies, [o.lead for o, _ in new], [o.job for o, _ in new], [record for o, audit in new for record in (o.outbox_event, audit)],
    ):
        db.add_all(saved_together)
        db.flush()
    return outcomes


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
    scoped_key = (
        hashlib.sha256(f"manual|{user_id or ''}|{company.id}|{idempotency_key.strip()}".encode("utf-8")).hexdigest()
        if idempotency_key and idempotency_key.strip()
        else None
    )
    if scoped_key:
        existing = db.scalar(select(ResearchJob).where(ResearchJob.idempotency_key == scoped_key))
        if existing is not None:
            if user_id is not None and existing.created_by_user_id != user_id:
                raise IdempotencyConflictError("Idempotency key belongs to another user")
            if existing.company_id != company.id or existing.depth != depth:
                raise IdempotencyConflictError("Idempotency key cannot be reused with different research parameters")
            return existing, None, True

    now_iso = datetime.now(timezone.utc).isoformat()
    job = ResearchJob(
        company_id=company.id,
        lead_id=lead_id,
        created_by_user_id=user_id,
        status="QUEUED",
        depth=depth,
        progress_pct=0,
        current_stage="QUEUED",
        execution_id=uuid.uuid4().hex,
        request_id=request_id,
        idempotency_key=scoped_key or f"manual:{company.id}:{uuid.uuid4().hex}",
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
