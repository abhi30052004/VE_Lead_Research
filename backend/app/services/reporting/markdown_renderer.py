"""Clean, portable UTF-8 Markdown renderer using standard Markdown syntax."""
from __future__ import annotations

import re

from app.services.reporting.normalizer import NormalizedReport


def _esc_cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").split())


def _md_url(url: str) -> str:
    return re.sub(r"\s+", "%20", url.strip())


def render_markdown_report(normalized: NormalizedReport) -> str:
    """Render a NormalizedReport into clean, portable UTF-8 Markdown without raw HTML."""
    lines: list[str] = [
        f"# {normalized.app_title} — Company Intelligence Report",
        "",
        f"## {normalized.company_name}",
        "",
    ]

    if normalized.logo.source_url and not normalized.logo.is_placeholder:
        lines.append(f"![{normalized.company_name} Logo]({_md_url(normalized.logo.source_url)})")
        lines.append("")

    if normalized.is_partial:
        lines.append("> **Note:** Partial Research Report — some sources were unavailable or restricted during collection.")
        lines.append("")

    # Company Overview
    lines.append("### Company Overview")
    lines.append("")
    website_val = (
        f"[{normalized.official_website}]({_md_url(normalized.official_website)})"
        if normalized.official_website
        else "Not verified"
    )
    lines.append(f"- **Official Website:** {website_val}")
    lines.append(f"- **Country & Location:** {normalized.country_location}")
    if normalized.industry:
        lines.append(f"- **Industry:** {normalized.industry}")
    lines.append(f"- **Research Date:** {normalized.research_date_iso}")
    lines.append(f"- **Report Status:** {normalized.status_label}")
    if normalized.short_description:
        lines.append(f"- **Summary:** {normalized.short_description}")
    for reg in normalized.registration_details:
        lines.append(f"- **Registration:** {reg}")
    lines.append("")

    # Executive Summary
    lines.append("## Executive Summary")
    lines.append("")
    lines.append(f"- **Company Identity Assessment:** {normalized.identity_assessment}")
    lines.append(f"- **Business Credibility:** {normalized.business_credibility}")
    lines.append(f"- **Risk Classification:** {normalized.risk_classification}")
    lines.append(f"- **Recommended Action:** {normalized.recommended_action}")
    lines.append("")
    for item in normalized.key_findings:
        src_suffix = f" ({', '.join(item.source_names)})" if item.source_names else ""
        lines.append(f"- **{item.label}:** {item.detail}{src_suffix}")
    for note in normalized.decision_notes:
        lines.append(f"- {note}")
    lines.append("")

    # Intelligence Scorecard
    if normalized.scorecard:
        lines.append("## Intelligence Scorecard")
        lines.append("")
        lines.append("| Metric | Score |")
        lines.append("| --- | ---: |")
        for metric in normalized.scorecard:
            lines.append(f"| {_esc_cell(metric.label)} | {_esc_cell(metric.value_display)} |")
        lines.append("")

    # Business Intelligence
    if normalized.business_intelligence:
        lines.append("## Business Intelligence")
        lines.append("")
        for sub in normalized.business_intelligence:
            lines.append(f"### {sub.title}")
            lines.append("")
            for item in sub.items:
                lines.append(f"- **{item.label}** ({item.status}): {item.detail}")
            lines.append("")

    # Business Opportunities
    if normalized.opportunities or normalized.sales_approach:
        lines.append("## Business Opportunities")
        lines.append("")
        lines.append(f"*{normalized.opportunity_distinction_note}*")
        lines.append("")
        for opp in normalized.opportunities:
            lines.append(f"- **{opp.title}** (Priority: {opp.priority}): {opp.suitability_note}")
        if normalized.sales_approach:
            lines.append(f"- **Recommended Sales Approach:** {normalized.sales_approach}")
        for action in normalized.next_actions:
            lines.append(f"- **Next Action:** {action}")
        lines.append("")

    # Risk and Compliance
    if normalized.risk_and_compliance:
        lines.append("## Risk and Compliance")
        lines.append("")
        for sub in normalized.risk_and_compliance:
            lines.append(f"### {sub.title}")
            lines.append("")
            for item in sub.items:
                lines.append(f"- **{item.label}** ({item.status}): {item.detail}")
            lines.append("")

    # Research Sources
    if normalized.sources or normalized.research_limitations:
        lines.append("## Research Sources")
        lines.append("")
        for src in normalized.sources:
            link_part = f"[{src.name}]({_md_url(src.url)})" if src.url else src.name
            lines.append(f"- {link_part} — {src.category} ({src.status})")
        if normalized.research_limitations:
            lines.append("")
            lines.append("### Research Limitations")
            lines.append("")
            for lim in normalized.research_limitations:
                lines.append(f"- {lim}")
        lines.append("")

    lines.append(f"> {normalized.disclaimer}")
    return "\n".join(lines).rstrip() + "\n"
