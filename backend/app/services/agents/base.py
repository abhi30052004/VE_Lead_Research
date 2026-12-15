from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from app.services.providers.source_roles import classify_source

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language, sanitize_untrusted_text
from app.db.models import Evidence, ResearchJob
from app.services.pipeline.curator import is_source_stale, normalize_source_url, rank_source_authority
from app.services.pipeline.run_scope import current_run_cutoff


def registry_excerpt(res: Any) -> str:
    """One wording for a registry record, so entity resolution and A2 share a single evidence row."""
    return (
        f"Legal name: {res.legal_name or 'N/A'} | Record ID: {res.registration_number or 'N/A'} | "
        f"Status: {res.legal_status or 'N/A'} | Address: {res.registered_address or 'N/A'}"
    )


def _same_evidence_this_run(
    db: Session, *, job_id: uuid.UUID, normalized_url: str, source_type: str, verification_status: str, excerpt: str
) -> Evidence | None:
    """A row already holding this exact observation. Any difference in content or status is new evidence."""
    stmt = select(Evidence).where(Evidence.job_id == job_id, Evidence.normalized_url == normalized_url)
    job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
    if job is not None:
        # Rows from before a retry belong to the earlier run's audit trail.
        stmt = stmt.where(Evidence.retrieved_at >= current_run_cutoff(job))
    wanted = (normalized_url, source_type, verification_status, excerpt)
    for row in db.scalars(stmt).all():
        if (row.normalized_url, row.source_type, row.verification_status, row.excerpt) == wanted:
            return row
    return None


def create_evidence(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    agent: str,
    title: str,
    summary: str,
    url: str,
    source_type: str,
    excerpt: str = "",
    verification_status: str = "PARTIALLY_VERIFIED",
    confidence: float = 0.7,
    related_score_factor: str | None = None,
    is_primary_source: bool = False,
    published_at: datetime | None = None,
    source_entity: str | None = None,
    target_entity: str | None = None,
    provider: str | None = None,
    entity_matches: bool = True,
) -> Evidence:
    """Persist an immutable, job-versioned Evidence record, or return the one this run already has."""
    if not entity_matches:
        raise ValueError("Evidence belongs to an unrelated legal entity")
    safe_summary = enforce_legal_safe_language(sanitize_untrusted_text(summary, max_len=1500))
    safe_excerpt = sanitize_untrusted_text(excerpt, max_len=1200)
    content_hash = hashlib.sha256(f"{url}|{title}|{safe_excerpt}".encode("utf-8")).hexdigest()
    normalized_url = normalize_source_url(url)[:1024]

    existing = _same_evidence_this_run(
        db, job_id=job_id, normalized_url=normalized_url, source_type=source_type[:64],
        verification_status=verification_status, excerpt=safe_excerpt,
    )
    if existing is not None:
        if existing.published_at is None and published_at is not None:
            existing.published_at = published_at
            existing.is_stale = is_source_stale(published_at)
            db.flush()
        return existing

    ev = Evidence(
        company_id=company_id,
        job_id=job_id,
        agent=agent,
        title=sanitize_untrusted_text(title, max_len=250) or "Untitled Evidence",
        summary=safe_summary,
        url=url[:1024],
        source_type=source_type[:64],
        source_role=classify_source(url, source_type),
        target_entity=(target_entity or str(company_id))[:255],
        source_entity=(source_entity or "UNKNOWN")[:255],
        provider=(provider or next((name for name in ("tavily", "wikidata", "wikipedia", "gleif", "companies_house", "sec_edgar", "gdelt", "duckduckgo", "rdap") if name in source_type), "public_http"))[:64],
        routing_version=2,
        eligible_for_research=True,
        published_at=published_at,
        retrieved_at=datetime.now(timezone.utc),
        excerpt=safe_excerpt,
        verification_status=verification_status,
        confidence=round(max(0.0, min(1.0, confidence)), 2),
        related_score_factor=related_score_factor,
        is_primary_source=is_primary_source,
        content_hash=content_hash,
        normalized_url=normalized_url,
        authority_rank=rank_source_authority(claim_type="general", source_type=source_type, url=url, is_primary_source=is_primary_source),
        is_stale=is_source_stale(published_at),
    )
    db.add(ev)
    db.flush()
    return ev


def filter_valid_evidence_ids(candidate_ids: list[str], valid_ids: set[str]) -> list[str]:
    """Ensure agents never cite fabricated or nonexistent evidence IDs."""
    return [eid for eid in candidate_ids if eid in valid_ids]
