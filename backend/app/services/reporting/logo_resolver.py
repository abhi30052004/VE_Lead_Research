"""Secure, identity-validated, cached company logo resolver with initials fallback."""
from __future__ import annotations

import ipaddress
import io
import re
import socket
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from app.schemas.reports import CompanyReport

_MAX_LOGO_BYTES = 1_500_000
_REQUEST_TIMEOUT_SEC = 2.5
_CACHE_TTL_SEC = 3600.0
_MIN_IMAGE_DIM = 16
_ALLOWED_IMAGE_FORMATS = {"PNG", "JPEG", "JPG", "WEBP", "ICO", "GIF", "BMP"}

_CACHE_LOCK = threading.Lock()
_LOGO_CACHE: dict[str, tuple[float, ResolvedLogo]] = {}


@dataclass(frozen=True)
class ResolvedLogo:
    image_bytes: bytes | None
    mime_type: str | None
    source_url: str | None
    width: int | None
    height: int | None
    initials: str
    is_placeholder: bool


def compute_initials(company_name: str) -> str:
    """Compute 1-2 uppercase initials for neutral company fallback badges."""
    cleaned = re.sub(r"[^\w\s]", " ", company_name or "").strip()
    parts = [p for p in cleaned.split() if p]
    if not parts:
        return "CO"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return f"{parts[0][0]}{parts[1][0]}".upper()


def render_initials_badge_png(initials: str, size: int = 96) -> bytes:
    """Render a clean neutral PNG badge with company initials."""
    img = Image.new("RGBA", (size, size), (241, 245, 249, 255))  # #F1F5F9
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [(1, 1), (size - 2, size - 2)],
        radius=max(10, size // 6),
        fill=(241, 245, 249, 255),
        outline=(203, 213, 225, 255),  # #CBD5E1
        width=2,
    )
    font = ImageFont.load_default()
    bbox = draw.textbbox((0, 0), initials, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((size - tw) / 2, (size - th) / 2), initials, fill=(51, 65, 85, 255), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _normalize_host(host: str | None) -> str:
    return (host or "").strip().lower().removeprefix("www.")


def is_safe_public_url(url: str) -> bool:
    """Validate URL scheme and reject private/loopback/link-local/reserved destinations."""
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                return False
    except OSError:
        # DNS may be unavailable in offline/test environments; allow hostname validation to proceed safely.
        return True
    return True


def _host_matches_domain(url: str, verified_domain: str) -> bool:
    host = _normalize_host(urlsplit(url).hostname)
    target = _normalize_host(verified_domain)
    if not host or not target:
        return False
    return host == target or host.endswith(f".{target}")


def _extract_verified_domain(report: CompanyReport) -> str | None:
    if report.company.domain:
        domain = _normalize_host(report.company.domain)
        if "." in domain:
            return domain
    for source in report.sources:
        if source.direct_link and source.source_type == "official_website" and source.status in {"VERIFIED", "PARTIALLY_VERIFIED"}:
            host = _normalize_host(urlsplit(source.url).hostname)
            if "." in host:
                return host
    return None


def _validate_and_normalize_image(raw_bytes: bytes) -> tuple[bytes, int, int] | None:
    """Verify image integrity via Pillow and convert to PNG preserving colors and aspect ratio."""
    if not raw_bytes or len(raw_bytes) > _MAX_LOGO_BYTES:
        return None
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt not in _ALLOWED_IMAGE_FORMATS:
                return None
            probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            width, height = img.size
            if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM:
                return None
            # Reject extreme banners (e.g. 1200x40 hero strips)
            aspect = max(width, height) / max(1, min(width, height))
            if aspect > 6.0:
                return None
            converted = img.convert("RGBA") if img.mode not in {"RGB", "RGBA"} else img
            out = io.BytesIO()
            converted.save(out, format="PNG")
            return out.getvalue(), width, height
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def _discover_logo_urls_from_html(base_url: str, html: str, verified_domain: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    candidates: list[str] = []
    for link in soup.find_all("link"):
        rel = " ".join(link.get("rel") or []).lower()
        href = (link.get("href") or "").strip()
        if href and any(token in rel for token in ("apple-touch-icon", "icon", "shortcut icon")):
            candidates.append(urljoin(base_url, href))
    for meta in soup.find_all("meta"):
        prop = (meta.get("property") or meta.get("name") or "").lower()
        content = (meta.get("content") or "").strip()
        if content and prop in {"og:logo", "og:image", "twitter:image"} and "logo" in content.lower():
            candidates.append(urljoin(base_url, content))
    deduped: list[str] = []
    for url in candidates:
        if url not in deduped and is_safe_public_url(url) and _host_matches_domain(url, verified_domain):
            deduped.append(url)
    return deduped


def _fetch_bytes(client: httpx.Client, url: str) -> tuple[bytes, str] | None:
    if not is_safe_public_url(url):
        return None
    try:
        with client.stream("GET", url, follow_redirects=True) as resp:
            if resp.status_code != 200:
                return None
            if not is_safe_public_url(str(resp.url)):
                return None
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > _MAX_LOGO_BYTES:
                    return None
                chunks.append(chunk)
            return b"".join(chunks), (resp.headers.get("content-type") or "").lower()
    except (httpx.HTTPError, ValueError):
        return None


def resolve_company_logo(report: CompanyReport, *, allow_network: bool = True) -> ResolvedLogo:
    """Resolve and cache a validated official company logo, or return a neutral initials placeholder."""
    initials = compute_initials(report.company.name)
    placeholder = ResolvedLogo(
        image_bytes=None,
        mime_type=None,
        source_url=None,
        width=None,
        height=None,
        initials=initials,
        is_placeholder=True,
    )

    verified_domain = _extract_verified_domain(report)
    if not verified_domain:
        return placeholder

    # Do not fetch a logo if company identity is explicitly conflicting with zero verified website
    if report.scores and report.scores.identity_confidence < 15:
        has_verified_site = any(
            s.source_type == "official_website" and s.status == "VERIFIED"
            for s in report.sources
        )
        if not has_verified_site:
            return placeholder

    cache_key = f"{verified_domain}:{initials}"
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _LOGO_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]

    if not allow_network:
        return placeholder

    candidate_urls: list[str] = [
        f"https://{verified_domain}/apple-touch-icon.png",
        f"https://{verified_domain}/favicon.ico",
    ]
    base_url = f"https://{verified_domain}/"

    resolved = placeholder
    try:
        with httpx.Client(timeout=_REQUEST_TIMEOUT_SEC, headers={"User-Agent": "VE-LeadResearch-ReportExport/1.0"}) as client:
            # First inspect homepage HTML for official icon/logo tags on the same verified domain
            homepage_res = _fetch_bytes(client, base_url)
            if homepage_res:
                body, ctype = homepage_res
                if "html" in ctype or b"<html" in body[:512].lower():
                    html_candidates = _discover_logo_urls_from_html(
                        base_url, body.decode("utf-8", errors="ignore"), verified_domain
                    )
                    candidate_urls = html_candidates + [u for u in candidate_urls if u not in html_candidates]

            for url in candidate_urls[:6]:
                if not _host_matches_domain(url, verified_domain):
                    continue
                fetched = _fetch_bytes(client, url)
                if not fetched:
                    continue
                img_bytes, _ = fetched
                validated = _validate_and_normalize_image(img_bytes)
                if validated:
                    png_bytes, width, height = validated
                    resolved = ResolvedLogo(
                        image_bytes=png_bytes,
                        mime_type="image/png",
                        source_url=url,
                        width=width,
                        height=height,
                        initials=initials,
                        is_placeholder=False,
                    )
                    break
    except Exception:
        resolved = placeholder

    with _CACHE_LOCK:
        _LOGO_CACHE[cache_key] = (now, resolved)
    return resolved


def clear_logo_cache() -> None:
    """Clear the in-memory logo cache (primarily for testing)."""
    with _CACHE_LOCK:
        _LOGO_CACHE.clear()
