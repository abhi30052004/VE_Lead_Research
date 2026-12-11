from __future__ import annotations

import json
import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import AgentRun, Evidence, OutboxEvent, ResearchJob
from app.schemas.research import BusinessActivityReport
from app.services.llm import LLMManager
from app.services.orchestrator.graph import execute_research_workflow
from app.services.orchestrator.intake import create_manual_research_job, intake_lead
from app.services.providers.crawl import CrawledPage
from app.services.providers.domain import DomainIntel
from app.services.providers.registry import RegistryLookupResult, RegistryOfficer
from app.services.providers.search import SearchHit


def test_end_to_end_pipeline_retry_and_history_preservation(db_session, monkeypatch):
    # Mock external network providers cleanly
    monkeypatch.setattr(
        "app.services.agents.a1_website.search_web_public",
        lambda db, q, **kw: [SearchHit(title="Acme Cloud", url="https://acmecloud.io", snippet="Acme Cloud official", provider="duckduckgo")],
    )
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain",
        lambda db, dom, **kw: DomainIntel(domain=dom, dns_resolved=True, tls_valid=True, domain_age_days=1200, rdap_created_at="2023-01-01T00:00:00Z"),
    )
    monkeypatch.setattr(
        "app.services.agents.a1_website.crawl_company_site",
        lambda db, url, **kw: [
            CrawledPage(
                url="https://acmecloud.io",
                final_url="https://acmecloud.io",
                status_code=200,
                title="Acme Cloud | Enterprise SaaS & AI Automation",
                text="Acme Cloud delivers enterprise software platforms, cloud data engineering, AI automation, and open careers for dedicated developers.",
                emails=["contact@acmecloud.io"],
                phones=["+1-415-555-0199"],
                social_links={"linkedin": "https://linkedin.com/company/acmecloud"},
                content_hash="hash-1",
            )
        ],
    )
    monkeypatch.setattr(
        "app.services.agents.a2_legal.lookup_company_registry",
        lambda db, **kw: RegistryLookupResult(
            country="US",
            coverage_status="COVERED",
            registry_name="sec_edgar",
            match_found=True,
            registration_number="CIK-00012345",
            legal_name="Acme Cloud Inc",
            legal_status="Active",
            registered_address="100 Main St, San Francisco, US",
            officers=[RegistryOfficer(name="Jane Doe", role="CEO", appointed_on="2023-01-15")],
            match_confidence=0.9,
            match_reasoning="Matched SEC EDGAR record.",
            source_url="https://www.sec.gov/edgar/browse/?CIK=00012345",
        ),
    )
    monkeypatch.setattr(
        "app.services.agents.a3_reputation.search_web_public",
        lambda db, q, **kw: [
            SearchHit(title="Acme Cloud LinkedIn", url="https://linkedin.com/company/acmecloud", snippet="acmecloud.io · 45 employees", provider="duckduckgo")
        ],
    )

    # 1. Lead intake without website -> A1 discovers website, creates job + outbox atomically
    outcome = intake_lead(
        db_session,
        company_name="Acme Cloud Inc",
        website=None,
        business_email="ops@acmecloud.io",
        country="US",
        industry="Software",
        source="ui",
    )
    db_session.commit()
    assert outcome.outbox_event is not None
    assert outcome.outbox_event.event_type == "RESEARCH_JOB_CREATED"

    job_id = str(outcome.job.id)
    status_res = execute_research_workflow(job_id)
    assert status_res == "COMPLETED"

    db_session.expire_all()
    job = db_session.scalar(select(ResearchJob).where(ResearchJob.id == outcome.job.id))
    assert job is not None
    assert job.status == "COMPLETED"
    assert job.progress_pct == 100
    assert job.scorecard is not None
    assert job.triage_decision is not None
    assert job.triage_decision.tier == "LOW"
    assert "a4_business" in job.partial_results
    assert "a6_opportunity" in job.partial_results
    # A6 consumed real A4 output
    assert len(job.partial_results["a6_opportunity"]["recommendations"]) >= 1

    ev_count_run1 = db_session.query(Evidence).filter(Evidence.job_id == job.id).count()
    assert ev_count_run1 >= 4

    # 2. Repeat research on same company preserves prior job & evidence
    job2, _, _ = create_manual_research_job(db_session, company=outcome.company, depth="standard")
    db_session.commit()
    assert execute_research_workflow(str(job2.id)) == "COMPLETED"

    db_session.expire_all()
    total_jobs = db_session.query(ResearchJob).filter(ResearchJob.company_id == outcome.company.id).count()
    assert total_jobs == 2
    assert db_session.query(Evidence).filter(Evidence.job_id == job.id).count() == ev_count_run1
    assert db_session.query(Evidence).filter(Evidence.job_id == job2.id).count() >= 4


def test_partial_results_survive_agent_failure_and_retry_uses_new_execution_id(db_session, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("Simulated A3 timeout")

    monkeypatch.setattr(
        "app.services.agents.a1_website.crawl_company_site",
        lambda db, url, **kw: [
            CrawledPage(url=url, final_url=url, status_code=200, title="Beta Corp", text="Beta Corp software engineering services.", content_hash="h2")
        ],
    )
    monkeypatch.setattr("app.services.agents.a1_website.inspect_domain", lambda db, d, **kw: DomainIntel(domain=d, dns_resolved=True, tls_valid=True, domain_age_days=500))
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", boom)
    monkeypatch.setattr("app.services.agents.a2_legal.lookup_company_registry", lambda db, **kw: RegistryLookupResult(country="IN", coverage_status="NOT_COVERED", registry_name="gleif"))

    outcome = intake_lead(
        db_session,
        company_name="Beta Corp",
        website="https://betacorp.example",
        business_email="hello@betacorp.example",
        country="IN",
    )
    db_session.commit()
    old_exec_id = outcome.job.execution_id

    res = execute_research_workflow(str(outcome.job.id))
    assert res == "PARTIAL"
    db_session.expire_all()
    job = db_session.scalar(select(ResearchJob).where(ResearchJob.id == outcome.job.id))
    assert job is not None
    assert job.status == "PARTIAL"
    assert job.scorecard is not None  # Partial results still produced scorecard & triage!

    # Now fix A3 and simulate retry with new execution_id
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda db, q, **kw: [])
    job.retry_count += 1
    job.execution_id = uuid.uuid4().hex
    assert job.execution_id != old_exec_id
    job.status = "QUEUED"
    db_session.commit()

    res2 = execute_research_workflow(str(job.id))
    assert res2 == "COMPLETED"


def test_llm_failover_chain_and_invalid_json_retry(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_testkey1234567890")
    monkeypatch.setenv("GROQ_PRIMARY_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_SECONDARY_MODEL", "openai/gpt-oss-20b")
    get_settings.cache_clear()

    mgr = LLMManager()
    calls: list[tuple[str, str]] = []

    def fake_call(provider: str, model: str, system_prompt: str, user_prompt: str):
        calls.append((provider, model))
        if model == "openai/gpt-oss-120b":
            raise RuntimeError("429 Rate Limited")
        if model == "openai/gpt-oss-20b" and len(calls) == 2:
            return "not-valid-json", 10  # triggers bounded retry!
        return json.dumps({"industry": "Software", "business_model": "B2B SaaS"}), 42

    monkeypatch.setattr(mgr, "_call_provider", fake_call)
    res = mgr.generate_structured(
        system_prompt="Extract",
        context_payload={"company_name": "Acme", "contact_email": "secret@acme.com"},
        response_model=BusinessActivityReport,
    )
    assert res.available is True
    assert res.provider == "groq"
    assert res.model == "openai/gpt-oss-20b"
    assert res.parsed is not None and res.parsed.industry == "Software"
    assert len(calls) == 3

    monkeypatch.setenv("LLM_PROVIDER", "disabled")
    monkeypatch.setenv("GROQ_API_KEY", "")
    get_settings.cache_clear()
