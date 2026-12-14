from __future__ import annotations

from types import SimpleNamespace
import uuid

import pytest

from app.schemas.research import (
    BusinessActivityReport,
    EntityResolutionResult,
    FinancialReport,
    LegalReport,
    OpportunityRecommendation,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.a5_risk import run_a5_risk_investigator
from app.services.agents.a6_opportunity import VE_SERVICE_CATALOG, run_a6_opportunity_investigator
from app.services.llm import llm_manager
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.triage import evaluate_triage


class _StubSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        self.added.append(obj)

    def flush(self) -> None:
        pass


def test_a5_separates_technical_uncertainty_from_negative_evidence() -> None:
    stub = _StubSession()
    ev_web = str(uuid.uuid4())
    ev_reg = str(uuid.uuid4())

    # Case A: Technical uncertainty & provider unavailability only
    rep_uncertain, _, _, _ = run_a5_risk_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        lead_email="info@acme.example",
        website_report=WebsiteReport(
            domain="acme.example",
            reachable=False,
            http_status=403,
            access_status="RESTRICTED",
            failure_classification="ACCESS_RESTRICTED",
            domain_age_days=None,
            evidence_ids=[ev_web],
        ),
        legal_report=LegalReport(
            country="US",
            coverage_status="COVERED",
            lookup_outcome="REGISTRY_UNAVAILABLE",
            match_found=False,
        ),
        reputation_report=ReputationReport(search_available=False),
        business_report=BusinessActivityReport(),
        regulatory_news_report=RegulatoryNewsReport(news_available=False, gdelt_available=False),
        entity_resolution=EntityResolutionResult(status="AMBIGUOUS", confidence=0.4, reasoning="Multiple similar names"),
        conflicts=[],
        valid_evidence_ids={ev_web},
    )
    assert rep_uncertain.escalation_recommended is False
    assert rep_uncertain.technical_uncertainties
    assert all(f.signal_type == "TECHNICAL_UNCERTAINTY" for f in rep_uncertain.flags)
    assert all(f.status == "UNKNOWN" for f in rep_uncertain.flags)

    # Case B: Actual negative evidence (parked + dissolved registry + official warning)
    rep_negative, _, _, _ = run_a5_risk_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        lead_email="info@badcorp.example",
        website_report=WebsiteReport(
            domain="badcorp.example",
            reachable=True,
            http_status=200,
            domain_age_days=500,
            is_parked=True,
            evidence_ids=[ev_web],
        ),
        legal_report=LegalReport(
            country="GB",
            coverage_status="COVERED",
            lookup_outcome="MATCHED",
            match_found=True,
            company_active=False,
            legal_name="BadCorp Ltd",
            legal_status="Dissolved",
            official_warnings=["FCA unauthorized firm notice"],
            evidence_ids=[ev_reg],
        ),
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
        conflicts=[],
        valid_evidence_ids={ev_web, ev_reg},
    )
    assert rep_negative.escalation_recommended is True
    assert rep_negative.escalation_reasons
    high_strong = [f for f in rep_negative.flags if f.severity == "HIGH" and f.evidence_strength == "STRONG"]
    assert high_strong
    assert all(f.signal_type == "NEGATIVE_EVIDENCE" for f in high_strong)


def test_a5_no_fraud_classification_for_gmail_domain_age_missing_social_or_unavailable_records() -> None:
    stub = _StubSession()
    ev_web = str(uuid.uuid4())
    rep, _, _, _ = run_a5_risk_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        lead_email="founder@gmail.com",
        website_report=WebsiteReport(
            domain="newstartup.example",
            reachable=True,
            http_status=200,
            tls_valid=True,
            domain_age_days=20,
            evidence_ids=[ev_web],
        ),
        legal_report=LegalReport(country="IN", coverage_status="NOT_COVERED", lookup_outcome="JURISDICTION_NOT_COVERED"),
        reputation_report=ReputationReport(profiles=[], search_available=False),
        business_report=BusinessActivityReport(industry="Software"),
        regulatory_news_report=RegulatoryNewsReport(news_available=False, gdelt_available=False),
        conflicts=[],
        valid_evidence_ids={ev_web},
    )
    assert rep.escalation_recommended is False
    combined_text = " ".join([rep.summary, *(f.title + " " + f.description for f in rep.flags)]).lower()
    for banned in ("fraud", "fraudulent", "scam", "illegal"):
        assert banned not in combined_text
    assert "do not indicate" in rep.summary.lower()


def test_a5_prevents_duplicate_penalties_and_detects_conflicts_and_unsupported_claims() -> None:
    stub = _StubSession()
    ev_web = str(uuid.uuid4())
    ev_reg = str(uuid.uuid4())
    ev_biz = str(uuid.uuid4())

    rep, _, _, _ = run_a5_risk_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        lead_email="sales@gmail.com",
        website_report=WebsiteReport(domain="acme.example", reachable=True, http_status=200, domain_age_days=600, evidence_ids=[ev_web]),
        legal_report=LegalReport(
            country="US",
            coverage_status="COVERED",
            match_found=True,
            legal_name="Acme Corp",
            official_warnings=["SEC Trading Suspension Order 2025"],
            evidence_ids=[ev_reg],
        ),
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(
            industry="Software",
            self_reported_claims=["Serving 10,000 Fortune enterprises globally"],
            corroborated_facts=[],
            matches_stated_identity=False,
            identity_consistency_notes="Website promotes crypto trading instead of stated healthcare SaaS.",
            evidence_ids=[ev_biz],
        ),
        regulatory_news_report=RegulatoryNewsReport(
            material_regulatory_actions=["SEC Trading Suspension Order 2025"],
            evidence_ids=[ev_reg],
        ),
        conflicts=[
            ConflictDraft(
                field="business_email",
                values=[{"source": "lead_email", "value": "@gmail.com"}],
                evidence_ids=[ev_web],
                confidence=0.95,
                severity="MEDIUM",
                description="Free-mail domain used.",
            ),
            ConflictDraft(
                field="company_name",
                values=[{"source": "lead", "value": "Acme"}, {"source": "registry", "value": "Other LLC"}],
                evidence_ids=[ev_reg],
                confidence=0.85,
                severity="HIGH",
                description="Material company name mismatch.",
            ),
        ],
        valid_evidence_ids={ev_web, ev_reg, ev_biz},
    )

    email_flags = [f for f in rep.flags if "free-mail" in f.title.lower() or "business_email" in f.title.lower()]
    assert len(email_flags) == 1

    warning_flags = [f for f in rep.flags if "sec trading suspension" in f.description.lower()]
    assert len(warning_flags) == 1

    assert rep.unsupported_claims
    assert any(f.signal_type == "UNSUPPORTED_CLAIM" for f in rep.flags)
    assert any(f.signal_type == "CONFLICT" for f in rep.flags)


def test_a5_escalates_serious_evidence_backed_findings_in_triage() -> None:
    stub = _StubSession()
    ev_reg = str(uuid.uuid4())
    w = WebsiteReport(domain="clean.example", reachable=True, http_status=200, dns_resolved=True, tls_valid=True, domain_age_days=1200, pages_crawled=["https://clean.example", "https://clean.example/about"], evidence_ids=[ev_reg])
    l = LegalReport(country="GB", coverage_status="COVERED", match_found=True, company_active=False, legal_name="Clean Ltd", legal_status="Dissolved", match_confidence=0.9, evidence_ids=[ev_reg])
    r = ReputationReport()
    b = BusinessActivityReport(industry="Technology", services_and_products=["Software"], evidence_ids=[ev_reg])

    risk_rep, _, _, _ = run_a5_risk_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        lead_email="ops@clean.example",
        website_report=w,
        legal_report=l,
        reputation_report=r,
        business_report=b,
        conflicts=[],
        valid_evidence_ids={ev_reg},
    )
    assert risk_rep.escalation_recommended is True

    sc = compute_deterministic_scores(
        lead_email="ops@clean.example",
        website_report=w,
        legal_report=l,
        reputation_report=r,
        business_report=b,
        risk_report=risk_rep,
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=3,
    )
    triage = evaluate_triage(sc, l, [], risk_report=risk_rep)
    assert triage.tier == "HIGH"
    assert triage.action == "ESCALATE"


def test_a6_deterministic_mapping_and_10_service_catalog() -> None:
    expected_services = {
        "Dedicated Developers",
        "Software Development",
        "AI/ML",
        "AI Automation",
        "Data Engineering",
        "QA & Testing",
        "IT Support",
        "Customer Support",
        "Back-Office Operations",
        "Digital Marketing",
    }
    assert {name for name, _ in VE_SERVICE_CATALOG} == expected_services

    ev_id = str(uuid.uuid4())
    rep, prov, _model, _tok = run_a6_opportunity_investigator(
        company_name="Acme SaaS Inc",
        country="US",
        website_report=WebsiteReport(
            domain="acmesaas.example",
            reachable=True,
            domain_age_days=1500,
            pages_crawled=["https://acmesaas.example", "https://acmesaas.example/careers", "https://acmesaas.example/platform"],
            sections_detected=["platform", "careers"],
            evidence_ids=[ev_id],
        ),
        reputation_report=ReputationReport(employee_presence_signals=["50-200 employees on public directory"]),
        business_report=BusinessActivityReport(
            industry="B2B SaaS",
            business_model="Subscription software platform",
            services_and_products=["Cloud software platform", "AI workflow automation", "Data analytics pipeline"],
            technology_and_ops_capabilities=["API integrations", "Machine learning"],
            hiring_and_expansion_signals=["Hiring engineering developer team"],
            evidence_ids=[ev_id],
        ),
        financial_report=FinancialReport(
            business_maturity="Established",
            expansion_and_hiring_signals=["Opening regional engineering hub"],
            evidence_ids=[ev_id],
        ),
        valid_evidence_ids={ev_id},
    )
    assert prov == "disabled"
    assert rep.recommendations
    for rec in rep.recommendations:
        assert rec.service_area in expected_services
        assert rec.observed_signal
        assert rec.evidence_ids
        assert rec.potential_requirement
        assert rec.suggested_sales_approach
        assert rec.confidence_level in ("HIGH", "MEDIUM", "LOW")
        assert rec.assumptions_and_limitations


def test_a6_guardrails_no_confirmed_intent_or_invented_budgets(monkeypatch: pytest.MonkeyPatch) -> None:
    ev_id = str(uuid.uuid4())
    fake_llm = OpportunityReport(
        outsourcing_suitability="HIGH",
        recommendations=[
            OpportunityRecommendation(
                service_area="Dedicated Developers",
                suitability="HIGH",
                observed_signal="Careers page lists software engineering roles.",
                potential_requirement="Confirmed purchasing intention with $500k budget and ready to buy immediately.",
                suggested_sales_approach="Pitch dedicated team.",
                reasoning="Confirmed purchasing intention.",
                confidence=0.85,
                evidence_ids=[ev_id],
            )
        ],
        evidence_ids=[ev_id],
    )
    monkeypatch.setattr(
        llm_manager,
        "generate_structured",
        lambda **_kw: SimpleNamespace(available=True, provider="groq", model="mock", parsed=fake_llm, tokens_used=42),
    )

    rep, prov, _model, _tok = run_a6_opportunity_investigator(
        company_name="Acme SaaS Inc",
        country="US",
        website_report=WebsiteReport(domain="acmesaas.example", reachable=True, evidence_ids=[ev_id]),
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(industry="SaaS", services_and_products=["Software"], evidence_ids=[ev_id]),
        valid_evidence_ids={ev_id},
    )
    assert prov == "groq"
    assert len(rep.recommendations) == 1
    rec = rep.recommendations[0]
    joined = f"{rec.potential_requirement} {rec.reasoning}".lower()
    assert "confirmed purchasing intention" not in joined
    assert "$500k budget" not in joined
    assert "ready to buy" not in joined
    assert rec.assumptions_and_limitations


def test_high_opportunity_cannot_reduce_risk_or_override_identity_uncertainty() -> None:
    ev_id = str(uuid.uuid4())
    high_opp = OpportunityReport(
        outsourcing_suitability="HIGH",
        recommendations=[
            OpportunityRecommendation(service_area=name, suitability="HIGH", reasoning="Strong signal", confidence=0.9, evidence_ids=[ev_id])
            for name, _ in VE_SERVICE_CATALOG[:4]
        ],
        evidence_ids=[ev_id],
    )

    # 1. High-risk company (parked + official warning)
    w_risk = WebsiteReport(domain="parked.example", reachable=True, is_parked=True, domain_age_days=30, evidence_ids=[ev_id])
    l_risk = LegalReport(country="US", coverage_status="COVERED", match_found=False, official_warnings=["SEC warning"], evidence_ids=[ev_id])
    b_high = BusinessActivityReport(
        industry="SaaS",
        hiring_and_expansion_signals=["Hiring engineers"],
        technology_and_ops_capabilities=["AI", "Cloud"],
        evidence_ids=[ev_id],
    )
    sc_no_opp = compute_deterministic_scores(
        lead_email="hi@gmail.com",
        website_report=w_risk,
        legal_report=l_risk,
        reputation_report=ReputationReport(),
        business_report=b_high,
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=2,
    )
    sc_high_opp = compute_deterministic_scores(
        lead_email="hi@gmail.com",
        website_report=w_risk,
        legal_report=l_risk,
        reputation_report=ReputationReport(),
        business_report=b_high,
        risk_report=RiskReport(),
        opportunity_report=high_opp,
        conflicts=[],
        total_evidence_count=2,
    )
    assert sc_high_opp.opportunity > sc_no_opp.opportunity
    assert sc_high_opp.risk == sc_no_opp.risk
    triage_high_risk = evaluate_triage(sc_high_opp, l_risk, [])
    assert triage_high_risk.tier == "MEDIUM"  # No validated adverse flags supplied
    assert triage_high_risk.action == "REVIEW"

    # 2. Identity uncertainty (low identity confidence / low coverage) with high opportunity
    w_uncertain = WebsiteReport(domain="uncertain.example", reachable=False, http_status=403, evidence_ids=[ev_id])
    l_uncertain = LegalReport(country="US", coverage_status="COVERED", lookup_outcome="AMBIGUOUS_MATCH", match_found=False)
    sc_uncertain = compute_deterministic_scores(
        lead_email="ops@uncertain.example",
        website_report=w_uncertain,
        legal_report=l_uncertain,
        reputation_report=ReputationReport(),
        business_report=b_high,
        risk_report=RiskReport(),
        opportunity_report=high_opp,
        conflicts=[],
        total_evidence_count=1,
    )
    assert sc_uncertain.opportunity >= 60.0
    assert sc_uncertain.identity_confidence < 60.0
    triage_uncertain = evaluate_triage(sc_uncertain, l_uncertain, [])
    assert triage_uncertain.tier != "LOW"
    assert triage_uncertain.action != "PROCEED"
