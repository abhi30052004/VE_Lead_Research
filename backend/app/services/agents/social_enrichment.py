"""Bounded public social collection, with independent section outcomes and provenance."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from app.schemas.research import SocialCollectedItem, SocialSectionOutcome
from app.services.providers.search import SearchBudgetExceeded, SearchUnavailable, SearchHit
from app.services.providers.source_roles import normalize_platform_url

SECTIONS = ("about", "contacts", "posts")
SECTION_PATHS = {
    "linkedin": ("/about/", "/people/", "/posts/"),
    "facebook": ("/about", "/about", "/posts"),
    "youtube": ("/about", "/about", "/videos"),
}
POST_PATH = re.compile(r"/(?:posts/[^/]+|status/\d+|p/[^/]+|reel/[^/]+|watch|shorts/[^/]+)|[?&]v=", re.I)
CONTACT_LINE = re.compile(r"@|\b(?:CEO|CTO|CFO|founder|director|head of|president|contact|phone|email)\b", re.I)
BUSINESS_ROLE = re.compile(r"\b(?:CEO|CTO|CFO|founder|director|head of|president)\b", re.I)


def is_business_lead(hit, profile, company_name):
    """Personal search excerpts must explicitly name the employer and a business role."""
    parsed = urlparse(hit.url)
    return bool(profile.platform == "linkedin" and parsed.scheme in ("http", "https")
                and (parsed.hostname or "").lower() in ("linkedin.com", "www.linkedin.com")
                and parsed.path.startswith("/in/") and BUSINESS_ROLE.search(hit.snippet)
                and re.search(rf"(?<!\w){re.escape(company_name)}(?!\w)", hit.snippet, re.I))


def same_profile(url, profile):
    match = normalize_platform_url(url)
    target = normalize_platform_url(profile.url)
    return bool(match and target and match.platform == target.platform and match.canonical_url.casefold() == target.canonical_url.casefold())


def belongs_to_profile(url, profile):
    if same_profile(url, profile):
        return True
    parsed = urlparse(url)
    # LinkedIn post permalinks encode the publishing organization's slug.
    return bool(profile.platform == "linkedin" and parsed.scheme in ("http", "https")
                and (parsed.hostname or "").lower() in ("linkedin.com", "www.linkedin.com")
                and profile.handle and parsed.path.lower().startswith(f"/posts/{profile.handle.lower()}_"))


def page_failure(page):
    if page is None:
        return "FAILED", "No page response was returned."
    code = page.status_code
    if code == 429:
        return "RATE_LIMITED", "Rate limit reached."
    if code in (404, 410) or getattr(page, "page_status", None) == "NOT_FOUND":
        return "NOT_FOUND", "The requested page does not exist."
    path = urlparse(page.final_url or page.url).path
    if code == 401 or re.search(r"/(?:login|signin|authwall|uas/login|accounts/login)(?:/|$)", path, re.I) or (
        len(page.text.strip()) < 400 and re.search(r"sign\s+in|log\s+in|join\s+linkedin|create\s+an\s+account", page.text, re.I)
    ):
        return "LOGIN_WALL", "Login is required to read this section."
    if page.page_status == "ROBOTS_DISALLOWED":
        return "RESTRICTED", "The site's robots rules disallow automated collection."
    if code in (403, 451) or page.page_status == "BLOCKED":
        return "RESTRICTED", "The site blocked automated access."
    if not 200 <= code < 300 or page.page_status == "INACCESSIBLE":
        return "FAILED", "The page could not be retrieved."
    if len(page.text.strip()) < 80:
        return "FAILED", "The page did not contain enough readable content."
    return None


def parse_date(value):
    try:
        date = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date
    except (TypeError, ValueError):
        return None


def enrich_profiles(profiles, *, db, company_id, job_id, company_name, domain, budget,
                    fetch, search, evidence, manager, details, matches_entity, seed_evidence=()):
    evidence_ids = []
    hits_out = []
    budget_exhausted = False
    search_available = True
    cache = {}
    blocked_platforms = {}

    def read(url, platform):
        if url in cache:
            return cache[url]
        if platform in blocked_platforms:
            return None, blocked_platforms[platform]
        if budget is not None and not budget.spend("pages"):
            return None, ("BUDGET_SKIPPED", "Page collection budget reached.")
        try:
            page = fetch(db, url, job_id=job_id)
            failure = page_failure(page)
        except Exception:
            page, failure = None, ("FAILED", "The page request failed.")
        error = None if not failure else {
            "LOGIN_WALL": "401 login required", "RESTRICTED": "403 blocked",
            "NOT_FOUND": "404 not found", "RATE_LIMITED": "429 rate limit",
        }.get(failure[0], failure[1])
        manager.finalize_reservation(db, None, provider=platform, operation="social_profile", job_id=job_id,
                                     success=failure is None, error=error, affect_health=False)
        cache[url] = page, failure
        if failure and failure[0] in ("LOGIN_WALL", "RESTRICTED", "RATE_LIMITED"):
            blocked_platforms[platform] = failure
        return page, failure

    def save(profile, section, text, url, method, provider, published=None):
        text = text.strip()[:1100]
        if not text or any(i.section == section and i.url == url and i.text == text for i in profile.collected):
            return
        ev = evidence(db, company_id=company_id, job_id=job_id, agent="A3_REPUTATION",
                      title=f"{profile.platform.title()} {section}: {company_name}",
                      summary=f"{section.title()} collected via {method}. {text[:600]}",
                      url=url, excerpt=text, source_type=f"social_{'search' if method == 'Indexed search excerpt' else 'profile'}_{profile.platform}_{section}",
                      provider=provider, verification_status="PARTIALLY_VERIFIED", confidence=0.6 if method == "Indexed search excerpt" else 0.75,
                      is_primary_source=method != "Indexed search excerpt", published_at=parse_date(published),
                      related_score_factor="social_presence")
        evidence_ids.append(str(ev.id))
        profile.collected.append(SocialCollectedItem(section=section, text=text, url=url, method=method,
                                retrieved_at=datetime.now(timezone.utc).isoformat(), published_at=published, evidence_id=str(ev.id)))

    eligible = sorted(
        (p for p in profiles if p.ownership_status != "INCONSISTENT"),
        key=lambda p: 0 if p.platform == "linkedin" else 1,
    )[:6]
    # Discovery snippets are already paid for and evidenced. Reuse their original provenance.
    for profile in eligible:
        for ev in seed_evidence:
            if not (getattr(ev, "source_type", "") or "").startswith("social_search_") or getattr(ev, "verification_status", "") == "CONFLICTING":
                continue
            snippet = getattr(ev, "excerpt", "") or ""
            hit = SearchHit(title=ev.title, url=ev.url, snippet=snippet, provider=getattr(ev, "provider", None) or "unknown")
            if not snippet or not same_profile(ev.url, profile) or not matches_entity(hit, company_name, domain) or POST_PATH.search(ev.url):
                continue
            timestamp = getattr(ev, "retrieved_at", None)
            for section in ("about", "contacts") if CONTACT_LINE.search(snippet) else ("about",):
                profile.collected.append(SocialCollectedItem(section=section, text=snippet, url=ev.url,
                    method="Indexed search excerpt", retrieved_at=timestamp.isoformat() if timestamp else datetime.now(timezone.utc).isoformat(), evidence_id=str(ev.id)))
            profile.about_summary = profile.about_summary or snippet[:300]
            evidence_ids.append(str(ev.id))

    section_searches = {}

    def search_section(section):
        nonlocal budget_exhausted, search_available
        if section in section_searches:
            return section_searches[section]
        clauses = []
        for profile in eligible:
            path = urlparse(profile.url).path
            if profile.platform == "linkedin":
                if section == "posts":
                    path = "/posts/"
                elif section == "contacts":
                    path = "/in/"
            clauses.append(f"site:{urlparse(profile.url).netloc}{path}")
        query = f'"{company_name}" ({" OR ".join(dict.fromkeys(clauses))}) ' + {
            "about": "about company", "contacts": "contact email founder director", "posts": "posts updates",
        }[section]
        agent = "A3_SOCIAL" if section in ("contacts", "posts") else "A3_REPUTATION"
        result = ([], None)
        if budget is not None and not budget.acquire_search(query, agent=agent):
            budget_exhausted = True
            result = ([], ("BUDGET_SKIPPED", "Search fallback budget reached."))
        else:
            try:
                result = (search(db, query, job_id=job_id, max_results=10), None)
            except SearchBudgetExceeded:
                budget_exhausted = True
                result = ([], ("BUDGET_SKIPPED", "Search fallback budget reached."))
            except SearchUnavailable:
                search_available = False
                result = ([], ("UNAVAILABLE", "Search fallback is unavailable."))
        section_searches[section] = result
        return result

    # Each section gets a turn across platforms before moving on to the next section.
    for section_index, section in enumerate(SECTIONS):
        for profile in eligible:
            outcome = SocialSectionOutcome(section=section)
            profile.sections.append(outcome)
            suffix = SECTION_PATHS.get(profile.platform, ("", "", ""))[section_index]
            url = profile.url.rstrip("/") + suffix
            page, failure = read(url, profile.platform)
            if section == "about" and url.rstrip("/") != profile.url.rstrip("/") and failure and failure[0] == "NOT_FOUND":
                base_page, base_failure = read(profile.url, profile.platform)
                if not base_failure or base_failure[0] != "NOT_FOUND":
                    url = profile.url
                    page, failure = base_page, base_failure
            outcome.direct_status = failure[0] if failure else "EXTRACTED"
            outcome.reason = failure[1] if failure else None
            if not failure and not same_profile(page.final_url or page.url, profile):
                failure = ("FAILED", "The page redirected to a different profile.")
                outcome.direct_status, outcome.reason = failure
            if not failure:
                if section == "about":
                    extracted = details(page.title, page.meta_description, page.text, None)
                    profile.about_summary = extracted["about_summary"]
                    profile.follower_signal = extracted["follower_signal"] or profile.follower_signal
                    profile.employee_signal = extracted["employee_signal"] or profile.employee_signal
                    save(profile, section, page.text[:1100], page.final_url or url, "Public page", page.provider)
                    clean_domain = (domain or "").lower().removeprefix("www.")
                    if clean_domain and re.search(rf"(?<![\w.-]){re.escape(clean_domain)}(?![\w.-])", page.text.lower()):
                        profile.links_to_official_domain = profile.verified = True
                        profile.ownership_status = "VERIFIED_OWNERSHIP"
                elif section == "contacts":
                    lines = [line.strip() for line in page.text.splitlines() if CONTACT_LINE.search(line)]
                    contacts = list(dict.fromkeys([*page.emails, *page.phones, *lines]))
                    if contacts:
                        save(profile, section, "\n".join(contacts)[:1100], page.final_url or url, "Public page", page.provider)
                else:
                    post_urls = list(dict.fromkeys(link for link in page.relevant_links
                                if POST_PATH.search(link) and belongs_to_profile(link, profile)))[:5]
                    for post_url in post_urls:
                        post, post_failure = read(post_url, profile.platform)
                        if not post_failure and belongs_to_profile(post.final_url or post.url, profile):
                            save(profile, section, post.text, post.final_url or post_url, "Public post", post.provider, post.published_at)
                        elif post_failure:
                            outcome.reason = post_failure[1]

            if not any(item.section == section for item in profile.collected):
                hits, search_failure = search_section(section)
                if search_failure:
                    outcome.status = search_failure[0]
                    outcome.reason = (outcome.reason + " " if outcome.reason else "") + search_failure[1]
                for hit in hits:
                    attributable = belongs_to_profile(hit.url, profile) or (section == "contacts" and is_business_lead(hit, profile, company_name))
                    if not matches_entity(hit, company_name, domain) or not attributable:
                        continue
                    if section == "posts" and not POST_PATH.search(hit.url):
                        continue
                    if section == "contacts" and not CONTACT_LINE.search(hit.snippet):
                        continue
                    if not hit.snippet:
                        continue
                    save(profile, section, hit.snippet, hit.url, "Indexed search excerpt", hit.provider,
                         hit.published_at if section == "posts" else None)
                    hits_out.append(hit)
                    if section == "about" and not profile.about_summary:
                        profile.about_summary = hit.snippet[:300]
            items = [item for item in profile.collected if item.section == section]
            if items:
                outcome.status = "PARTIAL" if failure or all(i.method == "Indexed search excerpt" for i in items) else "COLLECTED"
            elif outcome.status == "NOT_ATTEMPTED":
                outcome.status = failure[0] if failure else "NOT_FOUND"
                outcome.reason = outcome.reason or "No attributable public details were found for this section."

    for profile in eligible:
        dated_posts = [i for i in profile.collected if i.section == "posts" and parse_date(i.published_at)]
        dated_posts.sort(key=lambda i: parse_date(i.published_at), reverse=True)
        profile.collected.sort(key=lambda item: (SECTIONS.index(item.section),
                               -(parse_date(item.published_at).timestamp() if parse_date(item.published_at) else 0)))
        if dated_posts:
            latest = dated_posts[0]
            profile.latest_post = f"Most recent post found ({latest.published_at}): {latest.text[:220]} — {latest.url}"
        else:
            profile.latest_post = None
        if profile.collected:
            profile.fetch_status = "EXTRACTED" if all(s.status == "COLLECTED" for s in profile.sections) else "PARTIAL"
        else:
            status = profile.sections[0].direct_status
            profile.fetch_status = status if status in ("RESTRICTED", "LOGIN_WALL", "NOT_FOUND", "RATE_LIMITED", "FAILED") else "NOT_ATTEMPTED"
    return evidence_ids, hits_out, budget_exhausted, search_available
