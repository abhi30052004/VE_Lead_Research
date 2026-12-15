from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field
from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from app.core.security import sanitize_untrusted_text, wrap_untrusted_content
from app.db.models import Claim, ClaimEvidence
from app.schemas.research import (
    BusinessActivityReport,
    ClaimEvidenceLinkOut,
    ClaimOut,
    ClaimVerificationStatus,
    ClaimVerificationSummary,
    FinancialReport,
    FollowUpResearchTask,
    LegalReport,
    RegulatoryNewsReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.llm import llm_manager

CLAIM_VERIFIER_PROMPT = (
    "You are an evidence verification specialist.\n"
    "Evaluate whether the supplied claim is supported by the supplied evidence.\n"
    "Check:\n"
    "- Correct company identity.\n"
    "- Relevance of the source.\n"
    "- Source authority.\n"
    "- Exact factual support.\n"
    "- Date and numerical consistency.\n"
    "- Independence of corroborating sources.\n"
    "- Conflicting information.\n"
    "Do not treat a valid URL as proof.\n"
    "Do not treat company marketing claims as independently verified facts.\n"
    "Do not resolve material contradictions without supporting evidence.\n"
    "Return:\n"
    "- Claim ID.\n"
    "- Verification status.\n"
    "- Supporting evidence IDs.\n"
    "- Contradicting evidence IDs.\n"
    "- Verification reasoning.\n"
    "- Missing information.\n"
    "- Recommended follow-up research, if necessary."
)


class LLMClaimVerificationOutput(BaseModel):
    claim_id: str
    verification_status: ClaimVerificationStatus
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    verification_reasoning: str = ""
    missing_information: list[str] = Field(default_factory=list)
    recommended_follow_up_research: str | None = None
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.curator import (
    CollectedEvidenceBundle,
    parse_publication_date,
    rank_source_authority,
)
from app.services.pipeline.normalization import extract_domain

_REG_NO_PATTERNS = {
    "GB": re.compile(r"^(?:[A-Z]{2}\d{6}|\d{8})$", re.IGNORECASE),
    "US": re.compile(r"^[A-Z0-9\-]{5,20}$", re.IGNORECASE),
}
_GENERAL_REG_NO_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-/]{2,31}$", re.IGNORECASE)
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "their", "company",
    "services", "solutions", "inc", "ltd", "llc", "corp", "plc", "using", "based",
}


def validate_registration_number(reg_no: str | None, country: str = "") -> tuple[bool, str]:
    val = (reg_no or "").strip()
    if not val:
        return False, "Missing registration number."
    pat = _REG_NO_PATTERNS.get((country or "").upper(), _GENERAL_REG_NO_RE)
    if pat.match(val):
        return True, f"Valid registration number format ({val})."
    if _GENERAL_REG_NO_RE.match(val):
        return True, f"Accepted general registration identifier format ({val})."
    return False, f"Unrecognized registration number format: '{val}'."


def validate_date_value(raw: str | None) -> tuple[bool, datetime | None, str]:
    dt = parse_publication_date(raw)
    if dt is None:
        return False, None, "Date could not be parsed."
    now_year = datetime.now(timezone.utc).year
    if dt.year < 1800 or dt.year > now_year + 1:
        return False, dt, f"Implausible date year ({dt.year})."
    return True, dt, "Valid date."


def validate_numerical_claim(value: float | int | None, evidence_texts: list[str]) -> tuple[bool, str]:
    if value is None:
        return False, "No numeric value provided."
    num_str = str(int(value)) if float(value).is_integer() else str(value)
    comma_str = f"{int(value):,}" if float(value).is_integer() else f"{value:,.2f}"
    blob = " ".join(evidence_texts).lower()
    if num_str in blob or comma_str.lower() in blob:
        return True, f"Numeric value '{num_str}' matched in cited evidence text."
    # Check abbreviated millions/billions (e.g. 1_500_000 -> 1.5m)
    if float(value) >= 1_000_000:
        millions = round(float(value) / 1_000_000, 1)
        m_str = f"{millions:g}m"
        if m_str in blob.replace(" ", ""):
            return True, f"Numeric value '{m_str}' matched in cited evidence text."
    return False, f"Numeric value '{num_str}' not found in cited evidence text."


def check_textual_evidence_support(claim_text: str, evidence_text: str) -> tuple[bool, float, str]:
    """
    Semantic/lexical evidence-support check: a valid URL alone does NOT prove support.
    Requires meaningful content overlap between claim and evidence excerpt/summary.
    """
    safe_ev = sanitize_untrusted_text(evidence_text, max_len=2000).lower()
    clean_claim = (claim_text or "").strip().lower()
    if not clean_claim or not safe_ev:
        return False, 0.0, "Empty claim or evidence text."

    claim_tokens = [
        t for t in re.findall(r"[a-z0-9]+", clean_claim)
        if len(t) >= 3 and t not in _STOPWORDS
    ]
    if not claim_tokens:
        return False, 0.1, "No distinctive claim tokens to verify."

    matched = sum(1 for t in claim_tokens if re.search(rf"\b{re.escape(t)}\b", safe_ev))
    token_cov = matched / len(claim_tokens)
    fuzzy_set = fuzz.token_set_ratio(clean_claim, safe_ev[:1500]) / 100.0
    score = round(0.6 * token_cov + 0.4 * fuzzy_set, 3)

    if token_cov >= 0.5 or (len(claim_tokens) >= 2 and matched >= 2 and fuzzy_set >= 0.65):
        return True, score, f"Evidence text supports claim ({matched}/{len(claim_tokens)} key tokens, score={score})."
    return False, score, f"Evidence text does not substantiate claim ({matched}/{len(claim_tokens)} key tokens, score={score})."


def build_safe_verification_prompt_context(
    claim_text: str,
    excerpts: list[str],
    entity_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Wrap all webpage excerpts in untrusted_data delimiters to prevent prompt injection."""
    return {
        "claim": sanitize_untrusted_text(claim_text, max_len=400),
        "evidence_excerpts": [wrap_untrusted_content("evidence", ex, max_len=1200) for ex in excerpts[:5]],
        "entity_context": entity_context or {},
    }


def verify_claim_with_llm(
    *,
    claim_id: str,
    claim_text: str,
    entity_context: dict[str, Any],
    excerpts: list[str],
    valid_evidence_ids: set[str],
) -> LLMClaimVerificationOutput | None:
    """Optional LLM-assisted semantic claim check using Runtime prompt 3 and untrusted-data isolation."""
    ctx = build_safe_verification_prompt_context(claim_text, excerpts, entity_context=entity_context)
    ctx["claim_id"] = claim_id
    res = llm_manager.generate_structured(
        system_prompt=CLAIM_VERIFIER_PROMPT,
        context_payload=ctx,
        response_model=LLMClaimVerificationOutput,
        valid_evidence_ids=valid_evidence_ids,
    )
    if res.available and isinstance(res.parsed, LLMClaimVerificationOutput):
        return res.parsed
    return None


def _evidence_text(ev: Any) -> str:
    return " ".join(
        p for p in (
            getattr(ev, "title", ""),
            getattr(ev, "summary", ""),
            getattr(ev, "excerpt", ""),
        ) if p
    )


def verify_and_extract_claims(
    *,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    financial_report: FinancialReport | None,
    regulatory_news_report: RegulatoryNewsReport | None,
    conflicts: list[ConflictDraft],
    bundle: CollectedEvidenceBundle,
) -> ClaimVerificationSummary:
    """
    Extract typed claims across all agents, link them to deduplicated & entity-relevant
    evidence, run deterministic + textual support verification, detect contradictions
    (including conflicting dates and stale evidence), and emit targeted follow-up tasks.
    """
    excluded_ids = set(bundle.excluded_irrelevant_ids)
    ev_by_id: dict[str, Any] = {
        str(getattr(ev, "id", "")): ev
        for ev in bundle.evidence_rows
        if str(getattr(ev, "id", "")) not in excluded_ids
    }
    claims: list[ClaimOut] = []
    contradictions: list[str] = []
    follow_ups: list[FollowUpResearchTask] = []

    def _link_evidence(
        *,
        claim_type: str,
        claim_text: str,
        candidate_ids: list[str],
        require_numeric: float | int | None = None,
    ) -> tuple[list[ClaimEvidenceLinkOut], int, bool, list[str]]:
        links: list[ClaimEvidenceLinkOut] = []
        independent_groups: set[str] = set()
        non_self_groups: set[str] = set()
        notes: list[str] = []

        for eid in candidate_ids:
            ev = ev_by_id.get(eid)
            if ev is None:
                continue  # Invented or irrelevant evidence ID rejected
            ev_text = _evidence_text(ev)
            source_type = getattr(ev, "source_type", "")
            auth = rank_source_authority(
                claim_type=claim_type,
                source_type=source_type,
                url=getattr(ev, "url", ""),
                is_primary_source=bool(getattr(ev, "is_primary_source", False)),
            )
            supported, sup_score, sup_reason = check_textual_evidence_support(claim_text, ev_text)
            if require_numeric is not None:
                num_ok, num_note = validate_numerical_claim(require_numeric, [ev_text])
                if not num_ok:
                    supported = False
                    sup_score = min(sup_score, 0.3)
                    sup_reason = num_note
                else:
                    supported = True
                    sup_score = max(sup_score, 0.85)
                    sup_reason = num_note

            if getattr(ev, "is_stale", False):
                notes.append(f"Cited source '{getattr(ev, 'title', eid)}' is stale (>730 days old).")

            is_self = source_type in ("official_website", "website_code") or source_type.startswith("job_board_")
            rel_type = "SELF_REPORTS" if is_self else ("SUPPORTS" if supported else "MENTIONS")
            links.append(
                ClaimEvidenceLinkOut(
                    evidence_id=eid,
                    relationship_type=rel_type,  # type: ignore[arg-type]
                    authority_score=auth,
                    support_score=sup_score,
                    rationale=sup_reason,
                )
            )
            if supported:
                gid = getattr(ev, "dedup_group_id", None) or eid
                independent_groups.add(gid)
                if not is_self:
                    non_self_groups.add(gid)

        return links, len(independent_groups), bool(non_self_groups), notes

    # 1. Legal registration claim
    if legal_report.match_found and legal_report.legal_name:
        reg_ok, reg_note = validate_registration_number(legal_report.registration_number, legal_report.country)
        claim_txt = f"{legal_report.legal_name} registered in {legal_report.country} ({legal_report.registration_number or 'no number'})"
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="legal_registration",
            claim_text=f"{legal_report.legal_name} {legal_report.registration_number or ''}",
            candidate_ids=legal_report.evidence_ids,
        )
        has_name_conflict = any(c.field in ("company_name", "country") for c in conflicts)
        if has_name_conflict:
            status = "CONFLICTING"
            contradictions.append("Registry legal identity conflicts with submitted company details.")
            follow_ups.append(
                FollowUpResearchTask(
                    reason="Registry legal name or jurisdiction conflicts with lead input.",
                    target_field="legal_registration",
                    suggested_query=f'"{company_name}" "{legal_report.legal_name}" registration',
                    priority=9,
                )
            )
        elif links and has_ext and (reg_ok or not legal_report.registration_number):
            status = "VERIFIED"
        elif links:
            status = "UNVERIFIED"
        else:
            status = "UNVERIFIED"
        claims.append(
            ClaimOut(
                claim_type="legal_registration",
                subject=company_name,
                claim_text=claim_txt,
                normalized_value=legal_report.registration_number or legal_report.legal_name,
                verification_status=status,  # type: ignore[arg-type]
                confidence=0.92 if status == "VERIFIED" else 0.45,
                source_agent="A2_LEGAL",
                independent_source_count=indep_cnt,
                validation_notes="; ".join([reg_note, *notes]),
                evidence_links=links,
            )
        )
    else:
        claims.append(
            ClaimOut(
                claim_type="legal_registration",
                subject=company_name,
                claim_text=f"Corporate registration in {legal_report.country}",
                verification_status="NOT_AVAILABLE" if legal_report.coverage_status == "NOT_COVERED" or legal_report.lookup_outcome == "REGISTRY_UNAVAILABLE" else "UNVERIFIED",
                confidence=0.2,
                source_agent="A2_LEGAL",
                independent_source_count=0,
                validation_notes=legal_report.match_reasoning or "No verified registry record.",
            )
        )

    # 2. Incorporation date vs Domain RDAP date consistency
    inc_ok, inc_dt, inc_note = validate_date_value(legal_report.incorporation_date)
    rdap_ok, rdap_dt, rdap_note = validate_date_value(website_report.rdap_created_at)
    if legal_report.incorporation_date:
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="incorporation_date",
            claim_text=f"{legal_report.legal_name or company_name} {legal_report.incorporation_date}",
            candidate_ids=legal_report.evidence_ids,
        )
        date_conflict = False
        if inc_ok and rdap_ok and inc_dt and rdap_dt:
            # Domain registered > 2 years BEFORE incorporation is a notable timeline anomaly
            if (inc_dt - rdap_dt).days > 730:
                date_conflict = True
                contradictions.append(
                    f"Domain RDAP date ({rdap_dt.date()}) precedes incorporation date ({inc_dt.date()}) by >2 years."
                )
                follow_ups.append(
                    FollowUpResearchTask(
                        reason="Domain registration predates official incorporation by over 2 years.",
                        target_field="incorporation_date",
                        suggested_query=f'"{company_name}" founded incorporated "{website_report.domain}"',
                        priority=7,
                    )
                )
        status = "CONFLICTING" if (date_conflict or not inc_ok) else ("VERIFIED" if (links and has_ext) else "UNVERIFIED")
        claims.append(
            ClaimOut(
                claim_type="incorporation_date",
                subject=company_name,
                claim_text=f"Incorporated on {legal_report.incorporation_date}",
                normalized_value=inc_dt.date().isoformat() if inc_dt else legal_report.incorporation_date,
                verification_status=status,  # type: ignore[arg-type]
                confidence=0.9 if status == "VERIFIED" else 0.4,
                source_agent="A2_LEGAL",
                independent_source_count=indep_cnt,
                validation_notes="; ".join([inc_note, *notes]),
                evidence_links=links,
            )
        )

    # 3. Domain registration age (RDAP)
    if website_report.domain_age_days is not None:
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="domain_age",
            claim_text=f"{website_report.domain} domain age {website_report.domain_age_days}",
            candidate_ids=website_report.evidence_ids,
        )
        dom_valid = bool(website_report.domain and extract_domain(website_report.domain))
        claims.append(
            ClaimOut(
                claim_type="domain_age",
                subject=website_report.domain or company_name,
                claim_text=f"Domain age {website_report.domain_age_days} days (RDAP: {website_report.rdap_created_at or 'recorded'})",
                normalized_value=str(website_report.domain_age_days),
                verification_status="VERIFIED" if (dom_valid and links and has_ext) else "UNVERIFIED",
                confidence=0.92 if (dom_valid and links) else 0.4,
                source_agent="A1_WEBSITE",
                independent_source_count=indep_cnt,
                validation_notes=rdap_note if website_report.rdap_created_at else "RDAP age recorded.",
                evidence_links=links,
            )
        )
    else:
        claims.append(
            ClaimOut(
                claim_type="domain_age",
                subject=website_report.domain or company_name,
                claim_text="Domain registration age",
                verification_status="NOT_AVAILABLE",
                confidence=0.0,
                source_agent="A1_WEBSITE",
                validation_notes="RDAP creation date unavailable.",
            )
        )

    # 4. Business activity & self-reported claims (website alone -> SELF_REPORTED, never VERIFIED)
    all_biz_pool = list(dict.fromkeys(
        business_report.evidence_ids + website_report.evidence_ids + legal_report.evidence_ids + reputation_report.evidence_ids
    ))
    if business_report.industry and business_report.industry.lower() != "unknown":
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="business_activity",
            claim_text=business_report.industry,
            candidate_ids=all_biz_pool,
        )
        if business_report.matches_stated_identity is False:
            status = "CONFLICTING"
            contradictions.append("Observed business activity conflicts with stated lead industry.")
        elif indep_cnt >= 2 and has_ext:
            status = "CORROBORATED"
        elif links:
            status = "INFERRED"
        else:
            status = "UNVERIFIED"
        claims.append(
            ClaimOut(
                claim_type="business_activity",
                subject=company_name,
                claim_text=f"Primary industry: {business_report.industry}",
                normalized_value=business_report.industry,
                verification_status=status,  # type: ignore[arg-type]
                confidence=0.8 if status == "CORROBORATED" else 0.55,
                source_agent="A4_BUSINESS",
                independent_source_count=indep_cnt,
                validation_notes="; ".join(notes),
                evidence_links=links,
            )
        )

    for service in business_report.services_and_products[:5]:
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="service_offering",
            claim_text=service,
            candidate_ids=all_biz_pool,
        )
        has_self_support = any(lk.relationship_type == "SELF_REPORTS" and lk.support_score >= 0.5 for lk in links)
        if indep_cnt >= 2 and has_ext:
            status = "CORROBORATED"
        elif has_self_support:
            status = "SELF_REPORTED"
        else:
            status = "UNVERIFIED"
        claims.append(
            ClaimOut(
                claim_type="service_offering",
                subject=company_name,
                claim_text=f"Offers: {service}",
                normalized_value=service,
                verification_status=status,  # type: ignore[arg-type]
                confidence=0.82 if status == "CORROBORATED" else (0.6 if status == "SELF_REPORTED" else 0.25),
                source_agent="A4_BUSINESS",
                independent_source_count=indep_cnt,
                validation_notes="; ".join(notes) or ("Self-reported on company website." if status == "SELF_REPORTED" else ""),
                evidence_links=links,
            )
        )

    for sr_claim in business_report.self_reported_claims[:3]:
        links, indep_cnt, has_ext, notes = _link_evidence(
            claim_type="business_activity",
            claim_text=sr_claim,
            candidate_ids=all_biz_pool,
        )
        has_self_support = any(lk.relationship_type == "SELF_REPORTS" and lk.support_score >= 0.5 for lk in links)
        if indep_cnt >= 2 and has_ext:
            status = "CORROBORATED"
        elif has_self_support:
            status = "SELF_REPORTED"
            follow_ups.append(
                FollowUpResearchTask(
                    reason="Self-reported business claim lacks independent corroboration.",
                    target_field="business_claim",
                    suggested_query=f'"{company_name}" "{sr_claim[:60]}"',
                    priority=4,
                )
            )
        else:
            status = "UNVERIFIED"
        claims.append(
            ClaimOut(
                claim_type="self_reported_claim",
                subject=company_name,
                claim_text=sr_claim,
                verification_status=status,  # type: ignore[arg-type]
                confidence=0.75 if status == "CORROBORATED" else (0.5 if status == "SELF_REPORTED" else 0.2),
                source_agent="A4_BUSINESS",
                independent_source_count=indep_cnt,
                validation_notes="Company website establishes what is claimed, not independent proof." if status == "SELF_REPORTED" else "; ".join(notes),
                evidence_links=links,
            )
        )

    # 5. Financial numeric claims (A7)
    if financial_report is not None:
        if financial_report.reported_revenue is not None:
            links, indep_cnt, has_ext, notes = _link_evidence(
                claim_type="financial_metric",
                claim_text=f"Revenue {financial_report.revenue_display or financial_report.reported_revenue}",
                candidate_ids=financial_report.evidence_ids,
                require_numeric=financial_report.reported_revenue,
            )
            status = "VERIFIED" if (links and has_ext and indep_cnt >= 1) else "UNVERIFIED"
            claims.append(
                ClaimOut(
                    claim_type="financial_metric",
                    subject=company_name,
                    claim_text=f"Reported revenue: {financial_report.revenue_display or financial_report.reported_revenue}",
                    normalized_value=str(financial_report.reported_revenue),
                    verification_status=status,  # type: ignore[arg-type]
                    confidence=0.92 if status == "VERIFIED" else 0.3,
                    source_agent="A7_FINANCIAL",
                    independent_source_count=indep_cnt,
                    validation_notes="; ".join(notes),
                    evidence_links=links,
                )
            )
        elif financial_report.disclosure_status == "NOT_AVAILABLE":
            claims.append(
                ClaimOut(
                    claim_type="financial_metric",
                    subject=company_name,
                    claim_text="Public financial disclosures",
                    verification_status="NOT_AVAILABLE",
                    confidence=0.0,
                    source_agent="A7_FINANCIAL",
                    validation_notes="Public financial disclosures not available.",
                )
            )

    # 6. Regulatory actions (A8)
    if regulatory_news_report is not None:
        for action in regulatory_news_report.material_regulatory_actions[:3]:
            links, indep_cnt, has_ext, notes = _link_evidence(
                claim_type="regulatory_action",
                claim_text=action,
                candidate_ids=regulatory_news_report.evidence_ids,
            )
            claims.append(
                ClaimOut(
                    claim_type="regulatory_action",
                    subject=company_name,
                    claim_text=action,
                    verification_status="VERIFIED" if (links and has_ext) else "UNVERIFIED",
                    confidence=0.9 if (links and has_ext) else 0.35,
                    source_agent="A8_REGULATORY",
                    independent_source_count=indep_cnt,
                    validation_notes="; ".join(notes),
                    evidence_links=links,
                )
            )

    status_counts: dict[str, int] = {}
    for c in claims:
        status_counts[c.verification_status] = status_counts.get(c.verification_status, 0) + 1

    return ClaimVerificationSummary(
        total_claims=len(claims),
        status_counts=status_counts,
        claims=claims,
        contradictions=list(dict.fromkeys(contradictions)),
        follow_up_tasks=follow_ups[:6],
    )


def persist_claims_and_links(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    summary: ClaimVerificationSummary,
) -> list[Claim]:
    """Persist verified Claim and ClaimEvidence relationship rows in Neon/PostgreSQL."""
    created: list[Claim] = []
    for c in summary.claims:
        row = Claim(
            company_id=company_id,
            job_id=job_id,
            claim_type=c.claim_type[:64],
            subject=c.subject[:255],
            claim_text=c.claim_text,
            normalized_value=c.normalized_value[:512] if c.normalized_value else None,
            verification_status=c.verification_status,
            confidence=round(max(0.0, min(1.0, c.confidence)), 2),
            source_agent=c.source_agent[:48],
            independent_source_count=c.independent_source_count,
            validation_notes=c.validation_notes,
            metadata_json=c.metadata,
        )
        db.add(row)
        db.flush()

        seen_eids: set[uuid.UUID] = set()
        for link in c.evidence_links:
            try:
                ev_uuid = uuid.UUID(link.evidence_id)
            except (ValueError, TypeError):
                continue
            if ev_uuid in seen_eids:
                continue
            seen_eids.add(ev_uuid)
            db.add(
                ClaimEvidence(
                    claim_id=row.id,
                    evidence_id=ev_uuid,
                    relationship_type=link.relationship_type,
                    authority_score=round(max(0.0, min(1.0, link.authority_score)), 2),
                    support_score=round(max(0.0, min(1.0, link.support_score)), 2),
                    rationale=link.rationale,
                )
            )
        created.append(row)
    db.flush()
    return created
