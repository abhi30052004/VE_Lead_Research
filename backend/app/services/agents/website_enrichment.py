"""Recover indexed excerpts of missing corporate sections without retrying access blocks."""
from urllib.parse import urlsplit

from app.schemas.research import WebsiteDetail
from app.services.agents.base import create_evidence
from app.services.providers.search import SearchUnavailable, search_web_public


def indexed_website_details(db, *, domain, company_id, job_id, budget):
    query = f"site:{domain} (about OR team OR leadership OR contact)"
    if budget is not None and not budget.acquire_search(query, agent="A1_WEBSITE"):
        return [], "Search budget did not permit recovery of missing website sections."
    try:
        hits = search_web_public(db, query, job_id=job_id, max_results=8)
    except SearchUnavailable:
        return [], "Indexed website search was unavailable."
    details = []
    for hit in hits:
        parsed = urlsplit(hit.url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if parsed.scheme not in ("http", "https") or host != domain.lower().removeprefix("www.") or not hit.snippet.strip():
            continue
        path = parsed.path.lower()
        section = "contacts" if "contact" in path else "leadership" if any(w in path for w in ("team", "leadership", "management")) else "overview" if any(w in path for w in ("about", "company")) or path in ("", "/") else None
        if section is None:
            continue
        ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="A1_WEBSITE",
            title=hit.title or f"Indexed {section} page", summary=f"Indexed website excerpt: {hit.snippet[:600]}",
            url=hit.url, source_type="website_search_indexed", excerpt=hit.snippet,
            verification_status="PARTIALLY_VERIFIED", confidence=0.6, provider=hit.provider, is_primary_source=False)
        details.append(WebsiteDetail(section=section, label=f"{section.title()} page excerpt", text=hit.snippet[:1100],
                                     url=hit.url, evidence_id=str(ev.id), method="Indexed search excerpt"))
    return details, None if details else "No indexed excerpts of the missing website sections were found."
