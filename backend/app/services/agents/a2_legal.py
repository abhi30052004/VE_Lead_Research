from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.db.models import Officer, RegistryRecord
from app.schemas.research import LegalReport, OfficerInfo, WebsiteReport
from app.services.agents.base import create_evidence
from app.services.providers.registry import lookup_company_registry


def run_a2_legal_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
) -> LegalReport:
    """A2 Legal Investigator: verify public corporate registration using A1 hints + explicit country coverage."""
    res = lookup_company_registry(
        db,
        company_name=company_name,
        country=country,
        candidate_names=website_report.extracted_company_names,
        job_id=job_id,
    )

    evidence_ids: list[str] = []
    ev = create_evidence(
        db,
        company_id=company_id,
        job_id=job_id,
        agent="A2_LEGAL",
        title=f"Registry check ({res.registry_name}) - {res.coverage_status}",
        summary=res.match_reasoning or f"Checked {res.registry_name} for {company_name} ({country}).",
        url=res.source_url or f"https://search.gleif.org/#/search/{company_name}",
        source_type=f"registry_{res.registry_name}",
        excerpt=(
            f"Legal name: {res.legal_name or 'N/A'} | Reg#: {res.registration_number or 'N/A'} | "
            f"Status: {res.legal_status or 'N/A'} | Address: {res.registered_address or 'N/A'}"
        ),
        verification_status="VERIFIED" if res.match_found else "UNVERIFIED",
        confidence=res.match_confidence if res.match_found else 0.4,
        related_score_factor="legal_registration",
        is_primary_source=True,
    )
    evidence_ids.append(str(ev.id))

    reg_row = RegistryRecord(
        company_id=company_id,
        job_id=job_id,
        registry_name=res.registry_name,
        country=country,
        coverage_status=res.coverage_status,
        registration_number=res.registration_number,
        legal_name=res.legal_name,
        legal_status=res.legal_status,
        registered_address=res.registered_address,
        record=res.raw_record,
        match_confidence=res.match_confidence,
        match_reasoning=res.match_reasoning,
        evidence_id=ev.id,
    )
    db.add(reg_row)
    db.flush()

    officers_out: list[OfficerInfo] = []
    for off in res.officers:
        db.add(
            Officer(
                registry_record_id=reg_row.id,
                name=off.name,
                role=off.role,
                appointed_on=off.appointed_on,
                resigned_on=off.resigned_on,
            )
        )
        officers_out.append(
            OfficerInfo(
                name=off.name,
                role=off.role,
                appointed_on=off.appointed_on,
                resigned_on=off.resigned_on,
            )
        )
    db.flush()

    return LegalReport(
        country=country,
        coverage_status="COVERED" if res.coverage_status == "COVERED" else "NOT_COVERED",
        registry_used=res.registry_name,
        match_found=res.match_found,
        registration_number=res.registration_number,
        legal_name=res.legal_name,
        legal_status=res.legal_status,
        registered_address=res.registered_address,
        officers=officers_out,
        match_confidence=res.match_confidence,
        match_reasoning=res.match_reasoning,
        official_warnings=res.official_warnings,
        limitations=res.limitations,
        evidence_ids=evidence_ids,
    )
