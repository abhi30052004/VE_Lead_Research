from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import SSRFError, sanitize_untrusted_text, validate_url_ssrf
from app.services.pipeline.normalization import extract_domain, normalize_company_name
from app.services.providers.archived_homepage import SOURCE_TYPE as ARCHIVED_HOMEPAGE
from app.services.providers.crawl import CrawledPage, fetch_page
from app.services.providers.domain import DomainIntel
from app.services.providers.search import SearchHit
from app.services.providers.source_roles import classify_source

logger = get_logger(__name__)

# Platforms whose pages are never fetched for enrichment; only their public search snippets are used.
_NO_FETCH_ROLES = {"SOCIAL_PROFILE", "CUSTOMER_REVIEW"}
_NO_FETCH_HOSTS = ("google.com", "tiktok.com", "pinterest.com", "indeed.com", "ambitionbox.com", "crunchbase.com")

_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "ref"}

_PLACEHOLDER_PATTERNS = [
    re.compile(r"\blorem ipsum\b", re.IGNORECASE),
    re.compile(r"\bcoming soon\b", re.IGNORECASE),
    re.compile(r"\bunder construction\b", re.IGNORECASE),
    re.compile(r"\byour company name\b", re.IGNORECASE),
    re.compile(r"\bexample\.com\b", re.IGNORECASE),
    re.compile(r"\binsert text here\b", re.IGNORECASE),
]

_PARKED_PATTERNS = [
    re.compile(r"\bthis domain is for sale\b", re.IGNORECASE),
    re.compile(r"\bbuy this domain\b", re.IGNORECASE),
    re.compile(r"\bdomain is parked\b", re.IGNORECASE),
    re.compile(r"\bparked free\b", re.IGNORECASE),
    re.compile(r"\b(sedo|hugedomains|afternic|dan\.com)\b", re.IGNORECASE),
]

_TEMPLATE_PHRASES = [
    "we are a leading provider of innovative solutions",
    "passionate team of experts dedicated to excellence",
    "transforming ideas into reality",
    "all rights reserved. powered by wordpress theme",
]

_DEFAULT_STALE_DAYS = 730


@dataclass
class CuratedSource:
    category: str  # official_site | registry | social | reputation | search
    title: str
    url: str
    normalized_url: str
    snippet: str
    source_type: str
    is_primary_source: bool
    relevance_score: float
    content_hash: str
    published_at: str | None = None
    entity_relevance_score: float = 1.0
    authority_rank: float = 0.5
    dedup_group_id: str | None = None
    is_syndicated_duplicate: bool = False
    is_stale: bool = False
    enriched: bool = False


@dataclass
class CollectedEvidenceBundle:
    evidence_rows: list[Any] = field(default_factory=list)
    independent_group_count: int = 0
    excluded_irrelevant_ids: list[str] = field(default_factory=list)
    syndicated_duplicate_ids: list[str] = field(default_factory=list)
    stale_evidence_ids: list[str] = field(default_factory=list)


def normalize_source_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    filtered_qs = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in _TRACKING_PARAMS]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(("https", host, path, "", urlencode(filtered_qs), ""))


# Registry pages that are the same for every company, so they prove nothing about one of them.
_SHARED_REGISTRY_PAGES = {"mca.gov.in/content/mca/global/en/mca/master-data/mds.html"}
_HOMEPAGE_PATH = re.compile(r"/?(?:(?:index|default|home)(?:\.\w+)?|[a-z]{2}[-_][a-z]{2})?/?", re.I)


def is_generic_url(url: str) -> bool:
    """True for a site's homepage or a shared search page, which cannot support a fact about one company."""
    parsed = urlparse(normalize_source_url(url))
    if f"{parsed.netloc}{parsed.path}".lower() in _SHARED_REGISTRY_PAGES:
        return True
    # Single-page sites such as GLEIF keep the record address in the fragment.
    record_fragment = urlparse((url or "").strip()).fragment.startswith(("/", "!/"))
    return bool(_HOMEPAGE_PATH.fullmatch(parsed.path)) and not parsed.query and not record_fragment


def is_third_party_homepage(url: str, own_domain: str | None) -> bool:
    """A generic page outside the company's own site. Naming the company does not make it evidence."""
    host, own = extract_domain(url) or "", extract_domain(own_domain)
    return is_generic_url(url) and not (own and (host == own or host.endswith(f".{own}")))


def parse_publication_date(raw: str | datetime | None) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    val = str(raw).strip()
    if not val:
        return None
    try:
        iso = val.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m", "%Y"):
        try:
            dt = datetime.strptime(val[:10], fmt).replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    try:
        dt = parsedate_to_datetime(val)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def is_source_stale(
    published_at: str | datetime | None,
    *,
    reference_time: datetime | None = None,
    max_age_days: int = _DEFAULT_STALE_DAYS,
) -> bool:
    dt = parse_publication_date(published_at)
    if dt is None:
        return False
    ref = reference_time or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return (ref - dt).days > max_age_days


def _word_shingles(text: str, k: int = 4) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(tokens) < k:
        return set(tokens)
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def text_similarity(text_a: str, text_b: str) -> float:
    """Compute near-duplicate similarity (0.0-1.0) combining token-set ratio and 4-word shingle Jaccard."""
    a = (text_a or "").strip()
    b = (text_b or "").strip()
    if not a or not b:
        return 0.0
    shingles_a = _word_shingles(a)
    shingles_b = _word_shingles(b)
    jaccard = (len(shingles_a & shingles_b) / len(shingles_a | shingles_b)) if (shingles_a and shingles_b) else 0.0
    token_ratio = fuzz.token_set_ratio(a[:1200], b[:1200]) / 100.0
    return round(max(jaccard, 0.5 * jaccard + 0.5 * token_ratio), 3)


def rank_source_authority(
    *,
    claim_type: str,
    source_type: str,
    url: str = "",
    is_primary_source: bool = False,
) -> float:
    """
    Claim-specific source authority ranking (0.0-1.0).
    Official registries/regulators outrank media and company websites for legal/regulatory/financial claims;
    company websites establish SELF_REPORTED claims only.
    """
    st = (source_type or "").lower()
    ct = (claim_type or "general").lower()
    dom = extract_domain(url) or ""

    is_registry = st.startswith("registry_") or st in ("sec_edgar", "companies_house", "gleif", "financial_filing")
    is_regulator = st in ("official_regulator", "government_publication") or any(
        gov in dom for gov in (".gov", ".gov.uk", "sec.gov", "fca.org.uk", "sebi.gov.in", "ftc.gov")
    )
    is_rdap = st == "rdap_dns_tls"
    is_official_site = st == "official_website" or is_primary_source
    is_reputable_media = st in ("reputable_media", "reputation_news", "news_gdelt")

    if ct in ("legal_registration", "registration_number", "incorporation_date", "legal_status"):
        if is_registry:
            return 0.98
        if is_regulator:
            return 0.92
        if is_rdap:
            return 0.55
        if is_official_site:
            return 0.45
        if is_reputable_media:
            return 0.40
        return 0.25

    if ct in ("regulatory_action", "regulatory_warning"):
        if is_regulator or is_registry:
            return 0.98
        if is_reputable_media:
            return 0.65
        if is_official_site:
            return 0.30
        return 0.35

    if ct in ("financial_metric", "revenue", "employee_count"):
        if is_registry:
            return 0.98
        if is_reputable_media:
            return 0.55
        if is_official_site:
            return 0.50
        return 0.25

    if ct == "domain_age":
        return 0.98 if is_rdap else 0.25

    if ct in ("business_activity", "service_offering", "client_or_project", "reputation_mention"):
        if is_registry or is_regulator:
            return 0.90
        if is_reputable_media or st.startswith("reputation_"):
            return 0.80
        if is_official_site:
            return 0.70
        return 0.45

    # General fallback
    if is_registry or is_regulator or is_rdap:
        return 0.95
    if is_official_site:
        return 0.80
    if is_reputable_media:
        return 0.65
    return 0.45


def score_entity_relevance(
    *,
    company_name: str,
    official_domain: str | None,
    title: str,
    url: str,
    text: str,
    source_type: str = "",
) -> tuple[float, bool, str]:
    """
    Validate whether a source actually relates to the target company.
    Returns (relevance_score, is_relevant, reason).
    """
    st = (source_type or "").lower()
    if st in ("rdap_dns_tls", "official_website") or st.startswith("registry_"):
        return 1.0, True, "Primary technical or registry record for target entity."

    norm_target = normalize_company_name(company_name)
    url_dom = extract_domain(url) or ""
    off_dom = extract_domain(official_domain or "") or ""
    blob = f"{title} {text}".lower()

    if off_dom and (url_dom == off_dom or off_dom in blob):
        return 0.95, True, f"Matches official domain '{off_dom}'."

    if norm_target:
        target_tokens = [t for t in norm_target.split() if len(t) >= 3]
        if norm_target in blob:
            return 0.9, True, f"Exact normalized company name '{norm_target}' found."
        if target_tokens:
            matched = sum(1 for t in target_tokens if re.search(rf"\b{re.escape(t)}\b", blob))
            ratio = matched / len(target_tokens)
            fuzzy = fuzz.partial_ratio(norm_target, blob[:1000]) / 100.0
            score = round(max(ratio * 0.9, fuzzy * 0.75), 2)
            if ratio >= 0.6 or (len(target_tokens) == 1 and matched == 1) or fuzzy >= 0.82:
                return score, True, f"Company name tokens matched ({matched}/{len(target_tokens)})."
            return score, False, f"Low entity relevance ({matched}/{len(target_tokens)} name tokens matched)."

    return 0.5, True, "No company name filter available."


def curate_sources(
    *,
    official_domain: str | None,
    pages: list[CrawledPage],
    search_hits_by_category: dict[str, list[SearchHit]],
    max_per_category: int | None = None,
    company_name: str | None = None,
) -> list[CuratedSource]:
    """
    Normalize URLs, deduplicate exact & syndicated/near-duplicate sources,
    validate entity relevance, rank by authority & relevance, and cap per category.
    """
    settings = get_settings()
    cap = max_per_category or settings.max_curated_sources_per_category
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    by_category: dict[str, list[CuratedSource]] = {}
    accepted_texts: list[tuple[str, str]] = []  # (group_id, text)

    def _assign_dedup_group(text: str, chash: str) -> tuple[str, bool]:
        if len(text.strip()) >= 60:
            for gid, prev_text in accepted_texts:
                if text_similarity(text, prev_text) >= 0.82:
                    return gid, True
        gid = chash[:16]
        accepted_texts.append((gid, text))
        return gid, False

    # 1. Official crawled pages (highest reliability)
    for page in pages:
        nurl = normalize_source_url(page.final_url or page.url)
        chash = page.content_hash or hashlib.sha256(page.text.encode("utf-8")).hexdigest()
        if nurl in seen_urls or (chash in seen_hashes and len(page.text) > 100):
            continue
        seen_urls.add(nurl)
        seen_hashes.add(chash)
        is_primary = bool(official_domain and official_domain in nurl)
        gid, is_dup = _assign_dedup_group(f"{page.title} {page.text[:1200]}", chash)
        pub_raw = getattr(page, "published_at", None)
        by_category.setdefault("official_site", []).append(
            CuratedSource(
                category="official_site",
                title=page.title or nurl,
                url=page.final_url or page.url,
                normalized_url=nurl,
                snippet=page.text[:1500],
                source_type="official_website",
                is_primary_source=is_primary,
                relevance_score=0.98 if is_primary else 0.75,
                content_hash=chash,
                published_at=pub_raw,
                entity_relevance_score=1.0,
                authority_rank=rank_source_authority(
                    claim_type="business_activity",
                    source_type="official_website",
                    url=page.final_url or page.url,
                    is_primary_source=is_primary,
                ),
                dedup_group_id=gid,
                is_syndicated_duplicate=is_dup,
                is_stale=is_source_stale(pub_raw),
            )
        )

    # 2. Search hits grouped by category
    for cat, hits in search_hits_by_category.items():
        for idx, hit in enumerate(hits):
            nurl = normalize_source_url(hit.url)
            text_sig = hashlib.sha256(f"{hit.title}:{hit.snippet}".lower().encode("utf-8")).hexdigest()
            if nurl in seen_urls or text_sig in seen_hashes:
                continue
            seen_urls.add(nurl)
            seen_hashes.add(text_sig)
            is_primary = bool(official_domain and official_domain in nurl)
            ent_score = 1.0
            if company_name:
                ent_score, is_rel, _ = score_entity_relevance(
                    company_name=company_name,
                    official_domain=official_domain,
                    title=hit.title,
                    url=hit.url,
                    text=hit.snippet,
                    source_type=f"search_{hit.provider}",
                )
                if not is_rel and not is_primary:
                    continue

            gid, is_dup = _assign_dedup_group(f"{hit.title} {hit.snippet}", text_sig)
            reliability = 0.9 if is_primary else (0.8 if cat in ("registry", "social") else 0.65)
            relevance = max(0.2, (reliability - idx * 0.05) * (0.5 + 0.5 * ent_score))
            by_category.setdefault(cat, []).append(
                CuratedSource(
                    category=cat,
                    title=hit.title or nurl,
                    url=hit.url,
                    normalized_url=nurl,
                    snippet=hit.snippet,
                    source_type=f"search_{hit.provider}",
                    is_primary_source=is_primary,
                    relevance_score=round(relevance, 3),
                    content_hash=text_sig,
                    published_at=hit.published_at,
                    entity_relevance_score=ent_score,
                    authority_rank=rank_source_authority(
                        claim_type="reputation_mention",
                        source_type=f"search_{hit.provider}",
                        url=hit.url,
                        is_primary_source=is_primary,
                    ),
                    dedup_group_id=gid,
                    is_syndicated_duplicate=is_dup,
                    is_stale=is_source_stale(hit.published_at),
                )
            )

    curated: list[CuratedSource] = []
    for cat, items in by_category.items():
        items.sort(key=lambda x: (x.is_primary_source, not x.is_syndicated_duplicate, x.relevance_score), reverse=True)
        curated.extend(items[:cap])
    return curated


def _is_fetch_restricted(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return classify_source(url) in _NO_FETCH_ROLES or any(host == h or host.endswith("." + h) for h in _NO_FETCH_HOSTS)


def enrich_curated_sources(
    db: Session,
    sources: list[CuratedSource],
    *,
    job_id: uuid.UUID | None = None,
    max_enrich: int = 3,
) -> list[CuratedSource]:
    """
    Full-page enrichment for permitted, entity-relevant, non-duplicate sources
    that only have short search snippets. Respects SSRF & robots.txt via fetch_page and
    never fetches social or review platforms.
    """
    enriched_count = 0
    attempts = 0
    for src in sources:
        if enriched_count >= max_enrich or attempts >= max_enrich * 2:
            break
        if src.is_syndicated_duplicate or src.source_type == "official_website":
            continue
        if src.entity_relevance_score < 0.5 or len(src.snippet) >= 450 or _is_fetch_restricted(src.url):
            continue
        try:
            validate_url_ssrf(src.url)
        except SSRFError:
            continue
        attempts += 1
        try:
            page = fetch_page(db, src.url, job_id=job_id)
        except Exception as exc:
            logger.warning("Source enrichment fetch failed: %s", type(exc).__name__)
            continue
        if page is None or page.page_status != "ACCESSIBLE" or _is_fetch_restricted(page.final_url or page.url):
            continue
        if page.status_code == 200 and len(page.text.strip()) > len(src.snippet):
            src.snippet = sanitize_untrusted_text(page.text, max_len=2000)
            src.content_hash = page.content_hash or hashlib.sha256(src.snippet.encode("utf-8")).hexdigest()
            src.enriched = True
            enriched_count += 1
    return sources


def collect_and_curate_job_evidence(
    *,
    company_name: str,
    official_domain: str | None,
    evidence_rows: list[Any],
) -> CollectedEvidenceBundle:
    """
    Aggregate persisted Evidence rows from all research agents for a job:
    - Normalize URLs & deduplicate content hashes
    - Detect near-duplicate / syndicated copies across different URLs
    - Validate entity relevance and score authority
    - Flag stale publication dates
    """
    sorted_rows = sorted(
        # An old homepage says what was true then, so it supports no claim about the company today.
        [ev for ev in evidence_rows if getattr(ev, "eligible_for_research", True) is not False
         and getattr(ev, "source_type", "") != ARCHIVED_HOMEPAGE],
        key=lambda ev: (
            bool(getattr(ev, "is_primary_source", False)),
            rank_source_authority(
                claim_type="general",
                source_type=getattr(ev, "source_type", ""),
                url=getattr(ev, "url", ""),
                is_primary_source=bool(getattr(ev, "is_primary_source", False)),
            ),
            float(getattr(ev, "confidence", 0.5)),
        ),
        reverse=True,
    )

    seen_groups: dict[str, str] = {}  # dedup_group_id -> representative text
    seen_hashes: dict[str, str] = {}  # content_hash -> dedup_group_id
    seen_urls: dict[str, str] = {}    # normalized_url -> dedup_group_id
    excluded_irrelevant: list[str] = []
    syndicated_dups: list[str] = []
    stale_ids: list[str] = []

    for ev in sorted_rows:
        url = getattr(ev, "url", "") or ""
        nurl = normalize_source_url(url)
        title = getattr(ev, "title", "") or ""
        excerpt = getattr(ev, "excerpt", "") or ""
        summary = getattr(ev, "summary", "") or ""
        text_body = f"{title} {excerpt or summary}".strip()
        chash = getattr(ev, "content_hash", "") or hashlib.sha256(f"{nurl}|{text_body}".encode("utf-8")).hexdigest()

        ent_score, is_rel, _ = score_entity_relevance(
            company_name=company_name,
            official_domain=official_domain,
            title=title,
            url=url,
            text=text_body,
            source_type=getattr(ev, "source_type", ""),
        )
        # Website discovery records homepages of sites that turned out not to be the company's.
        # A registry match stays valid even when the registry has no page per company.
        if not getattr(ev, "source_type", "").startswith(("registry_", "official_website")) and is_third_party_homepage(url, official_domain):
            ent_score, is_rel = 0.0, False
        auth_rank = rank_source_authority(
            claim_type="general",
            source_type=getattr(ev, "source_type", ""),
            url=url,
            is_primary_source=bool(getattr(ev, "is_primary_source", False)),
        )
        stale = is_source_stale(getattr(ev, "published_at", None))

        is_dup = False
        group_id: str | None = None

        if nurl and nurl in seen_urls:
            group_id = seen_urls[nurl]
            is_dup = True
        elif chash in seen_hashes:
            group_id = seen_hashes[chash]
            is_dup = True
        elif len(text_body) >= 60:
            for gid, rep_text in seen_groups.items():
                if text_similarity(text_body, rep_text) >= 0.82:
                    group_id = gid
                    is_dup = True
                    break

        if group_id is None:
            group_id = chash[:16]
            seen_groups[group_id] = text_body[:1200]
            if nurl:
                seen_urls[nurl] = group_id
            seen_hashes[chash] = group_id

        ev.normalized_url = nurl[:1024]
        ev.dedup_group_id = group_id
        ev.is_syndicated_duplicate = is_dup
        ev.entity_relevance_score = ent_score
        ev.authority_rank = auth_rank
        ev.is_stale = stale

        ev_id = str(getattr(ev, "id", ""))
        if not is_rel:
            excluded_irrelevant.append(ev_id)
        if is_dup:
            syndicated_dups.append(ev_id)
        if stale:
            stale_ids.append(ev_id)

    return CollectedEvidenceBundle(
        evidence_rows=sorted_rows,
        independent_group_count=len(seen_groups),
        excluded_irrelevant_ids=excluded_irrelevant,
        syndicated_duplicate_ids=syndicated_dups,
        stale_evidence_ids=stale_ids,
    )


def analyze_website_authenticity(
    pages: list[CrawledPage],
    domain_intel: DomainIntel | None,
) -> dict[str, Any]:
    """Detect placeholder content, parked domains, template duplication signals, and missing contacts."""
    flags: list[str] = []
    is_parked = False
    has_placeholder = False
    template_signals: list[str] = []

    if not pages:
        flags.append("website_unreachable_or_empty")
        return {
            "authenticity_flags": flags,
            "is_parked": False,
            "has_placeholder_text": False,
            "duplicate_template_signals": template_signals,
        }

    combined_text = "\n".join(f"{p.title}\n{p.text}" for p in pages)
    all_emails: set[str] = set()
    all_phones: set[str] = set()
    for p in pages:
        all_emails.update(p.emails)
        all_phones.update(p.phones)

    for pat in _PARKED_PATTERNS:
        if pat.search(combined_text):
            is_parked = True
            flags.append("parked_domain_indicators")
            break

    for pat in _PLACEHOLDER_PATTERNS:
        if pat.search(combined_text):
            has_placeholder = True
            flags.append("placeholder_text_detected")
            break

    lower_text = combined_text.lower()
    for phrase in _TEMPLATE_PHRASES:
        if phrase in lower_text:
            template_signals.append(phrase)
    if len(template_signals) >= 2:
        flags.append("generic_template_boilerplate")

    # Duplicate content across multiple distinct page URLs
    hashes = [p.content_hash for p in pages if p.content_hash and len(p.text) > 100]
    if len(hashes) >= 3 and len(set(hashes)) == 1:
        flags.append("identical_content_across_pages")
        template_signals.append("identical_page_hash_across_subpages")

    if not all_emails and not all_phones:
        flags.append("missing_public_contact_details")

    if len(combined_text.strip()) < 200:
        flags.append("minimal_website_content")

    if domain_intel and domain_intel.tls_valid is False:
        flags.append("invalid_or_missing_tls")

    if any(getattr(p, "is_js_only", False) for p in pages) and len(combined_text.strip()) < 200:
        flags.append("javascript_only_shell")

    if any(getattr(p, "page_status", "") == "BLOCKED" or p.status_code in (401, 403, 429) for p in pages):
        flags.append("access_blocked_by_site")

    return {
        "authenticity_flags": sorted(set(flags)),
        "is_parked": is_parked,
        "has_placeholder_text": has_placeholder,
        "duplicate_template_signals": template_signals,
    }
