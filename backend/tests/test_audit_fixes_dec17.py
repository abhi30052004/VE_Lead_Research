from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import Company, OutboxEvent, ResearchJob
from app.schemas.leads import LeadCreate
from app.schemas.reports import CompanyReport, IntelligenceSection, ReportCompany, ReportDecision, ReportFinding, ReportJob, ReportScores, ReportSection, ReportSource
from app.services.orchestrator.intake import (
    IdempotencyConflictError,
    compute_lead_idempotency_key,
    intake_lead,
    intake_leads,
)
from app.services.orchestrator.outbox import dispatch_outbox_events
from app.services.pipeline.fact_checker import run_final_fact_check


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with SessionLocal() as db:
        yield db


def test_fact_checker_rejects_unsupported_overview_figure_and_removes_unbacked_source() -> None:
    comp_id = uuid.uuid4()
    ev_id = str(uuid.uuid4())
    ev = SimpleNamespace(
        id=ev_id,
        company_id=comp_id,
        url="https://acme.example/about",
        title="Acme About",
        summary="Makes software",
        excerpt="Acme makes software.",
    )
    report = CompanyReport(
        generated_at="2026-12-17T00:00:00Z",
        company=ReportCompany(id=str(comp_id), name="Acme Corp", domain="acme.example", country="US", industry="Technology"),
        job=ReportJob(id=str(uuid.uuid4()), status="COMPLETED", completed_at=None),
        executive_summary=[ReportFinding(label="Summary", detail="Acme makes software.", status="PARTIALLY_VERIFIED", references=["S1"])],
        sections=[
            ReportSection(key=k, title=k.title(), findings=[])
            for k in ("website", "registry", "reputation", "business", "risk", "opportunity")
        ],
        verification=[],
        scores=ReportScores(identity_confidence=80, credibility=70, risk=10, opportunity=None, research_coverage=60),
        score_factors=[],
        triage=ReportDecision(tier="LOW", action="PROCEED", insufficient_data=False, rule_fired="R1", is_override=False, override_reason=None),
        important_sources=[],
        limitations=[],
        disclaimer="Public source research.",
        sources=[
            ReportSource(
                reference="S1",
                title="Acme About",
                url="https://acme.example/about",
                source_type="official_website",
                status="VERIFIED",
                confidence=0.9,
                retrieved_at="2026-12-17T00:00:00Z",
                evidence_ids=[ev_id],
            ),
            ReportSource(
                reference="S2",
                title="Invented Source",
                url="https://unbacked.example/page",
                source_type="public_web",
                status="VERIFIED",
                confidence=0.9,
                retrieved_at="2026-12-17T00:00:00Z",
                evidence_ids=[ev_id],
            ),
        ],
        intelligence_sections=[
            IntelligenceSection(
                key="overview",
                title="Overview",
                findings=[
                    ReportFinding(
                        label="Headcount",
                        detail="Acme Corp employs 999999 employees globally.",
                        status="VERIFIED",
                        references=["S1"],
                    )
                ],
            )
        ],
    )
    outcome = run_final_fact_check(report, evidence_items=[ev], company_id=str(comp_id))
    assert outcome.passed is False
    assert [s.reference for s in outcome.report.sources] == ["S1"]
    assert outcome.report.intelligence_sections[0].findings[0].status == "UNKNOWN"


def test_explicit_idempotency_keys_are_user_scoped_and_conflict_checked(db_session) -> None:
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    key_a = compute_lead_idempotency_key(
        company_name="Acme", business_email=None, website="https://acme.example",
        country="US", explicit_key="same-request", created_by_user_id=user_a,
    )
    key_b = compute_lead_idempotency_key(
        company_name="Acme", business_email=None, website="https://acme.example",
        country="US", explicit_key="same-request", created_by_user_id=user_b,
    )
    assert key_a != key_b

    out_a = intake_lead(
        db_session, company_name="Acme", website="https://acme.example", country="US",
        idempotency_key="same-request", created_by_user_id=user_a,
    )
    out_b = intake_lead(
        db_session, company_name="Acme", website="https://acme.example", country="US",
        idempotency_key="same-request", created_by_user_id=user_b,
    )
    assert out_a.lead.id != out_b.lead.id
    assert out_a.deduplicated is False
    assert out_b.deduplicated is False

    with pytest.raises(IdempotencyConflictError):
        intake_lead(
            db_session, company_name="Different Co", website="https://different.example", country="US",
            idempotency_key="same-request", created_by_user_id=user_a,
        )


def test_same_name_conflicting_domains_never_merge_single_or_bulk(db_session) -> None:
    out_1 = intake_lead(
        db_session, company_name="Apex Solutions", website="https://apex-one.example", country="US",
    )
    out_2 = intake_lead(
        db_session, company_name="Apex Solutions", website="https://apex-two.example", country="US",
    )
    assert out_1.company.id != out_2.company.id

    bulk = intake_leads(
        db_session,
        [
            LeadCreate(company_name="Apex Solutions", website="https://apex-three.example", country="US"),
            LeadCreate(company_name="Apex Solutions", website="https://apex-one.example", country="US"),
        ],
        source="csv",
    )
    assert bulk[0].company.id not in (out_1.company.id, out_2.company.id)
    assert bulk[1].company.id == out_1.company.id
    assert db_session.query(Company).count() == 3


def test_crm_delivery_outbox_blocks_non_completed_job(db_session) -> None:
    comp = Company(id=uuid.uuid4(), name="Test Co", normalized_name="test", domain="test.example", country="US")
    job = ResearchJob(
        id=uuid.uuid4(), company_id=comp.id, status="PARTIAL", depth="standard",
        progress_pct=100, current_stage="PARTIAL", execution_id="exec1", idempotency_key="job-key-1",
    )
    ev = OutboxEvent(
        job_id=job.id, event_type="CRM_DELIVERY",
        payload={"job_id": str(job.id), "company_id": str(comp.id)},
        delivery_status="PENDING",
    )
    db_session.add_all([comp, job, ev])
    db_session.commit()

    dispatch_outbox_events(db_session, limit=10)
    db_session.refresh(ev)
    assert ev.delivery_status == "DEAD_LETTER"
    assert "PARTIAL" in (ev.last_error or "")


def test_source_activity_distinguishes_api_response_from_verified_match() -> None:
    from datetime import datetime, timezone
    from app.db.models import ProviderUsageLog
    from app.services.pipeline.source_activity import summarise_attempts

    logs = [
        ProviderUsageLog(
            provider="gleif",
            operation="registry_lookup",
            success=True,
            cached=False,
            created_at=datetime.now(timezone.utc),
        ),
        ProviderUsageLog(
            provider="tavily",
            operation="search",
            success=True,
            cached=False,
            created_at=datetime.now(timezone.utc),
        ),
    ]
    rows = {r.key: r for r in summarise_attempts(logs, evidence=[])}
    assert rows["gleif"].status == "NOT_FOUND"
    assert "API responded" in (rows["gleif"].reason or "")
    assert rows["tavily"].status == "NOT_FOUND"
    assert "Search completed" in (rows["tavily"].reason or "")
