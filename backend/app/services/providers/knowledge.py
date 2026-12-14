"""Public MediaWiki discovery. Supporting references, never legal verification."""
from __future__ import annotations

import json
import re
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.security import validate_url_ssrf
from app.services.pipeline.identity import (
    WIKIDATA_COUNTRY_ISO2,
    any_name_matches,
    names_match,
    normalize_cik,
    normalize_country,
    normalize_lei,
)
from app.services.pipeline.normalization import normalize_domain_psl
from app.services.providers.manager import provider_manager

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
PROPERTIES = {"P856": "websites", "P452": "industry", "P17": "country", "P159": "headquarters",
              "P571": "inception", "P1278": "lei", "P5531": "cik", "P31": "instance_of",
              "P1448": "official_names"}


def public_json(db, provider, url, params=None, *, job_id=None):
    key = "v1:" + url + json.dumps(params or {}, sort_keys=True)
    cached = provider_manager.get_cached(db, provider, key)
    if cached is not None:
        return cached
    reservation = provider_manager.reserve_quota(db, provider, job_id=job_id)
    if reservation is None:
        raise RuntimeError(f"{provider} request budget unavailable")
    try:
        def fetch():
            with httpx.Client(timeout=min(10, get_settings().provider_timeout_seconds), trust_env=False) as client:
                response = client.get(url, params=params, headers={"User-Agent": "VELeadResearch/1.0 public-company-research"})
                response.raise_for_status()
                if len(response.content) > 4_000_000:
                    raise ValueError("Public knowledge response exceeded size budget")
                data = response.json()
                if "error" in data:
                    raise ValueError("MediaWiki returned an API error")
                return data
        data = provider_manager.execute_with_policy(provider, fetch, max_retries=0)
        provider_manager.finalize_reservation(db, reservation, provider=provider, operation="entity_discovery", job_id=job_id, success=True)
        provider_manager.put_cached(db, provider, key, url, data, 86400)
        return data
    except Exception as exc:
        provider_manager.finalize_reservation(db, reservation, provider=provider, operation="entity_discovery", job_id=job_id, success=False, error=type(exc).__name__)
        raise


def claim_values(entity, prop):
    values = []
    for claim in entity.get("claims", {}).get(prop, []):
        if claim.get("rank") == "deprecated":
            continue
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict):
            value = value.get("id") or value.get("time") or value.get("text")
        if value is not None:
            values.append(value)
    return values


# Humans, disambiguation pages, cities, countries, software products and brands are not companies.
_FORBIDDEN_TYPES = {"Q5", "Q4167410", "Q515", "Q6256", "Q7397", "Q431289", "Q167270"}
_BUSINESS_DESCRIPTION = re.compile(
    r"\b(company|corporation|business|enterprise|manufacturer|bank|firm|conglomerate|retailer|agency|provider|consultancy|startup)\b", re.I)
_SELECTION_MARGIN = 2.0


def discover_company(db, name, *, website=None, country=None, identifiers=None, job_id=None):
    """Wikidata discovery: candidate entities ranked by deterministic identity signals.

    Discovery evidence only, never authoritative legal verification. A candidate is eligible only with
    an exact name/alias/official-name match (legitimate formatting variations allowed), a business type,
    a safe P856 website, no supplied-domain conflict, no jurisdiction conflict and no identifier conflict.
    Fuzzy similarity is never used. Selection is withheld unless one eligible candidate clearly leads.
    """
    requested_iso = normalize_country(country)
    known_ids = identifiers or {}
    want_lei = normalize_lei(known_ids.get("lei"))
    want_cik = normalize_cik(known_ids.get("cik"))
    supplied_domain = normalize_domain_psl(website or "").get("registered_domain")

    search = public_json(db, "wikidata", WIKIDATA_API,
                         {"action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": 7, "format": "json"}, job_id=job_id)
    ids = [hit["id"] for hit in search.get("search", []) if re.fullmatch(r"Q\d+", hit.get("id", ""))]
    if not ids:
        return {"selected": None, "candidates": [], "requested_country": requested_iso}
    data = public_json(db, "wikidata", WIKIDATA_API,
                       {"action": "wbgetentities", "ids": "|".join(ids), "props": "labels|aliases|descriptions|claims|sitelinks", "languages": "en", "format": "json"}, job_id=job_id)
    candidates = []
    for qid, entity in data.get("entities", {}).items():
        label = entity.get("labels", {}).get("en", {}).get("value", "")
        aliases = [a.get("value", "") for a in entity.get("aliases", {}).get("en", [])]
        description = entity.get("descriptions", {}).get("en", {}).get("value", "")
        fields = {key: claim_values(entity, prop) for prop, key in PROPERTIES.items()}
        legal_names = [n for n in fields.get("official_names", []) if isinstance(n, str)]
        country_isos = sorted({WIKIDATA_COUNTRY_ISO2[c] for c in fields["country"] if c in WIKIDATA_COUNTRY_ISO2})

        exact_label = names_match(name, label)
        name_match = exact_label or any_name_matches(name, [*aliases, *legal_names])
        business = bool(fields["instance_of"]) and not _FORBIDDEN_TYPES.intersection(fields["instance_of"]) and bool(
            fields["industry"] or fields["lei"] or fields["cik"] or _BUSINESS_DESCRIPTION.search(description))
        safe_sites = []
        for site in fields["websites"]:
            try:
                validate_url_ssrf(site, resolve_dns=False)
                safe_sites.append(site)
            except (ValueError, TypeError):
                continue
        fields["websites"] = safe_sites
        site_domains = {normalize_domain_psl(s).get("registered_domain") for s in safe_sites} - {None}
        domain_conflict = bool(supplied_domain and supplied_domain not in site_domains)
        domain_match = bool(supplied_domain and supplied_domain in site_domains)
        jurisdiction_conflict = bool(requested_iso and country_isos and requested_iso not in country_isos)
        jurisdiction_match = bool(requested_iso and requested_iso in country_isos)
        cand_leis = {normalize_lei(v) for v in fields["lei"]} - {None}
        cand_ciks = {normalize_cik(v) for v in fields["cik"]} - {None}
        identifier_conflict = bool((want_lei and cand_leis and want_lei not in cand_leis)
                                   or (want_cik and cand_ciks and want_cik not in cand_ciks))
        identifier_match = bool((want_lei and want_lei in cand_leis) or (want_cik and want_cik in cand_ciks))

        accepted = name_match and business and bool(safe_sites) and not domain_conflict \
            and not jurisdiction_conflict and not identifier_conflict
        reasons = []
        if not name_match: reasons.append("Name/alias does not match submitted company")
        if not business: reasons.append("Entity type lacks business identity support")
        if not safe_sites: reasons.append("No safe official website property")
        if domain_conflict: reasons.append("Official website conflicts with supplied domain")
        if jurisdiction_conflict:
            reasons.append(f"Jurisdiction conflict: requested {requested_iso}, candidate country {', '.join(country_isos)} (possible same-name company or affiliate)")
        if identifier_conflict: reasons.append("Identifier conflict with known LEI/CIK")

        # Deterministic rank; name signals are prerequisites, corroborating signals break ties.
        rank = 0.0
        if accepted:
            rank = 3.0 if exact_label else 2.0
            rank += 3.0 if identifier_match else 0.0
            rank += 3.0 if domain_match else 0.0
            rank += 2.0 if jurisdiction_match else 0.0
            rank += 1.0 if (cand_leis or cand_ciks) else 0.0
            rank += 0.5 if entity.get("sitelinks", {}).get("enwiki") else 0.0
        positives = [r for r, ok in (("exact label match" if exact_label else "alias/official-name match", name_match),
                                     ("supplied domain matches P856", domain_match),
                                     (f"jurisdiction {requested_iso} matches", jurisdiction_match),
                                     ("known identifier matches", identifier_match)) if ok]
        candidates.append({"qid": qid, "name": label, "aliases": aliases, "legal_names": legal_names,
                           "description": description, **fields, "country_iso": country_isos,
                           "wikipedia_title": entity.get("sitelinks", {}).get("enwiki", {}).get("title"),
                           "eligible": accepted, "rank": rank, "evidence_role": "DISCOVERY",
                           "reasons": reasons or ["Exact company name/alias and business type with P856 website"],
                           "match_signals": positives,
                           "source_url": f"https://www.wikidata.org/wiki/{qid}"})
    eligible = sorted((c for c in candidates if c["eligible"]), key=lambda c: (-c["rank"], c["qid"]))
    selected = None
    if len(eligible) == 1:
        selected = eligible[0]
    elif len(eligible) > 1 and eligible[0]["rank"] - eligible[1]["rank"] >= _SELECTION_MARGIN:
        selected = eligible[0]
        for other in eligible[1:]:
            other["reasons"].append(f"Ranked below {selected['qid']} on corroborating identity signals")
    elif eligible:
        for candidate in eligible:
            candidate["reasons"].append("Multiple matching entities; selection withheld")
    return {"selected": selected, "candidates": candidates, "requested_country": requested_iso}


def wikipedia_description(db, candidate, *, job_id=None):
    title = candidate.get("wikipedia_title")
    if not title:
        return None
    data = public_json(db, "wikipedia", WIKIPEDIA_API,
                       {"action": "query", "titles": title, "prop": "extracts|pageprops|extlinks", "exintro": 1,
                        "explaintext": 1, "exchars": 2500, "ellimit": 20, "redirects": 1, "format": "json"}, job_id=job_id)
    for page in data.get("query", {}).get("pages", {}).values():
        if page.get("pageprops", {}).get("wikibase_item") != candidate["qid"]:
            continue
        references = []
        for link in page.get("extlinks", []):
            url = link.get("*", "")
            try:
                validate_url_ssrf(url, resolve_dns=False)
                references.append(url)
            except (ValueError, TypeError):
                continue
        return {"url": "https://en.wikipedia.org/wiki/" + quote(page["title"].replace(" ", "_")),
                "excerpt": page.get("extract", ""), "references": references, "qid": candidate["qid"]}
    return None
