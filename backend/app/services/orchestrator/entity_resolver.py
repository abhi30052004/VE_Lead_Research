from __future__ import annotations

import re
import uuid
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import SSRFError, validate_url_ssrf
from app.db.models import EntityCandidateRecord
from app.schemas.research import CanonicalEntity, EntityCandidate, EntityResolutionResult, WebsiteValidation
from app.services.agents.a1_website import _is_official_candidate
from app.services.agents.base import create_evidence, registry_excerpt
from app.services.pipeline.identity import (
    any_name_matches,
    normalize_cik,
    normalize_country,
    normalize_lei,
    text_mentions_name,
)
from app.services.pipeline.normalization import (
    analyze_email_domain,
    fuzzy_name_similarity,
    normalize_company_name,
    normalize_domain_psl,
    normalize_website_url,
)
from app.services.providers.crawl import CrawledPage, fetch_page
from app.services.providers.registry import _normalize_country_iso2, lookup_company_registry
from app.services.providers.search import SearchUnavailable, search_web_public
from app.services.providers.knowledge import discover_company, wikipedia_description

logger = get_logger(__name__)

_NON_OFFICIAL_HOSTS = {
    "linkedin.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "youtube.com",
    "wikipedia.org",
    "crunchbase.com",
    "bloomberg.com",
    "glassdoor.com",
    "yelp.com",
    "bbb.org",
    "trustpilot.com",
}

_SUBSIDIARY_RE = re.compile(r"\b(?:subsidiary\s+of|a\s+[\w\s.&-]{2,40}\s+company|division\s+of|wholly\s+owned\s+by)\b", re.IGNORECASE)
_PARENT_RE = re.compile(r"\b(?:parent\s+company|holding\s+company|holdings|group\s+plc|group\s+inc)\b", re.IGNORECASE)
_TRADING_AS_RE = re.compile(r"\b(?:trading\s+as|t/a|d/?b/?a|doing\s+business\s+as)\s+([A-Za-z0-9\s.&'\-]{2,60})", re.IGNORECASE)


def _is_official_search_host(url: str) -> bool:
    psl = normalize_domain_psl(url)
    reg = psl.get("registered_domain") or ""
    host = psl.get("host") or ""
    if not psl["valid"] or not host:
        return False
    return not any(reg == d or host == d or host.endswith(f".{d}") for d in _NON_OFFICIAL_HOSTS)


def detect_relationship_type(
    *,
    lead_name: str,
    candidate_name: str,
    text_blob: str = "",
    lead_country: str = "",
    candidate_country: str | None = None,
    domain_matches_lead: bool = False,
) -> str:
    """Detect primary, parent, subsidiary, trading-name, or unrelated-similar entity relationship."""
    blob = f"{candidate_name} {text_blob}".strip()
    lead_norm = normalize_company_name(lead_name)
    cand_norm = normalize_company_name(candidate_name)

    if _TRADING_AS_RE.search(blob) and lead_norm and cand_norm and lead_norm != cand_norm:
        return "TRADING_NAME"
    if _SUBSIDIARY_RE.search(blob):
        return "SUBSIDIARY"
    if _PARENT_RE.search(blob) and lead_norm and cand_norm and lead_norm != cand_norm and lead_norm in cand_norm:
        return "PARENT"

    lead_iso = _normalize_country_iso2(lead_country)
    cand_iso = _normalize_country_iso2(candidate_country or "")
    if (
        lead_iso
        and lead_iso not in ("WORLDWIDE", "GLOBAL", "UNKNOWN")
        and cand_iso
        and len(cand_iso) == 2
        and cand_iso != lead_iso
        and not domain_matches_lead
    ):
        return "UNRELATED_SIMILAR"

    if domain_matches_lead or (lead_norm and cand_norm and (lead_norm == cand_norm or lead_norm in cand_norm or cand_norm in lead_norm)):
        return "PRIMARY"
    return "CANDIDATE"


def _score_candidate(
    cand: EntityCandidate,
    *,
    lead_name: str,
    lead_reg_domain: str | None,
    email_reg_domain: str | None,
    lead_country: str,
    lead_industry: str | None,
) -> EntityCandidate:
    """
    Deterministically score an EntityCandidate using evidence-weighted matching.
    RapidFuzz similarity is supporting evidence only (capped at 0.12) and never resolves alone.
    """
    sim = fuzzy_name_similarity(lead_name, cand.name)
    cand.fuzzy_similarity = sim

    score = 0.0
    reasons: list[str] = []
    conflicts: list[str] = list(cand.conflict_reasons)
    signal_count = 0

    # 1. Domain alignment with supplied website or corporate email
    if cand.registered_domain:
        if email_reg_domain and cand.registered_domain == email_reg_domain:
            score += 0.35
            signal_count += 1
            reasons.append(f"Registered domain '{cand.registered_domain}' matches corporate email domain")
        elif email_reg_domain and cand.registered_domain != email_reg_domain:
            score -= 0.15
            conflicts.append(f"Candidate domain '{cand.registered_domain}' differs from corporate email domain '{email_reg_domain}'")
        if lead_reg_domain and cand.registered_domain == lead_reg_domain:
            score += 0.30
            signal_count += 1
            reasons.append(f"Registered domain '{cand.registered_domain}' matches supplied website")
        elif lead_reg_domain and cand.registered_domain != lead_reg_domain:
            score -= 0.15
            conflicts.append(f"Candidate domain '{cand.registered_domain}' differs from supplied '{lead_reg_domain}'")

        # Domain stem vs normalized company name (light deterministic cue)
        lead_stem_tokens = [t for t in normalize_company_name(lead_name).split() if len(t) >= 3]
        dom_stem = cand.registered_domain.split(".")[0]
        if any(tok in dom_stem for tok in lead_stem_tokens):
            score += 0.12
            signal_count += 1
            reasons.append("Domain stem matches normalized company name")

    # 2. Official website signals extracted
    if cand.source == "official_website" and cand.evidence_ids:
        score += 0.18
        signal_count += 1
        reasons.append("Extracted identity signals from reachable public website")

    if cand.source == "official_website" and cand.metadata.get("wikidata"):
        score += 0.25
        signal_count += 1
        reasons.append("Website content corroborates matched Wikidata P856 reference")

    # 3. Registry & registration number corroboration
    if cand.registration_number:
        score += 0.30
        signal_count += 1
        reasons.append(f"Matched registry record #{cand.registration_number}")

    # 4. Country / jurisdiction match or conflict
    lead_iso = _normalize_country_iso2(lead_country)
    cand_iso = _normalize_country_iso2(cand.country or "")
    if lead_iso and lead_iso not in ("WORLDWIDE", "GLOBAL", "UNKNOWN") and cand_iso and len(cand_iso) == 2:
        if cand_iso == lead_iso:
            score += 0.12
            reasons.append(f"Jurisdiction matches ({cand_iso})")
        else:
            score -= 0.25
            conflicts.append(f"Jurisdiction mismatch: expected '{lead_iso}', candidate has '{cand_iso}'")

    # 5. Industry signal alignment
    if lead_industry and cand.industry and fuzzy_name_similarity(lead_industry, cand.industry) >= 0.6:
        score += 0.08
        reasons.append("Industry aligns with lead input")

    # 6. Supporting RapidFuzz similarity (strictly supporting, max +0.12; NEVER resolves alone)
    if sim >= 0.85:
        score += 0.12
        reasons.append(f"RapidFuzz supporting name similarity ({sim:.2f})")
    elif sim >= 0.65:
        score += 0.06
        reasons.append(f"Moderate RapidFuzz similarity ({sim:.2f})")
    elif sim < 0.45 and cand.name:
        score -= 0.10
        conflicts.append(f"Low name similarity ({sim:.2f})")

    # Rule #7: Require >= 2 independent corroborating signals; fuzzy or single uncorroborated cue cannot resolve
    if signal_count < 2:
        score = min(score, 0.45)

    cand.evidence_score = round(max(0.0, min(1.0, score)), 3)
    cand.match_reasons = list(dict.fromkeys(reasons))
    cand.conflict_reasons = list(dict.fromkeys(conflicts))
    return cand


_COPYRIGHT_RE = re.compile(r"(?:©|\(c\)|copyright)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?)?\s*([A-Za-z0-9&.,' \-]{2,80})", re.IGNORECASE)
_LEAD_ONLY_SIGNALS = {"lead_asserted"}
_DISCOVERY_SOURCES = {"wikidata", "search"}


def _registry_scheme(registry_name: str) -> str:
    low = (registry_name or "").lower()
    if "sec" in low:
        return "SEC_CIK"
    if "gleif" in low:
        return "LEI"
    return (registry_name or "REGISTRY").upper()


_GENERIC_TLDS = {"com", "org", "net", "io", "co", "ai", "biz", "info", "app", "tech", "global", "group", "inc"}


def _tld_alignment(domain: str, jurisdiction: str | None) -> float:
    """Prefer generic or same-jurisdiction domains over other countries' ccTLDs (e.g. a GB lead and tesco.cz)."""
    psl = normalize_domain_psl(domain)
    tld = (psl.get("suffix") or "").split(".")[-1].lower()
    if not tld:
        return 0.0
    if jurisdiction:
        expected = "uk" if jurisdiction == "GB" else jurisdiction.lower()
        if tld == expected:
            return 0.6
    if tld in _GENERIC_TLDS:
        return 0.4
    return -1.0 if jurisdiction else -0.2


def _rank_website_candidate(info: dict, lead_stem_tokens: list[str], jurisdiction: str | None = None) -> float:
    sources: set[str] = info["sources"]
    rank = 0.0
    if "wikidata" in sources:
        rank += 3.0
    if "lead_input" in sources:
        rank += 2.0
    if "email_domain" in sources:
        rank += 2.0
    if "search" in sources:
        rank += 1.0 + max(0, 4 - (info.get("search_rank") or 0)) * 0.1
    rank += max(0, len(sources) - 1) * 1.0  # independent pointers converging on one domain
    if info.get("wikidata_order") is not None:
        rank -= min(info["wikidata_order"], 10) * 0.05  # keep the knowledge base's own listing order
    stem = (info["registered_domain"] or "").split(".")[0].replace("-", "")
    if lead_stem_tokens and (stem.startswith(lead_stem_tokens[0]) or stem == "".join(lead_stem_tokens)):
        rank += 0.5
    rank += _tld_alignment(info["registered_domain"] or "", jurisdiction)
    return round(rank, 3)


def _ownership_signals(
    page: CrawledPage,
    *,
    domain: str,
    sources: set[str],
    names: list[str],
    wikidata_domains: set[str],
    wikipedia_domains: set[str],
    registry_ids: list[str],
    lead_domains: set[str],
) -> list[str]:
    """Positive ownership evidence for a domain. Name presence alone is never ownership evidence."""
    signals: list[str] = []
    if domain in wikidata_domains:
        signals.append("wikidata_p856")
    if domain in wikipedia_domains:
        signals.append("wikipedia_reference")
    org = page.json_ld_org or {}
    org_url_domain = normalize_domain_psl(org.get("url") or "").get("registered_domain") if org.get("url") else None
    if any_name_matches(org.get("name") or "", names) or any_name_matches(org.get("legalName") or "", names):
        if org_url_domain in (None, domain):
            signals.append("jsonld_organization")
    text = page.text[:40000]
    for match in _COPYRIGHT_RE.finditer(text):
        if any(text_mentions_name(match.group(1), n) for n in names):
            signals.append("copyright_notice")
            break
    compact = re.sub(r"\s+", "", text)
    if any(rid and len(rid) >= 5 and rid in compact for rid in registry_ids):
        signals.append("registry_identifier_on_site")
    if domain in lead_domains:
        signals.append("lead_asserted")
        if sources & _DISCOVERY_SOURCES:
            signals.append("lead_domain_converges")
    return list(dict.fromkeys(signals))


def resolve_company_entity(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    website: str | None = None,
    business_email: str = "",
    country: str = "WORLDWIDE",
    industry: str | None = None,
    allow_external_discovery: bool = True,
) -> EntityResolutionResult:
    """
    Resolve one canonical company entity.

    Order: lead inputs -> registry (authoritative identifiers) -> Wikidata discovery (country/identifier aware)
    -> ranked website candidates validated for positive ownership evidence -> evidence-supported consolidation.
    RESOLVED requires at least two independent corroborating source families and no material contradiction.
    Ambiguous, subsidiary/parent and same-name foreign entities are never merged.
    """
    settings = get_settings()
    norm_name = normalize_company_name(company_name)
    lead_iso = normalize_country(country)
    limitations: list[str] = []
    evidence_ids: list[str] = []
    candidates_by_key: dict[str, EntityCandidate] = {}

    # 1. Normalize supplied website and email domains via PSL
    norm_site_url = normalize_website_url(website)
    site_psl = normalize_domain_psl(norm_site_url) if norm_site_url else {"valid": False}
    if norm_site_url and not site_psl["valid"]:
        limitations.append(f"Supplied website URL '{website}' failed public-suffix/URL validation and was not trusted.")
        norm_site_url = None
    elif norm_site_url:
        try:
            validate_url_ssrf(norm_site_url, resolve_dns=False)
        except SSRFError as exc:
            limitations.append(f"Supplied website rejected by SSRF guard ({exc}).")
            norm_site_url = None
            site_psl = {"valid": False}

    lead_reg_domain: str | None = site_psl.get("registered_domain") if site_psl.get("valid") else None
    email_info = analyze_email_domain(business_email, lead_reg_domain)
    email_psl = normalize_domain_psl(email_info["email_domain"]) if (email_info["email_domain"] and not email_info["is_free_mail"]) else {"valid": False}
    email_reg_domain: str | None = email_psl.get("registered_domain") if email_psl.get("valid") else None
    lead_domains = {d for d in (lead_reg_domain, email_reg_domain) if d}

    # Website candidates keyed by registered domain: {url, registered_domain, sources, search_rank}
    site_candidates: dict[str, dict] = {}

    def _add_site(url: str | None, source: str, *, search_rank: int | None = None) -> None:
        if not url:
            return
        reg = normalize_domain_psl(url).get("registered_domain")
        if not reg or not _is_official_search_host(url):
            return
        info = site_candidates.setdefault(reg, {"url": url, "registered_domain": reg, "sources": set(), "search_rank": None})
        if source == "wikidata" and info.get("wikidata_order") is None:
            info["wikidata_order"] = sum(1 for i in site_candidates.values() if i.get("wikidata_order") is not None)
        info["sources"].add(source)
        if source == "lead_input":
            info["url"] = url  # prefer the exact URL the lead supplied
        if search_rank is not None and info["search_rank"] is None:
            info["search_rank"] = search_rank

    if lead_reg_domain:
        candidates_by_key[f"domain:{lead_reg_domain}"] = EntityCandidate(
            candidate_id=f"cand-seed-{lead_reg_domain}",
            name=company_name.strip(),
            normalized_name=norm_name,
            domain=site_psl.get("host") or lead_reg_domain,
            registered_domain=lead_reg_domain,
            website_url=norm_site_url,
            country=country.strip().upper() if country else None,
            industry=industry,
            relationship_type="PRIMARY",
            source="lead_input",
        )
        _add_site(norm_site_url, "lead_input")
    if email_reg_domain and email_reg_domain != lead_reg_domain:
        candidates_by_key[f"domain:{email_reg_domain}"] = EntityCandidate(
            candidate_id=f"cand-email-{email_reg_domain}",
            name=company_name.strip(),
            normalized_name=norm_name,
            domain=email_reg_domain,
            registered_domain=email_reg_domain,
            website_url=f"https://{email_reg_domain}",
            country=country.strip().upper() if country else None,
            industry=industry,
            relationship_type="CANDIDATE",
            source="email_domain",
        )
    if email_reg_domain:
        _add_site(f"https://{email_reg_domain}", "email_domain")

    # 2. Registry identity first: authoritative identifiers help disambiguate knowledge-base candidates.
    reg_res = None
    reg_cand: EntityCandidate | None = None
    if allow_external_discovery:
        try:
            reg_res = lookup_company_registry(db, company_name=company_name, country=country, job_id=job_id)
            if reg_res.lookup_outcome == "AMBIGUOUS_MATCH":
                limitations.append(f"Registry {reg_res.registry_name} returned several similarly named records; none selected.")
            if reg_res.match_found and reg_res.legal_name:
                ev_id_list: list[str] = []
                if reg_res.source_url:
                    ev = create_evidence(
                        db,
                        company_id=company_id,
                        job_id=job_id,
                        agent="ENTITY_RESOLVER",
                        title=f"Registry identity signal ({reg_res.registry_name})",
                        summary=reg_res.match_reasoning or f"Registry match {reg_res.legal_name}",
                        url=reg_res.source_url,
                        source_type=f"registry_{reg_res.registry_name}",
                        source_entity=reg_res.legal_name,
                        target_entity=company_name,
                        provider=reg_res.registry_name,
                        excerpt=registry_excerpt(reg_res),
                        verification_status="VERIFIED",
                        confidence=reg_res.match_confidence or 0.8,
                        related_score_factor="entity_resolution",
                        is_primary_source=True,
                    )
                    evidence_ids.append(str(ev.id))
                    ev_id_list.append(str(ev.id))
                rel = detect_relationship_type(
                    lead_name=company_name,
                    candidate_name=reg_res.legal_name,
                    text_blob=reg_res.match_reasoning,
                    lead_country=country,
                    candidate_country=reg_res.country,
                    domain_matches_lead=False,
                )
                # Registry records carry no domain: attaching the lead's unvalidated domain would be a silent merge.
                reg_cand = EntityCandidate(
                    candidate_id=f"cand-reg-{reg_res.registry_name}-{reg_res.registration_number or '1'}",
                    name=reg_res.legal_name,
                    normalized_name=normalize_company_name(reg_res.legal_name),
                    country=reg_res.country,
                    registration_number=reg_res.registration_number,
                    address=reg_res.registered_address,
                    relationship_type=rel,
                    source=f"registry_{reg_res.registry_name}",
                    evidence_ids=ev_id_list,
                    metadata={"scheme": _registry_scheme(reg_res.registry_name), "lei": reg_res.lei},
                )
                candidates_by_key[f"registry:{reg_res.registry_name}:{reg_res.registration_number or reg_res.legal_name}"] = reg_cand
        except Exception as exc:
            logger.debug("Entity registry signal skipped/failed: %s", exc)
            limitations.append(f"Registry identity lookup unavailable ({type(exc).__name__}).")

    known_ids: dict[str, str] = {}
    if reg_cand is not None and reg_cand.relationship_type not in ("UNRELATED_SIMILAR", "PARENT", "SUBSIDIARY") and reg_res is not None:
        if reg_res.lei:
            known_ids["lei"] = reg_res.lei
        if _registry_scheme(reg_res.registry_name) == "SEC_CIK" and reg_res.registration_number:
            known_ids["cik"] = reg_res.registration_number
        if _registry_scheme(reg_res.registry_name) == "LEI" and reg_res.registration_number and not known_ids.get("lei"):
            known_ids["lei"] = reg_res.registration_number

    # 3. Wikidata discovery (supporting evidence only), country- and identifier-aware.
    knowledge = None
    wikidata_withheld = False
    wikipedia_domains: set[str] = set()
    knowledge_ev_ids: list[str] = []
    if allow_external_discovery:
        try:
            discovery = discover_company(db, company_name, website=norm_site_url, country=country,
                                         identifiers=known_ids, job_id=job_id)
            knowledge = discovery["selected"]
            wikidata_withheld = knowledge is None and any(c.get("eligible") for c in discovery["candidates"])
            for item in discovery["candidates"]:
                db.add(EntityCandidateRecord(
                    company_id=company_id, job_id=job_id, candidate_name=item["name"][:255],
                    normalized_name=normalize_company_name(item["name"])[:255], source="wikidata",
                    relationship_type="CANDIDATE", fuzzy_similarity=0.0, evidence_score=0.0,
                    is_selected=bool(knowledge and item["qid"] == knowledge["qid"]),
                    resolution_status="DISCOVERY", details=item))
            if knowledge:
                ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="ENTITY_RESOLVER",
                    title=f"Wikidata identity: {knowledge['name']}", summary=knowledge["description"],
                    url=knowledge["source_url"], source_type="wikidata", excerpt=str(knowledge)[:1200],
                    verification_status="PARTIALLY_VERIFIED", confidence=0.65)
                evidence_ids.append(str(ev.id))
                knowledge_ev_ids.append(str(ev.id))
                for site in knowledge["websites"]:
                    _add_site(site, "wikidata")
                primary_site = knowledge["websites"][0]
                domain = normalize_domain_psl(primary_site).get("registered_domain")
                candidates_by_key[f"wikidata:{knowledge['qid']}"] = EntityCandidate(
                    candidate_id=f"cand-{knowledge['qid']}", name=knowledge["name"],
                    normalized_name=normalize_company_name(knowledge["name"]), domain=domain,
                    registered_domain=domain, website_url=primary_site, source="wikidata",
                    country=(knowledge["country_iso"][0] if len(knowledge.get("country_iso") or []) == 1 else None),
                    evidence_ids=[str(ev.id)], metadata={**knowledge, "domain_validated": False})
                article = wikipedia_description(db, knowledge, job_id=job_id)
                if article and article["excerpt"]:
                    wiki_ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="ENTITY_RESOLVER",
                        title=f"Wikipedia company description: {knowledge['name']}", summary=article["excerpt"][:1000],
                        url=article["url"], source_type="wikipedia", excerpt=article["excerpt"],
                        verification_status="PARTIALLY_VERIFIED", confidence=0.6)
                    evidence_ids.append(str(wiki_ev.id))
                    knowledge_ev_ids.append(str(wiki_ev.id))
                    knowledge["supporting_references"] = article["references"]
                    wikipedia_domains = {normalize_domain_psl(r).get("registered_domain") for r in article["references"]} - {None}
            elif wikidata_withheld:
                limitations.append("Several Wikidata entities match this name; knowledge-base selection withheld.")
        except Exception as exc:
            limitations.append(f"Structured company discovery unavailable ({type(exc).__name__}).")

    # 4. Permitted public search for website candidates when nothing else points to a website
    if allow_external_discovery and not norm_site_url and not knowledge:
        c_hint = "" if (country or "").strip().upper() in ("WORLDWIDE", "GLOBAL", "UNKNOWN", "") else f" {country.strip()}"
        try:
            hits = search_web_public(db, f'"{company_name}"{c_hint} official website', job_id=job_id, max_results=5)
            # Same size as A1's discovery search so A1 reuses the cached answer instead of paying again.
            for idx, hit in enumerate(hits[:4]):
                if not _is_official_search_host(hit.url):
                    continue
                hpsl = normalize_domain_psl(hit.url)
                reg = hpsl.get("registered_domain")
                if not reg or not _is_official_candidate(hit.url):
                    continue
                ev = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="ENTITY_RESOLVER",
                    title=f"Entity website candidate: {hit.title or reg}",
                    summary=f"Public search candidate URL {hit.url} for '{company_name}'.",
                    url=hit.url,
                    source_type=f"search_{hit.provider}",
                    excerpt=hit.snippet,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.65,
                    related_score_factor="entity_resolution",
                    is_primary_source=False,
                )
                evidence_ids.append(str(ev.id))
                _add_site(hit.url, "search", search_rank=idx)
                rel = detect_relationship_type(
                    lead_name=company_name,
                    candidate_name=hit.title or company_name,
                    text_blob=hit.snippet,
                    lead_country=country,
                    domain_matches_lead=(reg == email_reg_domain),
                )
                key = f"domain:{reg}"
                if key not in candidates_by_key:
                    candidates_by_key[key] = EntityCandidate(
                        candidate_id=f"cand-search-{idx}-{reg}",
                        name=(hit.title.split("|")[0].split("-")[0].strip() if hit.title else company_name.strip())[:250],
                        normalized_name=normalize_company_name(hit.title or company_name),
                        domain=hpsl.get("host"),
                        registered_domain=reg,
                        website_url=hit.url,
                        country=country.strip().upper() if country else None,
                        relationship_type=rel,
                        source="search",
                        evidence_ids=[str(ev.id)],
                        metadata={"snippet": hit.snippet[:300]},
                    )
        except SearchUnavailable:
            limitations.append("Public search unavailable during entity website discovery.")
        except Exception as exc:
            logger.debug("Entity search discovery error: %s", exc)

    # 5. Rank website candidates, then validate within a shared budget until one shows ownership evidence.
    names_for_match = [company_name]
    if knowledge:
        names_for_match += [knowledge["name"], *knowledge.get("aliases", [])[:8], *knowledge.get("legal_names", [])]
    if reg_cand is not None and reg_cand.relationship_type not in ("UNRELATED_SIMILAR", "PARENT", "SUBSIDIARY"):
        names_for_match.append(reg_cand.name)
    names_for_match = [n for n in dict.fromkeys(names_for_match) if n]
    wikidata_domains = ({normalize_domain_psl(s).get("registered_domain") for s in knowledge["websites"]} - {None}) if knowledge else set()
    registry_ids = [re.sub(r"\s+", "", reg_cand.registration_number)] if reg_cand is not None and reg_cand.registration_number else []
    lead_stem_tokens = [t for t in norm_name.split() if len(t) >= 3]
    rank_jurisdiction = lead_iso or (knowledge["country_iso"][0] if knowledge and len(knowledge.get("country_iso") or []) == 1 else None)
    for info in site_candidates.values():
        info["rank"] = _rank_website_candidate(info, lead_stem_tokens, rank_jurisdiction)
    ranked_sites = sorted(site_candidates.values(), key=lambda i: (-i["rank"], i["registered_domain"]))

    validations: list[WebsiteValidation] = []
    accepted_validation: WebsiteValidation | None = None
    accepted_page: CrawledPage | None = None
    budget_left = settings.entity_max_website_validations
    for info in ranked_sites:
        v = WebsiteValidation(url=info["url"], registered_domain=info["registered_domain"], rank=info["rank"],
                              sources=sorted(info["sources"]))
        validations.append(v)
        if accepted_validation is not None:
            v.reason = "Not attempted: a higher-ranked candidate was validated"
            continue
        if not allow_external_discovery:
            v.reason = "External discovery disabled"
            continue
        if budget_left <= 0:
            v.reason = "Not validated: website validation budget exhausted"
            continue
        budget_left -= 1
        try:
            page = fetch_page(db, info["url"], job_id=job_id)
        except Exception as exc:
            v.reason = f"Fetch failed ({type(exc).__name__})"
            continue
        if not page or not (200 <= page.status_code < 300) or not page.text.strip():
            v.reason = "Page unreachable, non-2xx or empty"
            continue
        v.fetched = True
        final_url = page.final_url or page.url
        final_reg = normalize_domain_psl(final_url).get("registered_domain") or info["registered_domain"]
        if final_reg != info["registered_domain"] and not _is_official_search_host(final_url):
            v.reason = f"Redirected to non-official host {final_reg}"
            continue
        blob = (page.title or "") + " " + page.text[:12000]
        v.name_present = any(text_mentions_name(blob, n) for n in names_for_match) or norm_name in normalize_company_name(blob)
        site_title_name = (page.title.split("|")[0].split("-")[0].strip() if page.title else "") or company_name
        rel = detect_relationship_type(
            lead_name=company_name,
            candidate_name=site_title_name,
            text_blob=page.text[:800],
            lead_country=country,
            domain_matches_lead=bool(final_reg and final_reg in lead_domains),
        )
        if not v.name_present:
            v.reason = "Company name not present on page"
            continue
        signals = _ownership_signals(
            page, domain=final_reg, sources=info["sources"], names=names_for_match,
            wikidata_domains=wikidata_domains, wikipedia_domains=wikipedia_domains,
            registry_ids=registry_ids, lead_domains=lead_domains,
        )
        if final_reg != info["registered_domain"]:
            # Ownership signals referencing the original domain carry over to a same-name redirect target.
            signals += [s for s in _ownership_signals(
                page, domain=info["registered_domain"], sources=info["sources"], names=names_for_match,
                wikidata_domains=wikidata_domains, wikipedia_domains=wikipedia_domains,
                registry_ids=registry_ids, lead_domains=lead_domains) if s not in signals]
        v.ownership_signals = signals
        independent = [s for s in signals if s not in _LEAD_ONLY_SIGNALS]
        v.accepted = bool(independent)
        candidate_key = f"web:{final_reg}"
        if v.accepted:
            v.reason = f"Ownership evidence: {', '.join(independent)}"
            ev = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="ENTITY_RESOLVER",
                title=page.title or f"Website identity check ({final_reg})",
                summary=f"Extracted identity signals from {final_url}. Ownership evidence: {', '.join(independent)}.",
                url=final_url,
                source_type="official_website",
                excerpt=page.text[:600],
                verification_status="VERIFIED",
                confidence=0.85,
                related_score_factor="entity_resolution",
                is_primary_source=True,
            )
            evidence_ids.append(str(ev.id))
            v.evidence_id = str(ev.id)
        else:
            v.reason = "Company name present but no positive ownership evidence beyond lead assertion"
        candidates_by_key[candidate_key] = EntityCandidate(
            candidate_id=f"cand-web-{final_reg}",
            name=site_title_name[:250],
            normalized_name=normalize_company_name(site_title_name),
            domain=normalize_domain_psl(final_url).get("host"),
            registered_domain=final_reg,
            website_url=final_url,
            country=country.strip().upper() if country else None,
            address=page.addresses[0] if getattr(page, "addresses", None) else None,
            relationship_type=rel,
            source="official_website" if v.accepted else "website_unvalidated",
            evidence_ids=[v.evidence_id] if v.evidence_id else [],
            metadata={"emails": page.emails[:3], "ownership_signals": signals,
                      "wikidata": knowledge if "wikidata_p856" in signals else None},
        )
        if v.accepted:
            accepted_validation, accepted_page = v, page

    # 6. Deterministically score all candidates (ranking/persistence only; status comes from consolidation)
    scored = [
        _score_candidate(
            cand,
            lead_name=company_name,
            lead_reg_domain=lead_reg_domain,
            email_reg_domain=email_reg_domain,
            lead_country=country,
            lead_industry=industry,
        )
        for cand in candidates_by_key.values()
    ]
    scored.sort(key=lambda c: (-c.evidence_score, -c.fuzzy_similarity, c.candidate_id))
    related = [c for c in scored if c.relationship_type in ("PARENT", "SUBSIDIARY", "TRADING_NAME")]
    unrelated = [c for c in scored if c.relationship_type == "UNRELATED_SIMILAR"]

    # 7. Evidence-supported consolidation into one canonical entity
    canon, families, web_cand = _consolidate(
        company_name=company_name,
        lead_iso=lead_iso,
        knowledge=knowledge,
        knowledge_ev_ids=knowledge_ev_ids,
        accepted_validation=accepted_validation,
        accepted_page=accepted_page,
        web_cand=candidates_by_key.get(f"web:{accepted_validation.registered_domain}") if accepted_validation else None,
        reg_res=reg_res,
        reg_cand=reg_cand,
        wikidata_domains=wikidata_domains,
    )

    competing_lead_domains = bool(lead_reg_domain and email_reg_domain and lead_reg_domain != email_reg_domain)
    top = scored[0] if scored else None
    status = "UNRESOLVED"
    if canon.contradictions:
        status = "AMBIGUOUS"
        reasoning = "Material identity contradictions; sources kept separate: " + "; ".join(canon.contradictions)
    elif len(families) >= 2:
        status = "RESOLVED"
        reasoning = (f"Resolved '{canon.legal_name or canon.display_name}' from independent corroboration: "
                     f"{', '.join(families)}.")
        if competing_lead_domains:
            canon.merge_notes.append("Lead website and corporate email domains differ; official domain chosen by ownership evidence.")
    elif unrelated:
        status = "AMBIGUOUS"
        reasoning = "Candidate entities with similar names exist in different countries without conclusive primary disambiguation."
    elif competing_lead_domains:
        status = "AMBIGUOUS"
        reasoning = (f"Supplied website domain '{lead_reg_domain}' and corporate email domain '{email_reg_domain}' differ "
                     "and neither is validated by ownership evidence; candidates kept unmerged.")
    elif wikidata_withheld or (reg_res is not None and reg_res.lookup_outcome == "AMBIGUOUS_MATCH"):
        status = "AMBIGUOUS"
        reasoning = "Multiple same-name entities matched in public sources; selection withheld."
    else:
        reasoning = (
            "Insufficient independent corroboration to uniquely resolve company identity "
            f"(corroborating sources: {', '.join(families) or 'none'}); "
            "partial research permitted, automatic low-risk approval prohibited."
        )
    canon.resolution_status = status  # type: ignore[assignment]

    resolved_entity: EntityCandidate | None = None
    if status == "RESOLVED":
        base = web_cand or candidates_by_key.get(f"wikidata:{knowledge['qid']}" if knowledge else "") or reg_cand
        if base is not None:
            resolved_entity = base.model_copy(update={
                "name": canon.legal_name or canon.display_name,
                "registered_domain": canon.official_domain,
                "domain": canon.official_domain if canon.official_domain else base.domain,
                "website_url": canon.official_website,
                "country": canon.jurisdiction or base.country,
                "registration_number": canon.registration_identifier or base.registration_number,
                "address": canon.registered_address or base.address,
                "relationship_type": "PRIMARY",
                "evidence_ids": list(dict.fromkeys([*base.evidence_ids, *canon.supporting_evidence_ids])),
            })
        confidence = min(0.95, 0.6 + 0.15 * (len(families) - 1))
    else:
        confidence = min(top.evidence_score if top else 0.0, 0.5)

    # 8. Persist candidates and rejected website validations in Neon
    selected_ids = {resolved_entity.candidate_id} if resolved_entity else set()
    for cand in scored:
        db.add(
            EntityCandidateRecord(
                company_id=company_id,
                job_id=job_id,
                candidate_name=cand.name[:255],
                normalized_name=cand.normalized_name[:255],
                domain=cand.domain[:255] if cand.domain else None,
                registered_domain=cand.registered_domain[:255] if cand.registered_domain else None,
                country=cand.country[:64] if cand.country else None,
                registration_number=cand.registration_number[:128] if cand.registration_number else None,
                relationship_type=cand.relationship_type,
                source=cand.source[:64],
                fuzzy_similarity=cand.fuzzy_similarity,
                evidence_score=cand.evidence_score,
                is_selected=cand.candidate_id in selected_ids,
                resolution_status=status,
                details={
                    "website_url": cand.website_url,
                    "address": cand.address,
                    "industry": cand.industry,
                    "match_reasons": cand.match_reasons,
                    "conflict_reasons": cand.conflict_reasons,
                    "evidence_ids": cand.evidence_ids,
                    "metadata": cand.metadata,
                },
            )
        )
    for v in validations:
        if v.accepted:
            continue
        db.add(EntityCandidateRecord(
            company_id=company_id, job_id=job_id, candidate_name=(v.registered_domain or v.url)[:255],
            normalized_name=(v.registered_domain or "")[:255], domain=v.registered_domain, registered_domain=v.registered_domain,
            relationship_type="CANDIDATE", source="website_validation", fuzzy_similarity=0.0, evidence_score=0.0,
            is_selected=False, resolution_status="REJECTED", details=v.model_dump(mode="json")))
    db.flush()

    return EntityResolutionResult(
        status=status,  # type: ignore[arg-type]
        canonical_entity=canon,
        website_validations=validations,
        resolved_entity=resolved_entity,
        candidates=scored,
        related_entities=related,
        unrelated_similar_entities=unrelated,
        confidence=round(confidence, 3),
        reasoning=reasoning,
        allow_auto_low_risk=(status == "RESOLVED"),
        limitations=limitations,
        evidence_ids=evidence_ids,
    )


def _consolidate(
    *,
    company_name: str,
    lead_iso: str | None,
    knowledge: dict | None,
    knowledge_ev_ids: list[str],
    accepted_validation: WebsiteValidation | None,
    accepted_page: CrawledPage | None,
    web_cand: EntityCandidate | None,
    reg_res,
    reg_cand: EntityCandidate | None,
    wikidata_domains: set[str],
) -> tuple[CanonicalEntity, list[str], EntityCandidate | None]:
    """Merge knowledge-base, validated website and registry identity only where identity is corroborated.

    Identifiers are compared only within the same scheme (LEI vs LEI, CIK vs CIK); different schemes never
    conflict. Parent, subsidiary and foreign same-name records are never merged.
    """
    canon = CanonicalEntity(display_name=company_name.strip())
    families: list[str] = []
    known_names: list[str] = [company_name]

    if knowledge:
        families.append("KNOWLEDGE_BASE")
        canon.wikidata_qid = knowledge["qid"]
        canon.identifiers["WIKIDATA_QID"] = knowledge["qid"]
        canon.display_name = knowledge["name"] or canon.display_name
        canon.trading_names = list(dict.fromkeys([n for n in [knowledge["name"], *knowledge.get("aliases", [])[:6]] if n]))
        if knowledge.get("legal_names"):
            canon.legal_name = knowledge["legal_names"][0]
        lei = next((normalize_lei(v) for v in knowledge.get("lei", []) if normalize_lei(v)), None)
        cik = next((normalize_cik(v) for v in knowledge.get("cik", []) if normalize_cik(v)), None)
        if lei:
            canon.lei = canon.identifiers["LEI"] = lei
        if cik:
            canon.sec_cik = canon.identifiers["SEC_CIK"] = cik
        isos = knowledge.get("country_iso") or []
        if len(isos) == 1:
            canon.jurisdiction = isos[0]
        canon.supporting_evidence_ids.extend(knowledge_ev_ids)
        canon.corroborating_sources.append(f"wikidata:{knowledge['qid']}")
        known_names += [knowledge["name"], *knowledge.get("aliases", []), *knowledge.get("legal_names", [])]

    merged_web: EntityCandidate | None = None
    if accepted_validation is not None:
        domain = accepted_validation.registered_domain
        rel = web_cand.relationship_type if web_cand else "PRIMARY"
        site_name = web_cand.name if web_cand else company_name
        if knowledge and wikidata_domains and domain not in wikidata_domains:
            canon.contradictions.append(
                f"Validated website domain '{domain}' differs from Wikidata official website ({', '.join(sorted(wikidata_domains))})")
        elif rel in ("UNRELATED_SIMILAR", "PARENT") or (rel == "SUBSIDIARY" and not any_name_matches(site_name, known_names)):
            canon.merge_notes.append(f"Website '{domain}' describes a related ({rel.lower()}) entity; not merged.")
        else:
            families.append("OFFICIAL_WEBSITE")
            canon.official_domain = domain
            canon.official_website = accepted_page.final_url or accepted_page.url if accepted_page else accepted_validation.url
            canon.official_domain_validated = True
            if accepted_validation.evidence_id:
                canon.supporting_evidence_ids.append(accepted_validation.evidence_id)
            canon.corroborating_sources.append(f"website:{domain} ({', '.join(s for s in accepted_validation.ownership_signals if s != 'lead_asserted')})")
            merged_web = web_cand
    elif knowledge:
        canon.merge_notes.append("Wikidata official website was not validated by an ownership check; not used as the official domain.")

    if reg_res is not None and reg_cand is not None:
        rel = reg_cand.relationship_type
        scheme = _registry_scheme(reg_res.registry_name)
        reg_id = reg_res.registration_number
        reg_lei = normalize_lei(reg_res.lei) or (normalize_lei(reg_id) if scheme == "LEI" else None)
        reg_cik = normalize_cik(reg_id) if scheme == "SEC_CIK" else None
        reg_iso = normalize_country(reg_res.country)
        id_matches: list[str] = []
        id_conflicts: list[str] = []
        if canon.lei and reg_lei:
            (id_matches if canon.lei == reg_lei else id_conflicts).append(
                f"LEI {'matches' if canon.lei == reg_lei else 'differs'} (knowledge base {canon.lei} vs registry {reg_lei})")
        if canon.sec_cik and reg_cik:
            (id_matches if canon.sec_cik == reg_cik else id_conflicts).append(
                f"SEC CIK {'matches' if canon.sec_cik == reg_cik else 'differs'} (knowledge base {canon.sec_cik} vs registry {reg_cik})")
        name_ok = any_name_matches(reg_res.legal_name, known_names)
        site_text = (accepted_page.title + " " + accepted_page.text[:40000]) if (accepted_page and merged_web is not None) else ""
        site_ok = bool(site_text) and (text_mentions_name(site_text, reg_res.legal_name)
                                       or bool(reg_id and len(reg_id) >= 5 and reg_id.replace(" ", "") in re.sub(r"\s+", "", site_text)))
        jurisdiction_ok = canon.jurisdiction is None or reg_iso is None or reg_iso == canon.jurisdiction

        if rel in ("UNRELATED_SIMILAR", "PARENT", "SUBSIDIARY"):
            canon.merge_notes.append(f"Registry record '{reg_res.legal_name}' ({reg_res.country}) is {rel.lower()}; not merged.")
        elif id_conflicts:
            canon.contradictions.extend(id_conflicts)
        elif id_matches or (name_ok and jurisdiction_ok and (site_ok or knowledge is not None or not families)):
            families.append("LEGAL_REGISTRY")
            canon.legal_name = reg_res.legal_name
            canon.registered_address = reg_res.registered_address
            canon.registration_authority = reg_res.registration_authority or reg_res.registry_name
            canon.registration_identifier = reg_id
            if reg_id:
                canon.identifiers[scheme] = reg_cik if scheme == "SEC_CIK" else (reg_lei if scheme == "LEI" else reg_id)
            if reg_lei and not canon.lei:
                canon.lei = canon.identifiers["LEI"] = reg_lei
            if reg_cik and not canon.sec_cik:
                canon.sec_cik = reg_cik
            canon.jurisdiction = canon.jurisdiction or reg_iso
            canon.supporting_evidence_ids.extend(reg_cand.evidence_ids)
            basis = id_matches or [r for r, ok in (("legal name matches", name_ok), ("named on validated website", site_ok)) if ok]
            canon.corroborating_sources.append(f"registry:{reg_res.registry_name} ({'; '.join(basis)})")
        else:
            why = []
            if not name_ok:
                why.append("legal name does not match known names")
            if not jurisdiction_ok:
                why.append(f"jurisdiction {reg_iso} differs from {canon.jurisdiction}")
            if name_ok and jurisdiction_ok:
                why.append("no identifier or website corroboration")
            canon.merge_notes.append(f"Registry record '{reg_res.legal_name}' not merged: {', '.join(why)}.")

    if canon.jurisdiction is None and lead_iso and families:
        canon.merge_notes.append(f"Jurisdiction {lead_iso} taken from lead input only (not independently confirmed).")
    if canon.legal_name and not any_name_matches(canon.legal_name, canon.trading_names):
        canon.trading_names = list(dict.fromkeys([*canon.trading_names, canon.display_name]))
    canon.supporting_evidence_ids = list(dict.fromkeys(canon.supporting_evidence_ids))
    return canon, families, merged_web
