from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    OpportunityRecommendation,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskFlagOut,
    RiskReport,
    WebsiteReport,
)
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.scoring import SCORING_RULE_VERSION, compute_deterministic_scores
from app.services.pipeline.triage import TRIAGE_RULE_VERSION, evaluate_triage


def test_rule_version_provisional_label_and_tls_not_proof_of_legitimacy() -> None:
    ev_id = str(uuid.uuid4())
    w = WebsiteReport(domain="acme.example", reachable=True, http_status=200, dns_resolved=True, tls_valid=True, evidence_ids=[ev_id])
    l = LegalReport(country="US", coverage_status="COVERED", match_found=False)
    sc = compute_deterministic_scores(
        lead_email="ops@acme.example",
        website_report=w,
        legal_report=l,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=1,
    )
    assert sc.rule_version == SCORING_RULE_VERSION
    assert SCORING_RULE_VERSION in sc.rationale
    assert "not calibrated probabilities" in sc.rationale.lower()

    tls_factor = next(f for f in sc.factors if "tls" in f.factor.lower())
    assert "does not prove business legitimacy" in tls_factor.reasoning.lower()

    triage = evaluate_triage(sc, l, [])
    assert triage.rule_version == TRIAGE_RULE_VERSION


def test_missing_information_reduces_coverage_without_inflating_risk() -> None:
    ev_id = str(uuid.uuid4())
    w_blocked = WebsiteReport(
        domain="shielded.example",
        reachable=False,
        http_status=403,
        access_status="RESTRICTED",
        failure_classification="ACCESS_RESTRICTED",
        domain_age_days=None,
        evidence_ids=[ev_id],
    )
    l_unavail = LegalReport(country="US", coverage_status="COVERED", lookup_outcome="REGISTRY_UNAVAILABLE", match_found=False)
    r_unavail = ReputationReport(search_available=False)

    sc = compute_deterministic_scores(
        lead_email="ops@shielded.example",
        website_report=w_blocked,
        legal_report=l_unavail,
        reputation_report=r_unavail,
        business_report=BusinessActivityReport(),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=0,
    )
    assert sc.risk == 0.0  # Missing coverage is not adverse company evidence
    assert sc.research_coverage == 0.0
    assert sc.missing_information
    triage = evaluate_triage(sc, l_unavail, [])
    assert triage.tier == "MEDIUM"
    assert triage.action == "REVIEW"
    assert triage.insufficient_data is True


def test_distinguishes_domain_age_from_incorporation_age_and_genuine_startup() -> None:
    ev_id = str(uuid.uuid4())
    old_inc = (datetime.now(timezone.utc) - timedelta(days=1500)).date().isoformat()
    w_rebrand = WebsiteReport(
        domain="rebrand.example",
        reachable=True,
        http_status=200,
        dns_resolved=True,
        tls_valid=True,
        domain_age_days=45,  # Recent domain
        pages_crawled=["https://rebrand.example", "https://rebrand.example/about"],
        evidence_ids=[ev_id],
    )
    l_old = LegalReport(
        country="GB",
        coverage_status="COVERED",
        match_found=True,
        legal_name="Established Holdings Ltd",
        legal_status="Active",
        incorporation_date=old_inc,
        match_confidence=0.92,
        evidence_ids=[ev_id],
    )
    sc_established = compute_deterministic_scores(
        lead_email="team@rebrand.example",
        website_report=w_rebrand,
        legal_report=l_old,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(industry="FinTech", services_and_products=["Payments"], evidence_ids=[ev_id]),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=4,
    )
    assert any("incorporation age" in f.factor.lower() for f in sc_established.factors)
    assert sc_established.risk < 35.0  # Established corporate entity with new rebrand domain is NOT high risk
    triage = evaluate_triage(sc_established, l_old, [])
    assert triage.action != "ESCALATE"

    # Genuine young startup with Gmail -> REVIEW, not ESCALATE (no fraud label)
    w_startup = WebsiteReport(
        domain="youngstartup.io",
        reachable=True,
        http_status=200,
        dns_resolved=True,
        tls_valid=True,
        domain_age_days=120,
        pages_crawled=["https://youngstartup.io", "https://youngstartup.io/product"],
        evidence_ids=[ev_id],
    )
    l_none = LegalReport(country="IN", coverage_status="NOT_COVERED", match_found=False)
    sc_startup = compute_deterministic_scores(
        lead_email="founder@gmail.com",
        website_report=w_startup,
        legal_report=l_none,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(industry="SaaS", services_and_products=["Analytics"], evidence_ids=[ev_id]),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=2,
    )
    triage_startup = evaluate_triage(sc_startup, l_none, [])
    assert triage_startup.tier == "MEDIUM"
    assert triage_startup.action == "REVIEW"


def test_duplicate_indicators_and_correlated_evidence_do_not_double_count() -> None:
    ev1 = SimpleNamespace(
        id=uuid.uuid4(),
        entity_relevance_score=0.95,
        dedup_group_id="grp-1",
        authority_rank=0.9,
        verification_status="VERIFIED",
    )
    ev2_dup = SimpleNamespace(
        id=uuid.uuid4(),
        entity_relevance_score=0.95,
        dedup_group_id="grp-1",  # Correlated/syndicated copy of ev1
        authority_rank=0.9,
        verification_status="VERIFIED",
    )
    ev3_irrel = SimpleNamespace(
        id=uuid.uuid4(),
        entity_relevance_score=0.1,  # Irrelevant source
        dedup_group_id="grp-irrel",
        authority_rank=0.5,
        verification_status="UNVERIFIED",
    )
    dup_conflicts = [
        ConflictDraft(field="company_name", values=[], evidence_ids=[str(ev1.id)], confidence=0.85, severity="HIGH", description="Name mismatch"),
        ConflictDraft(field="company_name", values=[], evidence_ids=[str(ev2_dup.id)], confidence=0.85, severity="HIGH", description="Duplicate name mismatch"),
    ]
    w = WebsiteReport(domain="acme.example", reachable=True, http_status=200, dns_resolved=True, evidence_ids=[str(ev1.id), str(ev2_dup.id), str(ev3_irrel.id)])
    l = LegalReport(country="US", coverage_status="COVERED", match_found=True, legal_name="Other Corp", match_confidence=0.9, evidence_ids=[str(ev1.id)])

    sc = compute_deterministic_scores(
        lead_email="ops@acme.example",
        website_report=w,
        legal_report=l,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=dup_conflicts,
        total_evidence_count=2,
        evidence_items=[ev1, ev2_dup, ev3_irrel],
    )
    conflict_factors = [f for f in sc.factors if "Cross-verification conflict: company_name" in f.factor]
    assert len(conflict_factors) == 1  # Duplicate conflict on same field is not double-counted
    reach_factor = next(f for f in sc.factors if f.factor == "Reachable official website & DNS")
    assert reach_factor.evidence_ids == [str(ev1.id)]  # Deduplicated & irrelevant excluded


def test_high_opportunity_high_risk_company_escalates_and_conflicting_evidence_reviews() -> None:
    ev_id = str(uuid.uuid4())
    high_opp = OpportunityReport(
        outsourcing_suitability="HIGH",
        recommendations=[
            OpportunityRecommendation(service_area="Software Development", suitability="HIGH", reasoning="Strong signal", confidence=0.9, evidence_ids=[ev_id]),
            OpportunityRecommendation(service_area="Dedicated Developers", suitability="HIGH", reasoning="Hiring", confidence=0.9, evidence_ids=[ev_id]),
            OpportunityRecommendation(service_area="AI/ML", suitability="HIGH", reasoning="AI", confidence=0.9, evidence_ids=[ev_id]),
        ],
        evidence_ids=[ev_id],
    )
    w = WebsiteReport(domain="risky.example", reachable=True, is_parked=True, domain_age_days=20, evidence_ids=[ev_id])
    l = LegalReport(country="US", coverage_status="COVERED", match_found=True, legal_name="Risky Corp", match_confidence=0.9, official_warnings=["SEC enforcement action"], evidence_ids=[ev_id])
    rn = RegulatoryNewsReport(material_regulatory_actions=["SEC enforcement action"], evidence_ids=[ev_id])

    sc = compute_deterministic_scores(
        lead_email="ops@risky.example",
        website_report=w,
        legal_report=l,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(hiring_and_expansion_signals=["Hiring"], technology_and_ops_capabilities=["AI"], evidence_ids=[ev_id]),
        risk_report=RiskReport(),
        opportunity_report=high_opp,
        conflicts=[],
        total_evidence_count=3,
        regulatory_news_report=rn,
    )
    assert sc.opportunity >= 75.0
    assert sc.risk >= 65.0
    triage = evaluate_triage(sc, l, [], regulatory_news_report=rn)
    assert triage.tier == "HIGH"
    assert triage.action == "ESCALATE"


def test_adverse_media_dns_failure_identity_mismatch_and_business_conflict_score_risk() -> None:
    ev_id = str(uuid.uuid4())
    w = WebsiteReport(
        domain="dead-mismatch.example",
        reachable=False,
        dns_resolved=False,
        authenticity_flags=["website_identity_mismatch"],
        evidence_ids=[ev_id],
    )
    risk_rep = RiskReport(
        flags=[
            RiskFlagOut(
                category="adverse_media",
                severity="HIGH",
                status="PRESENT",
                title="Enforcement notice",
                description="Confirmed regulatory enforcement notice.",
                evidence_ids=[ev_id],
                confidence=0.85,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG",
            )
        ]
    )
    conflicts = [
        ConflictDraft(
            field="business_activity",
            severity="MEDIUM",
            description="Stated SaaS vs actual wholesale.",
            values=[],
            evidence_ids=[ev_id],
            confidence=0.8,
        )
    ]
    sc = compute_deterministic_scores(
        lead_email="ops@dead-mismatch.example",
        website_report=w,
        legal_report=LegalReport(country="US", coverage_status="COVERED", match_found=False),
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
        risk_report=risk_rep,
        opportunity_report=OpportunityReport(),
        conflicts=conflicts,
        total_evidence_count=1,
    )
    # 25 (DNS) + 20 (identity mismatch) + 8 (business_activity conflict) + 20 (adverse media HIGH) = 73.0
    assert sc.risk == 73.0
    assert any("dns" in f.factor.lower() for f in sc.factors)
    assert any("identity mismatch" in f.factor.lower() for f in sc.factors)
    assert any("adverse media" in f.factor.lower() for f in sc.factors)

