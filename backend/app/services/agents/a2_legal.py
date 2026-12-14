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
    evidence_id = None
    if res.match_found and res.source_url:
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A2_LEGAL",
            title=f"Public registry record ({res.registry_name})",
            summary=res.match_reasoning,
            url=res.source_url,
            source_type=f"registry_{res.registry_name}",
            source_entity=res.legal_name, target_entity=company_name, provider=res.registry_name,
            excerpt=(
                f"Legal name: {res.legal_name or 'N/A'} | Record ID: {res.registration_number or 'N/A'} | "
                f"Status: {res.legal_status or 'N/A'} | Address: {res.registered_address or 'N/A'}"
            ),
            verification_status="VERIFIED",
            confidence=res.match_confidence,
            related_score_factor="legal_registration",
            is_primary_source=True,
        )
        evidence_id = ev.id
        evidence_ids.append(str(evidence_id))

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
        evidence_id=evidence_id,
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

    missing_info: list[str] = []
    if not res.match_found:
        missing_info.append("Verified corporate registration record")
    else:
        if not res.incorporation_date:
            missing_info.append("Official incorporation/registration date")
        if not res.registered_address:
            missing_info.append("Registered corporate address")
        if not officers_out:
            missing_info.append("Public corporate officers/directors roster")

    if res.match_found and evidence_id is not None:
        verification_status = "VERIFIED" if res.company_active is not False else "PARTIALLY_VERIFIED"
    elif res.lookup_outcome == "AMBIGUOUS_MATCH":
        verification_status = "CONFLICTING"
    else:
        verification_status = "UNVERIFIED"

    return LegalReport(
        country=country,
        coverage_status="COVERED" if res.coverage_status == "COVERED" else "NOT_COVERED",
        registry_used=res.registry_name,
        lookup_outcome=res.lookup_outcome,  # type: ignore[arg-type]
        verification_status=verification_status,  # type: ignore[arg-type]
        match_found=evidence_id is not None,
        company_active=res.company_active,
        registration_number=res.registration_number,
        legal_name=res.legal_name,
        legal_status=res.legal_status,
        registered_address=res.registered_address,
        incorporation_date=res.incorporation_date,
        lei=res.lei, legal_jurisdiction=res.legal_jurisdiction,
        registration_authority=res.registration_authority,
        registration_authority_entity_id=res.registration_authority_entity_id,
        lei_record_status=res.lei_record_status,
        lei_initial_registration_date=res.lei_initial_registration_date,
        lei_last_update_date=res.lei_last_update_date,
        lei_next_renewal_date=res.lei_next_renewal_date,
        officers=officers_out,
        candidate_matches=res.candidate_matches,
        match_confidence=res.match_confidence,
        match_reasoning=res.match_reasoning,
        official_warnings=res.official_warnings if evidence_id else [],
        missing_information=missing_info,
        limitations=res.limitations,
        evidence_ids=evidence_ids,
    )
