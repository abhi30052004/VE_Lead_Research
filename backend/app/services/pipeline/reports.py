from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any

from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from app.core.security import enforce_legal_safe_language
from app.db.models import Company, Conflict, Evidence, ResearchJob, RiskFlag, Scorecard, TriageDecision

DISCLAIMER = (
    "DISCLAIMER: This report is an automated sales research and decision-support summary compiled from "
    "publicly accessible sources. Findings represent verification indicators, not legal, credit, or KYC determinations. "
    "Missing or uncovered registry information is classified as UNKNOWN / NOT_COVERED and does not imply wrongdoing."
)


def build_report_payload(
    *,
    company: Company,
    job: ResearchJob,
    scorecard: Scorecard | None,
    triage: TriageDecision | None,
    evidence_items: list[Evidence],
    conflicts: list[Conflict],
    risk_flags: list[RiskFlag],
) -> dict[str, Any]:
    """Build sanitized, legally cautious JSON report structure."""
    partial = job.partial_results or {}
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": DISCLAIMER,
        "company": {
            "id": str(company.id),
            "name": company.name,
            "domain": company.domain,
            "country": company.country,
            "industry": company.industry,
        },
        "job": {
            "id": str(job.id),
            "status": job.status,
            "depth": job.depth,
            "execution_id": job.execution_id,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        },
        "triage": {
            "tier": triage.tier if triage else "MEDIUM",
            "action": triage.action if triage else "REVIEW",
            "insufficient_data": triage.insufficient_data if triage else True,
            "rule_fired": triage.rule_fired if triage else "UNAVAILABLE",
            "decided_by": triage.decided_by if triage else "system",
            "is_override": triage.is_override if triage else False,
            "override_reason": triage.override_reason if triage else None,
        },
        "scores": {
            "identity_confidence": scorecard.identity_confidence if scorecard else 0.0,
            "credibility": scorecard.credibility if scorecard else 0.0,
            "risk": scorecard.risk if scorecard else 0.0,
            "opportunity": scorecard.opportunity if scorecard else 0.0,
            "research_coverage": scorecard.research_coverage if scorecard else 0.0,
            "rationale": enforce_legal_safe_language(scorecard.rationale if scorecard else ""),
            "missing_information": scorecard.missing_information if scorecard else [],
        },
        "agents": partial,
        "conflicts": [
            {
                "field": c.field,
                "severity": c.severity,
                "description": enforce_legal_safe_language(c.description),
                "values": c.values,
                "evidence_ids": c.evidence_ids,
            }
            for c in conflicts
        ],
        "risk_flags": [
            {
                "category": rf.category,
                "severity": rf.severity,
                "status": rf.status,
                "title": enforce_legal_safe_language(rf.title),
                "description": enforce_legal_safe_language(rf.description),
                "evidence_ids": rf.evidence_ids,
            }
            for rf in risk_flags
        ],
        "evidence": [
            {
                "id": str(e.id),
                "agent": e.agent,
                "title": e.title,
                "summary": enforce_legal_safe_language(e.summary),
                "url": e.url,
                "source_type": e.source_type,
                "verification_status": e.verification_status,
                "confidence": e.confidence,
                "retrieved_at": e.retrieved_at.isoformat(),
            }
            for e in evidence_items
        ],
    }
    return payload


def render_markdown_report(payload: dict[str, Any]) -> str:
    comp = payload["company"]
    triage = payload["triage"]
    scores = payload["scores"]
    lines = [
        f"# VE Lead Intelligence Report: {comp['name']}",
        "",
        f"> {payload['disclaimer']}",
        "",
        "## Executive Summary & Triage",
        f"- **Company:** {comp['name']} ({comp.get('domain') or 'No domain'})",
        f"- **Country:** {comp['country']}",
        f"- **Triage Tier:** **{triage['tier']}** -> Action: **{triage['action']}**",
        f"- **Rule Fired:** `{triage['rule_fired']}`",
        f"- **Insufficient Data:** {triage['insufficient_data']}",
        "",
        "## Deterministic Scores (0-100)",
        f"- **Identity Confidence:** {scores['identity_confidence']}",
        f"- **Credibility:** {scores['credibility']}",
        f"- **Risk:** {scores['risk']}",
        f"- **Opportunity:** {scores['opportunity']}",
        f"- **Research Coverage:** {scores['research_coverage']}",
        "",
        f"*{scores['rationale']}*",
        "",
    ]

    if scores.get("missing_information"):
        lines.append("## Coverage Limitations & Unknowns")
        for m in scores["missing_information"]:
            lines.append(f"- {m}")
        lines.append("")

    if payload.get("conflicts"):
        lines.append("## Cross-Verification Conflicts")
        for c in payload["conflicts"]:
            lines.append(f"- **[{c['severity']}] {c['field']}**: {c['description']}")
        lines.append("")

    if payload.get("risk_flags"):
        lines.append("## Risk Indicators")
        for rf in payload["risk_flags"]:
            lines.append(f"- **[{rf['severity']}/{rf['status']}] {rf['title']}**: {rf['description']}")
        lines.append("")

    opp = (payload.get("agents") or {}).get("a6_opportunity") or {}
    if opp.get("recommendations"):
        lines.append("## Outsourcing & Technology Opportunities")
        lines.append(f"- **Estimated Size Band:** {opp.get('company_size_band', 'Unknown')}")
        lines.append(f"- **Business Maturity:** {opp.get('business_maturity', 'Unknown')}")
        for rec in opp["recommendations"][:8]:
            lines.append(f"- **{rec.get('service_area')} ({rec.get('suitability')})**: {rec.get('reasoning')}")
        lines.append("")

    lines.append("## Evidence Citations")
    for ev in payload.get("evidence", [])[:25]:
        lines.append(f"- `{ev['id']}` [{ev['agent']} / {ev['verification_status']}] **{ev['title']}** - {ev['url']}")

    return enforce_legal_safe_language("\n".join(lines))


def render_pdf_report(payload: dict[str, Any]) -> bytes:
    """Render a clean PDF report using ReportLab."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=LETTER, title=f"VE Report - {payload['company']['name']}")
    styles = getSampleStyleSheet()
    story = []

    comp = payload["company"]
    triage = payload["triage"]
    scores = payload["scores"]

    story.append(Paragraph(f"VE Lead Research Report: {comp['name']}", styles["Title"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(payload["disclaimer"], styles["Italic"]))
    story.append(Spacer(1, 12))

    story.append(Paragraph("Executive Triage", styles["Heading2"]))
    story.append(
        Paragraph(
            f"Domain: {comp.get('domain') or 'Unknown'} | Country: {comp['country']} | "
            f"Tier: <b>{triage['tier']}</b> | Action: <b>{triage['action']}</b> | Rule: {triage['rule_fired']}",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 10))

    story.append(Paragraph("Scorecard (0-100)", styles["Heading2"]))
    story.append(
        Paragraph(
            f"Identity Confidence: {scores['identity_confidence']} | Credibility: {scores['credibility']} | "
            f"Risk: {scores['risk']} | Opportunity: {scores['opportunity']} | Coverage: {scores['research_coverage']}",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 6))
    story.append(Paragraph(scores["rationale"], styles["Normal"]))
    story.append(Spacer(1, 10))

    if payload.get("conflicts"):
        story.append(Paragraph("Cross-Verification Conflicts", styles["Heading2"]))
        for c in payload["conflicts"]:
            story.append(Paragraph(f"[{c['severity']}] {c['field']}: {c['description']}", styles["Normal"]))
        story.append(Spacer(1, 10))

    if payload.get("risk_flags"):
        story.append(Paragraph("Risk Indicators", styles["Heading2"]))
        for rf in payload["risk_flags"]:
            story.append(Paragraph(f"[{rf['severity']}/{rf['status']}] {rf['title']} - {rf['description']}", styles["Normal"]))
        story.append(Spacer(1, 10))

    opp = (payload.get("agents") or {}).get("a6_opportunity") or {}
    if opp.get("recommendations"):
        story.append(Paragraph("Outsourcing & Technology Opportunities", styles["Heading2"]))
        for rec in opp["recommendations"][:8]:
            story.append(
                Paragraph(f"{rec.get('service_area')} ({rec.get('suitability')}): {rec.get('reasoning')}", styles["Normal"])
            )
        story.append(Spacer(1, 10))

    story.append(Paragraph("Evidence Citations", styles["Heading2"]))
    for ev in payload.get("evidence", [])[:20]:
        story.append(
            Paragraph(f"[{ev['agent']} / {ev['verification_status']}] {ev['title']} ({ev['url']})", styles["Normal"])
        )

    doc.build(story)
    return buf.getvalue()
