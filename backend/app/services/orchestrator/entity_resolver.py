from __future__ import annotations

import re
import uuid
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.security import SSRFError, validate_url_ssrf
from app.db.models import EntityCandidateRecord
from app.schemas.research import EntityCandidate, EntityResolutionResult
from app.services.agents.a1_website import _is_official_candidate
from app.services.agents.base import create_evidence
from app.services.pipeline.normalization import (
    analyze_email_domain,
    fuzzy_name_similarity,
    normalize_company_name,
    normalize_domain_psl,
    normalize_website_url,
)
from app.services.providers.crawl import fetch_page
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
    Resolve canonical company entity using PSL domain normalization, RapidFuzz supporting similarity,
    website/search/registry signals, and deterministic evidence-weighted ranking.
    Never merges ambiguous companies or allows auto low-risk approval when unresolved/ambiguous.
    """
    norm_name = normalize_company_name(company_name)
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

    # Seed candidates from lead-supplied corporate domain and/or corporate email domain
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

    # Structured discovery precedes downstream investigators and preserves rejected matches.
    knowledge = None
    if allow_external_discovery:
        try:
            discovery = discover_company(db, company_name, website=norm_site_url, job_id=job_id)
            knowledge = discovery["selected"]
            for item in discovery["candidates"]:
                db.add(EntityCandidateRecord(
                    company_id=company_id, job_id=job_id, candidate_name=item["name"][:255],
                    normalized_name=normalize_company_name(item["name"])[:255], source="wikidata",
                    relationship_type="CANDIDATE", fuzzy_similarity=0.0, evidence_score=0.0,
                    is_selected=False, resolution_status="DISCOVERY", details=item))
            if knowledge:
                site = knowledge["websites"][0]
                domain = normalize_domain_psl(site).get("registered_domain")
                ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="ENTITY_RESOLVER",
                    title=f"Wikidata identity: {knowledge['name']}", summary=knowledge["description"],
                    url=knowledge["source_url"], source_type="wikidata", excerpt=str(knowledge)[:1200],
                    verification_status="PARTIALLY_VERIFIED", confidence=0.65)
                evidence_ids.append(str(ev.id))
                if domain:
                    candidates_by_key.setdefault(f"domain:{domain}", EntityCandidate(
                        candidate_id=f"cand-{knowledge['qid']}", name=knowledge["name"],
                        normalized_name=normalize_company_name(knowledge["name"]), domain=domain,
                        registered_domain=domain, website_url=site, source="wikidata",
                        evidence_ids=[str(ev.id)], metadata=knowledge))
                article = wikipedia_description(db, knowledge, job_id=job_id)
                if article and article["excerpt"]:
                    wiki_ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="ENTITY_RESOLVER",
                        title=f"Wikipedia company description: {knowledge['name']}", summary=article["excerpt"][:1000],
                        url=article["url"], source_type="wikipedia", excerpt=article["excerpt"],
                        verification_status="PARTIALLY_VERIFIED", confidence=0.6)
                    evidence_ids.append(str(wiki_ev.id))
                    knowledge["supporting_references"] = article["references"]
                    # Follow bounded official references with the same robots/SSRF guards as all crawling.
                    followed = 0
                    for reference in article["references"]:
                        if followed >= 2:
                            break
                        if normalize_domain_psl(reference).get("registered_domain") != domain:
                            continue
                        followed += 1
                        ref_page = fetch_page(db, reference, job_id=job_id)
                        if ref_page and ref_page.status_code == 200 and normalize_company_name(company_name) in normalize_company_name(ref_page.text):
                            ref_ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="ENTITY_RESOLVER",
                                title=ref_page.title or "Official supporting reference", summary=ref_page.text[:800],
                                url=ref_page.final_url, source_type="official_website", excerpt=ref_page.text[:1200],
                                verification_status="PARTIALLY_VERIFIED", confidence=0.75, is_primary_source=True)
                            evidence_ids.append(str(ref_ev.id))
        except Exception as exc:
            limitations.append(f"Structured company discovery unavailable ({type(exc).__name__}).")

    # 2. Discover candidate websites via permitted public search when website is missing
    if allow_external_discovery and not norm_site_url and not knowledge:
        c_hint = "" if (country or "").strip().upper() in ("WORLDWIDE", "GLOBAL", "UNKNOWN", "") else f" {country.strip()}"
        try:
            hits = search_web_public(db, f'"{company_name}"{c_hint} official website', job_id=job_id, max_results=4)
            for idx, hit in enumerate(hits):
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

    # 3. Extract lightweight identity signals from top website candidate (root page only, cached in Neon)
    top_site_candidate = next(iter(candidates_by_key.values()), None)
    if allow_external_discovery and top_site_candidate and top_site_candidate.website_url:
        try:
            page = fetch_page(db, top_site_candidate.website_url, job_id=job_id)
            if page and 200 <= page.status_code < 300 and page.text.strip() and normalize_company_name(company_name) in normalize_company_name(page.title + " " + page.text[:12000]):
                fpsl = normalize_domain_psl(page.final_url or page.url)
                final_reg = fpsl.get("registered_domain") or top_site_candidate.registered_domain
                ev = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="ENTITY_RESOLVER",
                    title=page.title or f"Website identity check ({final_reg})",
                    summary=f"Extracted identity signals from {page.final_url or page.url}.",
                    url=page.final_url or page.url,
                    source_type="official_website",
                    excerpt=page.text[:600],
                    verification_status="VERIFIED",
                    confidence=0.85,
                    related_score_factor="entity_resolution",
                    is_primary_source=True,
                )
                evidence_ids.append(str(ev.id))
                site_title_name = (page.title.split("|")[0].split("-")[0].strip() if page.title else "") or top_site_candidate.name
                rel = detect_relationship_type(
                    lead_name=company_name,
                    candidate_name=site_title_name,
                    text_blob=page.text[:800],
                    lead_country=country,
                    domain_matches_lead=bool(final_reg and final_reg in (lead_reg_domain, email_reg_domain)),
                )
                candidates_by_key[f"web:{final_reg}"] = EntityCandidate(
                    candidate_id=f"cand-web-{final_reg}",
                    name=site_title_name[:250],
                    normalized_name=normalize_company_name(site_title_name),
                    domain=fpsl.get("host"),
                    registered_domain=final_reg,
                    website_url=page.final_url or page.url,
                    country=country.strip().upper() if country else None,
                    address=page.addresses[0] if getattr(page, "addresses", None) else None,
                    relationship_type=rel,
                    source="official_website",
                    evidence_ids=[str(ev.id)],
                    metadata={"emails": page.emails[:3], "wikidata": knowledge if knowledge and final_reg == top_site_candidate.registered_domain else None},
                )
        except Exception as exc:
            logger.debug("Entity website fetch skipped/failed: %s", exc)

    # 4. Registry identity corroboration (cached in Neon)
    if allow_external_discovery:
        try:
            reg_res = lookup_company_registry(db, company_name=company_name, country=country, job_id=job_id)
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
                        excerpt=f"Legal name: {reg_res.legal_name} | Reg#: {reg_res.registration_number or 'N/A'} | Country: {reg_res.country}",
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
                candidates_by_key[f"registry:{reg_res.registry_name}:{reg_res.registration_number or reg_res.legal_name}"] = EntityCandidate(
                    candidate_id=f"cand-reg-{reg_res.registry_name}-{reg_res.registration_number or '1'}",
                    name=reg_res.legal_name,
                    normalized_name=normalize_company_name(reg_res.legal_name),
                    domain=(lead_reg_domain or email_reg_domain) if rel != "UNRELATED_SIMILAR" else None,
                    registered_domain=(lead_reg_domain or email_reg_domain) if rel != "UNRELATED_SIMILAR" else None,
                    country=reg_res.country,
                    registration_number=reg_res.registration_number,
                    address=reg_res.registered_address,
                    relationship_type=rel,
                    source=f"registry_{reg_res.registry_name}",
                    evidence_ids=ev_id_list,
                )
        except Exception as exc:
            logger.debug("Entity registry signal skipped/failed: %s", exc)

    # 5. Deterministically score and rank all candidates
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
    primary_pool = [c for c in scored if c.relationship_type not in ("UNRELATED_SIMILAR", "PARENT", "SUBSIDIARY")]

    # 6. Determine RESOLVED vs AMBIGUOUS vs UNRESOLVED (never merge ambiguous companies!)
    status: str = "UNRESOLVED"
    resolved_entity: EntityCandidate | None = None
    confidence = 0.0
    reasoning = ""

    # Check conflicting registration numbers or distinct competing primary domains/countries
    distinct_reg_nums = {c.registration_number for c in scored if c.registration_number}
    distinct_domains = {c.registered_domain for c in primary_pool if c.registered_domain}
    top = primary_pool[0] if primary_pool else None
    second = primary_pool[1] if len(primary_pool) > 1 else None

    if len(distinct_reg_nums) > 1:
        status = "AMBIGUOUS"
        reasoning = "Conflicting registration numbers detected across candidate records; entities kept separate."
        confidence = top.evidence_score if top else 0.3
    elif unrelated and (not top or not top.evidence_ids or top.evidence_score < 0.65):
        status = "AMBIGUOUS"
        reasoning = "Candidate entities with similar names exist in different countries without conclusive primary disambiguation."
        confidence = max((c.evidence_score for c in scored), default=0.3)
    elif len(distinct_domains) > 1 and top and second and abs(top.evidence_score - second.evidence_score) < 0.15:
        status = "AMBIGUOUS"
        reasoning = "Multiple competing domains scored closely without clear disambiguation; candidates kept unmerged."
        confidence = top.evidence_score
    elif top and top.conflict_reasons and any("mismatch" in r.lower() or "differs" in r.lower() for r in top.conflict_reasons) and top.evidence_score < 0.65:
        status = "AMBIGUOUS"
        reasoning = "; ".join(top.conflict_reasons)
        confidence = top.evidence_score
    elif top and top.evidence_score >= 0.55 and not (top.source == "lead_input" and top.evidence_score <= 0.45):
        status = "RESOLVED"
        resolved_entity = top
        confidence = top.evidence_score
        reasoning = f"Resolved canonical entity '{top.name}' via {', '.join(top.match_reasons[:3]) or top.source}."
    else:
        status = "UNRESOLVED"
        confidence = top.evidence_score if top else 0.0
        reasoning = (
            "Insufficient corroborating evidence to uniquely resolve company identity; "
            "partial research permitted, automatic low-risk approval prohibited."
        )

    # 7. Persist EntityCandidate rows in Neon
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
                is_selected=(resolved_entity is not None and cand.candidate_id == resolved_entity.candidate_id),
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
    db.flush()

    return EntityResolutionResult(
        status=status,  # type: ignore[arg-type]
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
