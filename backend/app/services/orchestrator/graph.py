from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from operator import or_
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger, job_id_ctx
from app.db.models import (
    AgentRun,
    Claim,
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
    EntityResolutionResult,
    FinancialReport,
    LegalReport,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a2_legal import run_a2_legal_investigator
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.agents.a4_business import run_a4_business_investigator
from app.services.agents.a5_risk import run_a5_risk_investigator
from app.services.agents.a6_opportunity import run_a6_with_session
from app.services.agents.a7_financial import run_a7_financial_investigator
from app.services.agents.a8_regulatory import run_a8_regulatory_investigator
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.orchestrator.entity_resolver import resolve_company_entity
from app.services.orchestrator.events import job_event_bus
from app.services.orchestrator.quality_gate import (
    MAX_RE_RESEARCH_ROUNDS,
    apply_privacy_filter,
    evaluate_research_quality_gate,
    run_targeted_re_research,
)
from app.services.orchestrator.research_planner import create_research_plan
from app.services.pipeline.claim_verifier import persist_claims_and_links, verify_and_extract_claims
from app.services.pipeline.cross_verifier import ConflictDraft, run_cross_verification
from app.services.pipeline.fact_checker import fact_check_and_repair_report
from app.services.pipeline.curator import (
    CuratedSource,
    collect_and_curate_job_evidence,
    curate_sources,
    enrich_curated_sources,
    normalize_source_url,
)
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.source_activity import collect_source_activity
from app.services.pipeline.run_scope import current_run_cutoff
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.triage import TriageDraft, evaluate_triage
from app.services.providers.archived_homepage import SOURCE_TYPE as ARCHIVED_HOMEPAGE
from app.services.providers.crawl import CrawledPage
from app.services.providers.github import collect_github_company_signals
from app.services.providers.manager import provider_manager
from app.services.providers.search import SearchHit

logger = get_logger(__name__)

def _merge_unique_list(left: list[str] | None, right: list[str] | None) -> list[str]:
    merged: list[str] = []
    for item in [*(left or []), *(right or [])]:
        if item not in merged:
            merged.append(item)
    return merged


class ResearchState(TypedDict, total=False):
    job_id: str
    company_id: str
    execution_id: str
    depth: str
    started_monotonic: float
    company_name: str
    country: str
    supplied_website: str | None
    lead_email: str
    lead_industry: str | None
    prior_runs_count: int
    privacy_scrubbed: bool
    original_input: dict[str, Any]
    entity_resolution: dict[str, Any]
    # Validated identity used by investigators; populated only when entity resolution is RESOLVED.
    research_identity: dict[str, Any]
    research_plan: dict[str, Any]
    budget_snapshot: dict[str, Any]
    website_report: dict[str, Any]
    pages: list[CrawledPage]
    reputation_report: dict[str, Any]
    reputation_hits: list[SearchHit]
    github_signals: dict[str, Any]
    legal_report: dict[str, Any]
    curated_sources: list[CuratedSource]
    evidence_bundle: dict[str, Any]
    business_report: dict[str, Any]
    financial_report: dict[str, Any]
    regulatory_news_report: dict[str, Any]
    conflicts: list[ConflictDraft]
    claim_summary: dict[str, Any]
    quality_gate: dict[str, Any]
    re_research_round: int
    # Inputs improved by the latest re-research round (website, legal, reputation, evidence).
    re_research_updated: list[str]
    risk_report: dict[str, Any]
    opportunity_report: dict[str, Any]
    fact_check_passed: bool
    had_failures: Annotated[bool, or_]
    cancelled: Annotated[bool, or_]
    agent_errors: Annotated[list[str], _merge_unique_list]
    completed_stages: Annotated[list[str], _merge_unique_list]
    targeted_queries_tried: Annotated[list[str], _merge_unique_list]


def _identity(state: ResearchState) -> dict[str, Any]:
    return state.get("research_identity") or {}


def _search_name(state: ResearchState) -> str:
    """Validated common name when identity is RESOLVED, otherwise the (privacy-filtered) submitted name."""
    return _identity(state).get("display_name") or state["company_name"]


def _legal_name(state: ResearchState) -> str:
    ident = _identity(state)
    return ident.get("legal_name") or ident.get("display_name") or state["company_name"]


def _research_country(state: ResearchState) -> str:
    return _identity(state).get("jurisdiction") or state["country"]


def build_research_identity(er: EntityResolutionResult) -> dict[str, Any]:
    """Downstream identity contract. Only a RESOLVED canonical entity may override user input, and only
    ownership-validated domains may become authoritative website inputs."""
    canon = er.canonical_entity
    if er.status != "RESOLVED" or canon is None:
        return {}
    return {
        "display_name": canon.display_name,
        "legal_name": canon.legal_name,
        "trading_names": list(canon.trading_names),
        "jurisdiction": canon.jurisdiction,
        "official_domain": canon.official_domain if canon.official_domain_validated else None,
        "official_website": canon.official_website if canon.official_domain_validated else None,
        "identifiers": dict(canon.identifiers),
        "lei": canon.lei,
        "sec_cik": canon.sec_cik,
        "wikidata_qid": canon.wikidata_qid,
        "registration_authority": canon.registration_authority,
        "registration_identifier": canon.registration_identifier,
        "registered_address": canon.registered_address,
        "evidence_ids": list(canon.supporting_evidence_ids),
    }


def _remaining_budget_seconds(state: ResearchState) -> float:
    started = state.get("started_monotonic")
    budget = float(get_settings().research_job_budget_seconds)
    if started is None:
        return budget
    return max(0.0, budget - (time.monotonic() - started))


def _budget_exceeded(state: ResearchState) -> bool:
    return _remaining_budget_seconds(state) <= 0.0


def _restore_budget(state: ResearchState) -> SharedResearchBudget:
    return SharedResearchBudget.from_snapshot(state.get("budget_snapshot"), depth=state.get("depth", "standard"))


def _inputs_changed(state: ResearchState, *inputs: str) -> bool:
    """False when a re-research round left these inputs as they were, so the stage's earlier result still stands."""
    return int(state.get("re_research_round", 0)) == 0 or bool(set(inputs) & set(state.get("re_research_updated") or []))


def _clear_current_run_rows(db: Session, model: type[Claim] | type[Conflict], job: ResearchJob | None) -> None:
    """A stage that reruns within one execution replaces its own rows; earlier executions' rows are kept."""
    if job is not None and job.started_at is not None:
        db.execute(delete(model).where(model.job_id == job.id, model.created_at >= job.started_at))


def _max_pages_for_depth(depth: str) -> int:
    cap = get_settings().max_pages_per_job
    if depth == "quick":
        return min(4, cap)
    if depth == "deep":
        return cap
    return min(8, cap)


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
            existing_lifecycle = dict((job.partial_results or {}).get("_lifecycle") or {})
            existing_lifecycle.setdefault("received_at", job.created_at.isoformat())
            existing_lifecycle["started_at"] = now.isoformat()
            initial_partial = {"_lifecycle": existing_lifecycle}
            if job.status in ("QUEUED", "DISPATCHED", "RETRYING"):
                claimed = db.execute(
                    update(ResearchJob)
                    .where(
                        ResearchJob.id == job_uuid,
                        ResearchJob.status.in_(["QUEUED", "DISPATCHED", "RETRYING"]),
                        ResearchJob.execution_id == job.execution_id,
                    )
                    .values(status="RUNNING", started_at=now, current_stage="HYDRATING", progress_pct=5, partial_results=initial_partial, error_message=None)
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
                job.error_message = None
                job.partial_results = initial_partial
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
                "depth": job.depth,
                "started_monotonic": time.monotonic(),
                "company_name": lead.company_name if lead else company.name,
                "country": lead.country if lead else company.country,
                # Only the lead's own website counts as supplied. company.domain may hold an earlier run's
                # unvalidated discovery; feeding it back as lead input would make a wrong guess self-reinforcing.
                "supplied_website": (lead.website or None) if lead else (f"https://{company.domain}" if company.domain else None),
                "lead_email": lead.contact_email if lead else "",
                "lead_industry": (lead.industry if lead else company.industry),
                "prior_runs_count": prior_count,
                "re_research_round": 0,
                "had_failures": False,
                "cancelled": False,
                "agent_errors": [],
                "completed_stages": [],
                "targeted_queries_tried": [],
            }
            attempt_no = job.retry_count + 1

        graph = _build_langgraph(attempt_no=attempt_no)
        graph.invoke(init_state)
        with SessionLocal() as db:
            return db.scalar(select(ResearchJob.status).where(ResearchJob.id == job_uuid)) or "NOT_FOUND"
    finally:
        job_id_ctx.reset(token)


def _build_langgraph(*, attempt_no: int) -> Any:
    def node_privacy_filter(state: ResearchState) -> ResearchState:
        scrubbed = apply_privacy_filter(
            {
                "company_name": state.get("company_name"),
                "country": state.get("country"),
                "supplied_website": state.get("supplied_website"),
                "lead_industry": state.get("lead_industry"),
                "contact_email": state.get("lead_email"),
            }
        )
        original = state.get("original_input") or {
            "company_name": state.get("company_name"),
            "country": state.get("country"),
            "supplied_website": state.get("supplied_website"),
            "lead_industry": state.get("lead_industry"),
        }
        return {
            "privacy_scrubbed": True,
            "completed_stages": ["privacy_filter"],
            "original_input": original,
            "company_name": scrubbed.get("company_name") or state["company_name"],
        }

    def node_entity_resolution(state: ResearchState) -> ResearchState:
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                er = resolve_company_entity(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=state["company_name"],
                    website=state.get("supplied_website"),
                    business_email=state.get("lead_email", ""),
                    country=state["country"],
                    industry=state.get("lead_industry"),
                    # Defence in depth: no external discovery unless the privacy filter has run.
                    allow_external_discovery=bool(state.get("privacy_scrubbed")),
                )
                lat = int((time.perf_counter() - t0) * 1000)
                er_dump = er.model_dump(mode="json")
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="ENTITY_RESOLVER",
                    attempt=attempt_no,
                    status="COMPLETED",
                    result=er_dump,
                    latency_ms=lat,
                )
                if job:
                    _update_job_progress(
                        db,
                        job,
                        stage="ENTITY_RESOLUTION_DONE",
                        progress_pct=10,
                        partial_key="entity_resolution",
                        partial_value=er_dump,
                    )
                identity = build_research_identity(er)
                out: ResearchState = {"entity_resolution": er_dump, "research_identity": identity}
                if identity.get("official_website"):
                    # Validated official website replaces unvalidated input; the original stays in original_input.
                    out["supplied_website"] = identity["official_website"]
                return out
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                logger.exception("Entity resolution failed: %s", exc)
                fallback = EntityResolutionResult(
                    status="UNRESOLVED",
                    allow_auto_low_risk=False,
                    reasoning=f"Entity resolution failed: {exc}",
                    limitations=[f"Entity resolution failed: {exc}"],
                )
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="ENTITY_RESOLVER",
                    attempt=attempt_no,
                    status="FAILED",
                    error=str(exc),
                    latency_ms=lat,
                )
                if job:
                    _update_job_progress(
                        db,
                        job,
                        stage="ENTITY_RESOLUTION_FAILED",
                        progress_pct=10,
                        partial_key="entity_resolution",
                        partial_value=fallback.model_dump(mode="json"),
                    )
                return {"entity_resolution": fallback.model_dump(mode="json"), "had_failures": True}

    def node_research_planner(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        er = EntityResolutionResult.model_validate(state.get("entity_resolution") or {"status": "UNRESOLVED"})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                plan, budget = create_research_plan(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    industry=state.get("lead_industry"),
                    depth=state.get("depth", "standard"),
                    entity_resolution=er,
                )
                lat = int((time.perf_counter() - t0) * 1000)
                plan_dump = plan.model_dump(mode="json")
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="RESEARCH_PLANNER",
                    attempt=attempt_no,
                    status="COMPLETED",
                    result=plan_dump,
                    latency_ms=lat,
                )
                if job:
                    _update_job_progress(
                        db,
                        job,
                        stage="RESEARCH_PLAN_DONE",
                        progress_pct=15,
                        partial_key="research_plan",
                        partial_value=plan_dump,
                    )
                budget.begin_execution()
                return {"research_plan": plan_dump, "budget_snapshot": budget.snapshot()}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                logger.exception("Research planner failed: %s", exc)
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="RESEARCH_PLANNER",
                    attempt=attempt_no,
                    status="FAILED",
                    error=str(exc),
                    latency_ms=lat,
                )
                return {"had_failures": True}

    def node_a1(state: ResearchState) -> ResearchState:
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            t0 = time.perf_counter()
            try:
                er_state = state.get("entity_resolution")
                er_model = EntityResolutionResult.model_validate(er_state) if er_state else None
                rep, pages = run_a1_website_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    supplied_website=state.get("supplied_website"),
                    max_pages=_max_pages_for_depth(state.get("depth", "standard")),
                    entity_resolution=er_model,
                )
                # Update company domain if A1 discovered it
                if rep.domain:
                    comp = db.scalar(select(Company).where(Company.id == comp_uuid))
                    # Refresh a previously discovered domain each run; never overwrite a lead-supplied one.
                    if comp and (not comp.domain or not state.get("supplied_website")):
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
            budget = _restore_budget(state)
            t0 = time.perf_counter()
            try:
                er_state = state.get("entity_resolution")
                er_model = EntityResolutionResult.model_validate(er_state) if er_state else None
                rep, hits = run_a3_reputation_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    website_report=w_rep,
                    budget=budget,
                    evidence_since=current_run_cutoff(job) if job else None,
                )
                gh_res = collect_github_company_signals(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    website_report=w_rep,
                    reputation_report=rep,
                    entity_resolution=er_model,
                )
                gh_dump = {
                    "status": gh_res.status,
                    "organization": gh_res.organization,
                    "organization_url": gh_res.organization_url,
                    "reason": gh_res.reason,
                    "evidence_ids": gh_res.evidence_ids,
                    "items": [
                        {
                            "source": "github",
                            "organization": item.organization,
                            "repository": item.repository,
                            "description": item.description,
                            "url": item.url,
                            "last_pushed_at": item.last_pushed_at,
                            "match_reason": item.match_reason,
                            "evidence_id": item.evidence_id,
                        }
                        for item in gh_res.items
                    ],
                }
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A3_REPUTATION", attempt=attempt_no, status="COMPLETED", result=rep.model_dump(), latency_ms=lat)
                if job:
                    _update_job_progress(db, job, stage="A3_REPUTATION_DONE", progress_pct=35, partial_key="a3_reputation", partial_value=rep.model_dump())
                    _update_job_progress(db, job, stage="A3_REPUTATION_DONE", progress_pct=35, partial_key="github_signals", partial_value=gh_dump)
                return {"reputation_report": rep.model_dump(), "reputation_hits": hits, "github_signals": gh_dump, "budget_snapshot": budget.snapshot()}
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
                    company_name=_legal_name(state),
                    country=_research_country(state),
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
                fallback = LegalReport(country=_research_country(state), coverage_status="NOT_COVERED", limitations=[f"A2 failed: {exc}"])
                if job:
                    _update_job_progress(db, job, stage="A2_LEGAL_FAILED", progress_pct=50, partial_key="a2_legal", partial_value=fallback.model_dump())
                return {"legal_report": fallback.model_dump(), "had_failures": True}

    def node_collector(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            all_job_ev = list(
                db.scalars(
                    select(Evidence).where(
                        Evidence.job_id == job_uuid,
                        Evidence.retrieved_at >= (current_run_cutoff(job) if job else datetime.min.replace(tzinfo=timezone.utc)),
                    )
                ).all()
            )
            bundle = collect_and_curate_job_evidence(
                company_name=_search_name(state),
                official_domain=w_rep.domain,
                evidence_rows=all_job_ev,
            )
            db.commit()
            if job:
                _update_job_progress(db, job, stage="COLLECTOR_DONE", progress_pct=55)
        return {
            "evidence_bundle": {
                "independent_group_count": bundle.independent_group_count,
                "excluded_irrelevant_ids": bundle.excluded_irrelevant_ids,
                "syndicated_duplicate_ids": bundle.syndicated_duplicate_ids,
                "stale_evidence_ids": bundle.stale_evidence_ids,
            },
            "completed_stages": ["collector"],
        }

    def node_curator(state: ResearchState) -> ResearchState:
        if state.get("cancelled") or not _inputs_changed(state, "website", "reputation"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        t0 = time.perf_counter()
        curated = curate_sources(
            official_domain=w_rep.domain,
            pages=state.get("pages") or [],
            search_hits_by_category={"reputation": state.get("reputation_hits") or []},
            company_name=_search_name(state),
        )
        if state.get("depth") != "quick":
            with SessionLocal() as db:
                try:
                    curated = enrich_curated_sources(db, curated, job_id=job_uuid, max_enrich=2)
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    logger.warning("Source enrichment skipped: %s", type(exc).__name__)
        lat = int((time.perf_counter() - t0) * 1000)
        with SessionLocal() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="CURATOR",
                attempt=attempt_no,
                status="COMPLETED",
                result={"curated_count": len(curated), "urls": [c.normalized_url for c in curated[:10]]},
                latency_ms=lat,
            )
            if job:
                _update_job_progress(db, job, stage="CURATOR_DONE", progress_pct=60)
        return {"curated_sources": curated}

    def node_a4(state: ResearchState) -> ResearchState:
        if state.get("cancelled") or not _inputs_changed(state, "website", "legal", "reputation"):
            return {}
        if _budget_exceeded(state):
            fallback = BusinessActivityReport(identity_consistency_notes="Skipped LLM business enrichment because job time budget was exceeded.")
            return {"business_report": fallback.model_dump(), "had_failures": True}
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            valid_ids = {str(eid) for eid in db.scalars(select(Evidence.id).where(
                Evidence.job_id == job_uuid, Evidence.retrieved_at >= job.started_at,
            )).all()}
            budget = _restore_budget(state)
            planned_queries = [
                t["query"] for t in (state.get("research_plan") or {}).get("tasks", [])
                if t.get("agent") == "A4_BUSINESS" and t.get("status") == "PLANNED" and t.get("query")
            ]
            t0 = time.perf_counter()
            try:
                rep, prov, model, tokens = run_a4_business_investigator(
                    db,
                    company_id=uuid.UUID(state["company_id"]),
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    stated_industry=state.get("lead_industry"),
                    website_report=w_rep,
                    pages=state.get("pages") or [],
                    curated_sources=state.get("curated_sources") or [],
                    valid_evidence_ids=valid_ids,
                    legal_report=l_rep,
                    reputation_report=r_rep,
                    planned_queries=planned_queries,
                    budget=budget,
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
                if tokens:
                    budget.record_llm_call()
                return {"business_report": rep.model_dump(), "budget_snapshot": budget.snapshot()}
            except Exception as exc:
                db.rollback()
                lat = int((time.perf_counter() - t0) * 1000)
                _record_agent_run(db, job_id=job_uuid, agent="A4_BUSINESS", attempt=attempt_no, status="FAILED", error=str(exc), latency_ms=lat)
                fallback = BusinessActivityReport()
                if job:
                    _update_job_progress(db, job, stage="A4_BUSINESS_FAILED", progress_pct=72, partial_key="a4_business", partial_value=fallback.model_dump())
                return {"business_report": fallback.model_dump(), "budget_snapshot": budget.snapshot(), "had_failures": True}

    def node_a7_a8(state: ResearchState) -> ResearchState:
        if state.get("cancelled") or not _inputs_changed(state, "website", "legal", "reputation"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        budget = _restore_budget(state)
        # Earlier agents have finished; whatever was held for them and not used is available again.
        budget.release_allocations(keep=("A7_FINANCIAL", "A8_REGULATORY"))
        had_failures = False

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))

            t_a7 = time.perf_counter()
            try:
                f_rep, f_prov, f_model, f_tok = run_a7_financial_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_legal_name(state),
                    country=_research_country(state),
                    website_report=w_rep,
                    legal_report=l_rep,
                    reputation_report=r_rep,
                    business_report=b_rep,
                    budget=budget,
                    canonical_entity=_identity(state) or None,
                )
                f_lat = int((time.perf_counter() - t_a7) * 1000)
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="A7_FINANCIAL",
                    attempt=attempt_no,
                    status="COMPLETED",
                    result=f_rep.model_dump(mode="json"),
                    provider=f_prov,
                    model=f_model,
                    latency_ms=f_lat,
                    tokens_used=f_tok,
                )
            except Exception as exc:
                db.rollback()
                f_lat = int((time.perf_counter() - t_a7) * 1000)
                logger.exception("A7 Financial failed: %s", exc)
                had_failures = True
                f_rep = FinancialReport(limitations=[f"A7 failed: {exc}"])
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="A7_FINANCIAL",
                    attempt=attempt_no,
                    status="FAILED",
                    error=str(exc),
                    latency_ms=f_lat,
                )

            t_a8 = time.perf_counter()
            try:
                rn_rep, rn_prov, rn_model, rn_tok = run_a8_regulatory_investigator(
                    db,
                    company_id=comp_uuid,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    website_report=w_rep,
                    legal_report=l_rep,
                    budget=budget,
                )
                rn_lat = int((time.perf_counter() - t_a8) * 1000)
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="A8_REGULATORY",
                    attempt=attempt_no,
                    status="COMPLETED",
                    result=rn_rep.model_dump(mode="json"),
                    provider=rn_prov,
                    model=rn_model,
                    latency_ms=rn_lat,
                    tokens_used=rn_tok,
                )
            except Exception as exc:
                db.rollback()
                rn_lat = int((time.perf_counter() - t_a8) * 1000)
                logger.exception("A8 Regulatory/News failed: %s", exc)
                had_failures = True
                rn_rep = RegulatoryNewsReport(limitations=[f"A8 failed: {exc}"])
                _record_agent_run(
                    db,
                    job_id=job_uuid,
                    agent="A8_REGULATORY",
                    attempt=attempt_no,
                    status="FAILED",
                    error=str(exc),
                    latency_ms=rn_lat,
                )

            if job:
                _update_job_progress(db, job, stage="A7_A8_DONE", progress_pct=76, partial_key="a7_financial", partial_value=f_rep.model_dump(mode="json"))
                _update_job_progress(db, job, stage="A7_A8_DONE", progress_pct=78, partial_key="a8_regulatory", partial_value=rn_rep.model_dump(mode="json"))

        out_a78: ResearchState = {
            "financial_report": f_rep.model_dump(mode="json"),
            "regulatory_news_report": rn_rep.model_dump(mode="json"),
            "budget_snapshot": budget.snapshot(),
        }
        if had_failures:
            out_a78["had_failures"] = True
        return out_a78

    def node_cross_verifier(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})

        t_cv = time.perf_counter()
        conflicts = run_cross_verification(
            lead_company_name=_search_name(state),
            lead_website=state.get("supplied_website"),
            lead_email=state.get("lead_email", ""),
            lead_country=_research_country(state),
            lead_industry=state.get("lead_industry"),
            website_report=w_rep,
            legal_report=l_rep,
            reputation_report=r_rep,
            business_report=b_rep,
        )
        cv_lat = int((time.perf_counter() - t_cv) * 1000)
        with SessionLocal() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            _clear_current_run_rows(db, Conflict, job)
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
            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="CROSS_VERIFIER",
                attempt=attempt_no,
                status="COMPLETED",
                result={"conflicts_count": len(conflicts)},
                latency_ms=cv_lat,
            )
            if job:
                _update_job_progress(db, job, stage="CROSS_VERIFIER_DONE", progress_pct=80)
        return {"conflicts": conflicts, "completed_stages": ["cross_verifier"]}

    def node_claim_verification(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        f_rep = FinancialReport.model_validate(state["financial_report"]) if state.get("financial_report") else None
        rn_rep = RegulatoryNewsReport.model_validate(state["regulatory_news_report"]) if state.get("regulatory_news_report") else None
        conflicts = state.get("conflicts") or []

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            all_job_ev = list(
                db.scalars(
                    select(Evidence).where(
                        Evidence.job_id == job_uuid,
                        Evidence.retrieved_at >= (current_run_cutoff(job) if job else datetime.min.replace(tzinfo=timezone.utc)),
                    )
                ).all()
            )
            ev_bundle = collect_and_curate_job_evidence(
                company_name=_search_name(state),
                official_domain=w_rep.domain,
                evidence_rows=all_job_ev,
            )
            claim_summary = verify_and_extract_claims(
                company_name=_search_name(state),
                country=_research_country(state),
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                financial_report=f_rep,
                regulatory_news_report=rn_rep,
                conflicts=conflicts,
                bundle=ev_bundle,
            )
            _clear_current_run_rows(db, Claim, job)
            persist_claims_and_links(db, company_id=comp_uuid, job_id=job_uuid, summary=claim_summary)
            if job:
                _update_job_progress(
                    db,
                    job,
                    stage="CLAIM_VERIFICATION_DONE",
                    progress_pct=82,
                    partial_key="claim_verification",
                    partial_value={
                        "total_claims": claim_summary.total_claims,
                        "status_counts": claim_summary.status_counts,
                        "contradictions": claim_summary.contradictions,
                        "follow_up_tasks": [t.model_dump() for t in claim_summary.follow_up_tasks],
                    },
                )
            db.commit()
        return {
            "claim_summary": claim_summary.model_dump(),
            "evidence_bundle": {
                "independent_group_count": ev_bundle.independent_group_count,
                "excluded_irrelevant_ids": ev_bundle.excluded_irrelevant_ids,
                "syndicated_duplicate_ids": ev_bundle.syndicated_duplicate_ids,
                "stale_evidence_ids": ev_bundle.stale_evidence_ids,
            },
            "completed_stages": ["claim_verification"],
        }

    def node_quality_gate(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        er_res = EntityResolutionResult.model_validate(state["entity_resolution"]) if state.get("entity_resolution") else None
        from app.schemas.research import ClaimVerificationSummary

        c_sum = ClaimVerificationSummary.model_validate(state["claim_summary"]) if state.get("claim_summary") else None
        conflicts = state.get("conflicts") or []
        eb_data = state.get("evidence_bundle") or {}
        from app.services.pipeline.curator import CollectedEvidenceBundle

        ev_bundle = CollectedEvidenceBundle(
            evidence_rows=[],
            independent_group_count=int(eb_data.get("independent_group_count", 0)),
            excluded_irrelevant_ids=list(eb_data.get("excluded_irrelevant_ids") or []),
            syndicated_duplicate_ids=list(eb_data.get("syndicated_duplicate_ids") or []),
            stale_evidence_ids=list(eb_data.get("stale_evidence_ids") or []),
        )
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            qg = evaluate_research_quality_gate(
                entity_resolution=er_res,
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                claim_summary=c_sum,
                conflicts=conflicts,
                bundle=ev_bundle,
                re_research_round=int(state.get("re_research_round", 0)),
                remaining_seconds=_remaining_budget_seconds(state),
                has_provider_quota=not _budget_exceeded(state),
                search_configured=any(provider_manager.is_provider_configured(p) for p in ("tavily", "duckduckgo")),
                tried_queries=set(state.get("targeted_queries_tried") or []),
            )
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            if job:
                _update_job_progress(
                    db,
                    job,
                    stage="QUALITY_GATE_DONE",
                    progress_pct=85,
                    partial_key="_checkpoint",
                    partial_value={
                        "execution_id": state["execution_id"],
                        "re_research_round": int(state.get("re_research_round", 0)),
                        "quality_sufficient": qg.sufficient,
                        "completed_stages": state.get("completed_stages") or [],
                    },
                )
        return {
            "quality_gate": {
                "sufficient": qg.sufficient,
                "requirements": qg.requirements,
                "reasons": qg.reasons,
                "missing_categories": qg.missing_categories,
                "missing_critical_claims": qg.missing_critical_claims,
                "stages_to_retry": qg.stages_to_retry,
                "reformulated_queries": qg.reformulated_queries,
                "can_re_research": qg.can_re_research,
            },
            "completed_stages": ["quality_gate"],
        }

    def _route_quality_gate(state: ResearchState) -> str:
        if state.get("cancelled"):
            return "cancelled"
        qg = state.get("quality_gate") or {}
        if qg.get("can_re_research") and int(state.get("re_research_round", 0)) < MAX_RE_RESEARCH_ROUNDS and not _budget_exceeded(state):
            return "targeted_re_research"
        return "proceed"

    def _route_after_re_research(state: ResearchState) -> str:
        if state.get("cancelled"):
            return "cancelled"
        return "collector" if state.get("re_research_updated") else "proceed"

    def node_targeted_re_research(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        qg_dict = state.get("quality_gate") or {}
        from app.services.orchestrator.quality_gate import QualityGateResult

        qg = QualityGateResult(
            sufficient=bool(qg_dict.get("sufficient", False)),
            reasons=list(qg_dict.get("reasons") or []),
            missing_categories=list(qg_dict.get("missing_categories") or []),
            missing_critical_claims=list(qg_dict.get("missing_critical_claims") or []),
            stages_to_retry=list(qg_dict.get("stages_to_retry") or []),
            reformulated_queries=list(qg_dict.get("reformulated_queries") or []),
            can_re_research=bool(qg_dict.get("can_re_research", False)),
        )
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            budget = _restore_budget(state)
            updates = run_targeted_re_research(
                db,
                company_id=comp_uuid,
                job_id=job_uuid,
                company_name=_search_name(state),
                country=_research_country(state),
                supplied_website=state.get("supplied_website"),
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                quality_gate=qg,
                tried_queries=set(state.get("targeted_queries_tried") or []),
                depth=state.get("depth", "standard"),
                re_research_round=int(state.get("re_research_round", 0)),
                remaining_seconds=_remaining_budget_seconds(state),
                pages=state.get("pages") or [],
                budget=budget,
                entity_resolution=EntityResolutionResult.model_validate(state["entity_resolution"]) if state.get("entity_resolution") else None,
                evidence_since=current_run_cutoff(job) if job else None,
            )
            if job:
                _update_job_progress(db, job, stage=f"RE_RESEARCH_ROUND_{updates['re_research_round']}", progress_pct=85)
        updates["budget_snapshot"] = budget.snapshot()
        updates["completed_stages"] = [f"targeted_re_research_{updates['re_research_round']}"]
        return updates

    def node_a5_a6(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        f_rep = FinancialReport.model_validate(state["financial_report"]) if state.get("financial_report") else None
        rn_rep = RegulatoryNewsReport.model_validate(state["regulatory_news_report"]) if state.get("regulatory_news_report") else None
        er_res = EntityResolutionResult.model_validate(state["entity_resolution"]) if state.get("entity_resolution") else None
        conflicts = state.get("conflicts") or []
        had_failures = False

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            valid_ids = {str(eid) for eid in db.scalars(select(Evidence.id).where(
                Evidence.job_id == job_uuid, Evidence.retrieved_at >= job.started_at,
            )).all()}

            t0 = time.perf_counter()
            t_a6 = t0
            with ThreadPoolExecutor(max_workers=1) as a6_pool:
                a6_fut = a6_pool.submit(
                    run_a6_with_session,
                    job_id=job_uuid,
                    company_name=_search_name(state),
                    country=_research_country(state),
                    website_report=w_rep,
                    reputation_report=r_rep,
                    business_report=b_rep,
                    valid_evidence_ids=valid_ids,
                    financial_report=f_rep,
                )
                try:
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
                        financial_report=f_rep,
                        regulatory_news_report=rn_rep,
                        entity_resolution=er_res,
                    )
                    r_lat = int((time.perf_counter() - t0) * 1000)
                    _record_agent_run(
                        db,
                        job_id=job_uuid,
                        agent="A5_RISK",
                        attempt=attempt_no,
                        status="COMPLETED",
                        result=risk_rep.model_dump(),
                        provider=r_prov,
                        model=r_model,
                        latency_ms=r_lat,
                        tokens_used=r_tok,
                    )
                except Exception as exc:
                    db.rollback()
                    r_lat = int((time.perf_counter() - t0) * 1000)
                    logger.exception("A5 Risk failed: %s", exc)
                    had_failures = True
                    risk_rep = RiskReport(summary=f"Risk analysis unavailable ({type(exc).__name__}).")
                    _record_agent_run(
                        db,
                        job_id=job_uuid,
                        agent="A5_RISK",
                        attempt=attempt_no,
                        status="FAILED",
                        error=str(exc),
                        latency_ms=r_lat,
                    )

                try:
                    opp_rep, o_prov, o_model, o_tok = a6_fut.result()
                    o_lat = int((time.perf_counter() - t_a6) * 1000)
                    _record_agent_run(
                        db,
                        job_id=job_uuid,
                        agent="A6_OPPORTUNITY",
                        attempt=attempt_no,
                        status="COMPLETED",
                        result=opp_rep.model_dump(),
                        provider=o_prov,
                        model=o_model,
                        latency_ms=o_lat,
                        tokens_used=o_tok,
                    )
                except Exception as exc:
                    db.rollback()
                    o_lat = int((time.perf_counter() - t_a6) * 1000)
                    logger.exception("A6 Opportunity failed: %s", exc)
                    had_failures = True
                    opp_rep = OpportunityReport(model_used=f"failed:{type(exc).__name__}")
                    _record_agent_run(
                        db,
                        job_id=job_uuid,
                        agent="A6_OPPORTUNITY",
                        attempt=attempt_no,
                        status="FAILED",
                        error=str(exc),
                        latency_ms=o_lat,
                    )

            if job:
                _update_job_progress(db, job, stage="A5_A6_DONE", progress_pct=90, partial_key="a5_risk", partial_value=risk_rep.model_dump())
                _update_job_progress(db, job, stage="A5_A6_DONE", progress_pct=92, partial_key="a6_opportunity", partial_value=opp_rep.model_dump())

        out: ResearchState = {
            "risk_report": risk_rep.model_dump(),
            "opportunity_report": opp_rep.model_dump(),
            "completed_stages": ["a5_a6"],
        }
        if had_failures:
            out["had_failures"] = True
        return out

    def node_scoring_triage(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            if job:
                _update_job_progress(db, job, stage="SCORING_TRIAGE_DONE", progress_pct=94)
        return {"completed_stages": ["scoring_triage"]}

    def node_report_generation(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            if job:
                _update_job_progress(db, job, stage="REPORT_GENERATION_DONE", progress_pct=96)
        return {"completed_stages": ["report_generation"]}

    def node_final_fact_check(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        f_rep = FinancialReport.model_validate(state.get("financial_report") or {})
        rn_rep = RegulatoryNewsReport.model_validate(state.get("regulatory_news_report") or {})
        rk_rep = RiskReport.model_validate(state.get("risk_report") or {})
        op_rep = OpportunityReport.model_validate(state.get("opportunity_report") or {})

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid))
            stmt = select(Evidence.id).where(Evidence.job_id == job_uuid)
            if job:
                stmt = stmt.where(Evidence.retrieved_at >= current_run_cutoff(job))
            valid_ids = {str(eid) for eid in db.scalars(stmt).all()}
            cited_ids = {
                eid
                for rep in (w_rep, l_rep, r_rep, f_rep, rn_rep, rk_rep, op_rep)
                for eid in rep.evidence_ids
            }
            invented = [eid for eid in cited_ids if eid not in valid_ids]
            fact_ok = not bool(invented)
            if job:
                _update_job_progress(db, job, stage="FINAL_FACT_CHECK_DONE", progress_pct=98)
        out: ResearchState = {"fact_check_passed": fact_ok, "completed_stages": ["final_fact_check"]}
        if not fact_ok:
            out["had_failures"] = True
            out["agent_errors"] = [f"Final fact-check detected unpersisted citation(s): {invented[:3]}"]
        return out

    def node_finalize(state: ResearchState) -> ResearchState:
        if state.get("cancelled"):
            return {}
        job_uuid = uuid.UUID(state["job_id"])
        comp_uuid = uuid.UUID(state["company_id"])
        w_rep = WebsiteReport.model_validate(state.get("website_report") or {})
        l_rep = LegalReport.model_validate(state.get("legal_report") or {"country": _research_country(state), "coverage_status": "NOT_COVERED"})
        r_rep = ReputationReport.model_validate(state.get("reputation_report") or {})
        b_rep = BusinessActivityReport.model_validate(state.get("business_report") or {})
        rk_rep = RiskReport.model_validate(state.get("risk_report") or {})
        op_rep = OpportunityReport.model_validate(state.get("opportunity_report") or {})
        conflicts = state.get("conflicts") or []
        settings = get_settings()

        with SessionLocal() as db:
            if _is_cancelled(db, job_uuid):
                return {"cancelled": True}
            # NO KEY UPDATE still blocks cancel/retry, but lets the quota ledger's own transaction insert
            # rows that reference this job while the report editor calls the LLM.
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_uuid).with_for_update(key_share=True))
            company = db.scalar(select(Company).where(Company.id == comp_uuid))
            if not job or not company:
                raise RuntimeError("Research job or company disappeared before finalization")
            if job.status != "RUNNING" or job.execution_id != state["execution_id"]:
                return state

            f_rep = FinancialReport.model_validate(state.get("financial_report") or {})
            rn_rep = RegulatoryNewsReport.model_validate(state.get("regulatory_news_report") or {})
            gh_ids = (state.get("github_signals") or {}).get("evidence_ids") or []
            current_ids = {uuid.UUID(eid) for report in (w_rep, l_rep, r_rep, f_rep, rn_rep) for eid in report.evidence_ids} | {
                uuid.UUID(eid) for eid in gh_ids
            }
            ev_rows = list(db.scalars(select(Evidence).where(Evidence.job_id == job_uuid, Evidence.id.in_(current_ids))).all())
            if not state.get("claim_summary"):
                all_job_ev = list(
                    db.scalars(
                        select(Evidence).where(
                            Evidence.job_id == job_uuid,
                            Evidence.retrieved_at >= (job.started_at or job.created_at),
                        )
                    ).all()
                )
                ev_bundle = collect_and_curate_job_evidence(
                    company_name=_search_name(state),
                    official_domain=w_rep.domain,
                    evidence_rows=all_job_ev,
                )
                claim_summary = verify_and_extract_claims(
                    company_name=_search_name(state),
                    country=_research_country(state),
                    website_report=w_rep,
                    legal_report=l_rep,
                    reputation_report=r_rep,
                    business_report=b_rep,
                    financial_report=f_rep,
                    regulatory_news_report=rn_rep,
                    conflicts=conflicts,
                    bundle=ev_bundle,
                )
                persist_claims_and_links(db, company_id=comp_uuid, job_id=job_uuid, summary=claim_summary)
                partial_now = dict(job.partial_results or {})
                partial_now["claim_verification"] = {
                    "total_claims": claim_summary.total_claims,
                    "status_counts": claim_summary.status_counts,
                    "contradictions": claim_summary.contradictions,
                    "follow_up_tasks": [t.model_dump() for t in claim_summary.follow_up_tasks],
                }
                job.partial_results = partial_now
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
            t_fin = time.perf_counter()
            score_draft = compute_deterministic_scores(
                lead_email=state.get("lead_email", ""),
                website_report=w_rep,
                legal_report=l_rep,
                reputation_report=r_rep,
                business_report=b_rep,
                risk_report=rk_rep,
                opportunity_report=op_rep,
                conflicts=conflicts,
                total_evidence_count=len({normalize_source_url(ev.url) for ev in ev_rows if ev.verification_status != "UNVERIFIED" and ev.source_type not in (ARCHIVED_HOMEPAGE, "github_repository")}),
                evidence_items=ev_rows,
                regulatory_news_report=rn_rep,
            )
            triage_draft = evaluate_triage(
                score_draft,
                l_rep,
                conflicts,
                risk_report=rk_rep,
                regulatory_news_report=rn_rep,
            )
            er_state = state.get("entity_resolution")
            if er_state:
                er_res = EntityResolutionResult.model_validate(er_state)
                if er_res.status == "AMBIGUOUS" and triage_draft.tier == "LOW":
                    triage_draft = TriageDraft("MEDIUM", "REVIEW", True, "ENTITY_AMBIGUOUS")
                elif er_res.status == "UNRESOLVED" and not er_res.allow_auto_low_risk and not l_rep.match_found and triage_draft.tier == "LOW":
                    triage_draft = TriageDraft("MEDIUM", "REVIEW", True, "ENTITY_UNRESOLVED")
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
            # Current execution only: a retried job keeps earlier runs' claims, which must not leak into this report.
            claim_rows = list(db.scalars(select(Claim).where(Claim.job_id == job_uuid, Claim.created_at >= job.started_at)).all())
            provs_used = list(db.scalars(select(AgentRun.provider).where(AgentRun.job_id == job_uuid, AgentRun.provider.is_not(None), AgentRun.created_at >= job.started_at)).all())
            activity = collect_source_activity(
                db, job_id=job_uuid, since=job.started_at, evidence=ev_rows, country=company.country, include_inactive=True,
            )
            fc_outcome = fact_check_and_repair_report(
                lambda do_edit: build_company_report(
                    db=db,
                    company=company,
                    job=job,
                    scorecard=sc,
                    triage=td,
                    evidence_items=ev_rows,
                    conflicts=conflict_rows,
                    risk_flags=rf_rows,
                    edit=do_edit,
                    claims=claim_rows,
                    providers_used=provs_used,
                    source_activity=activity,
                ),
                evidence_items=ev_rows,
                company_id=str(comp_uuid),
                expected_scores={
                    "identity_confidence": score_draft.identity_confidence,
                    "credibility": score_draft.credibility,
                    "risk": score_draft.risk,
                    "opportunity": score_draft.opportunity,
                    "research_coverage": score_draft.research_coverage,
                },
                expected_triage=(triage_draft.tier, triage_draft.action),
                max_retries=1,
            )
            report = fc_outcome.report
            if not fc_outcome.passed and job.status == "COMPLETED":
                logger.warning("Final fact-check failed for job %s: %s", job_uuid, "; ".join(fc_outcome.issues)[:2000])
                job.status = "PARTIAL"
                job.current_stage = "PARTIAL"
                job.error_message = job.error_message or "Final fact-check flagged unsupported items; published partial report."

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

            final_verified_ok = fc_outcome.passed and job.status == "COMPLETED"
            if job.lead_id:
                lead = db.scalar(select(Lead).where(Lead.id == job.lead_id))
                if lead:
                    lead.status = (
                        "NEEDS_REVIEW"
                        if (triage_draft.tier in ("MEDIUM", "HIGH") or not final_verified_ok)
                        else "COMPLETED"
                    )

            if settings.crm_auto_push_low_risk and triage_draft.tier == "LOW" and final_verified_ok:
                db.add(
                    OutboxEvent(
                        job_id=job.id,
                        event_type="CRM_DELIVERY",
                        payload={"job_id": str(job.id), "company_id": str(company.id), "triage": triage_draft.__dict__},
                        delivery_status="PENDING",
                    )
                )

            _record_agent_run(
                db,
                job_id=job_uuid,
                agent="SCORING",
                attempt=attempt_no,
                status="COMPLETED",
                result={"triage": triage_draft.__dict__},
                latency_ms=int((time.perf_counter() - t_fin) * 1000),
            )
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
    builder.add_node("privacy_filter", node_privacy_filter)
    builder.add_node("entity_resolution", node_entity_resolution)
    builder.add_node("research_planner", node_research_planner)
    builder.add_node("a1_website", node_a1)
    builder.add_node("a3_reputation", node_a3)
    builder.add_node("a2_legal", node_a2)
    builder.add_node("collector", node_collector)
    builder.add_node("curator", node_curator)
    builder.add_node("a4_business", node_a4)
    builder.add_node("a7_a8", node_a7_a8)
    builder.add_node("cross_verifier", node_cross_verifier)
    builder.add_node("claim_verification", node_claim_verification)
    builder.add_node("quality_gate", node_quality_gate)
    builder.add_node("targeted_re_research", node_targeted_re_research)
    builder.add_node("a5_a6", node_a5_a6)
    builder.add_node("scoring_triage", node_scoring_triage)
    builder.add_node("report_generation", node_report_generation)
    builder.add_node("final_fact_check", node_final_fact_check)
    builder.add_node("finalize", node_finalize)

    # Privacy filter runs strictly before entity resolution, the first stage that calls external providers.
    builder.add_edge(START, "privacy_filter")
    builder.add_edge("privacy_filter", "entity_resolution")
    builder.add_edge("entity_resolution", "research_planner")
    builder.add_edge("research_planner", "a1_website")
    builder.add_edge("a1_website", "a3_reputation")
    builder.add_edge("a1_website", "a2_legal")
    builder.add_edge(["a2_legal", "a3_reputation"], "collector")
    builder.add_edge("collector", "curator")
    builder.add_edge("curator", "a4_business")
    builder.add_edge("a4_business", "a7_a8")
    builder.add_edge("a7_a8", "cross_verifier")
    builder.add_edge("cross_verifier", "claim_verification")
    builder.add_edge("claim_verification", "quality_gate")
    builder.add_conditional_edges(
        "quality_gate",
        _route_quality_gate,
        {
            "targeted_re_research": "targeted_re_research",
            "proceed": "a5_a6",
            "cancelled": END,
        },
    )
    builder.add_conditional_edges(
        "targeted_re_research",
        _route_after_re_research,
        {"collector": "collector", "proceed": "a5_a6", "cancelled": END},
    )
    builder.add_edge("a5_a6", "scoring_triage")
    builder.add_edge("scoring_triage", "report_generation")
    builder.add_edge("report_generation", "final_fact_check")
    builder.add_edge("final_fact_check", "finalize")
    builder.add_edge("finalize", END)

    return builder.compile()
