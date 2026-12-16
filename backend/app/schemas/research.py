from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class JobBoard(BaseModel):
    """Open vacancies read from the public job board the company's website links to."""
    provider: str
    board: str
    url: str
    total: int
    at_least: bool = False  # the list was cut off, so the real total may be higher
    recent: int = 0  # posted in the last 30 days
    departments: dict[str, int] = Field(default_factory=dict)
    locations: dict[str, int] = Field(default_factory=dict)
    newest_titles: list[str] = Field(default_factory=list)
    skills: dict[str, int] = Field(default_factory=dict)  # skill -> vacancies that name it
    newest_date: str | None = None
    evidence_id: str | None = None


class WebsiteDetail(BaseModel):
    section: str
    label: str
    text: str
    url: str
    evidence_id: str
    method: str = "Public page"


class WebsiteReport(BaseModel):
    collected_details: list[WebsiteDetail] = Field(default_factory=list)
    page_outcomes: list[dict[str, str]] = Field(default_factory=list)
    supplied_url: str | None = None
    discovered_url: str | None = None
    final_url: str | None = None
    domain: str | None = None
    reachable: bool = False
    http_status: int | None = None
    dns_resolved: bool = False
    tls_valid: bool | None = None
    domain_age_days: int | None = None
    rdap_created_at: str | None = None
    pages_crawled: list[str] = Field(default_factory=list)
    sections_detected: list[str] = Field(default_factory=list)
    extracted_company_names: list[str] = Field(default_factory=list)
    extracted_addresses: list[str] = Field(default_factory=list)
    extracted_phones: list[str] = Field(default_factory=list)
    extracted_emails: list[str] = Field(default_factory=list)
    contact_sources: dict[str, str] = Field(default_factory=dict)  # email/phone/address -> page it was read from
    social_links: dict[str, str] = Field(default_factory=dict)
    authenticity_flags: list[str] = Field(default_factory=list)
    is_parked: bool = False
    has_placeholder_text: bool = False
    duplicate_template_signals: list[str] = Field(default_factory=list)
    access_status: str = "ACCESSIBLE"
    failure_classification: str = "VERIFIED_POSITIVE"
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTING"] = "UNVERIFIED"
    identity_alignment: Literal["ALIGNED", "PARTIAL", "MISMATCH", "UNVERIFIED"] = "UNVERIFIED"
    identity_comparison_notes: str = ""
    is_js_only: bool = False
    json_ld_org: dict[str, Any] = Field(default_factory=dict)
    historical_summary: str | None = None
    earlier_homepage: str | None = None  # what an archived copy said, not a current fact
    job_board: JobBoard | None = None
    page_technologies: list[str] = Field(default_factory=list)  # recognised in page code, not in page text
    page_technology_evidence_id: str | None = None
    summary: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class OfficerInfo(BaseModel):
    name: str
    role: str | None = None
    appointed_on: str | None = None
    resigned_on: str | None = None


class LegalReport(BaseModel):
    country: str
    coverage_status: Literal["COVERED", "NOT_COVERED"]
    registry_used: str | None = None
    lookup_outcome: Literal[
        "MATCHED",
        "NOT_FOUND",
        "AMBIGUOUS_MATCH",
        "REGISTRY_UNAVAILABLE",
        "JURISDICTION_NOT_COVERED",
    ] = "NOT_FOUND"
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTING"] = "UNVERIFIED"
    match_found: bool = False
    company_active: bool | None = None
    registration_number: str | None = None
    legal_name: str | None = None
    legal_status: str | None = None
    registered_address: str | None = None
    incorporation_date: str | None = None
    lei: str | None = None
    legal_jurisdiction: str | None = None
    registration_authority: str | None = None
    registration_authority_entity_id: str | None = None
    lei_record_status: str | None = None
    lei_initial_registration_date: str | None = None
    lei_last_update_date: str | None = None
    lei_next_renewal_date: str | None = None
    officers: list[OfficerInfo] = Field(default_factory=list)
    candidate_matches: list[dict[str, Any]] = Field(default_factory=list)
    match_confidence: float = 0.0
    match_reasoning: str = ""
    official_warnings: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class SocialCollectedItem(BaseModel):
    section: Literal["about", "contacts", "posts"]
    text: str
    url: str
    method: str
    retrieved_at: str
    published_at: str | None = None
    evidence_id: str


class SocialSectionOutcome(BaseModel):
    section: Literal["about", "contacts", "posts"]
    status: str = "NOT_ATTEMPTED"
    reason: str | None = None
    direct_status: str = "NOT_ATTEMPTED"


class SocialProfileOut(BaseModel):
    platform: str
    url: str
    handle: str | None = None
    links_to_official_domain: bool = False
    verified: bool = False
    ownership_status: Literal["VERIFIED_OWNERSHIP", "IDENTITY_MATCHED", "UNVERIFIED", "INCONSISTENT"] = "UNVERIFIED"
    outbound_from_official_site: bool = False
    employee_signal: str | None = None
    follower_signal: str | None = None
    about_summary: str | None = None
    latest_post: str | None = None
    fetch_status: Literal["NOT_ATTEMPTED", "EXTRACTED", "RESTRICTED", "LOGIN_WALL", "NOT_FOUND", "RATE_LIMITED", "FAILED", "PARTIAL"] = "NOT_ATTEMPTED"
    collected: list[SocialCollectedItem] = Field(default_factory=list)
    sections: list[SocialSectionOutcome] = Field(default_factory=list)
    evidence_id: str | None = None


class ReputationMention(BaseModel):
    classification: Literal[
        "CUSTOMER_OPINION",
        "UNVERIFIED_ALLEGATION",
        "CONFIRMED_REGULATORY_FINDING",
        "NEWS_MENTION",
    ]
    title: str
    source_url: str
    source_name: str = ""
    published_at: str | None = None
    excerpt: str = ""
    evidence_id: str | None = None


class ReputationReport(BaseModel):
    discovery_outcomes: dict[str, str] = Field(default_factory=dict)
    profiles: list[SocialProfileOut] = Field(default_factory=list)
    mentions: list[ReputationMention] = Field(default_factory=list)
    public_reviews_summary: str = ""
    search_available: bool = True
    search_outcome: Literal["COMPLETED", "BUDGET_SKIPPED", "UNAVAILABLE"] = "COMPLETED"
    search_budget_exhausted: bool = False
    complaints_or_news: list[str] = Field(default_factory=list)
    employee_presence_signals: list[str] = Field(default_factory=list)
    inconsistent_profiles: list[str] = Field(default_factory=list)
    potential_leads: list[str] = Field(default_factory=list)
    platform_outcomes: dict[str, Literal["FOUND", "NOT_FOUND", "SEARCH_FAILED", "BUDGET_SKIPPED", "RESTRICTED"]] = Field(default_factory=dict)
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTING"] = "UNVERIFIED"
    missing_information: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class BusinessActivityReport(BaseModel):
    confirmed_hiring: bool = False
    hiring_evidence_ids: list[str] = Field(default_factory=list)
    industry: str = "Unknown"
    business_model: str = "Unknown"
    services_and_products: list[str] = Field(default_factory=list)
    operating_regions: list[str] = Field(default_factory=list)
    identifiable_clients_or_projects: list[str] = Field(default_factory=list)
    hiring_and_expansion_signals: list[str] = Field(default_factory=list)
    technology_and_ops_capabilities: list[str] = Field(default_factory=list)
    business_processes: list[str] = Field(default_factory=list)
    self_reported_claims: list[str] = Field(default_factory=list)
    corroborated_facts: list[str] = Field(default_factory=list)
    matches_stated_identity: bool | None = None
    identity_consistency_notes: str = ""
    missing_information: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None


class RiskFlagOut(BaseModel):
    category: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"]
    status: Literal["PRESENT", "UNKNOWN", "CLEARED"]
    title: str
    description: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.5
    signal_type: Literal["NEGATIVE_EVIDENCE", "TECHNICAL_UNCERTAINTY", "CONFLICT", "UNSUPPORTED_CLAIM"] = "NEGATIVE_EVIDENCE"
    evidence_strength: Literal["STRONG", "MODERATE", "WEAK", "NONE"] = "MODERATE"
    escalate_for_review: bool = False


class RiskReport(BaseModel):
    flags: list[RiskFlagOut] = Field(default_factory=list)
    unknown_items: list[str] = Field(default_factory=list)
    technical_uncertainties: list[str] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    escalation_recommended: bool = False
    escalation_reasons: list[str] = Field(default_factory=list)
    summary: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None


class OpportunityRecommendation(BaseModel):
    procurement_barriers: list[str] = Field(default_factory=list)
    service_area: str
    suitability: Literal["HIGH", "MEDIUM", "LOW"]
    observed_signal: str = ""
    potential_requirement: str = ""
    suggested_discovery_question: str = ""
    suggested_sales_approach: str = ""
    reasoning: str = ""
    confidence: float = 0.5
    confidence_level: Literal["HIGH", "MEDIUM", "LOW"] = "MEDIUM"
    evidence_ids: list[str] = Field(default_factory=list)
    assumptions_and_limitations: list[str] = Field(default_factory=list)


class OpportunityReport(BaseModel):
    company_size_band: str = "Unknown"
    size_confidence: float = 0.3
    business_maturity: str = "Unknown"
    operational_complexity: str = "Unknown"
    technology_needs: list[str] = Field(default_factory=list)
    hiring_potential: str = "Unknown"
    outsourcing_suitability: Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"] = "UNKNOWN"
    recommendations: list[OpportunityRecommendation] = Field(default_factory=list)
    assumptions_and_limitations: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None


class ReviewOverrideRequest(BaseModel):
    decision: Literal["CONFIRM", "OVERRIDE"]
    tier: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    action: Literal["PROCEED", "REVIEW", "ESCALATE"] | None = None
    reason: str = Field(..., min_length=3, max_length=2000)


class FeedbackRequest(BaseModel):
    verdict_correct: bool
    reason: str = Field(default="", max_length=2000)


class ResearchStartRequest(BaseModel):
    company_id: UUID | None = None
    lead_id: UUID | None = None
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")
    idempotency_key: str | None = Field(default=None, max_length=128)


class EntityCandidate(BaseModel):
    candidate_id: str
    name: str
    normalized_name: str
    domain: str | None = None
    registered_domain: str | None = None
    website_url: str | None = None
    country: str | None = None
    registration_number: str | None = None
    address: str | None = None
    industry: str | None = None
    relationship_type: Literal[
        "PRIMARY",
        "PARENT",
        "SUBSIDIARY",
        "TRADING_NAME",
        "UNRELATED_SIMILAR",
        "CANDIDATE",
    ] = "CANDIDATE"
    source: str
    fuzzy_similarity: float = 0.0
    evidence_score: float = 0.0
    match_reasons: list[str] = Field(default_factory=list)
    conflict_reasons: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WebsiteValidation(BaseModel):
    """Outcome of validating one ranked website candidate during entity resolution."""

    url: str
    registered_domain: str | None = None
    rank: float = 0.0
    sources: list[str] = Field(default_factory=list)
    fetched: bool = False
    name_present: bool = False
    ownership_signals: list[str] = Field(default_factory=list)
    accepted: bool = False
    reason: str = ""
    evidence_id: str | None = None


class CanonicalEntity(BaseModel):
    """Evidence-supported consolidated identity. Sources merge only when identity is corroborated."""

    legal_name: str | None = None
    display_name: str
    trading_names: list[str] = Field(default_factory=list)
    official_domain: str | None = None
    official_website: str | None = None
    official_domain_validated: bool = False
    jurisdiction: str | None = None
    registered_address: str | None = None
    registration_authority: str | None = None
    registration_identifier: str | None = None
    # Identifier scheme -> value (e.g. LEI, SEC_CIK, WIKIDATA_QID, COMPANIES_HOUSE). Schemes are never cross-compared.
    identifiers: dict[str, str] = Field(default_factory=dict)
    lei: str | None = None
    sec_cik: str | None = None
    wikidata_qid: str | None = None
    corroborating_sources: list[str] = Field(default_factory=list)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    resolution_status: Literal["RESOLVED", "AMBIGUOUS", "UNRESOLVED"] = "UNRESOLVED"
    contradictions: list[str] = Field(default_factory=list)
    merge_notes: list[str] = Field(default_factory=list)


class EntityResolutionResult(BaseModel):
    status: Literal["RESOLVED", "AMBIGUOUS", "UNRESOLVED"]
    canonical_entity: CanonicalEntity | None = None
    website_validations: list[WebsiteValidation] = Field(default_factory=list)
    resolved_entity: EntityCandidate | None = None
    candidates: list[EntityCandidate] = Field(default_factory=list)
    related_entities: list[EntityCandidate] = Field(default_factory=list)
    unrelated_similar_entities: list[EntityCandidate] = Field(default_factory=list)
    confidence: float = 0.0
    reasoning: str = ""
    allow_auto_low_risk: bool = False
    limitations: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ResearchTask(BaseModel):
    task_id: str
    category: Literal["website", "legal", "reputation", "business", "financial", "regulatory"]
    agent: str
    priority: int = Field(ge=1, le=10)
    query: str | None = None
    target_url: str | None = None
    registry: str | None = None
    allocated_budget_units: int = Field(default=1, ge=0)
    status: Literal["PLANNED", "SKIPPED", "COMPLETED", "FAILED"] = "PLANNED"
    rationale: str = ""


class QueryRefinementOutput(BaseModel):
    additional_queries: list[str] = Field(default_factory=list)


class ResearchPlan(BaseModel):
    job_id: str
    depth: Literal["quick", "standard", "deep"]
    resolution_status: Literal["RESOLVED", "AMBIGUOUS", "UNRESOLVED"]
    jurisdiction: str
    registry_coverage: Literal["COVERED", "NOT_COVERED"]
    selected_registries: list[str] = Field(default_factory=list)
    tasks: list[ResearchTask] = Field(default_factory=list)
    query_templates: list[str] = Field(default_factory=list)
    llm_refined_queries: list[str] = Field(default_factory=list)
    budget_allocation: dict[str, Any] = Field(default_factory=dict)
    skipped_duplicates: list[str] = Field(default_factory=list)
    created_at: datetime


class FinancialReport(BaseModel):
    metrics: dict[str, Any] = Field(default_factory=dict)
    provider_failure: str | None = None
    disclosure_status: Literal["AVAILABLE", "PARTIAL", "NOT_AVAILABLE"] = "NOT_AVAILABLE"
    reporting_period: str | None = None
    currency: str | None = None
    reported_revenue: float | None = None
    revenue_display: str | None = None
    reported_employee_count: int | None = None
    estimated_company_size_range: str | None = None
    funding_and_acquisitions: list[str] = Field(default_factory=list)
    expansion_and_hiring_signals: list[str] = Field(default_factory=list)
    business_maturity: str = "Unknown"
    filings_checked: list[str] = Field(default_factory=list)
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTING"] = "UNVERIFIED"
    missing_information: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    model_used: str | None = None


ClaimVerificationStatus = Literal[
    "VERIFIED",
    "CORROBORATED",
    "SELF_REPORTED",
    "INFERRED",
    "CONFLICTING",
    "UNVERIFIED",
    "NOT_AVAILABLE",
]


class ClaimEvidenceLinkOut(BaseModel):
    evidence_id: str
    relationship_type: Literal["SUPPORTS", "CONTRADICTS", "SELF_REPORTS", "MENTIONS"] = "SUPPORTS"
    authority_score: float = 0.5
    support_score: float = 0.5
    rationale: str = ""


class ClaimOut(BaseModel):
    claim_type: str
    subject: str
    claim_text: str
    normalized_value: str | None = None
    verification_status: ClaimVerificationStatus = "UNVERIFIED"
    confidence: float = 0.5
    source_agent: str = "SYSTEM"
    independent_source_count: int = 0
    validation_notes: str = ""
    evidence_links: list[ClaimEvidenceLinkOut] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class FollowUpResearchTask(BaseModel):
    reason: str
    target_field: str
    suggested_query: str
    priority: int = Field(default=5, ge=1, le=10)


class ClaimVerificationSummary(BaseModel):
    total_claims: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)
    claims: list[ClaimOut] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    follow_up_tasks: list[FollowUpResearchTask] = Field(default_factory=list)


class RegulatoryNewsItem(BaseModel):
    category: Literal[
        "ALLEGATION",
        "INVESTIGATION",
        "FINAL_DECISION",
        "RESOLVED_MATTER",
        "ACQUISITION",
        "EXPANSION",
        "NEWS",
    ]
    title: str
    source_name: str = ""
    source_url: str
    source_authority: Literal[
        "OFFICIAL_REGULATOR",
        "GOVERNMENT_PUBLICATION",
        "REPUTABLE_MEDIA",
        "PUBLIC_WEB",
    ] = "PUBLIC_WEB"
    published_at: str | None = None
    retrieved_at: str = ""
    is_stale: bool = False
    excerpt: str = ""
    evidence_id: str | None = None


class RegulatoryNewsReport(BaseModel):
    news_available: bool = True
    gdelt_available: bool = True
    regulatory_lists_checked: list[str] = Field(default_factory=list)
    items: list[RegulatoryNewsItem] = Field(default_factory=list)
    material_regulatory_actions: list[str] = Field(default_factory=list)
    unresolved_allegations: list[str] = Field(default_factory=list)
    resolved_matters: list[str] = Field(default_factory=list)
    expansion_and_acquisitions: list[str] = Field(default_factory=list)
    absence_caveat: str = "Absence of adverse news or regulatory warnings does not prove legitimacy or regulatory compliance."
    verification_status: Literal["VERIFIED", "PARTIALLY_VERIFIED", "UNVERIFIED", "CONFLICTING"] = "UNVERIFIED"
    missing_information: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    model_used: str | None = None
