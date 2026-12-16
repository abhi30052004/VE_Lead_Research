from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.models import ResearchPlanRecord
from app.schemas.research import EntityResolutionResult, QueryRefinementOutput, ResearchPlan, ResearchTask
from app.services.llm import llm_manager
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.providers.registry import _normalize_country_iso2, get_country_coverage

logger = get_logger(__name__)

RESEARCH_PLANNER_PROMPT = (
    "You are a company research planning specialist.\n"
    "Create a targeted research plan for the supplied company.\n"
    "Use the company name, confirmed domain, jurisdiction and available evidence to generate relevant research tasks.\n"
    "Prioritize:\n"
    "- Correct entity identification.\n"
    "- Official website information.\n"
    "- Government registry information.\n"
    "- Independent business and reputation sources.\n"
    "- Financial disclosures where publicly available.\n"
    "- Regulatory and news information.\n"
    "- Business signals relevant to VE services.\n"
    "Do not repeat completed queries.\n"
    "Do not request confidential information.\n"
    "Do not suggest paid services or restricted scraping.\n"
    "Respect the remaining research budget.\n"
    "Return structured research tasks containing category, query, preferred source type, purpose, priority and expected evidence."
)


def create_research_plan(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    industry: str | None,
    depth: str,
    entity_resolution: EntityResolutionResult,
    prior_executed_queries: list[str] | None = None,
    prior_failed_requests: list[str] | None = None,
    enable_llm_refinement: bool = True,
) -> tuple[ResearchPlan, SharedResearchBudget]:
    """
    Generate an intelligent, priority-ordered ResearchPlan from resolved entity identity,
    jurisdiction coverage, depth mode (quick/standard/deep), and shared budget constraints.
    Persists the plan in Neon (`research_plans`).
    """
    norm_depth = depth if depth in ("quick", "standard", "deep") else "standard"
    budget = SharedResearchBudget(depth=norm_depth)
    # Reserve search capacity for social enrichment (contacts/posts) and per-platform discovery.
    for _ in range(2):
        if budget.can_spend("search", 2):
            budget.allocate_search("A3_SOCIAL")
    for _platform in ("linkedin", "facebook", "instagram", "x"):
        if budget.can_spend("search", 2):
            budget.allocate_search("A3_REPUTATION")
    if norm_depth != "quick" and budget.can_spend("search", 2):
        budget.allocate_search("A1_WEBSITE")
    for q in prior_executed_queries or []:
        budget.executed_queries.add(budget.normalize_key(q))
    for fk in prior_failed_requests or []:
        budget.record_failure(fk)

    resolved = entity_resolution.resolved_entity
    target_name = resolved.name if resolved else company_name.strip()
    target_domain = resolved.registered_domain if resolved else None
    target_url = resolved.website_url if resolved else None
    eff_country = (resolved.country if resolved and resolved.country else country) or "WORLDWIDE"
    jurisdiction = _normalize_country_iso2(eff_country)
    coverage_status, selected_registries = get_country_coverage(eff_country)
    country_hint = "" if jurisdiction in ("WORLDWIDE", "GLOBAL", "UNKNOWN", "") else f" {jurisdiction}"

    tasks: list[ResearchTask] = []
    query_templates: list[str] = []
    skipped_duplicates: list[str] = []

    def _add_search_task(
        task_id: str,
        category: str,
        agent: str,
        priority: int,
        query: str,
        rationale: str,
    ) -> None:
        clean_q = " ".join(query.strip().split())
        if budget.is_duplicate_or_failed(clean_q):
            skipped_duplicates.append(clean_q)
            tasks.append(
                ResearchTask(
                    task_id=task_id,
                    category=category,  # type: ignore[arg-type]
                    agent=agent,
                    priority=priority,
                    query=clean_q,
                    allocated_budget_units=0,
                    status="SKIPPED",
                    rationale=f"Skipped duplicate/previously failed query: {clean_q}",
                )
            )
            return
        if not budget.can_spend("search", 1):
            tasks.append(
                ResearchTask(
                    task_id=task_id,
                    category=category,  # type: ignore[arg-type]
                    agent=agent,
                    priority=priority,
                    query=clean_q,
                    allocated_budget_units=0,
                    status="SKIPPED",
                    rationale="Deferred because initial search budget is allocated (follow-up reserve preserved).",
                )
            )
            return
        budget.record_query(clean_q)
        budget.allocate_search(agent)
        query_templates.append(clean_q)
        tasks.append(
            ResearchTask(
                task_id=task_id,
                category=category,  # type: ignore[arg-type]
                agent=agent,
                priority=priority,
                query=clean_q,
                allocated_budget_units=1,
                status="PLANNED",
                rationale=rationale,
            )
        )

    # 1. Website & Domain Verification (Priority 1)
    page_budget = budget.pools["pages"].initial_allowance
    if target_url:
        if budget.is_duplicate_or_failed(target_url):
            tasks.append(
                ResearchTask(
                    task_id="task-website-crawl",
                    category="website",
                    agent="A1_WEBSITE",
                    priority=1,
                    target_url=target_url,
                    allocated_budget_units=0,
                    status="SKIPPED",
                    rationale="Target website URL previously failed.",
                )
            )
            skipped_duplicates.append(target_url)
        else:
            budget.spend("pages", min(page_budget, max(1, page_budget)))
            tasks.append(
                ResearchTask(
                    task_id="task-website-crawl",
                    category="website",
                    agent="A1_WEBSITE",
                    priority=1,
                    target_url=target_url,
                    allocated_budget_units=page_budget,
                    status="PLANNED",
                    rationale=f"Verify resolved domain '{target_domain}' DNS/TLS/RDAP and crawl up to {page_budget} pages.",
                )
            )
    elif entity_resolution.status == "AMBIGUOUS":
        tasks.append(
            ResearchTask(
                task_id="task-website-discover",
                category="website",
                agent="A1_WEBSITE",
                priority=1,
                allocated_budget_units=0,
                status="SKIPPED",
                rationale="Company identity is ambiguous; only a website supplied with the lead is checked.",
            )
        )
    else:
        _add_search_task(
            "task-website-discover",
            "website",
            "A1_WEBSITE",
            1,
            f'"{target_name}"{country_hint} official website',
            "No verified website resolved; discover official corporate domain via public search.",
        )

    # 2. Legal & Registry Verification (Priority 2)
    for idx, reg in enumerate(selected_registries):
        tasks.append(
            ResearchTask(
                task_id=f"task-legal-{reg}",
                category="legal",
                agent="A2_LEGAL",
                priority=2 + idx,
                registry=reg,
                allocated_budget_units=1,
                status="PLANNED",
                rationale=f"Query {reg} for jurisdiction '{jurisdiction}' ({coverage_status}).",
            )
        )

    # 3. Online Presence & Reputation (Priority 3)
    _add_search_task(
        "task-reputation-social",
        "reputation",
        "A3_REPUTATION",
        3,
        f'"{target_name}"{country_hint} (site:linkedin.com/company OR site:facebook.com OR site:x.com OR site:google.com/maps)',
        "Collect public social presence & employee-signal snippets without auth bypass.",
    )
    if norm_depth in ("standard", "deep"):
        _add_search_task(
            "task-reputation-reviews",
            "reputation",
            "A3_REPUTATION",
            4,
            f'"{target_name}"{country_hint} (reviews OR complaints OR news OR "regulatory warning")',
            "Collect public review, adverse media, and regulatory warning signals.",
        )

    # 4. Business Activity & Outsourcing Signals (Priority 4-5)
    ind_hint = f" {industry.strip()}" if industry and industry.strip() else ""
    if norm_depth == "deep":
        _add_search_task(
            "task-business-services",
            "business",
            "A4_BUSINESS",
            5,
            f'"{target_name}"{country_hint}{ind_hint} (clients OR case study OR careers OR hiring)',
            "Identify client proof, expansion, and technology/outsourcing signals.",
        )

    # 5. Financial & Regulatory Checks (Priority 5-6)
    if norm_depth in ("standard", "deep"):
        _add_search_task(
            "task-regulatory-check",
            "regulatory",
            "A8_REGULATORY",
            6,
            f'"{target_name}"{country_hint} (sanctions OR enforcement OR penalty OR lawsuit)',
            "Screen public regulatory warning lists, GDELT news, and enforcement notices.",
        )
    if norm_depth == "deep":
        _add_search_task(
            "task-financial-filings",
            "financial",
            "A7_FINANCIAL",
            7,
            f'"{target_name}"{country_hint} (annual report OR filing OR funding OR revenue)',
            "Check public financial filings or funding announcements without inventing metrics.",
        )

    # 6. Optional LLM Query Refinement (strictly additive queries only, never alters rules/budgets)
    llm_refined: list[str] = []
    # Standard depth has no planned A7 task, so leave one unit for its funding search.
    search_reserve = 0 if norm_depth == "deep" else 1
    if (
        enable_llm_refinement
        and norm_depth in ("standard", "deep")
        and budget.can_spend("llm", 1)
        and budget.can_spend("search", 1 + search_reserve)
    ):
        try:
            budget.spend("llm", 1)
            llm_res = llm_manager.generate_structured(
                system_prompt=RESEARCH_PLANNER_PROMPT,
                context_payload={
                    "company_name": target_name,
                    "domain": target_domain,
                    "country": jurisdiction,
                    "industry": industry,
                    "resolution_status": entity_resolution.status,
                    "existing_findings": {
                        "resolved_entity": entity_resolution.resolved_entity.model_dump() if entity_resolution.resolved_entity else None,
                        "selected_registries": selected_registries,
                    },
                    "previous_queries": query_templates,
                    "remaining_budget": budget.snapshot(),
                },
                response_model=QueryRefinementOutput,
                db=db,
                job_id=job_id,
            )
            if llm_res.available and isinstance(llm_res.parsed, QueryRefinementOutput):
                for q in llm_res.parsed.additional_queries[:2]:
                    clean_q = " ".join((q or "").strip().split())
                    if clean_q and not budget.is_duplicate_or_failed(clean_q) and budget.can_spend("search", 1 + search_reserve):
                        llm_refined.append(clean_q)
                        _add_search_task(
                            f"task-refined-{len(llm_refined)}",
                            "business",
                            "A4_BUSINESS",
                            8,
                            clean_q,
                            "Optional LLM-refined public verification query.",
                        )
        except Exception as exc:
            logger.debug("LLM query refinement skipped: %s", exc)

    tasks.sort(key=lambda t: (t.priority, t.task_id))
    plan = ResearchPlan(
        job_id=str(job_id),
        depth=norm_depth,  # type: ignore[arg-type]
        resolution_status=entity_resolution.status,
        jurisdiction=jurisdiction,
        registry_coverage=coverage_status,  # type: ignore[arg-type]
        selected_registries=selected_registries,
        tasks=tasks,
        query_templates=query_templates,
        llm_refined_queries=llm_refined,
        budget_allocation=budget.snapshot(),
        skipped_duplicates=skipped_duplicates,
        created_at=datetime.now(timezone.utc),
    )

    existing = db.scalar(select(ResearchPlanRecord).where(ResearchPlanRecord.job_id == job_id))
    if existing is None:
        db.add(
            ResearchPlanRecord(
                company_id=company_id,
                job_id=job_id,
                depth=plan.depth,
                resolution_status=plan.resolution_status,
                jurisdiction=plan.jurisdiction,
                registry_coverage=plan.registry_coverage,
                selected_registries=plan.selected_registries,
                tasks=[t.model_dump() for t in plan.tasks],
                budget_allocation=plan.budget_allocation,
                query_history={
                    "executed_queries": sorted(budget.executed_queries),
                    "failed_requests": sorted(budget.failed_requests),
                    "skipped_duplicates": plan.skipped_duplicates,
                },
            )
        )
    else:
        existing.depth = plan.depth
        existing.resolution_status = plan.resolution_status
        existing.jurisdiction = plan.jurisdiction
        existing.registry_coverage = plan.registry_coverage
        existing.selected_registries = plan.selected_registries
        existing.tasks = [t.model_dump() for t in plan.tasks]
        existing.budget_allocation = plan.budget_allocation
        existing.query_history = {
            "executed_queries": sorted(budget.executed_queries),
            "failed_requests": sorted(budget.failed_requests),
            "skipped_duplicates": plan.skipped_duplicates,
        }
    db.flush()

    return plan, budget
