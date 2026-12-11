from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from operator import or_
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger, job_id_ctx
from app.db.models import (
    AgentRun,
    Company,
    Conflict,
    Evidence,
    Lead,
    OutboxEvent,
    Report,
    ResearchJob,
    Scorecard,
    ScoreFactor,
    TriageDecision,
)
from app.db.session import SessionLocal
from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    OpportunityReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a2_legal import run_a2_legal_investigator
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.agents.a4_business import run_a4_business_investigator
from app.services.agents.a5_risk import run_a5_risk_investigator
from app.services.agents.a6_opportunity import run_a6_opportunity_investigator
from app.services.orchestrator.events import job_event_bus
from app.services.pipeline.cross_verifier import ConflictDraft, run_cross_verification
from app.services.pipeline.curator import CuratedSource, curate_sources, normalize_source_url
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.triage import TriageDraft, evaluate_triage
from app.services.providers.crawl import CrawledPage
from app.services.providers.search import SearchHit

logger = get_logger(__name__)

class ResearchState(TypedDict, total=False):
    job_id: str
    company_id: str
    execution_id: str
    company_name: str
    country: str
    supplied_website: str | None
    lead_email: str
    lead_industry: str | None
    prior_runs_count: int
    website_report: dict[str, Any]
    pages: list[CrawledPage]
    reputation_report: dict[str, Any]
    reputation_hits: list[SearchHit]
    legal_report: dict[str, Any]
    curated_sources: list[CuratedSource]
    business_report: dict[str, Any]
    conflicts: list[ConflictDraft]
    risk_report: dict[str, Any]
    opportunity_report: dict[str, Any]
    had_failures: Annotated[bool, or_]
    cancelled: Annotated[bool, or_]


def _is_cancelled(db: Session, job_uuid: uuid.UUID) -> bool:
    db.expire_all()
    status = db.scalar(select(ResearchJob.status).where(ResearchJob.id == job_uuid))
    return status == "CANCELLED"


def _update_job_progress(
    db: Session,
    job: ResearchJob,
    *,
    stage: str,
    progress_pct: int,
    partial_key: str | None = None,
    partial_value: Any = None,
) -> None:
    job = db.scalar(
        select(ResearchJob).where(ResearchJob.id == job.id).with_for_update().execution_options(populate_existing=True)
    )
    if job is None or job.status != "RUNNING":
        return
    if progress_pct >= job.progress_pct:
        job.current_stage = stage
        job.progress_pct = progress_pct
    if partial_key is not None:
        current = dict(job.partial_results or {})
        current[partial_key] = partial_value
        job.partial_results = current
    db.commit()
    job_event_bus.publish(
        str(job.id),
        "progress",
        {
            "status": job.status,
            "stage": job.current_stage,
            "progress_pct": job.progress_pct,
            "partial_key": partial_key,
        },
    )


def _record_agent_run(
    db: Session,
    *,
    job_id: uuid.UUID,
    agent: str,
    attempt: int,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    latency_ms: int | None = None,
    tokens_used: int = 0,
) -> None:
    db.add(
        AgentRun(
            job_id=job_id,
            agent=agent,
            attempt=attempt,
            status=status,
            result=result,
            error=error,
            provider=provider,
            model=model,
            latency_ms=latency_ms,
            tokens_used=tokens_used,
            completed_at=datetime.now(timezone.utc),
        )
    )
    db.commit()


def execute_research_workflow(
    job_id_str: str, *, allow_running_retry: bool = False, execution_id: str | None = None
) -> str:
    """Run the complete LangGraph research pipeline for a ResearchJob."""
    token = job_id_ctx.set(job_id_str)
    job_uuid = uuid.UUID(job_id_str)

    try:
        with SessionLocal() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            if job is None:
                logger.error("ResearchJob %s not found", job_id_str)
                return "NOT_FOUND"
            if execution_id and execution_id != job.execution_id:
                return "SKIPPED"
            if job.status in ("COMPLETED", "PARTIAL", "CANCELLED", "FAILED"):
                logger.info("Skipping duplicate/terminal ResearchJob %s (status=%s)", job_id_str, job.status)
                return job.status
            if job.status == "RUNNING" and not allow_running_retry:
                logger.info("Skipping duplicate active ResearchJob %s (already RUNNING)", job_id_str)
                return job.status

            company = db.scalar(select(Company).where(Company.id == job.company_id))
            lead = db.scalar(select(Lead).where(Lead.id == job.lead_id)) if job.lead_id else None
            if company is None:
                job.status = "FAILED"
                job.error_message = "Associated company record missing"
                db.commit()
                return "FAILED"

            now = datetime.now(timezone.utc)
            if job.status == "QUEUED":
                claimed = db.execute(
                    update(ResearchJob)
                    .where(ResearchJob.id == job_uuid, ResearchJob.status == "QUEUED", ResearchJob.execution_id == job.execution_id)
                    .values(status="RUNNING", started_at=now, current_stage="HYDRATING", progress_pct=5, partial_results={})
                ).rowcount
                if not claimed:
                    db.rollback()
                    refreshed = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
                    logger.info("Skipping duplicate ResearchJob %s already claimed by another worker", job_id_str)
                    return refreshed.status if refreshed else "SKIPPED"
                db.commit()
                db.refresh(job)
            else:
                job.status = "RUNNING"
                job.started_at = now
                job.current_stage = "HYDRATING"
                job.progress_pct = 5
                job.partial_results = {}
                db.commit()
            job_event_bus.publish(job_id_str, "started", {"status": "RUNNING", "stage": "HYDRATING", "progress_pct": 5})

            prior_count = (
                db.query(ResearchJob)
                .filter(ResearchJob.company_id == company.id, ResearchJob.id != job.id)
                .count()
            )

            init_state: ResearchState = {
                "job_id": job_id_str,
                "company_id": str(company.id),
                "execution_id": job.execution_id,
                "company_name": lead.company_name if lead else company.name,
                "country": lead.country if lead else company.country,
                "supplied_website": (lead.website if lead and lead.website else (f"https://{company.domain}" if company.domain else None)),
                "lead_email": lead.contact_email if lead else "",
                "lead_industry": (lead.industry if lead else company.industry),
                "prior_runs_count": prior_count,
                "had_failures": False,
                "cancelled": False,
            }
            attempt_no = job.retry_count + 1

        graph = _build_langgraph(attempt_no=attempt_no)
        graph.invoke(init_state)
        with SessionLocal() as db:
            return db.scalar(select(ResearchJob.status).where(ResearchJob.id == job_uuid)) or "NOT_FOUND"
    finally:
        job_id_ctx.reset(token)


def _build_langgraph(*, attempt_no: int) -> Any:
    def node_a1(state: ResearchState) -> ResearchState:
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                rep, pages = run_a1_website_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=state["company_name"],
                    country=state["country"],
                    supplied_website=state.get("supplied_website"),
                )
                # Update company domain if A1 discovered it
                if rep.domain:
                    comp = db.scalar(select(Company).where(Company.id == comp_uuid))
                    if comp and not comp.domain:
                        comp.domain = rep.domain
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A1_WEBSITE", attempt=attempt_no, status="COMPLETED", result=rep.model_dump(), latency_ms=lat)
                if job:
                    _update_job_progress(db, job, stage="A1_WEBSITE_DONE", progress_pct=20, partial_key="a1_website", partial_value=rep.model_dump())
                return {"website_report": rep.model_dump(), "pages": pages}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                logger.exception("A1 Website failed: %s", exc)
                _record_agent_run(db, job_id=job_uuid, agent="A1_WEBSITE", attempt=attempt_no, status="FAILED", error=str(exc), latency_ms=lat)
                fallback = WebsiteReport(supplied_url=state.get("supplied_website"), limitations=[f"A1 failed: {exc}"])
                if job:
                    _update_job_progress(db, job, stage="A1_WEBSITE_FAILED", progress_pct=20, partial_key="a1_website", partial_value=fallback.model_dump())
                return {"website_report": fallback.model_dump(), "pages": [], "had_failures": True}

    def node_a3(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                rep, hits = run_a3_reputation_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=state["company_name"],
                    country=state["country"],
                    website_report=w_rep,
                )
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A3_REPUTATION", attempt=attempt_no, status="COMPLETED", result=rep.model_dump(), latency_ms=lat)
                if job:
                    _update_job_progress(db, job, stage="A3_REPUTATION_DONE", progress_pct=35, partial_key="a3_reputation", partial_value=rep.model_dump())
                return {"reputation_report": rep.model_dump(), "reputation_hits": hits}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A3_REPUTATION", attempt=attempt_no, status="FAILED", error=str(exc), latency_ms=lat)
                fallback = ReputationReport(limitations=[f"A3 failed: {exc}"])
                if job:
                    _update_job_progress(db, job, stage="A3_REPUTATION_FAILED", progress_pct=35, partial_key="a3_reputation", partial_value=fallback.model_dump())
                return {"reputation_report": fallback.model_dump(), "reputation_hits": [], "had_failures": True}

    def node_a2(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                rep = run_a2_legal_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=state["company_name"],
                    country=state["country"],
                    website_report=w_rep,
                )
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A2_LEGAL", attempt=attempt_no, status="COMPLETED", result=rep.model_dump(), latency_ms=lat)
                if job:
                    _update_job_progress(db, job, stage="A2_LEGAL_DONE", progress_pct=50, partial_key="a2_legal", partial_value=rep.model_dump())
                return {"legal_report": rep.model_dump()}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A2_LEGAL", attempt=attempt_no, status="FAILED", error=str(exc), latency_ms=lat)
                fallback = LegalReport(country=state["country"], coverage_status="NOT_COVERED", limitations=[f"A2 failed: {exc}"])
                if job:
                    _update_job_progress(db, job, stage="A2_LEGAL_FAILED", progress_pct=50, partial_key="a2_legal", partial_value=fallback.model_dump())
                return {"legal_report": fallback.model_dump(), "had_failures": True}

    def node_curator(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return state
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        curated = curate_sources(
            official_domain=w_rep.domain,
            pages=state.get("pages") or [],
            search_hits_by_category={"reputation": state.get("reputation_hits") or []},
        )
        with SessionLocal() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="CURATOR",
                attempt=attempt_no,
                status="COMPLETED",
                result={"curated_count": len(curated), "urls": [c.normalized_url for c in curated[:10]]},
            )
            if job:
                _update_job_progress(db, job, stage="CURATOR_DONE", progress_pct=60)
        return {"curated_sources": curated}

    def node_a4(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return state
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            valid_ids = {str(eid) for eid in db.scalars(select(Evidence.id).where(
                Evidence.job_id == job_uuid, Evidence.retrieved_at >= job.started_at,
            )).all()}
            t0 = time.perf_counter()
            try:
                rep, prov, model, tokens = run_a4_business_investigator(
                    db,
                    company_name=state["company_name"],
                    country=state["country"],
                    stated_industry=state.get("lead_industry"),
                    website_report=w_rep,
                    pages=state.get("pages") or [],
                    curated_sources=state.get("curated_sources") or [],
                    valid_evidence_ids=valid_ids,
                )
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="A4_BUSINESS",
                    attempt=attempt_no,
                    status="COMPLETED",
                    result=rep.model_dump(),
                    provider=prov,
                    model=model,
                    latency_ms=lat,
                    tokens_used=tokens,
                )
                if job:
                    _update_job_progress(db, job, stage="A4_BUSINESS_DONE", progress_pct=72, partial_key="a4_business", partial_value=rep.model_dump())
                return {"business_report": rep.model_dump()}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A4_BUSINESS", attempt=attempt_no, status="FAILED", error=str(exc), latency_ms=lat)
                fallback = BusinessActivityReport()
                if job:
                    _update_job_progress(db, job, stage="A4_BUSINESS_FAILED", progress_pct=72, partial_key="a4_business", partial_value=fallback.model_dump())
                return {"business_report": fallback.model_dump(), "had_failures": True}

    def node_cross_verifier(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return state
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": state["country"], "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})

        conflicts = run_cross_verification(
            lead_company_name=state["company_name"],
            lead_website=state.get("supplied_website"),
            lead_email=state.get("lead_email", ""),
            lead_country=state["country"],
            lead_industry=state.get("lead_industry"),
            website_report=w_rep,
            legal_report=l_rep,
            reputation_report=r_rep,
            business_report=b_rep,
        )
        with SessionLocal() as db:
            for c in conflicts:
                db.add(
                    Conflict(
                        company_id=comp_uuid,
                        job_id=job_uuid,
                        field=c.field,
                        values=c.values,
                        evidence_ids=c.evidence_ids,
                        confidence=c.confidence,
                        severity=c.severity,
                        description=c.description,
                    )
                )
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="CROSS_VERIFIER",
                attempt=attempt_no,
                status="COMPLETED",
                result={"conflicts_count": len(conflicts)},
            )
            if job:
                _update_job_progress(db, job, stage="CROSS_VERIFIER_DONE", progress_pct=80)
        return {"conflicts": conflicts}

    def node_a5_a6(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return state
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": state["country"], "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        conflicts = state.get("conflicts") or []

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            valid_ids = {str(eid) for eid in db.scalars(select(Evidence.id).where(
                Evidence.job_id == job_uuid, Evidence.retrieved_at >= job.started_at,
            )).all()}

            t0 = time.perf_counter()
            risk_rep, r_prov, r_model, r_tok = run_a5_risk_investigator(
                db,
                company_id=comp_uuid,
                job_id=job_uuid,
                lead_email=state.get("lead_email", ""),
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                conflicts=conflicts,
                valid_evidence_ids=valid_ids,
            )
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="A5_RISK",
                attempt=attempt_no,
                status="COMPLETED",
                result=risk_rep.model_dump(),
                provider=r_prov,
                model=r_model,
                latency_ms=int((time.perf_counter() - t0) * 1000),
                tokens_used=r_tok,
            )

            t1 = time.perf_counter()
            opp_rep, o_prov, o_model, o_tok = run_a6_opportunity_investigator(
                company_name=state["company_name"],
                country=state["country"],
                website_report=w_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                valid_evidence_ids=valid_ids,
            )
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="A6_OPPORTUNITY",
                attempt=attempt_no,
                status="COMPLETED",
                result=opp_rep.model_dump(),
                provider=o_prov,
                model=o_model,
                latency_ms=int((time.perf_counter() - t1) * 1000),
                tokens_used=o_tok,
            )
            if job:
                _update_job_progress(db, job, stage="A5_A6_DONE", progress_pct=90, partial_key="a5_risk", partial_value=risk_rep.model_dump())
                _update_job_progress(db, job, stage="A5_A6_DONE", progress_pct=92, partial_key="a6_opportunity", partial_value=opp_rep.model_dump())

        return {"risk_report": risk_rep.model_dump(), "opportunity_report": opp_rep.model_dump()}

    def node_finalize(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return state
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": state["country"], "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        rk_rep = RiskReport.model_validate(state.get("risk_report") or {})
        op_rep = OpportunityReport.model_validate(state.get("opportunity_report") or {})
        conflicts = state.get("conflicts") or []
        settings = get_settings()

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid).with_for_update())
            company = db.scalar(select(Company).where(Company.id == comp_uuid))
            if not job or not company:
                raise RuntimeError("Research job or company disappeared before finalization")
            if job.status != "RUNNING" or job.execution_id != state["execution_id"]:
                return state

            current_ids = {uuid.UUID(eid) for report in (w_rep, l_rep, r_rep) for eid in report.evidence_ids}
            ev_rows = list(db.scalars(select(Evidence).where(Evidence.job_id == job_uuid, Evidence.id.in_(current_ids))).all())
            meaningful_evidence = any(
                ev.source_type == "official_website" and ev.verification_status == "VERIFIED" and ev.excerpt.strip()
                or ev.source_type.startswith("registry_") and ev.verification_status == "VERIFIED"
                for ev in ev_rows
            )
            job.status = "PARTIAL" if state.get("had_failures") or not meaningful_evidence else "COMPLETED"
            job.progress_pct = 100
            job.current_stage = job.status
            job.completed_at = datetime.now(timezone.utc)
            if job.status == "PARTIAL":
                job.error_message = (
                    "Insufficient company evidence for a complete report." if not meaningful_evidence
                    else "One or more research stages failed. Available findings are included."
                )
            score_draft = compute_deterministic_scores(
                lead_email=state.get("lead_email", ""),
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                risk_report=rk_rep,
                opportunity_report=op_rep,
                conflicts=conflicts,
                total_evidence_count=len({normalize_source_url(ev.url) for ev in ev_rows if ev.verification_status != "UNVERIFIED"}),
            )
            triage_draft = evaluate_triage(score_draft, l_rep, conflicts)
            if job.status == "PARTIAL" and (triage_draft.tier == "LOW" or not meaningful_evidence):
                triage_draft = TriageDraft("MEDIUM", "REVIEW", True, "INCOMPLETE_RESEARCH")

            sc = db.scalar(select(Scorecard).where(Scorecard.job_id == job_uuid))
            if sc is None:
                sc = Scorecard(
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    identity_confidence=score_draft.identity_confidence,
                    credibility=score_draft.credibility,
                    risk=score_draft.risk,
                    opportunity=score_draft.opportunity,
                    research_coverage=score_draft.research_coverage,
                    rationale=score_draft.rationale,
                    missing_information=score_draft.missing_information,
                )
                db.add(sc)
                db.flush()
            else:
                sc.identity_confidence = score_draft.identity_confidence
                sc.credibility = score_draft.credibility
                sc.risk = score_draft.risk
                sc.opportunity = score_draft.opportunity
                sc.research_coverage = score_draft.research_coverage
                sc.rationale = score_draft.rationale
                sc.missing_information = score_draft.missing_information
                for old_factor in list(sc.factors):
                    db.delete(old_factor)
                db.flush()

            for f in score_draft.factors:
                db.add(
                    ScoreFactor(
                        scorecard_id=sc.id,
                        score_name=f.score_name,
                        factor=f.factor,
                        weight=f.weight,
                        contribution=f.contribution,
                        reasoning=f.reasoning,
                        evidence_ids=f.evidence_ids,
                        confidence=f.confidence,
                        missing_info=f.missing_info,
                    )
                )

            td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job_uuid))
            if td is None:
                td = TriageDecision(
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    tier=triage_draft.tier,
                    action=triage_draft.action,
                    insufficient_data=triage_draft.insufficient_data,
                    rule_fired=triage_draft.rule_fired,
                    decided_by="system",
                )
                db.add(td)
            else:
                td.tier = triage_draft.tier
                td.action = triage_draft.action
                td.insufficient_data = triage_draft.insufficient_data
                td.rule_fired = triage_draft.rule_fired
                td.decided_by = "system"
                td.is_override = False
                td.override_reason = None
            db.flush()
            db.expire(sc, ["factors"])

            conflict_rows = list(db.scalars(select(Conflict).where(Conflict.job_id == job_uuid, Conflict.created_at >= job.started_at)).all())
            from app.db.models import RiskFlag

            rf_rows = list(db.scalars(select(RiskFlag).where(RiskFlag.job_id == job_uuid, RiskFlag.created_at >= job.started_at)).all())
            report = build_company_report(
                company=company,
                job=job,
                scorecard=sc,
                triage=td,
                evidence_items=ev_rows,
                conflicts=conflict_rows,
                risk_flags=rf_rows,
                edit=True,
            )

            db.add(
                Report(
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    format="json",
                    storage_reference="inline",
                    summary_json={"execution_id": job.execution_id, "report": report.model_dump(mode="json")},
                )
            )
            db.add(
                Report(
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    format="markdown",
                    storage_reference="generated-on-demand",
                )
            )
            db.add(
                Report(
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    format="pdf",
                    storage_reference="generated-on-demand",
                )
            )

            if job.lead_id:
                lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
                if lead:
                    lead.status = "NEEDS_REVIEW" if triage_draft.tier in ("MEDIUM", "HIGH") else "COMPLETED"

            if settings.crm_auto_push_low_risk and triage_draft.tier == "LOW":
                db.add(
                    OutboxEvent(
                        job_id=job.id,
                        event_type="CRM_DELIVERY",
                        payload={"job_id": str(job.id), "company_id": str(company.id), "triage": triage_draft.__dict__},
                        delivery_status="PENDING",
                    )
                )

            _record_agent_run(db, job_id=job_uuid, agent="SCORING", attempt=attempt_no, status="COMPLETED", result={"triage": triage_draft.__dict__})
            db.commit()

            job_event_bus.publish(
                str(job.id),
                "completed",
                {
                    "status": job.status,
                    "stage": job.current_stage,
                    "progress_pct": 100,
                    "triage_tier": triage_draft.tier,
                    "triage_action": triage_draft.action,
                },
            )
        return state

    builder = StateGraph(ResearchState)
    builder.add_node("a1_website", node_a1)
    builder.add_node("a3_reputation", node_a3)
    builder.add_node("a2_legal", node_a2)
    builder.add_node("curator", node_curator)
    builder.add_node("a4_business", node_a4)
    builder.add_node("cross_verifier", node_cross_verifier)
    builder.add_node("a5_a6", node_a5_a6)
    builder.add_node("finalize", node_finalize)

    builder.add_edge(START, "a1_website")
    builder.add_edge("a1_website", "a3_reputation")
    builder.add_edge("a1_website", "a2_legal")
    builder.add_edge(["a2_legal", "a3_reputation"], "curator")
    builder.add_edge("curator", "a4_business")
    builder.add_edge("a4_business", "cross_verifier")
    builder.add_edge("cross_verifier", "a5_a6")
    builder.add_edge("a5_a6", "finalize")
    builder.add_edge("finalize", END)

    return builder.compile()
