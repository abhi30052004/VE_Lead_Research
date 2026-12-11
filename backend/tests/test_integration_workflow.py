from __future__ import annotations

import json
import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import AgentRun, Evidence, OutboxEvent, Report, ResearchJob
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
    assert execute_research_workflow(job_id, execution_id="superseded-execution") == "SKIPPED"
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
    snapshot = db_session.scalar(select(Report).where(Report.job_id == job.id, Report.format == "json"))
    assert snapshot.summary_json["report"]["job"]["status"] == "COMPLETED"
    assert snapshot.summary_json["report"]["job"]["completed_at"]
    assert snapshot.summary_json["report"]["score_factors"]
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


def test_unavailable_sources_produce_partial_report_without_automatic_proceed(db_session, monkeypatch):
    monkeypatch.setattr("app.services.agents.a1_website.search_web_public", lambda *args, **kwargs: [])
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda *args, **kwargs: [])
    monkeypatch.setattr("app.services.agents.a2_legal.lookup_company_registry", lambda *args, **kwargs: RegistryLookupResult(
        country="IN", coverage_status="NOT_COVERED", registry_name="gleif",
    ))
    intake = intake_lead(db_session, company_name="Empty Sources & Co.", website=None,
                         business_email="audit@example.test", country="IN")
    db_session.commit()
    assert execute_research_workflow(str(intake.job.id)) == "PARTIAL"
    db_session.refresh(intake.job)
    assert intake.job.current_stage == "PARTIAL"
    assert intake.job.triage_decision.action == "REVIEW"
    assert intake.job.triage_decision.insufficient_data
    report = db_session.scalar(select(Report).where(Report.job_id == intake.job.id, Report.format == "json"))
    assert report.summary_json["report"]["job"]["status"] == "PARTIAL"
    opportunity = report.summary_json["report"]["sections"][-1]
    assert opportunity["findings"][0]["status"] == "UNKNOWN"
    assert report.summary_json["report"]["sources"] == []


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


def test_outbox_redis_disconnect_reconnect_result_backend_and_duplicate_delivery(db_session, monkeypatch):
    from app.services.orchestrator import outbox as outbox_mod
    from app.workers.celery_app import celery_app
    from app.workers.tasks import run_research_job_task

    try:
        # Prepare a fresh queued lead + outbox event in non-eager mode
        outcome = intake_lead(
            db_session,
            company_name="Outbox Recovery Co",
            website="https://outboxrecovery.example",
            business_email="ops@outboxrecovery.example",
            country="US",
        )
        db_session.commit()
        job = outcome.job
        ev = outcome.outbox_event
        assert job.status == "QUEUED"
        assert ev is not None

        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        get_settings.cache_clear()

        # 1. Redis broker unavailable during dispatch -> stays QUEUED & PENDING, then FAILED at 5 attempts
        monkeypatch.setattr(outbox_mod, "check_redis_endpoint", lambda url, timeout=0.8: (False, "ConnectionError"))
        for expected_attempt in range(1, 6):
            count = outbox_mod.dispatch_outbox_events(db_session)
            db_session.commit()
            db_session.refresh(ev)
            db_session.refresh(job)
            assert count == 0
            assert job.status == "QUEUED"
            assert ev.attempts == expected_attempt
            assert ev.last_error and "broker unreachable" in ev.last_error.lower()
            assert ev.delivery_status == ("FAILED" if expected_attempt >= 5 else "PENDING")

        # 2. Simulate Redis reconnect ONLY for broker while result_backend remains unreachable & broken
        if hasattr(celery_app, "backend") and celery_app.backend is not None:
            celery_app.backend._connection_error = RuntimeError("Retry limit exceeded while trying to reconnect to the Celery result store backend.")

        published_calls: list[dict] = []

        def fake_apply_async(*args, **kwargs):
            published_calls.append({"args": args, "kwargs": kwargs})
            return None

        monkeypatch.setattr(run_research_job_task, "apply_async", fake_apply_async)
        monkeypatch.setattr(
            outbox_mod,
            "check_redis_endpoint",
            lambda url, timeout=0.8: (True, "PONG") if url.endswith("/1") else (False, "Backend down"),
        )

        # Outbox recovery resets FAILED -> PENDING for QUEUED job and publishes cleanly with ignore_result=True
        recovered = outbox_mod.recover_outbox_events(db_session)
        db_session.commit()
        db_session.refresh(ev)
        assert recovered == 1
        assert ev.delivery_status == "DISPATCHED"
        assert ev.last_error is None
        assert len(published_calls) == 1
        assert published_calls[0]["kwargs"]["ignore_result"] is True
        assert published_calls[0]["kwargs"]["task_id"] == f"research:{job.id}:{job.execution_id}"

        # 3. Duplicate task delivery guard: if job is RUNNING or COMPLETED, duplicate execution/outbox is skipped
        job.status = "RUNNING"
        db_session.commit()
        assert execute_research_workflow(str(job.id), allow_running_retry=False) == "RUNNING"

        dup_ev = OutboxEvent(
            job_id=job.id,
            event_type="RESEARCH_JOB_CREATED",
            payload={"job_id": str(job.id), "company_id": str(job.company_id), "execution_id": job.execution_id},
            delivery_status="PENDING",
        )
        db_session.add(dup_ev)
        db_session.commit()
        assert outbox_mod.dispatch_outbox_events(db_session) == 0
        db_session.refresh(dup_ev)
        assert dup_ev.delivery_status == "DISPATCHED"
        assert len(published_calls) == 1  # No duplicate publish!

        # 4. Normal execution completes QUEUED -> RUNNING -> COMPLETED
        monkeypatch.setattr(
            "app.services.agents.a1_website.search_web_public",
            lambda db, q, **kw: [SearchHit(title="Outbox Recovery", url="https://outboxrecovery.example", snippet="Official", provider="duckduckgo")],
        )
        monkeypatch.setattr(
            "app.services.agents.a1_website.crawl_company_site",
            lambda db, url, **kw: [CrawledPage(url=url, final_url=url, status_code=200, title="Outbox Recovery Co", text="Software services", content_hash="h-out")],
        )
        monkeypatch.setattr(
            "app.services.agents.a1_website.inspect_domain",
            lambda db, dom, **kw: DomainIntel(domain=dom, dns_resolved=True, tls_valid=True, domain_age_days=800),
        )
        monkeypatch.setattr(
            "app.services.agents.a2_legal.lookup_company_registry",
            lambda db, **kw: RegistryLookupResult(country="US", coverage_status="COVERED", registry_name="gleif"),
        )
        monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda db, q, **kw: [])
        job.status = "QUEUED"
        db_session.commit()
        assert execute_research_workflow(str(job.id)) == "COMPLETED"
    finally:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
        get_settings.cache_clear()
