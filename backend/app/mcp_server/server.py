from __future__ import annotations

import json
import sys
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.v1.deps import authenticate_token, can_access_all_records, enforce_rate_limit, ensure_scope, get_request_id, resolve_access_token
from app.core.config import get_settings
from app.core.security import role_satisfies
from app.db.models import (
    AuditLog,
    Company,
    Evidence,
    ResearchJob,
    Scorecard,
    TriageDecision,
    User,
)
from app.db.session import SessionLocal, get_db
from app.services.orchestrator.intake import create_manual_research_job
from app.services.orchestrator.outbox import dispatch_outbox_events
from app.services.pipeline.normalization import extract_domain, normalize_company_name
from app.services.pipeline.report_content import load_company_report
from app.services.pipeline.reports import render_markdown_report
from app.services.pipeline.run_scope import current_run_cutoff

mcp_router = APIRouter(prefix="/mcp", tags=["mcp"])

MCP_TOOLS = [
    {
        "name": "research_company",
        "description": "Start an automated research job for a company (analyst role required).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "company_name": {"type": "string"},
                "country": {"type": "string"},
                "website": {"type": "string"},
                "depth": {"type": "string", "enum": ["quick", "standard", "deep"]},
            },
            "required": ["company_name"],
        },
    },
    {
        "name": "get_research_status",
        "description": "Get current status, progress, scores, and triage tier for a research job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    {
        "name": "get_company_report",
        "description": "Fetch the evidence-backed company report in markdown or json (no raw lead contacts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "format": {"type": "string", "enum": ["markdown", "json"]},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "get_evidence",
        "description": "List evidence records for a research job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "agent": {"type": "string"},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "list_review_queue",
        "description": "List Medium/High/Insufficient-data leads awaiting human review (manager role required).",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
        },
    },
]


def ensure_mcp_scope(scopes: list[str] | None, tool_name: str | None = None) -> None:
    """Starting research needs mcp:write; listing and reading tools need mcp:read."""
    ensure_scope(scopes, "mcp:write" if tool_name == "research_company" else "mcp:read")


def execute_mcp_tool(
    db: Session,
    *,
    user: User,
    tool_name: str,
    arguments: dict[str, Any],
    request_id: str = "-",
) -> dict[str, Any]:
    """Execute an authenticated, RBAC-checked, audited MCP tool."""
    if tool_name in ("override_triage", "push_crm"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MCP tools cannot override triage or push CRM updates",
        )

    def _audit(target_type: str, target_id: str) -> None:
        db.add(
            AuditLog(
                user_id=user.id,
                actor=user.email,
                action=f"MCP_{tool_name.upper()}",
                target_type=target_type,
                target_id=target_id,
                detail={"arguments_keys": sorted(arguments.keys())},
                request_id=request_id,
            )
        )
        db.flush()

    if tool_name == "research_company":
        if not role_satisfies(user.role, "analyst"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Analyst role required")
        company_name = str(arguments.get("company_name", "")).strip()
        country = str(arguments.get("country") or "").strip().upper() or "WORLDWIDE"
        website = arguments.get("website")
        depth = str(arguments.get("depth", "standard"))
        if not company_name:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="company_name is required")
        domain = extract_domain(website)
        norm = normalize_company_name(company_name)
        company = db.scalar(select(Company).where(Company.domain == domain)) if domain else None
        if company is None:
            company = db.scalar(select(Company).where(Company.normalized_name == norm, Company.country == country))
        if company is None:
            company = Company(name=company_name, normalized_name=norm, domain=domain, country=country)
            db.add(company)
            db.flush()

        job, _, _ = create_manual_research_job(db, company=company, depth=depth, request_id=request_id, user_id=user.id)
        _audit("research_job", str(job.id))
        db.commit()
        dispatch_outbox_events(db)
        db.commit()
        return {"job_id": str(job.id), "company_id": str(company.id), "status": job.status}

    if tool_name == "get_research_status":
        if not role_satisfies(user.role, "viewer"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer role required")
        job_id = uuid.UUID(str(arguments["job_id"]))
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
        if job is None or (user.role == "user" and job.created_by_user_id != user.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
        # A retried job keeps the previous run's scores until it finishes; do not present them as current.
        finalized = job.status in ("COMPLETED", "PARTIAL")
        sc = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id)) if finalized else None
        td = db.scalar(select(TriageDecision).where(TriageDecision.job_id == job.id)) if finalized else None
        _audit("research_job", str(job.id))
        db.commit()
        return {
            "job_id": str(job.id),
            "status": job.status,
            "progress_pct": job.progress_pct,
            "current_stage": job.current_stage,
            "scores": (
                {
                    "identity_confidence": sc.identity_confidence,
                    "credibility": sc.credibility,
                    "risk": sc.risk,
                    "opportunity": sc.opportunity,
                    "research_coverage": sc.research_coverage,
                }
                if sc
                else None
            ),
            "triage": {"tier": td.tier, "action": td.action, "rule_fired": td.rule_fired} if td else None,
        }

    if tool_name == "get_company_report":
        if not role_satisfies(user.role, "viewer"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer role required")
        job_id = uuid.UUID(str(arguments["job_id"]))
        fmt = str(arguments.get("format", "markdown")).lower()
        job = db.get(ResearchJob, job_id)
        if job is None or (user.role == "user" and job.created_by_user_id != user.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job or company not found")
        company = db.get(Company, job.company_id)
        if company is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job or company not found")
        payload = load_company_report(db, job, company)
        _audit("research_job", str(job_id))
        db.commit()
        if fmt == "json":
            return {"format": "json", "report": payload.model_dump(mode="json")}
        return {"format": "markdown", "report": render_markdown_report(payload)}

    if tool_name == "get_evidence":
        if not role_satisfies(user.role, "viewer"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Viewer role required")
        job_id = uuid.UUID(str(arguments["job_id"]))
        agent = arguments.get("agent")
        job = db.get(ResearchJob, job_id)
        if job is None or (user.role == "user" and job.created_by_user_id != user.id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
        stmt = select(Evidence).where(Evidence.job_id == job_id, Evidence.retrieved_at >= current_run_cutoff(job))
        if agent:
            stmt = stmt.where(Evidence.agent == str(agent))
        rows = list(db.scalars(stmt.order_by(Evidence.retrieved_at.asc())).all())
        _audit("research_job", str(job_id))
        db.commit()
        return {
            "evidence": [
                {
                    "id": str(e.id),
                    "agent": e.agent,
                    "title": e.title,
                    "summary": e.summary,
                    "url": e.url,
                    "verification_status": e.verification_status,
                    "confidence": e.confidence,
                }
                for e in rows
            ]
        }

    if tool_name == "list_review_queue":
        if not role_satisfies(user.role, "manager"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Manager role required")
        limit = min(int(arguments.get("limit", 25)), 100)
        rows = db.execute(
            select(TriageDecision, Company.name)
            .outerjoin(Company, Company.id == TriageDecision.company_id)
            .where(or_(TriageDecision.tier.in_(["MEDIUM", "HIGH"]), TriageDecision.insufficient_data.is_(True)))
            .order_by(TriageDecision.updated_at.desc())
            .limit(limit)
        ).all()
        _audit("review_queue", "list")
        db.commit()
        items = [
            {
                "job_id": str(td.job_id),
                "company_name": comp_name or "Unknown",
                "tier": td.tier,
                "action": td.action,
                "insufficient_data": td.insufficient_data,
                "rule_fired": td.rule_fired,
            }
            for td, comp_name in rows
        ]
        return {"items": items}

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown MCP tool: {tool_name}")


@mcp_router.post("")
async def mcp_jsonrpc_endpoint(
    request: Request,
    user: User = Depends(authenticate_token),
    _rl: None = Depends(enforce_rate_limit("mcp", get_settings().rate_limit_mcp_per_min)),
    db: Session = Depends(get_db),
):
    """Authenticated JSON-RPC 2.0 MCP endpoint for internal AI clients."""
    body = await request.json()
    rpc_id = body.get("id")
    method = body.get("method")
    params = body.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "ve-lead-research-mcp", "version": "1.0.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        ensure_mcp_scope(request.state.auth_scopes)
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        ensure_mcp_scope(request.state.auth_scopes, name)
        res = execute_mcp_tool(db, user=user, tool_name=name, arguments=args, request_id=get_request_id(request))
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {"content": [{"type": "text", "text": json.dumps(res)}], "structuredContent": res},
        }

    return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def run_stdio_mcp_loop() -> None:
    """Optional stdio MCP server runner using VE_MCP_TOKEN env var."""
    import os

    raw_token = os.environ.get("VE_MCP_TOKEN", "").strip()
    if not raw_token:
        raise RuntimeError("VE_MCP_TOKEN environment variable is required for stdio MCP mode")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        rpc_id = req.get("id")
        method = req.get("method")
        params = req.get("params") or {}
        with SessionLocal() as db:
            try:
                # Checked on every request, so expiry or revocation takes effect while the loop is running.
                tok, user = resolve_access_token(db, raw_token)
                if method == "tools/list":
                    ensure_mcp_scope(tok.scopes)
                    resp = {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": MCP_TOOLS}}
                elif method == "tools/call":
                    ensure_mcp_scope(tok.scopes, params.get("name", ""))
                    res = execute_mcp_tool(db, user=user, tool_name=params.get("name", ""), arguments=params.get("arguments") or {})
                    resp = {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": json.dumps(res)}]}}
                else:
                    resp = {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": "Unknown method"}}
            except HTTPException as exc:
                resp = {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32001, "message": str(exc.detail)}}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_mcp_loop()
