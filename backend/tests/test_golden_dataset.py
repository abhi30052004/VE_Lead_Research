from __future__ import annotations

import pytest

from app.schemas.research import BusinessActivityReport, LegalReport, OpportunityReport, ReputationReport, RiskReport, WebsiteReport
from app.services.pipeline.cross_verifier import run_cross_verification
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.triage import evaluate_triage

# Controlled 30-company Golden Dataset validating scoring & triage stability
GOLDEN_CASES = [
    # 8 Verified established businesses -> LOW / PROCEED
    ("Northstar Software Inc", "northstar.io", "ops@northstar.io", "US", "COVERED", True, True, 1100, False, False, 0, "LOW"),
    ("Albion Analytics Ltd", "albionanalytics.co.uk", "hello@albionanalytics.co.uk", "GB", "COVERED", True, True, 900, False, False, 0, "LOW"),
    ("Pacific Cloud Corp", "pacificcloud.com", "team@pacificcloud.com", "US", "COVERED", True, True, 1500, False, False, 0, "LOW"),
    ("Thames FinTech Plc", "thamesfintech.co.uk", "contact@thamesfintech.co.uk", "GB", "COVERED", True, True, 2000, False, False, 0, "LOW"),
    ("Summit Data Systems", "summitdata.ai", "info@summitdata.ai", "US", "COVERED", True, True, 750, False, False, 0, "LOW"),
    ("Horizon BioTech Inc", "horizonbiotech.com", "admin@horizonbiotech.com", "US", "COVERED", True, True, 1800, False, False, 0, "LOW"),
    ("Camden Logistics Ltd", "camdenlogistics.co.uk", "sales@camdenlogistics.co.uk", "GB", "COVERED", True, True, 800, False, False, 0, "LOW"),
    ("Cascade Robotics", "cascaderobotics.io", "eng@cascaderobotics.io", "US", "COVERED", True, True, 600, False, False, 0, "LOW"),

    # 5 Newly registered domains (<180 days) -> REVIEW; youth is not confirmed misconduct
    ("FreshLaunch Labs", "freshlaunch.ai", "founder@freshlaunch.ai", "US", "COVERED", False, True, 25, False, False, 0, "MEDIUM"),
    ("RapidScale Studio", "rapidscale.dev", "hi@gmail.com", "US", "COVERED", False, True, 12, False, False, 0, "MEDIUM"),
    ("NewVenture UK", "newventure.co.uk", "ceo@newventure.co.uk", "GB", "COVERED", False, True, 45, False, False, 0, "MEDIUM"),
    ("SparkNew Media", "sparknew.io", "contact@yahoo.com", "GB", "COVERED", False, True, 30, False, False, 0, "MEDIUM"),
    ("ZeroDay Commerce", "zerodayshop.com", "admin@zerodayshop.com", "US", "COVERED", False, True, 7, False, False, 0, "MEDIUM"),

    # 4 Parked websites without validated adverse findings -> REVIEW
    ("ParkedAlpha LLC", "parkedalpha.com", "sales@gmail.com", "US", "COVERED", False, True, 200, True, False, 0, "MEDIUM"),
    ("SedoHoldings Co", "sedoholdings.net", "info@sedoholdings.net", "GB", "COVERED", False, True, 400, True, True, 0, "MEDIUM"),
    ("DomainFlip Inc", "domainflip.org", "hi@outlook.com", "US", "COVERED", False, True, 90, True, False, 0, "MEDIUM"),
    ("ForSaleTech Ltd", "forsaletech.co.uk", "admin@forsaletech.co.uk", "GB", "COVERED", False, True, 50, True, True, 0, "MEDIUM"),

    # 4 Conflicting company details -> MEDIUM or HIGH
    ("Mismatch Name Corp", "mismatch.com", "ops@mismatch.com", "US", "COVERED", True, True, 800, False, False, 1, "MEDIUM"),
    ("CrossDomain Ltd", "crossdomain.co.uk", "ceo@unrelated-mail.com", "GB", "COVERED", True, True, 700, False, False, 0, "MEDIUM"),
    ("WrongCountry Inc", "wrongcountry.io", "info@wrongcountry.io", "US", "COVERED", True, True, 600, False, False, 1, "MEDIUM"),
    ("DualConflict Group", "dualconflict.com", "lead@anotherdomain.org", "US", "COVERED", True, True, 40, False, True, 1, "MEDIUM"),

    # 4 Unsupported registry countries (IN, SG, AE, BR) -> NOT_COVERED, NOT auto-High!
    ("Noida Tech Solutions", "noidatech.in", "contact@noidatech.in", "IN", "NOT_COVERED", False, True, 1400, False, False, 0, "MEDIUM"),
    ("LionCity Cloud Pte", "lioncitycloud.sg", "hello@lioncitycloud.sg", "SG", "NOT_COVERED", False, True, 1000, False, False, 0, "MEDIUM"),
    ("DesertAI Systems", "desertai.ae", "ops@desertai.ae", "AE", "NOT_COVERED", False, True, 800, False, False, 0, "MEDIUM"),
    ("RioDigital Ltda", "riodigital.com.br", "info@gmail.com", "BR", "NOT_COVERED", False, True, 900, False, False, 0, "MEDIUM"),

    # 3 Placeholder / template websites -> MEDIUM or HIGH
    ("LoremAgency Inc", "loremagency.com", "hi@loremagency.com", "US", "COVERED", False, True, 300, False, True, 0, "MEDIUM"),
    ("UnderConst Co", "underconst.co.uk", "team@gmail.com", "GB", "COVERED", False, True, 100, False, True, 0, "MEDIUM"),
    ("TemplateClone Ltd", "templateclone.io", "info@templateclone.io", "US", "COVERED", False, True, 400, False, True, 0, "MEDIUM"),

    # 2 Unreachable / limited public info -> MEDIUM (insufficient data) or HIGH
    ("GhostSite Co", "ghostsite-unreachable.invalid", "info@ghostsite-unreachable.invalid", "US", "COVERED", False, False, None, False, False, 0, "MEDIUM"),
    ("MinimalInfo Corp", "minimalinfo.invalid", "ceo@gmail.com", "IN", "NOT_COVERED", False, False, None, False, False, 0, "MEDIUM"),
]


@pytest.mark.parametrize(
    "name,domain,email,country,cov_status,reg_match,reachable,age_days,parked,placeholder,extra_conflict,expected_tier",
    GOLDEN_CASES,
)
def test_golden_dataset_30_companies(
    name, domain, email, country, cov_status, reg_match, reachable, age_days, parked, placeholder, extra_conflict, expected_tier
):
    w = WebsiteReport(
        supplied_url=f"https://{domain}",
        final_url=f"https://{domain}" if reachable else None,
        domain=domain,
        reachable=reachable,
        http_status=200 if reachable else None,
        dns_resolved=reachable,
        tls_valid=True if reachable else None,
        domain_age_days=age_days,
        pages_crawled=[f"https://{domain}", f"https://{domain}/about"] if reachable else [],
        is_parked=parked,
        has_placeholder_text=placeholder,
        authenticity_flags=(["parked_domain_indicators"] if parked else []) + (["placeholder_text_detected"] if placeholder else []),
        evidence_ids=["ev-web-1"] if reachable else [],
    )
    legal_name = "Completely Other Entity LLC" if (extra_conflict and name.startswith("Mismatch")) else name
    reg_addr = "101 Marina Bay, Singapore" if name.startswith("WrongCountry") else f"10 Main St, {country}"
    l = LegalReport(
        country=country,
        coverage_status=cov_status,
        registry_used="companies_house" if country == "GB" else ("sec_edgar" if country == "US" else "gleif"),
        match_found=reg_match,
        legal_name=legal_name if reg_match else None,
        legal_status="Active" if reg_match else None,
        registered_address=reg_addr if reg_match else None,
        match_confidence=0.9 if reg_match else 0.0,
        evidence_ids=["ev-reg-1"],
    )
    r = ReputationReport(
        profiles=[],
        evidence_ids=["ev-rep-1"] if reachable else [],
    )
    b = BusinessActivityReport(
        industry="Technology" if reachable else "Unknown",
        services_and_products=["Software Development"] if reachable else [],
        evidence_ids=["ev-web-1"] if reachable else [],
    )
    conflicts = run_cross_verification(
        lead_company_name=name,
        lead_website=f"https://{domain}",
        lead_email=email,
        lead_country=country,
        lead_industry="Technology",
        website_report=w,
        legal_report=l,
        reputation_report=r,
        business_report=b,
    )
    sc = compute_deterministic_scores(
        lead_email=email,
        website_report=w,
        legal_report=l,
        reputation_report=r,
        business_report=b,
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=conflicts,
        total_evidence_count=4 if reachable else 1,
    )
    td = evaluate_triage(sc, l, conflicts)
    assert td.tier == expected_tier, f"Failed for {name}: got {td.tier} ({td.rule_fired}, risk={sc.risk}, id={sc.identity_confidence}, cov={sc.research_coverage})"
    if not reachable:
        assert td.insufficient_data is True or td.tier in ("MEDIUM", "HIGH")
