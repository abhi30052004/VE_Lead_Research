"""Public MediaWiki discovery. Supporting references, never legal verification."""
from __future__ import annotations

import json
import re
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.security import validate_url_ssrf
from app.services.pipeline.normalization import normalize_company_name, normalize_domain_psl
from app.services.providers.manager import provider_manager

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
PROPERTIES = {"P856": "websites", "P452": "industry", "P17": "country", "P159": "headquarters",
              "P571": "inception", "P1278": "lei", "P5531": "cik", "P31": "instance_of"}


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
            value = value.get("id") or value.get("time")
        if value is not None:
            values.append(value)
    return values


def discover_company(db, name, *, website=None, job_id=None):
    search = public_json(db, "wikidata", WIKIDATA_API,
                         {"action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": 5, "format": "json"}, job_id=job_id)
    ids = [hit["id"] for hit in search.get("search", []) if re.fullmatch(r"Q\d+", hit.get("id", ""))]
    if not ids:
        return {"selected": None, "candidates": []}
    data = public_json(db, "wikidata", WIKIDATA_API,
                       {"action": "wbgetentities", "ids": "|".join(ids), "props": "labels|aliases|descriptions|claims|sitelinks", "languages": "en", "format": "json"}, job_id=job_id)
    candidates = []
    for qid, entity in data.get("entities", {}).items():
        label = entity.get("labels", {}).get("en", {}).get("value", "")
        aliases = [a.get("value", "") for a in entity.get("aliases", {}).get("en", [])]
        description = entity.get("descriptions", {}).get("en", {}).get("value", "")
        fields = {key: claim_values(entity, prop) for prop, key in PROPERTIES.items()}
        name_match = normalize_company_name(name) in {normalize_company_name(n) for n in [label, *aliases]}
        # Require business type signals and reject humans, places, disambiguation pages.
        forbidden = {"Q5", "Q4167410", "Q515", "Q6256"}
        business = bool(fields["instance_of"]) and not forbidden.intersection(fields["instance_of"]) and bool(
            fields["industry"] or fields["lei"] or fields["cik"] or re.search(r"\b(company|corporation|business|enterprise|manufacturer|bank|firm)\b", description, re.I))
        safe_sites = []
        for site in fields["websites"]:
            try:
                validate_url_ssrf(site, resolve_dns=False)
                safe_sites.append(site)
            except (ValueError, TypeError):
                continue
        fields["websites"] = safe_sites
        supplied_domain = normalize_domain_psl(website or "").get("registered_domain")
        domain_conflict = bool(supplied_domain and not any(normalize_domain_psl(s).get("registered_domain") == supplied_domain for s in safe_sites))
        accepted = name_match and business and bool(safe_sites) and not domain_conflict
        reasons = []
        if not name_match: reasons.append("Name/alias does not match submitted company")
        if not business: reasons.append("Entity type lacks business identity support")
        if not safe_sites: reasons.append("No safe official website property")
        if domain_conflict: reasons.append("Official website conflicts with supplied domain")
        candidates.append({"qid": qid, "name": label, "description": description, **fields,
                           "wikipedia_title": entity.get("sitelinks", {}).get("enwiki", {}).get("title"),
                           "eligible": accepted, "reasons": reasons or ["Exact company name/alias and business type with P856 website"],
                           "source_url": f"https://www.wikidata.org/wiki/{qid}"})
    eligible = [c for c in candidates if c["eligible"]]
    selected = eligible[0] if len(eligible) == 1 else None
    if len(eligible) > 1:
        for candidate in eligible:
            candidate["reasons"].append("Multiple matching entities; selection withheld")
    return {"selected": selected, "candidates": candidates}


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
