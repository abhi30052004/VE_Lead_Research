"""Deterministic identity helpers shared by entity discovery and consolidation.

Name matching here is intentionally strict: it accepts legitimate formatting variations of the
same name (legal suffixes, "&" vs "and", a leading "The", punctuation), never fuzzy similarity.
"""
from __future__ import annotations

import re

from app.services.pipeline.normalization import normalize_company_name

GENERIC_COUNTRIES = {"", "WORLDWIDE", "GLOBAL", "UNKNOWN", "INTERNATIONAL"}

# Wikidata country items (P17 values) -> ISO 3166-1 alpha-2. Unknown items yield no jurisdiction
# signal rather than a mismatch.
WIKIDATA_COUNTRY_ISO2: dict[str, str] = {
    "Q30": "US", "Q145": "GB", "Q183": "DE", "Q142": "FR", "Q38": "IT", "Q29": "ES", "Q668": "IN",
    "Q16": "CA", "Q408": "AU", "Q17": "JP", "Q148": "CN", "Q55": "NL", "Q39": "CH", "Q34": "SE",
    "Q31": "BE", "Q27": "IE", "Q334": "SG", "Q114": "KE", "Q258": "ZA", "Q155": "BR", "Q96": "MX",
    "Q20": "NO", "Q35": "DK", "Q33": "FI", "Q40": "AT", "Q45": "PT", "Q36": "PL", "Q884": "KR",
    "Q878": "AE", "Q664": "NZ", "Q8646": "HK", "Q865": "TW", "Q1033": "NG", "Q32": "LU", "Q801": "IL",
    "Q43": "TR", "Q159": "RU", "Q252": "ID", "Q833": "MY", "Q928": "PH", "Q869": "TH", "Q881": "VN",
    "Q79": "EG", "Q851": "SA", "Q843": "PK", "Q902": "BD", "Q414": "AR", "Q298": "CL", "Q739": "CO",
    "Q419": "PE", "Q213": "CZ", "Q28": "HU", "Q218": "RO", "Q41": "GR", "Q229": "CY", "Q233": "MT",
}

_EXTRA_COUNTRY_ALIASES = {
    "ITALY": "IT", "SPAIN": "ES", "ENGLAND": "GB", "SCOTLAND": "GB", "WALES": "GB", "NORTHERN IRELAND": "GB",
    "SWITZERLAND": "CH", "SWEDEN": "SE", "BELGIUM": "BE", "CHINA": "CN", "NEW ZEALAND": "NZ", "HONG KONG": "HK",
    "MEXICO": "MX", "NORWAY": "NO", "DENMARK": "DK", "FINLAND": "FI", "AUSTRIA": "AT", "PORTUGAL": "PT",
    "POLAND": "PL", "SOUTH KOREA": "KR", "KOREA": "KR", "ISRAEL": "IL", "LUXEMBOURG": "LU",
}


def normalize_country(country: str | None) -> str | None:
    """Return an ISO2 code for a specific jurisdiction, or None when generic/unknown."""
    from app.services.providers.registry import _normalize_country_iso2

    raw = " ".join((country or "").strip().upper().split())
    if raw in GENERIC_COUNTRIES:
        return None
    iso = _EXTRA_COUNTRY_ALIASES.get(raw) or _normalize_country_iso2(raw)
    return iso if len(iso) == 2 and iso.isalpha() else None


def countries_named_in(text: str | None) -> set[str]:
    """ISO2 codes of countries written out by name in free text such as a registered address."""
    from app.services.providers.registry import _COUNTRY_ISO2_ALIASES

    hay = " " + " ".join(re.sub(r"[^A-Z\s]", " ", (text or "").upper()).split()) + " "
    return {iso for name, iso in {**_COUNTRY_ISO2_ALIASES, **_EXTRA_COUNTRY_ALIASES}.items() if f" {name} " in hay}


def name_key(name: str | None) -> str:
    """Canonical comparison key for legitimate variations of one company name."""
    text = (name or "").replace("&", " and ").replace("+", " and ")
    norm = normalize_company_name(text)
    tokens = norm.split()
    if tokens and tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    return " ".join(tokens)


def names_match(a: str | None, b: str | None) -> bool:
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return False
    return ka == kb or ka.replace(" ", "") == kb.replace(" ", "")


def any_name_matches(target: str | None, names: list[str] | set[str] | tuple[str, ...]) -> bool:
    return any(names_match(target, n) for n in names if n)


def normalize_cik(value: str | int | None) -> str | None:
    digits = re.sub(r"\D", "", str(value or ""))
    return digits.lstrip("0") or None if digits else None


def normalize_lei(value: str | None) -> str | None:
    lei = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    return lei if len(lei) == 20 else None


def text_mentions_name(text: str | None, name: str | None) -> bool:
    """True when the normalized name key occurs as whole tokens in normalized text."""
    key = name_key(name)
    if not key or not text:
        return False
    hay = " " + " ".join(re.sub(r"[^a-z0-9\s]", " ", text.replace("&", " and ").lower()).split()) + " "
    return f" {key} " in hay
