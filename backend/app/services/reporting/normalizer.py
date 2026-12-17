"""Centralized report normalizer, noise filter, and filename builder."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.schemas.reports import CompanyReport, ReportFinding, ReportSource
from app.services.reporting.branding import APP_TITLE
from app.services.reporting.logo_resolver import ResolvedLogo, resolve_company_logo

_INTERNAL_REF_RE = re.compile(r"\s*\[S\d+(?:\s*,\s*S\d+)*\]|\b(?:Sources?:\s*)?S\d+\b(?=\s*(?:[,;.)]|$))")
_HTML_BLOCK_RE = re.compile(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONFIDENCE_PCT_RE = re.compile(r"\s*(?:[·•|,\-]\s*)?\(?\b\d{1,3}%\s*confidence\b\)?", re.IGNORECASE)
_TRACE_NOISE_RE = re.compile(
    r"(?:traceback\s*\(most recent call last\)|request_id\s*[:=]\s*\S+|execution_id\s*[:=]\s*\S+|"
    r"exception:|errno\s+\d+|getaddrinfo failed|http\s*5\d\d\b|stack\s*trace)",
    re.IGNORECASE,
)
_NAV_BOILERPLATE_RE = re.compile(
    r"\b(?:skip to (?:main )?content|accept all cookies|manage cookie preferences|"
    r"log in or sign up to view|sign in to view|join now to see|cookie policy|privacy policy|"
    r"javascript is disabled|enable javascript)\b",
    re.IGNORECASE,
)
_PERSONAL_EMAIL_RE = re.compile(r"\b([a-z]+\.[a-z]+@(?:gmail|yahoo|hotmail|outlook)\.[a-z]{2,})\b", re.IGNORECASE)

_SOURCE_NAME_MAP: tuple[tuple[str, str], ...] = (
    ("gleif", "GLEIF Company Registry"),
    ("api.gleif.org", "GLEIF Company Registry"),
    ("sec.gov", "SEC EDGAR"),
    ("edgar", "SEC EDGAR"),
    ("linkedin.com", "LinkedIn"),
    ("reuters.com", "Reuters"),
    ("ftc.gov", "Federal Trade Commission"),
    ("github.com", "GitHub"),
    ("web.archive.org", "Wayback Machine"),
    ("companieshouse.gov.uk", "UK Companies House"),
    ("opencorporates.com", "OpenCorporates"),
    ("wikipedia.org", "Wikipedia"),
    ("wikidata.org", "Wikidata"),
    ("bloomberg.com", "Bloomberg"),
    ("crunchbase.com", "Crunchbase"),
)

_ACTION_LABELS = {
    "PROCEED": "Proceed",
    "REVIEW": "Review",
    "ESCALATE": "Escalate",
}

_TIER_LABELS = {
    "LOW": "Low",
    "MEDIUM": "Medium",
    "HIGH": "High",
}


@dataclass(frozen=True)
class NormalizedFinding:
    label: str
    detail: str
    status: str  # Clean human status e.g. Verified, Partially verified, Conflicting, Unverified
    source_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScoreMetric:
    key: str
    label: str
    value_display: str
    raw_value: float | None


@dataclass(frozen=True)
class ReportSubSection:
    title: str
    items: tuple[NormalizedFinding, ...]


@dataclass(frozen=True)
class OpportunityItem:
    title: str
    priority: str
    suitability_note: str
    status: str
    source_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class NormalizedSource:
    name: str
    url: str | None
    category: str
    status: str


@dataclass(frozen=True)
class NormalizedReport:
    app_title: str
    company_name: str
    official_website: str | None
    country_location: str
    industry: str | None
    research_date_iso: str
    status_label: str
    is_partial: bool
    short_description: str | None
    registration_details: tuple[str, ...]
    logo: ResolvedLogo
    key_findings: tuple[NormalizedFinding, ...]
    identity_assessment: str
    business_credibility: str
    risk_classification: str
    recommended_action: str
    decision_notes: tuple[str, ...]
    scorecard: tuple[ScoreMetric, ...]
    business_intelligence: tuple[ReportSubSection, ...]
    opportunities: tuple[OpportunityItem, ...]
    opportunity_distinction_note: str
    sales_approach: str | None
    next_actions: tuple[str, ...]
    risk_and_compliance: tuple[ReportSubSection, ...]
    sources: tuple[NormalizedSource, ...]
    research_limitations: tuple[str, ...]
    disclaimer: str


def build_export_filename(company_name: str, research_date: datetime | None, ext: str) -> str:
    """Build sanitized dynamic filename: <Company>_Intelligence_Report_YYYY-MM-DD.<ext>."""
    cleaned_ext = ext.lstrip(".").lower()
    raw_name = (company_name or "").strip()
    # Keep Unicode word characters, replace runs of non-word/whitespace with underscore
    safe_company = re.sub(r"[^\w]+", "_", raw_name, flags=re.UNICODE).strip("_")
    safe_company = re.sub(r"_+", "_", safe_company)
    if not safe_company:
        safe_company = "Company"
    if len(safe_company) > 60:
        safe_company = safe_company[:60].rstrip("_") or "Company"
    dt = research_date or datetime.now(timezone.utc)
    date_part = dt.date().isoformat()
    return f"{safe_company}_Intelligence_Report_{date_part}.{cleaned_ext}"


def clean_text(text: str | None, *, max_len: int | None = None) -> str:
    """Strip internal IDs, raw HTML, nav boilerplate, trace noise, and repeated confidence %."""
    if not text:
        return ""
    cleaned = html.unescape(str(text))
    cleaned = _HTML_BLOCK_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _INTERNAL_REF_RE.sub("", cleaned)
    cleaned = _CONFIDENCE_PCT_RE.sub("", cleaned)
    cleaned = _PERSONAL_EMAIL_RE.sub("[personal contact omitted]", cleaned)
    cleaned = " ".join(cleaned.split())
    if _TRACE_NOISE_RE.search(cleaned):
        return ""
    if _NAV_BOILERPLATE_RE.search(cleaned) and len(cleaned) < 220:
        return ""
    # Clean dangling punctuation left after stripping [S1]
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    cleaned = cleaned.strip(" ·-")
    if max_len and len(cleaned) > max_len:
        truncated = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
        cleaned = f"{truncated}…"
    return cleaned


def human_status(status: str) -> str:
    mapping = {
        "VERIFIED": "Verified",
        "PARTIALLY_VERIFIED": "Partially verified",
        "CONFLICTING": "Conflicting",
        "INFERRED": "Inferred",
        "UNKNOWN": "Unverified",
    }
    return mapping.get(status.upper(), status.replace("_", " ").capitalize())


def format_source_name(source: ReportSource, company_domain: str | None = None) -> str:
    """Convert raw ReportSource metadata into a clean human-readable source name."""
    url_lower = (source.url or "").lower()
    provider_lower = (source.provider or "").lower()
    stype_lower = (source.source_type or "").lower()

    if stype_lower == "official_website":
        return "Official Company Website"
    if company_domain:
        host = (urlsplit(source.url or "").hostname or "").lower().removeprefix("www.")
        norm_domain = company_domain.lower().removeprefix("www.")
        if host == norm_domain or host.endswith(f".{norm_domain}"):
            return "Official Company Website"

    for token, label in _SOURCE_NAME_MAP:
        if token in url_lower or token in provider_lower or token in stype_lower:
            return label

    if stype_lower.startswith("rdap_"):
        return "Domain & DNS Registry"
    if stype_lower.startswith("regulatory_"):
        return "Regulatory Registry"
    if stype_lower.startswith("financial_"):
        return "Financial Filings"
    if stype_lower.startswith("job_board_"):
        return "Public Job Board"

    title = clean_text(source.title, max_len=70)
    if title:
        return title
    host = (urlsplit(source.url or "").hostname or "").removeprefix("www.")
    return host or "Public Record"


def _normalize_website_url(domain: str | None, sources: list[ReportSource]) -> str | None:
    for s in sources:
        if s.source_type == "official_website" and s.direct_link and s.url.startswith(("http://", "https://")):
            return s.url
    if domain:
        d = domain.strip()
        if d.startswith(("http://", "https://")):
            return d
        return f"https://{d}"
    return None


def _is_relevant_finding(finding: ReportFinding) -> bool:
    detail = clean_text(finding.detail)
    label = clean_text(finding.label)
    if not detail or not label:
        return False
    lower = detail.lower()
    if any(
        noise in lower
        for noise in (
            "provider disabled",
            "not configured",
            "api key missing",
            "404_bg",
            "disabled provider",
        )
    ):
        return False
    # Filter overly noisy unverified LinkedIn boilerplate
    if "linkedin" in label.lower() and len(detail) > 600 and "sign in" in lower:
        return False
    return True


def _normalize_findings(
    findings: list[ReportFinding],
    source_map: dict[str, ReportSource],
    company_domain: str | None,
    seen: set[str],
    *,
    max_detail_len: int = 360,
) -> list[NormalizedFinding]:
    result: list[NormalizedFinding] = []
    for item in findings:
        if not _is_relevant_finding(item):
            continue
        label = clean_text(item.label, max_len=80)
        detail = clean_text(item.detail, max_len=max_detail_len)
        if not label or not detail:
            continue
        # Skip unverified personal contacts
        if "personal" in label.lower() and item.status in {"UNKNOWN", "INFERRED"}:
            continue
        dedupe_key = f"{label.lower()}::{detail.lower()}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        src_names = tuple(
            dict.fromkeys(
                format_source_name(source_map[ref], company_domain)
                for ref in item.references
                if ref in source_map
            )
        )
        result.append(
            NormalizedFinding(
                label=label,
                detail=detail,
                status=human_status(item.status),
                source_names=src_names,
            )
        )
    return result


def normalize_report(report: CompanyReport, *, allow_logo_network: bool = True) -> NormalizedReport:
    """Build one clean, deduplicated NormalizedReport shared by PDF, DOCX, and Markdown."""
    source_map = {s.reference: s for s in report.sources}
    company_domain = report.company.domain
    official_website = _normalize_website_url(company_domain, report.sources)
    logo = resolve_company_logo(report, allow_network=allow_logo_network)

    research_dt = (
        report.research_metadata.research_date
        if report.research_metadata
        else (report.job.completed_at or report.generated_at)
    )
    status_upper = (
        report.research_metadata.completion_status
        if report.research_metadata
        else report.job.status
    ).upper()
    is_partial = status_upper == "PARTIAL"
    status_label = "Partial Research Report" if is_partial else "Completed Research Report"

    seen_findings: set[str] = set()

    # Executive summary
    key_findings = tuple(
        _normalize_findings(report.executive_summary, source_map, company_domain, seen_findings, max_detail_len=320)
    )

    # Scorecard — exact backend scores, never modified or fabricated
    score_defs = (
        ("risk", "Risk Score"),
        ("identity_confidence", "Identity Confidence"),
        ("credibility", "Credibility Score"),
        ("opportunity", "Opportunity Score"),
        ("research_coverage", "Research Coverage"),
    )
    scorecard_items: list[ScoreMetric] = []
    if report.scores is not None:
        for key, label in score_defs:
            val = getattr(report.scores, key, None)
            display = f"{format(val, 'g')} / 100" if val is not None else "Unassessed"
            scorecard_items.append(ScoreMetric(key=key, label=label, value_display=display, raw_value=val))

    # Decision & executive assessments
    if report.triage:
        risk_classification = _TIER_LABELS.get(report.triage.tier, report.triage.tier.title())
        recommended_action = _ACTION_LABELS.get(report.triage.action, report.triage.action.title())
        decision_notes: list[str] = []
        if report.triage.insufficient_data:
            decision_notes.append("Available public evidence is limited; manual verification is recommended before outreach.")
        if report.triage.override_reason:
            note = clean_text(report.triage.override_reason, max_len=240)
            if note:
                decision_notes.append(f"Review note: {note}")
    else:
        risk_classification = "Pending"
        recommended_action = "Review"
        decision_notes = ["Automated triage decision is pending."]

    if report.scores:
        id_score = report.scores.identity_confidence
        cred_score = report.scores.credibility
        identity_assessment = (
            f"Strong ({id_score:g}/100)" if id_score >= 70 else f"Moderate ({id_score:g}/100)" if id_score >= 40 else f"Limited ({id_score:g}/100)"
        )
        business_credibility = (
            f"High ({cred_score:g}/100)" if cred_score >= 70 else f"Moderate ({cred_score:g}/100)" if cred_score >= 40 else f"Limited ({cred_score:g}/100)"
        )
    else:
        identity_assessment = "Unassessed"
        business_credibility = "Unassessed"

    # Gather sections by key
    sections_by_key = {s.key: s for s in report.sections}
    intel_by_key = {s.key: s for s in report.intelligence_sections}

    # Short description & registration details for Company Overview
    short_description: str | None = None
    registration_details: list[str] = []
    if "overview" in intel_by_key:
        for item in intel_by_key["overview"].findings:
            lbl = clean_text(item.label).lower()
            det = clean_text(item.detail, max_len=260)
            if not det:
                continue
            if any(k in lbl for k in ("description", "summary", "about")) and not short_description:
                short_description = det
            elif any(k in lbl for k in ("registered", "incorporated", "legal", "lei", "registration")):
                registration_details.append(f"{clean_text(item.label)}: {det}")
    if "registry" in sections_by_key:
        for item in sections_by_key["registry"].findings:
            det = clean_text(item.detail, max_len=220)
            if det and "outside automated coverage" not in det.lower():
                entry = f"{clean_text(item.label)}: {det}"
                if entry not in registration_details:
                    registration_details.append(entry)

    # Business Intelligence subsections
    bi_subsections: list[ReportSubSection] = []
    bi_mapping = (
        ("Core Business Activities & Website", [sections_by_key.get("business"), sections_by_key.get("website")]),
        ("Products, Services & Business Model", [intel_by_key.get("business_model"), intel_by_key.get("overview")]),
        ("Key Leadership", [intel_by_key.get("leadership")]),
        ("Verified Business Contacts", [intel_by_key.get("contacts")]),
        ("Technology Stack", [intel_by_key.get("technology")]),
        ("Hiring & Growth Signals", [intel_by_key.get("hiring"), intel_by_key.get("growth")]),
        ("Online Presence & Reputation", [sections_by_key.get("reputation"), intel_by_key.get("customer_reputation"), intel_by_key.get("employee_reputation")]),
    )
    for sub_title, src_sections in bi_mapping:
        collected: list[NormalizedFinding] = []
        for sec in src_sections:
            if sec is None:
                continue
            collected.extend(_normalize_findings(sec.findings, source_map, company_domain, seen_findings, max_detail_len=300))
        if collected:
            bi_subsections.append(ReportSubSection(title=sub_title, items=tuple(collected)))

    # Financial info if available
    if report.financial_intelligence:
        fin_items: list[NormalizedFinding] = []
        for k, v in report.financial_intelligence.items():
            if v in (None, "", [], {}) or str(v).upper() in {"NOT_AVAILABLE", "UNKNOWN", "NONE"}:
                continue
            clean_val = clean_text(str(v), max_len=240)
            if clean_val:
                fin_items.append(NormalizedFinding(label=k.replace("_", " ").title(), detail=clean_val, status="Verified"))
        if fin_items:
            bi_subsections.append(ReportSubSection(title="Financial Information", items=tuple(fin_items)))

    # Business Opportunities
    opp_items: list[OpportunityItem] = []
    opp_section = sections_by_key.get("opportunity")
    if opp_section:
        for item in _normalize_findings(opp_section.findings, source_map, company_domain, seen_findings, max_detail_len=320):
            priority = "Medium"
            lower_det = item.detail.lower()
            if "high" in lower_det or "strong fit" in lower_det:
                priority = "High"
            elif "low" in lower_det or "limited" in lower_det:
                priority = "Low"
            opp_items.append(
                OpportunityItem(
                    title=item.label,
                    priority=priority,
                    suitability_note=item.detail,
                    status=item.status,
                    source_names=item.source_names,
                )
            )

    sales_approach: str | None = None
    next_actions: list[str] = []
    if recommended_action == "Proceed":
        sales_approach = "Direct consultative outreach highlighting Virtual Employee's dedicated remote staffing capabilities aligned with identified operational needs."
        next_actions.append("Validate key decision-maker contacts and tailor outreach to the company's active business lines.")
    elif recommended_action == "Review":
        sales_approach = "Targeted discovery outreach paired with light manual verification of company scale and organizational needs."
        next_actions.append("Confirm company website, active leadership, and registration gaps prior to formal proposal.")
    else:
        sales_approach = "Hold automated outreach until compliance and identity verification checks are completed."
        next_actions.append("Escalate risk indicators and identity conflicts for manual compliance review.")
    if is_partial:
        next_actions.append("Re-run or supplement research for restricted/unavailable sources before final engagement.")

    # Risk & Compliance
    risk_subsections: list[ReportSubSection] = []
    risk_sec = sections_by_key.get("risk")
    if risk_sec:
        risk_items = _normalize_findings(risk_sec.findings, source_map, company_domain, seen_findings, max_detail_len=300)
        if risk_items:
            risk_subsections.append(ReportSubSection(title="Risk Indicators & Verification Gaps", items=tuple(risk_items)))
    if report.verification:
        ver_items = _normalize_findings(report.verification, source_map, company_domain, seen_findings, max_detail_len=280)
        if ver_items:
            risk_subsections.append(ReportSubSection(title="Identity & Cross-Verification", items=tuple(ver_items)))
    if intel_by_key.get("news"):
        news_items = _normalize_findings(intel_by_key["news"].findings, source_map, company_domain, seen_findings, max_detail_len=260)
        if news_items:
            risk_subsections.append(ReportSubSection(title="News & Regulatory Updates", items=tuple(news_items[:5])))

    # Research Sources — only relevant, deduplicated, human-readable
    normalized_sources: list[NormalizedSource] = []
    seen_urls: set[str] = set()
    prioritized_refs = list(dict.fromkeys([*report.important_sources, *(s.reference for s in report.sources)]))
    for ref in prioritized_refs:
        src = source_map.get(ref)
        if not src:
            continue
        url = src.url if (src.direct_link and src.url.startswith(("http://", "https://"))) else None
        name = format_source_name(src, company_domain)
        dedupe_src = f"{name.lower()}::{(url or '').lower()}"
        if dedupe_src in seen_urls:
            continue
        seen_urls.add(dedupe_src)
        normalized_sources.append(
            NormalizedSource(
                name=name,
                url=url,
                category=src.category,
                status=human_status(src.status),
            )
        )

    # Concise research limitations (deduplicated & noise-filtered)
    clean_limitations: list[str] = []
    seen_lim: set[str] = set()
    for lim in report.limitations:
        cleaned_lim = clean_text(lim, max_len=240)
        if not cleaned_lim:
            continue
        if any(skip in cleaned_lim.lower() for skip in ("disabled provider", "not configured")):
            continue
        key = cleaned_lim.lower()
        if key not in seen_lim:
            seen_lim.add(key)
            clean_limitations.append(cleaned_lim)

    return NormalizedReport(
        app_title=APP_TITLE,
        company_name=report.company.name,
        official_website=official_website,
        country_location=report.company.country,
        industry=clean_text(report.company.industry, max_len=100) or None,
        research_date_iso=research_dt.date().isoformat(),
        status_label=status_label,
        is_partial=is_partial,
        short_description=short_description,
        registration_details=tuple(registration_details[:6]),
        logo=logo,
        key_findings=key_findings,
        identity_assessment=identity_assessment,
        business_credibility=business_credibility,
        risk_classification=risk_classification,
        recommended_action=recommended_action,
        decision_notes=tuple(decision_notes),
        scorecard=tuple(scorecard_items),
        business_intelligence=tuple(bi_subsections),
        opportunities=tuple(opp_items),
        opportunity_distinction_note=(
            "Potential service suitability is inferred from public business signals and does not represent confirmed purchasing intent."
        ),
        sales_approach=sales_approach,
        next_actions=tuple(next_actions),
        risk_and_compliance=tuple(risk_subsections),
        sources=tuple(normalized_sources[:20]),
        research_limitations=tuple(clean_limitations[:8]),
        disclaimer=clean_text(report.disclaimer, max_len=260)
        or "Public-source intelligence for business evaluation. Verify material gaps before acting.",
    )
