from __future__ import annotations

import uuid
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import filter_private_lead_data
from app.schemas.research import (
    BusinessActivityReport,
    ClaimVerificationSummary,
    EntityResolutionResult,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a2_legal import run_a2_legal_investigator
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.agents.base import create_evidence
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.curator import CollectedEvidenceBundle, is_third_party_homepage
from app.services.providers.search import search_web_public
from app.services.providers.manager import provider_manager

MAX_RE_RESEARCH_ROUNDS = 2


@dataclass
class QualityGateResult:
    sufficient: bool
    requirements: dict[str, str] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    missing_categories: list[str] = field(default_factory=list)
    missing_critical_claims: list[str] = field(default_factory=list)
    stages_to_retry: list[str] = field(default_factory=list)
    reformulated_queries: list[str] = field(default_factory=list)
    can_re_research: bool = False


def apply_privacy_filter(payload: dict[str, Any]) -> dict[str, Any]:
    """Scrub private lead PII/CRM fields before external/LLM research stages."""
    return filter_private_lead_data(payload)


def evaluate_research_quality_gate(
    *,
    entity_resolution: EntityResolutionResult | None,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    claim_summary: ClaimVerificationSummary | None,
    conflicts: list[ConflictDraft],
    bundle: CollectedEvidenceBundle | None,
    re_research_round: int,
    remaining_seconds: float,
    has_provider_quota: bool = True,
    search_configured: bool = True,
    tried_queries: set[str] | None = None,
) -> QualityGateResult:
    """
    Evaluate 6 quality criteria before A5/A6 and finalization:
    1. Entity resolution confidence
    2. Required research categories
    3. Missing critical claims
    4. Evidence authority & freshness
    5. Unresolved material contradictions
    6. Remaining research time & provider quota

    A further round is allowed only when it could change the result: a failed source to retry or a
    search not yet tried. Completed searches that found nothing are not repeated.
    """
    reasons: list[str] = []
    missing_categories: list[str] = []
    missing_critical_claims: list[str] = []
    stages_to_retry: list[str] = []
    queries: list[str] = []

    # 1. Entity resolution confidence
    if entity_resolution is not None and (entity_resolution.status != "RESOLVED" or entity_resolution.confidence < 0.6):
        reasons.append(f"Entity resolution is {entity_resolution.status} (confidence={entity_resolution.confidence:.2f}).")

    # 2. Required research categories
    # A1 does not pick a website from search while the identity is ambiguous, so only a known URL is worth retrying.
    can_discover_website = search_configured and not (entity_resolution and entity_resolution.status == "AMBIGUOUS")
    if not website_report.reachable:
        missing_categories.append("website")
        if website_report.http_status not in (401, 403, 429) and website_report.access_status not in ("BLOCKED", "RESTRICTED") and (
            can_discover_website or website_report.supplied_url or website_report.discovered_url
        ):
            stages_to_retry.append("a1_website")
    if legal_report.coverage_status == "COVERED" and legal_report.lookup_outcome == "REGISTRY_UNAVAILABLE":
        missing_categories.append("legal")
        if not any(code in " ".join(legal_report.limitations) for code in ("403", "401", "PermissionError")):
            stages_to_retry.append("a2_legal")
    if not reputation_report.search_available or (not reputation_report.profiles and not reputation_report.mentions):
        missing_categories.append("reputation")
        if search_configured and not reputation_report.search_available:
            stages_to_retry.append("a3_reputation")
    if business_report.industry == "Unknown" and not business_report.services_and_products:
        missing_categories.append("business")
        stages_to_retry.append("a4_business")

    # 3. Missing critical claims
    if claim_summary is not None:
        for c in claim_summary.claims:
            if c.claim_type in ("legal_registration", "business_activity") and c.verification_status == "UNVERIFIED":
                missing_critical_claims.append(c.claim_type)
        for task in claim_summary.follow_up_tasks:
            if not search_configured or task.suggested_query in (tried_queries or set()):
                continue
            if task.suggested_query and task.suggested_query not in queries:
                queries.append(task.suggested_query)

    # 4. Evidence authority & freshness
    if bundle is not None:
        if bundle.independent_group_count == 0:
            reasons.append("No independent verified evidence groups collected.")
        if bundle.stale_evidence_ids and len(bundle.stale_evidence_ids) == len(bundle.evidence_rows):
            reasons.append("All collected evidence is stale (>730 days).")

    # 5. Unresolved material contradictions
    material_conflicts = [c for c in conflicts if c.severity in ("MEDIUM", "HIGH")]
    if material_conflicts or (claim_summary and claim_summary.contradictions):
        reasons.append(f"Detected {len(material_conflicts)} material conflict(s) requiring verification.")

    if missing_categories:
        reasons.append(f"Missing/incomplete categories: {', '.join(missing_categories)}.")
    if missing_critical_claims:
        reasons.append(f"Unverified critical claims: {', '.join(sorted(set(missing_critical_claims)))}.")

    sufficient = not reasons and not missing_categories and not missing_critical_claims and not (
        bundle is not None and bundle.independent_group_count == 0
    )

    # 6. Remaining time, round cap (<=2), and provider quota
    can_retry = (
        not sufficient
        and re_research_round < MAX_RE_RESEARCH_ROUNDS
        and remaining_seconds > 5.0
        and has_provider_quota
        # A4 reruns whenever its inputs change, so on its own it is not a reason for another round.
        and bool(set(stages_to_retry) - {"a4_business"} or queries)
    )

    requirements = {
        "website_domain": "SUPPORTED" if website_report.reachable and website_report.dns_resolved else "INCOMPLETE",
        "legal_registration": "SUPPORTED" if legal_report.match_found else "INCOMPLETE",
        "online_reputation": "SUPPORTED" if reputation_report.profiles or reputation_report.mentions else "INCOMPLETE",
        "business_activity": "SUPPORTED" if business_report.services_and_products else "INCOMPLETE",
        "warning_signs": "ASSESSABLE" if website_report.evidence_ids or legal_report.evidence_ids else "UNASSESSED",
        "ve_opportunities": "ASSESSABLE" if business_report.evidence_ids and business_report.services_and_products else "UNASSESSED",
    }
    return QualityGateResult(
        sufficient=sufficient,
        requirements=requirements,
        reasons=reasons,
        missing_categories=missing_categories,
        missing_critical_claims=sorted(set(missing_critical_claims)),
        stages_to_retry=list(dict.fromkeys(stages_to_retry)),
        reformulated_queries=queries[:4],
        can_re_research=can_retry,
    )


def run_targeted_re_research(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    supplied_website: str | None,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    quality_gate: QualityGateResult,
    tried_queries: set[str],
    depth: str,
    re_research_round: int,
    remaining_seconds: float = 30,
    pages: list | None = None,
    budget: SharedResearchBudget | None = None,
    entity_resolution: EntityResolutionResult | None = None,
    evidence_since: datetime | None = None,
) -> dict[str, Any]:
    """
    Execute bounded targeted re-research for only the failed/missing stages,
    reusing existing valid evidence and reformulating unsuccessful queries.

    `re_research_updated` lists the inputs that improved; downstream stages rerun only for those.
    """
    settings = get_settings()
    if re_research_round >= MAX_RE_RESEARCH_ROUNDS or remaining_seconds <= 0:
        return {"re_research_round": re_research_round, "targeted_queries_tried": [], "re_research_updated": []}
    deadline = time.monotonic() + remaining_seconds
    updates: dict[str, Any] = {
        "re_research_round": re_research_round + 1,
        "targeted_queries_tried": [],
    }
    improved: list[str] = []
    max_pages = min(4, settings.max_pages_per_job)

    # Retry A1 only if website was unreachable and we have a candidate URL or search fallback
    if time.monotonic() < deadline and "a1_website" in quality_gate.stages_to_retry and not website_report.reachable:
        w_rep, pages = run_a1_website_investigator(
            db,
            company_id=company_id,
            job_id=job_id,
            company_name=company_name,
            country=country,
            supplied_website=supplied_website or website_report.discovered_url,
            max_pages=max_pages,
            entity_resolution=entity_resolution,
        )
        updates["website_report"] = w_rep.model_dump()
        if pages:
            updates["pages"] = pages
        website_report = w_rep
        if w_rep.reachable:
            improved.append("website")

    # Retry A2 only if registry was unavailable
    if time.monotonic() < deadline and "a2_legal" in quality_gate.stages_to_retry:
        l_rep = run_a2_legal_investigator(
            db,
            company_id=company_id,
            job_id=job_id,
            company_name=company_name,
            country=country,
            website_report=website_report,
        )
        updates["legal_report"] = l_rep.model_dump()
        if l_rep.lookup_outcome != "REGISTRY_UNAVAILABLE":
            improved.append("legal")

    # Retry A3 / alternative search queries
    if time.monotonic() < deadline and "a3_reputation" in quality_gate.stages_to_retry and any(provider_manager.is_provider_configured(p) for p in ("tavily", "duckduckgo")):
        r_rep, hits = run_a3_reputation_investigator(
            db,
            company_id=company_id,
            job_id=job_id,
            company_name=company_name,
            country=country,
            website_report=website_report,
            budget=budget,
            evidence_since=evidence_since,
        )
        updates["reputation_report"] = r_rep.model_dump()
        if r_rep.profiles or r_rep.mentions:
            improved.append("reputation")
        if hits:
            updates["reputation_hits"] = hits

    # Reformulated follow-up queries (skipping already-tried queries)
    new_queries: list[str] = []
    for q in quality_gate.reformulated_queries:
        if time.monotonic() >= deadline:
            break
        if q in tried_queries or q in new_queries:
            continue
        if budget is not None and not budget.acquire_search(q, agent="RE_RESEARCH", followup=True):
            continue
        new_queries.append(q)
        try:
            hits = search_web_public(db, q, max_results=3, job_id=job_id)
            for h in [h for h in hits if not is_third_party_homepage(h.url, website_report.domain)][:2]:
                create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="RE_RESEARCH",
                    title=h.title or q,
                    summary=h.snippet or h.title,
                    url=h.url,
                    source_type=f"search_{h.provider}",
                    excerpt=h.snippet,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.6,
                )
                if "evidence" not in improved:
                    improved.append("evidence")
        except Exception:
            continue

    updates["targeted_queries_tried"] = new_queries
    updates["re_research_updated"] = improved
    db.commit()
    return updates
