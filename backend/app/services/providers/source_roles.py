"""Central source-role routing and canonical platform URL normalization."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

REGISTRIES = ("gleif.org", "company-information.service.gov.uk", "company-information.service.gov.uk",
              "find-and-update.company-information.service.gov.uk", "mca.gov.in", "abr.business.gov.au")

CANONICAL_SOCIAL_PLATFORMS: tuple[str, ...] = ("linkedin", "facebook", "instagram", "x", "youtube", "github")

REVIEW_HOSTS: dict[str, tuple[str, str]] = {
    "trustpilot.com": ("trustpilot", "Trustpilot"),
    "g2.com": ("g2", "G2"),
    "capterra.com": ("capterra", "Capterra"),
    "yelp.com": ("yelp", "Yelp"),
    "glassdoor.com": ("glassdoor", "Glassdoor"),
    "bbb.org": ("bbb", "Better Business Bureau"),
    "clutch.co": ("clutch", "Clutch"),
    "goodfirms.co": ("goodfirms", "GoodFirms"),
}

DIRECTORY_HOSTS: dict[str, tuple[str, str]] = {
    "crunchbase.com": ("crunchbase", "Crunchbase"),
    "wikipedia.org": ("wikipedia", "Wikipedia"),
    "bloomberg.com": ("bloomberg", "Bloomberg"),
    "opencorporates.com": ("opencorporates", "OpenCorporates"),
    "dnb.com": ("dnb", "D&B"),
    "zoominfo.com": ("zoominfo", "ZoomInfo"),
    "apollo.io": ("apollo", "Apollo"),
    "pitchbook.com": ("pitchbook", "PitchBook"),
    "tracxn.com": ("tracxn", "Tracxn"),
}

SOCIAL_LABELS: dict[str, str] = {
    "linkedin": "LinkedIn",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "x": "X",
    "youtube": "YouTube",
    "github": "GitHub",
    "google_business": "Google Maps",
}

_FACEBOOK_EXCLUDED = {
    "sharer", "sharer.php", "share.php", "dialog", "login", "help", "policies", "privacy",
    "watch", "events", "groups", "marketplace", "plugins", "pg", "reel", "reels",
    "photo", "photos", "videos", "posts", "story.php", "permalink.php", "profile.php",
}
_INSTAGRAM_EXCLUDED = {"p", "reel", "reels", "stories", "explore", "accounts", "tv", "direct", "about"}
_X_EXCLUDED = {"intent", "share", "home", "search", "i", "hashtag", "login", "signup", "explore", "settings"}
_YOUTUBE_EXCLUDED = {"watch", "shorts", "results", "playlist", "feed", "embed", "live"}
_GITHUB_EXCLUDED = {"features", "pricing", "explore", "topics", "login", "signup", "settings", "marketplace", "sponsors", "about", "enterprise", "orgs"}
_URL_IN_HTML_RE = re.compile(r"https?://[^\s\"'<>()]+", re.IGNORECASE)


@dataclass(frozen=True)
class PlatformMatch:
    platform: str
    display_name: str
    category: Literal["social", "review", "directory"]
    canonical_url: str
    handle: str | None = None


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def normalize_platform_url(url: str) -> PlatformMatch | None:
    """Normalize a URL into a canonical social profile, review page, or directory link."""
    raw = (url or "").strip().rstrip(".,;)")
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    host = parsed.hostname.lower().removeprefix("www.")
    parts = [p for p in parsed.path.split("/") if p]
    first = parts[0].lower() if parts else ""

    if _host_matches(host, "linkedin.com"):
        if len(parts) >= 2 and first in ("company", "showcase", "school", "in"):
            slug = parts[1][:80]
            kind = "company" if first in ("company", "showcase", "school") else "in"
            return PlatformMatch("linkedin", "LinkedIn", "social", f"https://www.linkedin.com/{kind}/{slug}", slug)
        return None

    if _host_matches(host, "facebook.com") or host == "fb.com":
        if not parts or first in _FACEBOOK_EXCLUDED:
            return None
        if first == "p":
            if len(parts) < 2:
                return None
            handle = parts[1]
            return PlatformMatch("facebook", "Facebook", "social", f"https://www.facebook.com/p/{handle}", handle)
        if first == "people" and len(parts) >= 2:
            handle = parts[1][:80]
            page_path = "/".join(parts[:3]) if len(parts) >= 3 and parts[2].isdigit() else "/".join(parts[:2])
            return PlatformMatch("facebook", "Facebook", "social", f"https://www.facebook.com/{page_path}", handle)
        if first == "pages" and len(parts) >= 2:
            handle = parts[1][:80]
            page_path = "/".join(parts[:3]) if len(parts) >= 3 and parts[2].isdigit() else "/".join(parts[:2])
            return PlatformMatch("facebook", "Facebook", "social", f"https://www.facebook.com/{page_path}", handle)
        handle = parts[0][:80]
        return PlatformMatch("facebook", "Facebook", "social", f"https://www.facebook.com/{handle}", handle)

    if _host_matches(host, "instagram.com"):
        if not parts or first in _INSTAGRAM_EXCLUDED:
            return None
        handle = parts[0][:80]
        return PlatformMatch("instagram", "Instagram", "social", f"https://www.instagram.com/{handle}", handle)

    if _host_matches(host, "x.com") or _host_matches(host, "twitter.com"):
        if not parts or first in _X_EXCLUDED:
            return None
        handle = parts[0].lstrip("@")[:80]
        if not handle:
            return None
        return PlatformMatch("x", "X", "social", f"https://x.com/{handle}", handle)

    if _host_matches(host, "youtube.com"):
        if not parts or first in _YOUTUBE_EXCLUDED:
            return None
        if parts[0].startswith("@"):
            handle = parts[0][:80]
            return PlatformMatch("youtube", "YouTube", "social", f"https://www.youtube.com/{handle}", handle)
        if first in ("channel", "c", "user") and len(parts) >= 2:
            handle = parts[1][:80]
            return PlatformMatch("youtube", "YouTube", "social", f"https://www.youtube.com/{first}/{handle}", handle)
        return None

    if _host_matches(host, "github.com"):
        if not parts:
            return None
        if first == "orgs":
            if len(parts) >= 2:
                org = parts[1][:80]
                return PlatformMatch("github", "GitHub", "social", f"https://github.com/{org}", org)
            return None
        if first in _GITHUB_EXCLUDED:
            return None
        org = parts[0][:80]
        return PlatformMatch("github", "GitHub", "social", f"https://github.com/{org}", org)

    if host in ("google.com", "maps.google.com", "business.google.com") and ("maps" in raw.lower() or "business" in raw.lower()):
        handle = parts[-1][:80] if parts else None
        return PlatformMatch("google_business", "Google Maps", "social", f"https://{host}{parsed.path.rstrip('/')}", handle)

    for domain, (key, label) in REVIEW_HOSTS.items():
        if _host_matches(host, domain) and parts:
            return PlatformMatch(key, label, "review", f"https://{parsed.hostname.lower()}{parsed.path.rstrip('/')}", parts[-1][:80])

    for domain, (key, label) in DIRECTORY_HOSTS.items():
        if _host_matches(host, domain) and parts:
            return PlatformMatch(key, label, "directory", f"https://{parsed.hostname.lower()}{parsed.path.rstrip('/')}", parts[-1][:80])

    return None


def extract_social_links(html: str, same_as: list[str] | None = None) -> dict[str, str]:
    """Extract canonical company social profile URLs from HTML and JSON-LD sameAs."""
    social_links: dict[str, str] = {}
    for candidate in [*_URL_IN_HTML_RE.findall(html or ""), *(same_as or [])]:
        match = normalize_platform_url(candidate)
        if match and match.category == "social" and match.platform in CANONICAL_SOCIAL_PLATFORMS and match.platform not in social_links:
            social_links[match.platform] = match.canonical_url
    return social_links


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
    if any(host == h or host.endswith("." + h) for h in REVIEW_HOSTS):
        return "CUSTOMER_REVIEW"
    if kind.startswith("job_board_"):
        return "CAREERS_PAGE"
    official = kind in ("official_website", "website_code") or bool(official_domain and (host == official_domain or host.endswith("." + official_domain)))
    if official:
        if any(p in path for p in ("career", "/jobs")): return "CAREERS_PAGE"
        if any(p in path for p in ("procurement", "supplier")): return "PROCUREMENT_PAGE"
        return "OFFICIAL_WEBSITE"
    if kind.startswith(("news", "reputation_news")):
        return "NEWS_ARTICLE"
    return "SUPPORTING_REFERENCE"


def permitted_search_hit(url: str, provider: str) -> bool:
    return provider not in ("gleif", "searxng") and classify_source(url) != "LEGAL_REGISTRY"
