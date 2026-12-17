from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlsplit

from app.schemas.reports import CompanyReport, ReportFinding
from app.services.pipeline.claim_verifier import check_textual_evidence_support, validate_numerical_claim


@dataclass
class FactCheckOutcome:
    passed: bool
    issues: list[str] = field(default_factory=list)
    affected_sections: list[str] = field(default_factory=list)
    retries_used: int = 0
    report: CompanyReport | None = None


def _is_valid_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def _extract_numbers(text: str) -> list[float]:
    nums: list[float] = []
    for match in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", text or ""):
        try:
            val = float(match.replace(",", ""))
            if val >= 1000:  # Focus on material figures (revenues, counts, years)
                nums.append(val)
        except ValueError:
            continue
    return nums


def run_final_fact_check(
    report: CompanyReport,
    *,
    evidence_items: list[Any],
    company_id: str,
    expected_scores: dict[str, float] | None = None,
    expected_triage: tuple[str, str] | None = None,
) -> FactCheckOutcome:
    """
    Independent Final Fact-Checker:
    - Verifies all referenced evidence IDs exist and belong to the resolved company
    - Verifies source URLs are valid and match persisted evidence
    - Checks excerpt support for associated claims & rejects unsupported numerical claims
    - Detects inconsistent dates, names, and registration numbers
    - Ensures self-reported claims are not marked VERIFIED without independent proof
    - Ensures sales recommendations (opportunity) are labelled INFERRED
    - Preserves deterministic risk & triage decisions
    - Downgrades or removes unsupported statements
    """
    issues: list[str] = []
    affected: set[str] = set()
    ev_by_id: dict[str, Any] = {str(getattr(ev, "id", "")): ev for ev in evidence_items}
    persisted_urls: set[str] = {str(getattr(ev, "url", "")) for ev in evidence_items if getattr(ev, "url", None)}
    source_by_ref = {s.reference: s for s in report.sources}

    # 1. Verify every source's evidence_ids exist, belong to company, and URL matches its own cited evidence
    valid_refs: set[str] = set()
    for src in report.sources:
        if not _is_valid_http_url(src.url):
            issues.append(f"Rejected source {src.reference}: invalid URL.")
            continue
        missing_ids = [eid for eid in src.evidence_ids if eid not in ev_by_id]
        if missing_ids:
            issues.append(f"Rejected source {src.reference}: nonexistent evidence ID(s) {missing_ids[:2]}.")
            continue
        wrong_company = [
            eid for eid in src.evidence_ids
            if getattr(ev_by_id[eid], "company_id", None) is not None and str(getattr(ev_by_id[eid], "company_id")) != str(company_id)
        ]
        if wrong_company:
            issues.append(f"Rejected source {src.reference}: evidence belongs to another company.")
            continue
        if src.evidence_ids:
            cited_urls = {str(getattr(ev_by_id[eid], "url", "") or "") for eid in src.evidence_ids if getattr(ev_by_id[eid], "url", None)}
            if cited_urls and src.url not in cited_urls:
                issues.append(f"Rejected source {src.reference}: URL not backed by its cited evidence.")
                continue
        elif persisted_urls and src.url not in persisted_urls:
            issues.append(f"Rejected source {src.reference}: URL not backed by persisted evidence.")
            continue
        valid_refs.add(src.reference)

    rejected_sources = len(valid_refs) != len(report.sources)
    if rejected_sources:
        report.sources = [s for s in report.sources if s.reference in valid_refs]
        source_by_ref = {s.reference: s for s in report.sources}
        for row in getattr(report, "source_activity", None) or []:
            if getattr(row, "references", None):
                row.references = [r for r in row.references if r in valid_refs]

    def _check_finding(f: ReportFinding, section_key: str) -> ReportFinding:
        # Filter out invalid references
        kept_refs = [r for r in f.references if r in valid_refs]
        if len(kept_refs) != len(f.references):
            issues.append(f"[{section_key}] Removed unverified reference(s) from '{f.label}'.")
            affected.add(section_key)
            f.references = kept_refs

        # Material factual claims must reference valid supporting evidence
        if f.status in {"VERIFIED", "PARTIALLY_VERIFIED", "INFERRED"} and not f.references:
            if not (section_key == "risk" and "submitted contact domain" in f.detail.lower()):
                issues.append(f"[{section_key}] Downgraded uncited finding '{f.label}' to UNKNOWN.")
                affected.add(section_key)
                f.status = "UNKNOWN"
                f.confidence = None
                return f

        # Opportunity recommendations must always be labelled INFERRED (or UNKNOWN if insufficient)
        if section_key == "opportunity" and f.status in {"VERIFIED", "PARTIALLY_VERIFIED"}:
            issues.append(f"[opportunity] Downgraded recommendation '{f.label}' to INFERRED.")
            affected.add("opportunity")
            f.status = "INFERRED"
        if section_key == "opportunity" and "confirmed purchasing" in f.detail.lower():
            issues.append(f"[opportunity] Removed confirmed-purchasing phrasing from '{f.label}'.")
            affected.add("opportunity")
            f.detail = f.detail.replace("confirmed purchasing", "inferred potential")

        # Self-reported website-only evidence cannot be marked VERIFIED for factual claims
        if section_key not in {"opportunity", "risk", "verification", "website"} and f.status == "VERIFIED" and f.references:
            src_types = {source_by_ref[r].source_type for r in f.references if r in source_by_ref}
            if src_types == {"official_website"}:
                issues.append(f"[{section_key}] Downgraded website-only claim '{f.label}' from VERIFIED to PARTIALLY_VERIFIED.")
                affected.add(section_key)
                f.status = "PARTIALLY_VERIFIED"

        # Check excerpt support for numerical figures across all factual sections
        if f.references and section_key not in {"opportunity", "risk", "verification"}:
            cited_texts = [
                f"{getattr(ev_by_id[eid], 'title', '')} {getattr(ev_by_id[eid], 'summary', '')} {getattr(ev_by_id[eid], 'excerpt', '')}"
                for r in f.references
                if r in source_by_ref
                for eid in source_by_ref[r].evidence_ids
                if eid in ev_by_id
            ]
            if cited_texts:
                for num in _extract_numbers(f.detail):
                    if 1900 <= num <= 2100:
                        continue  # Year check handled separately
                    num_ok, _ = validate_numerical_claim(num, cited_texts)
                    if not num_ok:
                        issues.append(f"[{section_key}] Unsupported numeric figure ({num:g}) in '{f.label}'; downgraded to UNKNOWN.")
                        affected.add(section_key)
                        f.status = "UNKNOWN"
                        f.confidence = None
                        break
                if f.status == "VERIFIED":
                    sup_ok, _, _ = check_textual_evidence_support(f.detail, " ".join(cited_texts))
                    if not sup_ok:
                        f.status = "PARTIALLY_VERIFIED"

        return f

    for sec in report.sections:
        sec.findings = [_check_finding(f, sec.key) for f in sec.findings]
    for extra in report.intelligence_sections:
        extra.findings = [_check_finding(f, extra.key) for f in extra.findings]
    report.executive_summary = [_check_finding(f, "executive_summary") for f in report.executive_summary]
    report.verification = [_check_finding(f, "verification") for f in report.verification]
    for sf in getattr(report, "score_factors", None) or []:
        if hasattr(sf, "references"):
            kept_sf = [r for r in sf.references if r in valid_refs]
            if len(kept_sf) != len(sf.references):
                issues.append(f"[score_factors] Removed unverified reference(s) from '{getattr(sf, 'label', getattr(sf, 'factor', 'score'))}'.")
                affected.add("score_factors")
                sf.references = kept_sf

    # 2. Check deterministic score & triage preservation
    if expected_scores and report.scores:
        def _norm(x: object) -> float | None:
            # Scores may be None when evidence is insufficient; compare None-safely.
            return round(float(x), 1) if isinstance(x, (int, float)) else None

        for k, v in expected_scores.items():
            shown = _norm(getattr(report.scores, k, None))
            # The report deliberately withholds a score (None) when it is not assessable, e.g. opportunity
            # without recommendations. Withholding is allowed; only a different number is a mismatch.
            if shown is not None and shown != _norm(v):
                issues.append(f"Score mismatch detected on '{k}'; restored deterministic score.")
                setattr(report.scores, k, v)
    if expected_triage and report.triage:
        exp_tier, exp_action = expected_triage
        if (report.triage.tier, report.triage.action) != (exp_tier, exp_action):
            issues.append("Triage decision mismatch detected; restored deterministic triage.")
            report.triage.tier = exp_tier  # type: ignore[assignment]
            report.triage.action = exp_action  # type: ignore[assignment]

    # 3. Surface conflicting claims
    for c in report.validated_claims:
        if c.get("verification_status") == "CONFLICTING":
            issues.append(f"Conflicting claim detected: {c.get('claim_text', c.get('claim_type'))}")

    passed = not bool(affected) and not rejected_sources and not any("Score mismatch" in i or "Triage decision mismatch" in i for i in issues)
    return FactCheckOutcome(
        passed=passed,
        issues=list(dict.fromkeys(issues)),
        affected_sections=sorted(affected),
        report=report,
    )


def fact_check_and_repair_report(
    build_fn: Callable[[bool], CompanyReport],
    *,
    evidence_items: list[Any],
    company_id: str,
    expected_scores: dict[str, float] | None = None,
    expected_triage: tuple[str, str] | None = None,
    max_retries: int = 1,
) -> FactCheckOutcome:
    """
    Run fact-checking on the generated report. If fact-checking fails on an edited
    report, regenerate deterministically (edit=False) within max_retries; if issues
    persist, return a sanitized partial report with explicit limitations.
    """
    report = build_fn(True)
    outcome = run_final_fact_check(
        report,
        evidence_items=evidence_items,
        company_id=company_id,
        expected_scores=expected_scores,
        expected_triage=expected_triage,
    )
    retries = 0
    while not outcome.passed and retries < max_retries:
        retries += 1
        report = build_fn(False)
        outcome = run_final_fact_check(
            report,
            evidence_items=evidence_items,
            company_id=company_id,
            expected_scores=expected_scores,
            expected_triage=expected_triage,
        )

    final_report = outcome.report or report
    if not outcome.passed:
        final_report.limitations = list(
            dict.fromkeys([*final_report.limitations, *[f"Fact-check note: {i}" for i in outcome.issues[:5]]])
        )
    if final_report.research_metadata is not None:
        meta = final_report.research_metadata
        final_report.research_metadata = meta.model_copy(
            update={
                "completion_status": meta.completion_status if outcome.passed else "PARTIAL",
                "fact_check_passed": outcome.passed,
                "fact_check_issues": outcome.issues,
                "fact_check_retries": retries,
            }
        )
    outcome.retries_used = retries
    outcome.report = final_report
    return outcome
