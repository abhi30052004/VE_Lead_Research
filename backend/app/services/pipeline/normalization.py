from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import tldextract
from rapidfuzz import fuzz

_PSL_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)
_SYNTHETIC_TEST_TLDS = {"example", "test", "invalid", "localhost"}

_LEGAL_SUFFIXES = (
    "incorporated",
    "corporation",
    "private limited",
    "pvt ltd",
    "pty ltd",
    "limited",
    "company",
    "corp",
    "inc",
    "llc",
    "llp",
    "ltd",
    "plc",
    "gmbh",
    "sarl",
    "bv",
    "ag",
    "sa",
)

FREE_MAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.in",
    "yahoo.co.uk",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "zoho.com",
    "gmx.com",
    "mail.com",
    "rediffmail.com",
    "yandex.com",
}

ROLE_EMAIL_PREFIXES = {
    "info",
    "sales",
    "contact",
    "hello",
    "support",
    "admin",
    "office",
    "enquiries",
    "inquiries",
    "team",
    "hr",
    "careers",
    "billing",
    "marketing",
}


def normalize_company_name(name: str) -> str:
    """Normalize a company name for deduplication and matching."""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    tokens = cleaned.split()
    # Strip trailing corporate suffixes iteratively
    while tokens and tokens[-1] in {"private", "inc", "llc", "llp", "ltd", "limited", "corp", "corporation", "plc", "gmbh", "pvt", "pty", "co", "company", "sa", "ag", "bv"}:
        if tokens[-1] == "private" and len(tokens) == 1:
            break
        tokens.pop()
    return " ".join(tokens).strip() or re.sub(r"\s+", " ", (name or "").lower()).strip()


def extract_domain(url_or_domain: str | None) -> str | None:
    """Extract normalized root domain (without leading www.) from a URL or domain string."""
    if not url_or_domain:
        return None
    raw = url_or_domain.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host or None


def normalize_website_url(website: str | None) -> str | None:
    if not website:
        return None
    raw = website.strip()
    if not raw:
        return None
    if not raw.startswith(("http://", "https://")):
        raw = f"https://{raw}"
    return raw


def normalize_domain_psl(url_or_domain: str | None) -> dict[str, Any]:
    """
    Normalize a URL or hostname using the Mozilla Public Suffix List (offline snapshot).
    Returns host, registered_domain, subdomain, domain_stem, suffix, and is_valid flag.
    """
    if not url_or_domain or not url_or_domain.strip():
        return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}

    raw = url_or_domain.strip()
    if any(ch.isspace() for ch in raw):
        return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}

    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}

    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}

    host = parsed.hostname.lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host or not re.fullmatch(r"[a-z0-9.\-]+", host):
        return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}

    ext = _PSL_EXTRACTOR(host)
    if ext.domain and ext.suffix:
        reg = f"{ext.domain}.{ext.suffix}".lower()
        return {
            "valid": True,
            "host": host,
            "registered_domain": reg,
            "subdomain": (ext.subdomain or "").lower(),
            "stem": ext.domain.lower(),
            "suffix": ext.suffix.lower(),
        }

    # Support synthetic RFC 2606 / test TLDs (.example, .test, .invalid) without treating arbitrary invalid strings as valid
    parts = host.split(".")
    if len(parts) >= 2 and parts[-1] in _SYNTHETIC_TEST_TLDS and all(parts):
        reg = ".".join(parts[-2:])
        return {
            "valid": True,
            "host": host,
            "registered_domain": reg,
            "subdomain": ".".join(parts[:-2]),
            "stem": parts[-2],
            "suffix": parts[-1],
        }

    return {"valid": False, "host": None, "registered_domain": None, "subdomain": "", "stem": "", "suffix": ""}


def fuzzy_name_similarity(name_a: str, name_b: str) -> float:
    """
    Compute supporting RapidFuzz name similarity in [0.0, 1.0].
    Note: Fuzzy similarity is supporting evidence only and never suffices alone for identity resolution.
    """
    a = normalize_company_name(name_a)
    b = normalize_company_name(name_b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    score = max(fuzz.token_sort_ratio(a, b), fuzz.WRatio(a, b))
    return round(max(0.0, min(1.0, score / 100.0)), 3)


def analyze_email_domain(email: str, website_domain: str | None) -> dict[str, Any]:
    """Check free-mail usage, role-based prefix, and email-vs-website domain alignment."""
    norm_email = (email or "").strip().lower()
    if "@" not in norm_email:
        return {
            "email_domain": None,
            "is_free_mail": False,
            "is_role_based": False,
            "matches_website_domain": None,
        }
    local, email_domain = norm_email.split("@", 1)
    if email_domain.startswith("www."):
        email_domain = email_domain[4:]
    is_free = email_domain in FREE_MAIL_DOMAINS
    is_role = local.split("+")[0] in ROLE_EMAIL_PREFIXES

    matches_site: bool | None = None
    if website_domain:
        site_dom = website_domain.lower().removeprefix("www.")
        matches_site = email_domain == site_dom or email_domain.endswith(f".{site_dom}") or site_dom.endswith(f".{email_domain}")

    return {
        "email_domain": email_domain,
        "is_free_mail": is_free,
        "is_role_based": is_role,
        "matches_website_domain": matches_site,
    }
