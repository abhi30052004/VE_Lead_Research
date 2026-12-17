from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.db.models import Claim, Company, Evidence, ResearchJob, Scorecard, TriageDecision
from app.schemas.reports import (
    CompanyReport,
    ReportCompany,
    ReportDecision,
    ReportFinding,
    ReportJob,
    ReportMetadata,
    ReportScores,
    ReportSection,
    ReportSource,
)
from app.services.pipeline.fact_checker import fact_check_and_repair_report, run_final_fact_check
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.reports import render_markdown_report, render_pdf_report


def _sample_report(*, company_id: str, ev_id: str, url: str = "https://acme.example/about") -> CompanyReport:
    now = datetime.now(timezone.utc)
    return CompanyReport(
        generated_at=now,
        company=ReportCompany(id=company_id, name="Acme Corp", domain="acme.example", country="US", industry="SaaS"),
        job=ReportJob(id=str(uuid4()), status="COMPLETED", completed_at=now),
        executive_summary=[ReportFinding(label="Identity", detail="Acme Corp verified.", status="VERIFIED", confidence=0.9, references=["S1"])],
        sections=[
            ReportSection(key="website", title="Website and domain", findings=[ReportFinding(label="Site", detail="Acme Corp online.", status="VERIFIED", confidence=0.9, references=["S1"])]),
            ReportSection(key="registry", title="Company registry", findings=[ReportFinding(label="Registry", detail="Active corporation.", status="VERIFIED", confidence=0.9, references=["S1"])]),
            ReportSection(key="reputation", title="Online presence and reputation", findings=[ReportFinding(label="Profiles", detail="No issues.", status="UNKNOWN")]),
            ReportSection(key="business", title="Business activity", findings=[ReportFinding(label="Revenue", detail="Reported revenue USD 5000000.", status="VERIFIED", confidence=0.9, references=["S1"])]),
            ReportSection(key="risk", title="Risk indicators", findings=[ReportFinding(label="Risk", detail="Low risk.", status="UNKNOWN")]),
            ReportSection(key="opportunity", title="Business opportunities", findings=[ReportFinding(label="Dedicated Developers", detail="High opportunity (inferred).", status="INFERRED", confidence=0.6, references=["S1"])]),
        ],
        verification=[ReportFinding(label="Cross-verification", detail="Consistent.", status="UNKNOWN")],
        scores=ReportScores(identity_confidence=85, credibility=80, risk=15, opportunity=70, research_coverage=85),
        score_factors=[],
        triage=ReportDecision(tier="LOW", action="PROCEED", insufficient_data=False, rule_fired="RULE_5", is_override=False, override_reason=None),
        important_sources=["S1"],
        sources=[
            ReportSource(
                reference="S1",
                title="SEC EDGAR",
                url=url,
                source_type="registry_sec_edgar",
                status="VERIFIED",
                confidence=0.9,
                retrieved_at=now,
                evidence_ids=[ev_id],
            )
        ],
        research_metadata=ReportMetadata(
            research_date=now,
            duration_seconds=12.4,
            completion_status="COMPLETED",
            providers_used=["groq", "duckduckgo"],
        ),
        limitations=[],
        disclaimer="Disclaimer.",
    )


def test_citation_integrity_rejects_invented_url_and_wrong_company() -> None:
    comp_id = str(uuid4())
    other_comp_id = uuid4()
    ev = Evidence(
        id=uuid4(),
        company_id=other_comp_id,  # Belongs to a different company!
        title="Other Corp",
        url="https://acme.example/about",
        source_type="registry_sec_edgar",
        excerpt="Acme Corp revenue 5000000.",
        confidence=0.9,
        retrieved_at=datetime.now(timezone.utc),
        verification_status="VERIFIED",
    )
    rep = _sample_report(company_id=comp_id, ev_id=str(ev.id))
    outcome = run_final_fact_check(rep, evidence_items=[ev], company_id=comp_id)
    assert outcome.passed is False
    assert any("another company" in i for i in outcome.issues)
    assert outcome.report is not None
    assert outcome.report.sections[0].findings[0].status == "UNKNOWN"

    # Invented URL rejected
    ev_same = Evidence(
        id=uuid4(),
        company_id=uuid4(),
        title="Acme",
        url="https://real-persisted.example/",
        source_type="registry_sec_edgar",
        excerpt="Acme Corp",
        confidence=0.9,
        retrieved_at=datetime.now(timezone.utc),
        verification_status="VERIFIED",
    )
    rep_invented = _sample_report(company_id=str(ev_same.company_id), ev_id=str(ev_same.id), url="https://invented-url.example/fake")
    outcome2 = run_final_fact_check(rep_invented, evidence_items=[ev_same], company_id=str(ev_same.company_id))
    assert outcome2.passed is False
    assert any("not backed by persisted evidence" in i for i in outcome2.issues)


def test_unsupported_numerical_claims_and_self_reported_downgrade() -> None:
    comp_id = uuid4()
    ev = Evidence(
        id=uuid4(),
        company_id=comp_id,
        title="Acme Website",
        url="https://acme.example/about",
        source_type="official_website",
        excerpt="Acme Corp builds cloud software.",
        confidence=0.8,
        retrieved_at=datetime.now(timezone.utc),
        verification_status="VERIFIED",
    )
    rep = _sample_report(company_id=str(comp_id), ev_id=str(ev.id))
    rep.sources[0].source_type = "official_website"
    # Opportunity wrongly marked VERIFIED instead of INFERRED
    rep.sections[5].findings[0].status = "VERIFIED"

    outcome = run_final_fact_check(rep, evidence_items=[ev], company_id=str(comp_id))
    assert outcome.passed is False
    assert rep.sections[3].findings[0].status == "UNKNOWN"  # 5000000 not in excerpt
    assert rep.sections[5].findings[0].status == "INFERRED"  # Downgraded to INFERRED


def test_bounded_retry_partial_report_and_score_triage_consistency() -> None:
    comp_id = uuid4()
    ev = Evidence(
        id=uuid4(),
        company_id=comp_id,
        title="SEC",
        url="https://acme.example/about",
        source_type="registry_sec_edgar",
        excerpt="Acme Corp revenue 5000000.",
        confidence=0.9,
        retrieved_at=datetime.now(timezone.utc),
        verification_status="VERIFIED",
    )
    calls = {"edit": []}

    def _builder(do_edit: bool) -> CompanyReport:
        calls["edit"].append(do_edit)
        r = _sample_report(company_id=str(comp_id), ev_id=str(ev.id))
        if do_edit:
            r.sections[3].findings[0].detail = "Reported revenue USD 99999999."  # Unsupported on edited pass
        r.scores.risk = 5.0  # Tampered score
        r.triage.tier = "HIGH"  # Tampered triage
        return r

    outcome = fact_check_and_repair_report(
        _builder,
        evidence_items=[ev],
        company_id=str(comp_id),
        expected_scores={"identity_confidence": 85.0, "credibility": 80.0, "risk": 15.0, "opportunity": 70.0, "research_coverage": 85.0},
        expected_triage=("LOW", "PROCEED"),
        max_retries=1,
    )
    assert calls["edit"] == [True, False]
    assert outcome.retries_used == 1
    assert outcome.report is not None
    assert outcome.report.scores.risk == 15.0
    assert outcome.report.triage.tier == "LOW"
    assert outcome.report.triage.action == "PROCEED"


def test_report_builder_claims_metadata_markdown_and_pdf_rendering() -> None:
    now = datetime.now(timezone.utc)
    started = now - timedelta(seconds=8)
    company = Company(id=uuid4(), name="Acme Corp", domain="acme.example", country="US", industry="SaaS")
    job = ResearchJob(id=uuid4(), status="COMPLETED", created_at=started, started_at=started, completed_at=now)
    ev = Evidence(
        id=uuid4(),
        company_id=company.id,
        title="Acme Official",
        url="https://acme.example/",
        source_type="official_website",
        excerpt="Acme Corp provides cloud software development.",
        confidence=0.85,
        retrieved_at=now,
        verification_status="VERIFIED",
    )
    claim = Claim(
        claim_type="service_offering",
        subject="Acme Corp",
        claim_text="Offers: Cloud software development",
        verification_status="SELF_REPORTED",
        confidence=0.6,
        independent_source_count=1,
    )
    job.partial_results = {
        "a1_website": {"reachable": True, "evidence_ids": [str(ev.id)]},
        "a2_legal": {"country": "US", "coverage_status": "COVERED"},
        "a4_business": {"industry": "SaaS", "services_and_products": ["Cloud software development"], "evidence_ids": [str(ev.id)]},
    }
    sc = Scorecard(identity_confidence=75, credibility=70, risk=20, opportunity=60, research_coverage=70, missing_information=[])
    td = TriageDecision(tier="LOW", action="PROCEED", insufficient_data=False, is_override=False, rule_fired="RULE_5")

    report = build_company_report(
        company=company,
        job=job,
        scorecard=sc,
        triage=td,
        evidence_items=[ev],
        conflicts=[],
        risk_flags=[],
        claims=[claim],
        providers_used=["groq", "duckduckgo"],
    )
    assert report.research_metadata is not None
    assert report.research_metadata.duration_seconds == 8.0
    assert report.research_metadata.providers_used == ["groq", "duckduckgo"]
    assert len(report.validated_claims) == 1

    md = render_markdown_report(report)
    assert "Duration:" in md and "8s" in md
    assert "[S1](<" in md

    pdf = render_pdf_report(report)
    assert pdf.startswith(b"%PDF-")
    assert b"/Subtype /Link" in pdf
    assert b"/URI" in pdf


def test_score_check_tolerates_none_scores() -> None:
    """Regression: a None score (insufficient data) must not crash the final fact check."""
    comp_id = uuid4()
    ev = Evidence(
        id=uuid4(), company_id=comp_id, agent="A2_LEGAL", title="Registry", url="https://acme.example/about",
        source_type="registry_sec_edgar", excerpt="Acme Corp Active corporation revenue 5000000.", confidence=0.9,
        retrieved_at=datetime.now(timezone.utc), verification_status="VERIFIED",
    )
    rep = _sample_report(company_id=str(comp_id), ev_id=str(ev.id))
    rep.scores.opportunity = None  # type: ignore[assignment]
    outcome = run_final_fact_check(
        rep, evidence_items=[ev], company_id=str(comp_id),
        expected_scores={"identity_confidence": 85.0, "opportunity": None, "risk": 20.0},
    )
    assert rep.scores.opportunity is None
    assert rep.scores.risk == 20.0
    assert any("'risk'" in i for i in outcome.issues)
    assert not any("'opportunity'" in i for i in outcome.issues)


def test_withheld_report_score_is_not_a_mismatch() -> None:
    """The report hides opportunity when there are no recommendations; that must not fail the fact-check."""
    comp_id = uuid4()
    ev = Evidence(
        id=uuid4(), company_id=comp_id, agent="A2_LEGAL", title="Registry", url="https://acme.example/about",
        source_type="registry_sec_edgar", excerpt="Acme Corp Active corporation revenue 5000000.", confidence=0.9,
        retrieved_at=datetime.now(timezone.utc), verification_status="VERIFIED",
    )
    rep = _sample_report(company_id=str(comp_id), ev_id=str(ev.id))
    rep.scores.opportunity = None  # type: ignore[assignment]
    outcome = run_final_fact_check(
        rep, evidence_items=[ev], company_id=str(comp_id),
        expected_scores={"identity_confidence": 85.0, "credibility": 80.0, "risk": 15.0, "opportunity": 20.0, "research_coverage": 85.0},
    )
    assert rep.scores.opportunity is None
    assert not any("Score mismatch" in i for i in outcome.issues)


def test_build_company_report_keeps_scraped_official_website_when_name_or_domain_differs() -> None:
    """Scraped official_website evidence must populate 'Public website' as VERIFIED even if lead name has a typo or company.domain is unset."""
    from app.db.models import Company, ResearchJob
    from app.services.pipeline.report_content import build_company_report

    now = datetime.now(timezone.utc)
    company = Company(id=uuid4(), name="Delloite", domain=None, country="GB")
    ev_id = uuid4()
    ev = Evidence(
        id=ev_id,
        company_id=company.id,
        agent="A1_WEBSITE",
        title="Deloitte | Audit, Consulting, Financial Advisory",
        url="https://www.deloitte.com/uk/en.html",
        source_type="official_website",
        excerpt="Deloitte provides audit, consulting, tax and advisory services.",
        confidence=0.9,
        retrieved_at=now,
        verification_status="VERIFIED",
        provider="playwright",
    )
    job = ResearchJob(
        id=uuid4(),
        company_id=company.id,
        status="PARTIAL",
        created_at=now,
        completed_at=now,
        partial_results={
            "a1_website": {
                "domain": "deloitte.com",
                "reachable": True,
                "evidence_ids": [str(ev_id)],
            }
        },
    )
    report = build_company_report(
        company=company,
        job=job,
        scorecard=None,
        triage=None,
        evidence_items=[ev],
        conflicts=[],
        risk_flags=[],
    )
    website_sec = next(sec for sec in report.sections if sec.key == "website")
    pub = next(f for f in website_sec.findings if f.label == "Public website")
    assert pub.status == "VERIFIED"
    assert "Retrieved readable public content" in pub.detail
    assert pub.references

