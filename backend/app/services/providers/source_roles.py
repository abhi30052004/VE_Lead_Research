"""Central source-role routing. Authority is claim-specific, never inferred from search rank."""
from urllib.parse import urlparse

ROLES = {"OFFICIAL_WEBSITE", "LEGAL_REGISTRY", "FINANCIAL_FILING", "SOCIAL_PROFILE", "CUSTOMER_REVIEW",
         "NEWS_ARTICLE", "REGULATORY_NOTICE", "CAREERS_PAGE", "PROCUREMENT_PAGE", "DOMAIN_RECORD", "SUPPORTING_REFERENCE"}
REGISTRIES = ("gleif.org", "company-information.service.gov.uk", "company-information.service.gov.uk",
              "find-and-update.company-information.service.gov.uk", "mca.gov.in", "abr.business.gov.au")


def classify_source(url: str, source_type: str = "", official_domain: str | None = None) -> str:
    parsed = urlparse(url)
    host, path = (parsed.hostname or "").lower(), parsed.path.lower()
    kind = source_type.lower()
    if any(host == h or host.endswith("." + h) for h in REGISTRIES) or kind.startswith("registry_"):
        return "LEGAL_REGISTRY"
    if kind.startswith(("rdap", "dns", "tls", "domain")):
        return "DOMAIN_RECORD"
    if host == "data.sec.gov" or ((host == "sec.gov" or host.endswith(".sec.gov")) and any(p in path for p in ("/archives/", "/submissions/", "/xbrl/"))) or kind.startswith("financial_sec"):
        return "FINANCIAL_FILING"
    if kind.startswith("regulatory_official"):
        return "REGULATORY_NOTICE"
    if any(host == h or host.endswith("." + h) for h in ("linkedin.com", "facebook.com", "x.com", "twitter.com", "instagram.com", "youtube.com", "github.com")):
        return "SOCIAL_PROFILE"
    if any(host == h or host.endswith("." + h) for h in ("trustpilot.com", "glassdoor.com", "yelp.com", "bbb.org")):
        return "CUSTOMER_REVIEW"
    official = kind == "official_website" or bool(official_domain and (host == official_domain or host.endswith("." + official_domain)))
    if official:
        if any(p in path for p in ("career", "/jobs")): return "CAREERS_PAGE"
        if any(p in path for p in ("procurement", "supplier")): return "PROCUREMENT_PAGE"
        return "OFFICIAL_WEBSITE"
    if kind.startswith(("news", "reputation_news")):
        return "NEWS_ARTICLE"
    return "SUPPORTING_REFERENCE"


def permitted_search_hit(url: str, provider: str) -> bool:
    return provider not in ("gleif", "searxng") and classify_source(url) != "LEGAL_REGISTRY"
