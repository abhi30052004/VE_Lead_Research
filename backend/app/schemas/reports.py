from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from app.schemas.research import SocialProfileOut

Verification = Literal["VERIFIED", "PARTIALLY_VERIFIED", "CONFLICTING", "INFERRED", "UNKNOWN"]


class ReportCompany(BaseModel):
    id: str
    name: str
    domain: str | None
    country: str
    industry: str | None


class ReportJob(BaseModel):
    id: str
    status: str
    completed_at: datetime | None


class ReportDecision(BaseModel):
    tier: Literal["LOW", "MEDIUM", "HIGH"]
    action: Literal["PROCEED", "REVIEW", "ESCALATE"]
    insufficient_data: bool
    rule_fired: str
    is_override: bool
    override_reason: str | None


class ReportMetadata(BaseModel):
    research_date: datetime
    duration_seconds: float | None = None
    completion_status: str = "COMPLETED"
    research_outcome: str = "LIMITED"
    provider_failures: list[str] = Field(default_factory=list)
    providers_used: list[str] = Field(default_factory=list)
    fact_check_passed: bool = False
    fact_check_issues: list[str] = Field(default_factory=list)
    fact_check_retries: int = 0


class ReportScores(BaseModel):
    identity_confidence: float
    credibility: float
    risk: float | None
    opportunity: float | None
    research_coverage: float


class ReportFinding(BaseModel):
    label: str
    detail: str
    status: Verification
    confidence: float | None = Field(default=None, ge=0, le=1)
    references: list[str] = Field(default_factory=list)
    severity: str | None = None


class ReportSection(BaseModel):
    key: Literal["website", "registry", "reputation", "business", "risk", "opportunity"]
    title: str
    findings: list[ReportFinding]


class IntelligenceSection(BaseModel):
    key: str
    title: str
    findings: list[ReportFinding] = Field(min_length=1)


class UnavailableSection(BaseModel):
    key: str
    title: str
    reason: str


class PublicCompanySignalItem(BaseModel):
    source: str = "github"
    organization: str
    repository: str
    description: str | None = None
    url: str
    last_pushed_at: str | None = None
    match_reason: str = ""
    references: list[str] = Field(default_factory=list)


class PublicCompanySignals(BaseModel):
    status: Literal["COLLECTED", "EMPTY", "UNAVAILABLE", "NOT_ATTEMPTED"] = "NOT_ATTEMPTED"
    organization: str | None = None
    organization_url: str | None = None
    reason: str | None = None
    items: list[PublicCompanySignalItem] = Field(default_factory=list)


SourceStatus = Literal[
    "SUCCESS", "PARTIAL", "RESTRICTED", "NOT_FOUND", "NOT_CONFIGURED", "DISABLED", "QUOTA_EXCEEDED", "FAILED",
    "LINK_ONLY",  # a link was found but the page was never opened, so it is not an attempt
]


class SourceActivity(BaseModel):
    discovery_status: str | None = None
    """One source this run tried, or could not use."""

    source: str
    category: str
    status: SourceStatus
    attempts: int = 0
    succeeded: int = 0
    from_cache: int = 0
    reason: str | None = None
    key: str = ""  # stable id, e.g. "gleif" or "linkedin"
    method: str = ""
    references: list[str] = Field(default_factory=list)  # report sources this row produced
    profiles: list[SocialProfileOut] = Field(default_factory=list)


class SourceSummary(BaseModel):
    attempted: int
    successful: int
    partial: int
    restricted: int
    failed: int
    not_found: int
    verified_evidence: int


class ReportSource(BaseModel):
    category: str = "Other"
    collection_method: str = "Not recorded"
    published_at: datetime | None = None
    excerpt: str = ""
    source_role: str = "SUPPORTING_REFERENCE"
    provider: str = "unknown"
    reference: str
    title: str
    url: str
    source_type: str
    status: Verification
    confidence: float = Field(ge=0, le=1)
    retrieved_at: datetime
    evidence_ids: list[str] = Field(min_length=1)
    direct_link: bool = True  # False when the url is a shared page, not this company's own record
    record_id: str | None = None  # how to find the record when there is no direct link


class CompanyReport(BaseModel):
    schema_version: Literal[1] = 1
    generated_at: datetime
    company: ReportCompany
    job: ReportJob
    executive_summary: list[ReportFinding] = Field(min_length=1, max_length=3)
    sections: list[ReportSection]
    verification: list[ReportFinding]
    scores: ReportScores | None
    score_factors: list[ReportFinding]
    triage: ReportDecision | None
    important_sources: list[str]
    sources: list[ReportSource]
    intelligence_sections: list[IntelligenceSection] = Field(default_factory=list)
    unavailable_sections: list[UnavailableSection] = Field(default_factory=list)
    source_activity: list[SourceActivity] = Field(default_factory=list)
    source_summary: SourceSummary | None = None
    financial_intelligence: dict[str, Any] | None = None
    regulatory_news_intelligence: dict[str, Any] | None = None
    public_company_signals: PublicCompanySignals | None = None
    validated_claims: list[dict[str, Any]] = Field(default_factory=list)
    research_metadata: ReportMetadata | None = None
    limitations: list[str]
    disclaimer: str

    @model_validator(mode="after")
    def check_references(self) -> CompanyReport:
        if [section.key for section in self.sections] != ["website", "registry", "reputation", "business", "risk", "opportunity"]:
            raise ValueError("Expected all six report categories in order")
        references = {source.reference for source in self.sources}
        if len(references) != len(self.sources):
            raise ValueError("Source references must be unique")
        findings = self.executive_summary + self.verification + self.score_factors
        for section in [*self.sections, *self.intelligence_sections]:
            findings.extend(section.findings)
        if not references.issuperset(self.important_sources) or any(
            not references.issuperset(finding.references) for finding in findings
        ):
            raise ValueError("Report contains an unknown source reference")
        if self.public_company_signals and any(
            not references.issuperset(item.references) for item in self.public_company_signals.items
        ):
            raise ValueError("Public company signals contain an unknown source reference")
        return self


class ReportEditorialSelection(BaseModel):
    highlights: list[int] = Field(min_length=1, max_length=3)
