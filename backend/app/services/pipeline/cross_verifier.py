from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.schemas.research import BusinessActivityReport, LegalReport, ReputationReport, WebsiteReport
from app.services.pipeline.identity import countries_named_in, normalize_country
from app.services.pipeline.normalization import analyze_email_domain, extract_domain, normalize_company_name


@dataclass
class ConflictDraft:
    field: str
    values: list[dict[str, Any]]
    evidence_ids: list[str]
    confidence: float
    severity: str  # LOW | MEDIUM | HIGH
    description: str


def run_cross_verification(
    *,
    lead_company_name: str,
    lead_website: str | None,
    lead_email: str,
    lead_country: str,
    lead_industry: str | None,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport | None = None,
) -> list[ConflictDraft]:
    """
    Deterministically compare company details across Lead, Website (A1), Legal (A2),
    Reputation (A3), and Business Activity (A4). Emits explicit conflict records without auto-resolving.
    """
    conflicts: list[ConflictDraft] = []
    lead_norm = normalize_company_name(lead_company_name)
    lead_domain = extract_domain(lead_website) or website_report.domain

    # 1. Company Name comparison (Lead vs Registry vs Website)
    name_sources: list[dict[str, Any]] = [{"source": "lead_input", "value": lead_company_name}]
    name_ev: list[str] = []
    if legal_report.match_found and legal_report.legal_name:
        legal_norm = normalize_company_name(legal_report.legal_name)
        name_sources.append({"source": f"registry:{legal_report.registry_used}", "value": legal_report.legal_name})
        name_ev.extend(legal_report.evidence_ids)
        if legal_norm and lead_norm and legal_norm != lead_norm and lead_norm not in legal_norm and legal_norm not in lead_norm:
            conflicts.append(
                ConflictDraft(
                    field="company_name",
                    values=name_sources,
                    evidence_ids=name_ev,
                    confidence=0.82,
                    severity="HIGH",
                    description=f"Lead company name '{lead_company_name}' differs materially from registry legal name '{legal_report.legal_name}'.",
                )
            )

    # 2. Email domain vs Website domain
    email_info = analyze_email_domain(lead_email, lead_domain)
    if lead_domain and email_info["email_domain"]:
        if email_info["is_free_mail"]:
            conflicts.append(
                ConflictDraft(
                    field="business_email",
                    values=[
                        {"source": "lead_email", "value": f"@{email_info['email_domain']} (free-mail)"},
                        {"source": "company_domain", "value": lead_domain},
                    ],
                    evidence_ids=website_report.evidence_ids[:2],
                    confidence=0.95,
                    severity="MEDIUM",
                    description=f"Lead submitted free-mail domain '{email_info['email_domain']}' instead of corporate domain '{lead_domain}'.",
                )
            )
        elif email_info["matches_website_domain"] is False:
            conflicts.append(
                ConflictDraft(
                    field="email_vs_website_domain",
                    values=[
                        {"source": "lead_email_domain", "value": email_info["email_domain"]},
                        {"source": "website_domain", "value": lead_domain},
                    ],
                    evidence_ids=website_report.evidence_ids[:2],
                    confidence=0.9,
                    severity="HIGH",
                    description=f"Email domain '{email_info['email_domain']}' does not match company website domain '{lead_domain}'.",
                )
            )

    # 3. Website domain vs Discovered/Final redirect domain
    if website_report.supplied_url and website_report.final_url:
        sup_dom = extract_domain(website_report.supplied_url)
        fin_dom = extract_domain(website_report.final_url)
        if sup_dom and fin_dom and sup_dom != fin_dom:
            conflicts.append(
                ConflictDraft(
                    field="website_domain",
                    values=[
                        {"source": "supplied_url", "value": sup_dom},
                        {"source": "final_redirect_url", "value": fin_dom},
                    ],
                    evidence_ids=website_report.evidence_ids[:2],
                    confidence=0.88,
                    severity="MEDIUM",
                    description=f"Supplied domain '{sup_dom}' redirects to a different domain '{fin_dom}'.",
                )
            )

    # 4. Country comparison (Lead vs Registry)
    if legal_report.match_found and legal_report.registered_address:
        addr_upper = legal_report.registered_address.upper()
        lead_iso = normalize_country(lead_country)
        named = countries_named_in(addr_upper)
        # City names and a trailing ISO code can only confirm the lead country. They never raise a
        # conflict, because codes such as "DE" or "IN" are also US states.
        city_aliases = {
            "GB": ["LONDON"],
            "IN": ["BENGALURU", "MUMBAI", "DELHI", "NOIDA", "HYDERABAD", "CHENNAI"],
        }
        confirms_lead = lead_iso is not None and (
            lead_iso in named
            or addr_upper.rstrip(" .").endswith(f", {lead_iso}")
            or any(city in addr_upper for city in city_aliases.get(lead_iso, []))
        )
        if len(addr_upper) > 8 and lead_iso and named and not confirms_lead:
            conflicts.append(
                ConflictDraft(
                    field="country",
                    values=[
                        {"source": "lead_input", "value": lead_country},
                        {"source": f"registry:{legal_report.registry_used}", "value": legal_report.registered_address},
                    ],
                    evidence_ids=legal_report.evidence_ids[:2],
                    confidence=0.75,
                    severity="MEDIUM",
                    description=f"Lead country '{lead_country}' may conflict with registered address '{legal_report.registered_address}'.",
                )
            )

    # 5. Social profiles not linking to official domain
    if reputation_report.inconsistent_profiles:
        conflicts.append(
            ConflictDraft(
                field="social_profiles",
                values=[{"source": "reputation_agent", "value": p} for p in reputation_report.inconsistent_profiles[:3]],
                evidence_ids=reputation_report.evidence_ids[:3],
                confidence=0.7,
                severity="LOW",
                description="One or more discovered social profiles do not verify back to the official company domain.",
            )
        )

    # 6. Industry / Business activity consistency
    if lead_industry and business_report and business_report.matches_stated_identity is False and business_report.evidence_ids:
        conflicts.append(
            ConflictDraft(
                field="business_activity",
                values=[
                    {"source": "lead_industry", "value": lead_industry},
                    {"source": "observed_activity", "value": business_report.industry},
                ],
                evidence_ids=business_report.evidence_ids[:2],
                confidence=0.72,
                    severity="LOW",
                    description=f"Possible industry discrepancy between '{lead_industry}' and '{business_report.industry}'. Manual verification is required.",
            )
        )

    return conflicts
