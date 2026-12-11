from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field


class WebsiteReport(BaseModel):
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
    extracted_company_names: list[str] = Field(default_factory=list)
    extracted_addresses: list[str] = Field(default_factory=list)
    extracted_phones: list[str] = Field(default_factory=list)
    extracted_emails: list[str] = Field(default_factory=list)
    social_links: dict[str, str] = Field(default_factory=dict)
    authenticity_flags: list[str] = Field(default_factory=list)
    is_parked: bool = False
    has_placeholder_text: bool = False
    duplicate_template_signals: list[str] = Field(default_factory=list)
    summary: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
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
    match_found: bool = False
    registration_number: str | None = None
    legal_name: str | None = None
    legal_status: str | None = None
    registered_address: str | None = None
    incorporation_date: str | None = None
    officers: list[OfficerInfo] = Field(default_factory=list)
    match_confidence: float = 0.0
    match_reasoning: str = ""
    official_warnings: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class SocialProfileOut(BaseModel):
    platform: str
    url: str
    handle: str | None = None
    links_to_official_domain: bool = False
    verified: bool = False
    employee_signal: str | None = None
    evidence_id: str | None = None


class ReputationReport(BaseModel):
    profiles: list[SocialProfileOut] = Field(default_factory=list)
    public_reviews_summary: str = ""
    search_available: bool = True
    complaints_or_news: list[str] = Field(default_factory=list)
    employee_presence_signals: list[str] = Field(default_factory=list)
    inconsistent_profiles: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class BusinessActivityReport(BaseModel):
    industry: str = "Unknown"
    business_model: str = "Unknown"
    services_and_products: list[str] = Field(default_factory=list)
    operating_regions: list[str] = Field(default_factory=list)
    identifiable_clients_or_projects: list[str] = Field(default_factory=list)
    hiring_and_expansion_signals: list[str] = Field(default_factory=list)
    technology_and_ops_capabilities: list[str] = Field(default_factory=list)
    matches_stated_identity: bool | None = None
    identity_consistency_notes: str = ""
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


class RiskReport(BaseModel):
    flags: list[RiskFlagOut] = Field(default_factory=list)
    unknown_items: list[str] = Field(default_factory=list)
    summary: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None


class OpportunityRecommendation(BaseModel):
    service_area: str
    suitability: Literal["HIGH", "MEDIUM", "LOW"]
    reasoning: str
    confidence: float
    evidence_ids: list[str] = Field(default_factory=list)


class OpportunityReport(BaseModel):
    company_size_band: str = "Unknown"
    size_confidence: float = 0.3
    business_maturity: str = "Unknown"
    operational_complexity: str = "Unknown"
    technology_needs: list[str] = Field(default_factory=list)
    hiring_potential: str = "Unknown"
    outsourcing_suitability: Literal["HIGH", "MEDIUM", "LOW", "UNKNOWN"] = "UNKNOWN"
    recommendations: list[OpportunityRecommendation] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    model_used: str | None = None


class EvidenceOut(BaseModel):
    id: UUID
    company_id: UUID
    job_id: UUID
    agent: str
    title: str
    summary: str
    url: str
    source_type: str
    published_at: datetime | None
    retrieved_at: datetime
    excerpt: str
    verification_status: str
    confidence: float
    related_score_factor: str | None
    is_primary_source: bool


class ConflictOut(BaseModel):
    id: UUID
    field: str
    values: list[dict[str, Any]]
    evidence_ids: list[str]
    confidence: float
    severity: str
    description: str
    resolved: bool


class ScoreFactorOut(BaseModel):
    score_name: str
    factor: str
    weight: float
    contribution: float
    reasoning: str
    evidence_ids: list[str]
    confidence: float
    missing_info: str | None = None


class ScorecardOut(BaseModel):
    identity_confidence: float
    credibility: float
    risk: float
    opportunity: float
    research_coverage: float
    rationale: str
    missing_information: list[str]
    factors: list[ScoreFactorOut] = Field(default_factory=list)


class TriageOut(BaseModel):
    tier: Literal["LOW", "MEDIUM", "HIGH"]
    action: Literal["PROCEED", "REVIEW", "ESCALATE"]
    insufficient_data: bool
    rule_fired: str
    decided_by: str
    is_override: bool
    override_reason: str | None = None
    updated_at: datetime


class ReviewOverrideRequest(BaseModel):
    decision: Literal["CONFIRM", "OVERRIDE"]
    tier: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    action: Literal["PROCEED", "REVIEW", "ESCALATE"] | None = None
    reason: str = Field(..., min_length=3, max_length=2000)


class FeedbackRequest(BaseModel):
    verdict_correct: bool
    reason: str = Field(default="", max_length=2000)


class AgentRunOut(BaseModel):
    id: UUID
    agent: str
    attempt: int
    status: str
    provider: str | None
    model: str | None
    latency_ms: int | None
    tokens_used: int
    error: str | None
    result: dict[str, Any] | None
    created_at: datetime
    completed_at: datetime | None


class ResearchStartRequest(BaseModel):
    company_id: UUID | None = None
    lead_id: UUID | None = None
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")
    idempotency_key: str | None = Field(default=None, max_length=128)


class ResearchJobDetail(BaseModel):
    id: UUID
    company_id: UUID
    company_name: str
    company_domain: str | None
    company_country: str
    lead_id: UUID | None
    status: str
    depth: str
    progress_pct: int
    current_stage: str
    retry_count: int
    execution_id: str
    request_id: str
    error_message: str | None
    partial_results: dict[str, Any]
    agent_runs: list[AgentRunOut] = Field(default_factory=list)
    scorecard: ScorecardOut | None = None
    triage: TriageOut | None = None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
