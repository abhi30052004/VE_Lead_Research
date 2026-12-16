"""Anonymous public GitHub organization & repository signal adapter."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_untrusted_text, validate_url_ssrf
from app.schemas.research import EntityResolutionResult, ReputationReport, WebsiteReport
from app.services.agents.base import create_evidence
from app.services.pipeline.normalization import normalize_domain_psl
from app.services.providers.manager import provider_manager
from app.services.providers.source_roles import normalize_platform_url

logger = get_logger(__name__)

_GITHUB_API = "https://api.github.com"
_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-info-check)",
}
_MAX_REPOS = 3


class GitHubRateLimitError(RuntimeError):
    """Raised when GitHub anonymous API rate limit is reached."""


@dataclass
class GitHubRepoSignal:
    organization: str
    repository: str
    full_name: str
    url: str
    description: str | None = None
    last_pushed_at: str | None = None
    match_reason: str = ""
    evidence_id: str | None = None


@dataclass
class GitHubCollectionResult:
    status: str = "NOT_ATTEMPTED"  # COLLECTED | EMPTY | UNAVAILABLE | NOT_ATTEMPTED
    organization: str | None = None
    organization_url: str | None = None
    reason: str | None = None
    items: list[GitHubRepoSignal] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)


def _trusted_company_domain(
    website_report: WebsiteReport,
    entity_resolution: EntityResolutionResult | None,
) -> str | None:
    if website_report.domain and website_report.identity_alignment != "MISMATCH":
        if website_report.reachable or (
            entity_resolution
            and entity_resolution.resolved_entity
            and entity_resolution.resolved_entity.registered_domain == website_report.domain
        ):
            return website_report.domain.lower().removeprefix("www.")
    if entity_resolution and entity_resolution.resolved_entity and entity_resolution.resolved_entity.registered_domain:
        return entity_resolution.resolved_entity.registered_domain.lower().removeprefix("www.")
    return None


def _is_rate_limited(resp: httpx.Response) -> bool:
    if resp.status_code == 429:
        return True
    if resp.status_code == 403:
        if resp.headers.get("X-RateLimit-Remaining") == "0":
            return True
        return "rate limit" in (resp.text or "").lower()
    return False


def _fetch_org_and_repos(org: str, timeout: int) -> dict[str, Any]:
    """Fetch public GitHub organization metadata and up to 3 non-fork, non-archived repos."""
    org_url = f"{_GITHUB_API}/orgs/{org}"
    repos_url = f"{_GITHUB_API}/orgs/{org}/repos"
    validate_url_ssrf(org_url, resolve_dns=False)
    with httpx.Client(timeout=min(10, timeout), trust_env=False, headers=_HEADERS) as client:
        r_org = client.get(org_url)
        if _is_rate_limited(r_org):
            raise GitHubRateLimitError("GitHub API rate limit exceeded (HTTP 429)")
        if r_org.status_code == 404:
            return {"found": False, "is_org": False, "org": None, "repos": []}
        r_org.raise_for_status()
        org_data = r_org.json()
        if str(org_data.get("type") or "").lower() != "organization":
            return {"found": False, "is_org": False, "org": org_data, "repos": []}

        r_repos = client.get(
            repos_url,
            params={"type": "public", "sort": "pushed", "direction": "desc", "per_page": 10},
        )
        if _is_rate_limited(r_repos):
            raise GitHubRateLimitError("GitHub API rate limit exceeded (HTTP 429)")
        if r_repos.status_code == 404:
            return {"found": True, "is_org": True, "org": org_data, "repos": []}
        r_repos.raise_for_status()
        raw_repos = r_repos.json() if isinstance(r_repos.json(), list) else []

    filtered: list[dict[str, Any]] = []
    for repo in raw_repos:
        if not isinstance(repo, dict):
            continue
        if repo.get("fork") or repo.get("archived"):
            continue
        html_url = str(repo.get("html_url") or "").strip()
        name = str(repo.get("name") or "").strip()
        if not html_url or not name:
            continue
        desc_raw = repo.get("description")
        desc = sanitize_untrusted_text(str(desc_raw), max_len=240) if desc_raw else None
        pushed_at = str(repo.get("pushed_at") or "").strip() or None
        filtered.append(
            {
                "name": sanitize_untrusted_text(name, max_len=120),
                "full_name": sanitize_untrusted_text(str(repo.get("full_name") or f"{org}/{name}"), max_len=160),
                "url": html_url,
                "description": desc or None,
                "last_pushed_at": pushed_at,
            }
        )
        if len(filtered) >= _MAX_REPOS:
            break

    return {
        "found": True,
        "is_org": True,
        "org": {
            "login": org_data.get("login") or org,
            "name": org_data.get("name") or org,
            "blog": str(org_data.get("blog") or "").strip(),
            "html_url": str(org_data.get("html_url") or f"https://github.com/{org}"),
        },
        "repos": filtered,
    }


def collect_github_company_signals(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    website_report: WebsiteReport,
    reputation_report: ReputationReport,
    entity_resolution: EntityResolutionResult | None = None,
) -> GitHubCollectionResult:
    """
    Confirm a GitHub organization candidate discovered by A3 and collect up to 3
    non-fork, non-archived public repositories when association is corroborated.
    """
    gh_profiles = [p for p in reputation_report.profiles if p.platform == "github"]
    if not gh_profiles:
        return GitHubCollectionResult(status="NOT_ATTEMPTED", reason="No GitHub organization candidate discovered.")

    # Prefer a profile explicitly linked from a verified official website
    website_verified = bool(website_report.reachable and website_report.identity_alignment != "MISMATCH")
    trusted_domain = _trusted_company_domain(website_report, entity_resolution)
    gh_profiles.sort(key=lambda p: not (p.outbound_from_official_site and website_verified))

    candidate = gh_profiles[0]
    match = normalize_platform_url(candidate.url)
    handle = (match.handle if match and match.handle else candidate.handle) or ""
    if not handle:
        return GitHubCollectionResult(status="NOT_ATTEMPTED", reason="GitHub candidate URL did not yield an organization handle.")

    linked_from_verified_site = bool(candidate.outbound_from_official_site and website_verified)
    if not linked_from_verified_site and not trusted_domain:
        return GitHubCollectionResult(
            status="NOT_ATTEMPTED",
            reason="GitHub candidate has only a name/handle match without a verified company domain or website link.",
        )

    settings = get_settings()
    cache_key = f"v1:{handle.lower()}"
    cached = provider_manager.get_cached(db, "github", cache_key)
    payload: dict[str, Any] | None = None

    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider="github", operation="public_signal", job_id=job_id, success=True, cached=True
        )
        payload = cached
    else:
        res = provider_manager.reserve_quota(db, "github", job_id=job_id, units=1)
        if res is None:
            return GitHubCollectionResult(
                status="UNAVAILABLE",
                reason="GitHub provider quota or circuit limit reached.",
            )
        t0 = time.perf_counter()
        try:
            payload = provider_manager.execute_with_policy(
                "github",
                lambda: _fetch_org_and_repos(handle, settings.provider_timeout_seconds),
                max_retries=0,
            )
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, res, provider="github", operation="public_signal", job_id=job_id, success=True, latency_ms=lat
            )
            provider_manager.put_cached(
                db, "github", cache_key, f"{_GITHUB_API}/orgs/{handle}", payload, settings.cache_ttl_search_seconds
            )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, res, provider="github", operation="public_signal", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return GitHubCollectionResult(
                status="UNAVAILABLE",
                reason=f"GitHub collection failed ({type(exc).__name__}).",
            )

    if not payload or not payload.get("is_org"):
        return GitHubCollectionResult(
            status="NOT_ATTEMPTED",
            reason="GitHub handle did not resolve to a public organization account.",
        )

    org_info = payload.get("org") or {}
    org_login = str(org_info.get("login") or handle)
    org_html_url = str(org_info.get("html_url") or f"https://github.com/{org_login}")
    blog_url = str(org_info.get("blog") or "").strip()
    blog_domain = (normalize_domain_psl(blog_url).get("registered_domain") if blog_url else None) or None
    domain_corroborated = bool(trusted_domain and blog_domain and blog_domain.lower() == trusted_domain)

    if linked_from_verified_site and domain_corroborated:
        match_reason = f"Linked from verified company website and GitHub organization website matches {trusted_domain}."
    elif linked_from_verified_site:
        match_reason = "Explicitly linked from the verified company website."
    elif domain_corroborated:
        match_reason = f"GitHub organization website field matches verified domain {trusted_domain}."
    else:
        return GitHubCollectionResult(
            status="NOT_ATTEMPTED",
            reason="GitHub organization could not be corroborated against the verified company domain.",
        )

    repos = payload.get("repos") or []
    if not repos:
        return GitHubCollectionResult(
            status="EMPTY",
            organization=org_login,
            organization_url=org_html_url,
            reason="Confirmed GitHub organization has no non-fork, non-archived public repositories.",
        )

    items: list[GitHubRepoSignal] = []
    evidence_ids: list[str] = []
    for repo in repos[:_MAX_REPOS]:
        repo_name = str(repo["name"])
        repo_url = str(repo["url"])
        desc = repo.get("description")
        pushed_at = repo.get("last_pushed_at")
        pushed_label = f"last pushed {pushed_at[:10]}" if pushed_at else "no push date reported"
        excerpt_parts = [
            f"Organization: {org_login}",
            f"Repository: {repo.get('full_name') or repo_name}",
            f"Association: {match_reason}",
            f"Match evidence: {candidate.evidence_id or 'website'}",
            f"Activity: {pushed_label}",
        ]
        if desc:
            excerpt_parts.append(f"Description: {desc}")
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A3_REPUTATION",
            title=f"GitHub repository {org_login}/{repo_name}",
            summary=f"Public non-fork repository for {company_name} ({pushed_label}).",
            url=repo_url,
            source_type="github_repository",
            source_entity=org_login,
            target_entity=company_name,
            provider="github",
            excerpt=" | ".join(excerpt_parts),
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.85,
            related_score_factor="technical_signal",
            is_primary_source=True,
        )
        eid = str(ev.id)
        evidence_ids.append(eid)
        items.append(
            GitHubRepoSignal(
                organization=org_login,
                repository=repo_name,
                full_name=str(repo.get("full_name") or f"{org_login}/{repo_name}"),
                url=repo_url,
                description=desc,
                last_pushed_at=pushed_at,
                match_reason=match_reason,
                evidence_id=eid,
            )
        )

    return GitHubCollectionResult(
        status="COLLECTED",
        organization=org_login,
        organization_url=org_html_url,
        reason=match_reason,
        items=items,
        evidence_ids=evidence_ids,
    )
