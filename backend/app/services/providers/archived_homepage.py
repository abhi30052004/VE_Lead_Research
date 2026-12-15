"""Reads one archived copy of the company's homepage, about three years old, from the Wayback Machine.

It reports what that copy says. It never concludes that the company was renamed: the domain may have had another owner.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import validate_url_ssrf
from app.services.pipeline.normalization import normalize_company_name, normalize_domain_psl
from app.services.providers.crawl import extract_page_signals
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)

SOURCE_TYPE = "archived_homepage"
_HEADERS = {"User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-archive-check)"}
_TIMEOUT_SECONDS = 20  # per request; archived pages took 6 to 8 seconds when measured
_MAX_REQUESTS = 4  # the archive answers with a redirect to the nearest copy, and a saved page may redirect too
_MAX_SECONDS = 40
_MAX_BYTES = 2_000_000
_READS_PER_MINUTE = 3  # the archive refused connections after about 30 requests in a few minutes
_PAUSE_SECONDS = 600  # after a failure, leave the archive alone
_TARGET_AGE = timedelta(days=3 * 365)
_MIN_AGE = timedelta(days=365)
_COPY_URL = re.compile(r"^https?://web\.archive\.org/web/(\d{14})(?:[a-z]{2}_)?/(.+)$")

_lock = threading.Lock()
_recent_reads: deque[float] = deque()
_paused_until = 0.0


@dataclass
class ArchivedHomepage:
    copied_at: str  # YYYY-MM-DD
    url: str
    title: str = ""
    description: str = ""
    names_company: bool = False
    forwarded_to: str = ""  # another company's or brand's domain the address led to at that time


def _compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def _may_read_now() -> bool:
    """Kept apart from the shared circuit breaker, so a refused page never blocks the basic archive check."""
    now = time.monotonic()
    with _lock:
        while _recent_reads and _recent_reads[0] < now - 60:
            _recent_reads.popleft()
        if now < _paused_until or len(_recent_reads) >= _READS_PER_MINUTE:
            return False
        _recent_reads.append(now)
        return True


def _pause() -> None:
    global _paused_until
    with _lock:
        _paused_until = time.monotonic() + _PAUSE_SECONDS


def _fetch(domain: str, now: datetime) -> dict[str, str] | None:
    started = time.monotonic()
    url = f"https://web.archive.org/web/{(now - _TARGET_AGE).strftime('%Y%m%d')}id_/https://{domain}/"  # id_ = as saved, no toolbar
    with httpx.Client(timeout=_TIMEOUT_SECONDS, follow_redirects=False, trust_env=False, headers=_HEADERS) as client:
        for _ in range(_MAX_REQUESTS):
            if time.monotonic() - started > _MAX_SECONDS:
                break
            validate_url_ssrf(url, resolve_dns=False)
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    copy = _COPY_URL.match(urljoin(url, response.headers.get("location", "")))
                    if copy is None:
                        return None
                    stamp, original = copy[1], copy[2]
                    if datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc) > now - _MIN_AGE:
                        return None
                    target = normalize_domain_psl(original)["registered_domain"]
                    if target != normalize_domain_psl(domain)["registered_domain"]:
                        return {"stamp": stamp, "url": f"https://web.archive.org/web/{stamp}/https://{domain}/", "forwarded_to": target or ""}
                    url = f"https://web.archive.org/web/{stamp}id_/{original}"
                    continue
                if 400 <= response.status_code < 500 and response.status_code != 429:
                    return None  # no copy, or the saved copy is itself an error page
                response.raise_for_status()
                copy = _COPY_URL.match(url)
                if copy is None:
                    return None
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) >= _MAX_BYTES:
                        break
                html = body[:_MAX_BYTES].decode(response.encoding or "utf-8", errors="replace")
            page = extract_page_signals(copy[2], copy[2], 200, html)
            if page.page_status == "BLOCKED" or not page.title:
                return None
            return {"stamp": copy[1], "url": f"https://web.archive.org/web/{copy[1]}/{copy[2]}", "title": page.title,
                    "description": page.meta_description, "text": page.text}
    raise TimeoutError("The archive did not return the page within the request limit")


def read_archived_homepage(
    db: Session, domain: str, company_name: str, *, job_id: uuid.UUID | None = None,
) -> ArchivedHomepage | None:
    """The archived copy, or None when there is none or it could not be read. A failure never stops the research."""
    settings = get_settings()
    key = f"homepage:{domain}"
    saved = provider_manager.get_cached(db, "wayback", key)
    if saved is not None:
        provider_manager.finalize_reservation(
            db, None, provider="wayback", operation="archived_homepage", job_id=job_id, success=True, cached=True)
    else:
        if not provider_manager.is_provider_allowed("wayback")[0] or provider_manager.is_circuit_open("wayback")[0] or not _may_read_now():
            return None
        reservation = provider_manager.reserve_quota(db, "wayback", job_id=job_id, units=1)
        if reservation is None:
            return None
        started, error, found = time.perf_counter(), None, None
        try:
            found = _fetch(domain, datetime.now(timezone.utc))
        except Exception as exc:
            _pause()
            error = str(exc) or type(exc).__name__
            logger.warning("Archived homepage could not be read: %s", type(exc).__name__)
        provider_manager.finalize_reservation(
            db, reservation, provider="wayback", operation="archived_homepage", job_id=job_id, success=error is None,
            latency_ms=int((time.perf_counter() - started) * 1000), error=error)
        if error is not None:
            return None
        saved = found or {}
        provider_manager.put_cached(db, "wayback", key, domain, saved, settings.cache_ttl_archive_seconds)
    if not saved.get("stamp"):
        return None
    text = _compact(" ".join(saved.get(part, "") for part in ("title", "description", "text")))
    names = [_compact(normalize_company_name(company_name)), _compact(normalize_domain_psl(domain)["stem"] or "")]
    stamp = saved["stamp"]
    return ArchivedHomepage(
        copied_at=f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}", url=saved["url"], title=saved.get("title", ""),
        description=saved.get("description", ""), names_company=any(name and name in text for name in names),
        forwarded_to=saved.get("forwarded_to", ""),
    )


def describe_archived_homepage(copy: ArchivedHomepage, title_today: str = "") -> str:
    if copy.forwarded_to:
        return f"On {copy.copied_at} this address led to {copy.forwarded_to}."
    sentences = [f"The homepage saved on {copy.copied_at} had the title \"{copy.title}\"."]
    if copy.description and copy.description != copy.title:
        sentences.append(f"Its description was \"{copy.description}\".")
    if not copy.names_company:
        sentences.append("The text of that copy does not name the company. The site may have had another name or another owner then.")
    if title_today:
        sentences.append("The title is the same today." if title_today == copy.title else f"Today the title is \"{title_today}\".")
    return " ".join(sentences)
