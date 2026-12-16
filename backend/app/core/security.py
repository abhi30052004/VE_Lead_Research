from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
import threading
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlparse
from xml.sax.saxutils import escape, quoteattr

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

_password_hasher = PasswordHasher()
DUMMY_PASSWORD_HASH = _password_hasher.hash(secrets.token_urlsafe(24))

ROLE_LEVELS = {
    "viewer": 10,
    "analyst": 20,
    "manager": 30,
    "admin": 40,
    "service": 5,  # strictly scoped to webhook intake only
}

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "169.254.169.254",
    "100.100.100.200",
}

CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

_INJECTION_LINE_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"forget\s+(all\s+)?(previous|prior|your)\s+(instructions?|rules?)", re.IGNORECASE),
    re.compile(r"^\s*(system|assistant|developer)\s*:\s*", re.IGNORECASE),
    re.compile(r"<\|im_start\|>|<\|im_end\|>|\[INST\]|\[/INST\]|<system>|\[SYSTEM\]", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(a|an|in)\s+", re.IGNORECASE),
    re.compile(r"override\s+(safety|policy|system)\s+instructions?", re.IGNORECASE),
]

_PRIVATE_LEAD_KEYS = {
    "contact_email",
    "email",
    "business_email",
    "phone",
    "contact_phone",
    "notes",
    "additional_notes",
    "crm_data",
    "raw_payload",
    "lead_email",
    "lead_phone",
}

_UNSAFE_LEGAL_TERMS = [
    (re.compile(r"\bfraudulent\b", re.IGNORECASE), "high-risk indicator"),
    (re.compile(r"\bfraud\b", re.IGNORECASE), "unverified risk indicator"),
    (re.compile(r"\bscam(mer|s)?\b", re.IGNORECASE), "unverified risk indicator"),
    (re.compile(r"\billegal\b", re.IGNORECASE), "unverified compliance indicator"),
]


class SSRFError(Exception):
    """Raised when a URL violates SSRF safety rules."""


def generate_token(prefix: str = "ve_pat_") -> tuple[str, str]:
    """Generate a personal access token and its SHA-256 hash."""
    raw = f"{prefix}{secrets.token_urlsafe(32)}"
    return raw, hash_token(raw)


def hash_token(raw_token: str) -> str:
    """Hash a token with SHA-256 for storage and constant-time comparison."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_csrf_token(token_hash: str, token_id: str) -> str:
    """Derive a session-bound CSRF token from server-stored token metadata."""
    return hmac.new(token_hash.encode("utf-8"), token_id.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_csrf_token(token_hash: str, token_id: str, provided: str | None) -> bool:
    """Verify a client-supplied CSRF header against the active session in constant time."""
    if not provided or not provided.strip():
        return False
    expected = compute_csrf_token(token_hash, token_id)
    return hmac.compare_digest(provided.strip(), expected)


def hash_password(password: str) -> str:
    """Hash a password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash in constant time."""
    if not password or not password_hash:
        return False
    try:
        return bool(_password_hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def role_satisfies(user_role: str, required_role: str) -> bool:
    """Check RBAC permission. Service tokens are restricted solely to service endpoints."""
    if user_role == "service":
        return required_role == "service"
    if required_role == "service":
        return user_role in ("admin", "service")
    return ROLE_LEVELS.get(user_role, 0) >= ROLE_LEVELS.get(required_role, 999)


TOKEN_SCOPES = ("read", "write", "admin", "mcp:read", "mcp:write")
_IMPLIED_SCOPES = {"write": {"read"}, "mcp:write": {"mcp:read"}, "admin": set(TOKEN_SCOPES)}


def scope_satisfies(scopes: list[str] | None, required: str) -> bool:
    """Scopes only narrow what a token may do; the user's role is always checked as well."""
    return any(required == s or required in _IMPLIED_SCOPES.get(s, ()) for s in scopes or [])


def verify_webhook_hmac(
    payload: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    secret: str,
    tolerance_seconds: int = 300,
) -> tuple[bool, str]:
    """Validate HMAC-SHA256 webhook signature and timestamp tolerance."""
    if not secret:
        return False, "Webhook secret is not configured"
    if not signature_header or not timestamp_header:
        return False, "Missing signature or timestamp header"
    try:
        ts = int(timestamp_header)
    except ValueError:
        return False, "Invalid timestamp header"

    now = int(time.time())
    if abs(now - ts) > tolerance_seconds:
        return False, "Webhook timestamp outside tolerance window"

    sig_value = signature_header.strip()
    if sig_value.startswith("sha256="):
        sig_value = sig_value[7:]

    signed_payload = f"{timestamp_header}.".encode("utf-8") + payload
    expected_with_ts = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if hmac.compare_digest(sig_value.lower(), expected_with_ts.lower()):
        return True, "ok"
    return False, "Signature mismatch"


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (ip.version == 4 and ip in CGNAT_NETWORK)
    )


def resolve_public_addresses(host: str, port: int) -> list[str]:
    addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)))
    if not addresses or any(_is_blocked_ip(address) for address in addresses):
        raise SSRFError("Destination has no exclusively public addresses")
    return addresses


def validate_url_ssrf(url: str, resolve_dns: bool = True) -> str:
    """Validate an external HTTP(S) URL against SSRF targets and private IP ranges."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFError(f"Unsupported URL scheme: {parsed.scheme}")
    if not parsed.netloc or not parsed.hostname:
        raise SSRFError("URL must contain a valid hostname")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URL credentials are not permitted")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFError("Invalid URL port") from exc
    if port is not None and port != (443 if parsed.scheme == "https" else 80):
        raise SSRFError("Only standard public HTTP and HTTPS ports are permitted")

    host = parsed.hostname.lower().rstrip(".")
    if host in BLOCKED_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
        raise SSRFError(f"Blocked internal hostname: {host}")

    # Direct IP literal check
    ip_obj = None
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_blocked_ip(host):
            raise SSRFError(f"Blocked private or reserved IP address: {host}")
        return url.strip()

    if resolve_dns:
        try:
            resolve_public_addresses(host, port or (443 if parsed.scheme == "https" else 80))
        except socket.gaierror:
            # Allow unresolved hostnames to fail gracefully at HTTP fetch time unless literal blocked
            pass
    return url.strip()


def validate_browser_request_url(url: str, *, allow_safe_data_media: bool = False, resolve_dns: bool = True) -> str:
    """
    Enforce SSRF and scheme safety on browser navigation and subresource requests
    (blocks file://, ftp://, javascript:, private/loopback/cloud-metadata IPs, and DNS rebinding).
    """
    raw = (url or "").strip()
    lower = raw.lower()
    if allow_safe_data_media and lower.startswith(("data:image/", "data:font/", "blob:")):
        if lower.startswith("blob:http"):
            # Validate underlying origin of blob:https://... URL
            inner = raw.split(":", 1)[1]
            validate_url_ssrf(inner, resolve_dns=resolve_dns)
        return raw
    return validate_url_ssrf(raw, resolve_dns=resolve_dns)


def sanitize_untrusted_text(text: str, max_len: int = 8000) -> str:
    """Strip prompt-injection patterns from untrusted external web content."""
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        if any(pat.search(line) for pat in _INJECTION_LINE_PATTERNS):
            cleaned_lines.append("[filtered-instruction-like-text]")
        else:
            cleaned_lines.append(line)
    joined = "\n".join(cleaned_lines).strip()
    if len(joined) > max_len:
        return joined[:max_len] + "...[truncated]"
    return joined


def wrap_untrusted_content(source_label: str, text: str, max_len: int = 8000) -> str:
    """Isolate untrusted external content inside explicit XML delimiters."""
    safe = sanitize_untrusted_text(text, max_len=max_len)
    return f'<untrusted_data source={quoteattr(source_label)}>\n{escape(safe)}\n</untrusted_data>'


def filter_private_lead_data(data: dict[str, Any]) -> dict[str, Any]:
    """Strip private lead contact fields before sending payloads to external LLMs."""
    filtered: dict[str, Any] = {}
    for k, v in data.items():
        if k.lower() in _PRIVATE_LEAD_KEYS:
            continue
        if isinstance(v, dict):
            filtered[k] = filter_private_lead_data(v)
        elif isinstance(v, list):
            filtered[k] = [filter_private_lead_data(item) if isinstance(item, dict) else item for item in v]
        else:
            filtered[k] = v
    return filtered


def enforce_legal_safe_language(text: str, quoted_official_excerpts: list[str] | None = None) -> str:
    """Ensure automated report prose uses legally cautious wording unless quoting an official source."""
    if not text:
        return text
    excerpts = [e.lower() for e in (quoted_official_excerpts or []) if e]
    # If text exactly reproduces an official excerpt in quotes, preserve it; otherwise sanitize.
    result = text
    for pat, replacement in _UNSAFE_LEGAL_TERMS:
        def _replace(match: re.Match[str]) -> str:
            start = max(0, match.start() - 40)
            end = min(len(result), match.end() + 40)
            window = result[start:end].lower()
            if any(ex in window or match.group(0).lower() in ex for ex in excerpts) and ('"' in window or "'" in window):
                return match.group(0)
            return replacement

        result = pat.sub(_replace, result)
    return result


class RateLimiter:
    """Sliding-window rate limiter using Redis when reachable, with in-memory fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._redis_client: Any = None
        self._redis_retry_after: float = 0.0

    def _get_redis(self) -> Any:
        settings = get_settings()
        if settings.app_env == "test" or not settings.redis_url.strip():
            return None
        if self._redis_client is not None:
            return self._redis_client
        now = time.monotonic()
        if now < self._redis_retry_after:
            return None
        try:
            from app.services.orchestrator.outbox import create_redis_client

            client = create_redis_client(settings.redis_url, timeout=0.4)
            client.ping()
            self._redis_client = client
            self._redis_retry_after = 0.0
            return client
        except Exception:
            self._redis_retry_after = now + 15.0
            return None

    def allow(self, key: str, limit_per_min: int) -> tuple[bool, int]:
        """Return (allowed, remaining_requests_in_window)."""
        if limit_per_min <= 0:
            return True, 9999

        client = self._get_redis()
        if client is not None:
            try:
                bucket = int(time.time() // 60)
                rkey = f"rl:{key}:{bucket}"
                pipe = client.pipeline(transaction=False)
                pipe.incr(rkey)
                pipe.expire(rkey, 65, nx=True)
                count, _ = pipe.execute()
                allowed = int(count) <= limit_per_min
                return allowed, max(0, limit_per_min - int(count))
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass
                self._redis_client = None
                self._redis_retry_after = time.monotonic() + 15.0

        now = time.time()
        cutoff = now - 60.0
        with self._lock:
            dq = self._windows[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit_per_min:
                return False, 0
            dq.append(now)
            return True, limit_per_min - len(dq)

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
            self._redis_retry_after = 0.0
            if self._redis_client is not None:
                try:
                    self._redis_client.close()
                except Exception:
                    pass
                self._redis_client = None


class LoginBruteForceGuard:
    """Tracks consecutive failed login attempts via Redis (when available) with in-memory fallback."""

    def __init__(self, max_failures: int = 5, lockout_seconds: int = 300) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self._redis_client: Any = None
        self._redis_retry_after: float = 0.0

    def _get_redis(self) -> Any:
        settings = get_settings()
        if settings.app_env == "test" or not settings.redis_url.strip():
            return None
        if self._redis_client is not None:
            return self._redis_client
        now = time.monotonic()
        if now < self._redis_retry_after:
            return None
        try:
            from app.services.orchestrator.outbox import create_redis_client

            client = create_redis_client(settings.redis_url, timeout=0.3)
            client.ping()
            self._redis_client = client
            self._redis_retry_after = 0.0
            return client
        except Exception:
            self._redis_retry_after = now + 15.0
            return None

    def _drop_redis(self, client: Any) -> None:
        try:
            client.close()
        except Exception:
            pass
        self._redis_client = None
        self._redis_retry_after = time.monotonic() + 15.0

    def is_locked(self, key: str) -> bool:
        client = self._get_redis()
        if client is not None:
            try:
                raw = client.get(f"bf:{key}")
                return int(raw or 0) >= self.max_failures
            except Exception:
                self._drop_redis(client)
        now = time.time()
        cutoff = now - self.lockout_seconds
        with self._lock:
            dq = self._failures[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            return len(dq) >= self.max_failures

    def record_failure(self, key: str) -> int:
        client = self._get_redis()
        if client is not None:
            try:
                rkey = f"bf:{key}"
                pipe = client.pipeline(transaction=False)
                pipe.incr(rkey)
                pipe.expire(rkey, self.lockout_seconds, nx=True)
                count, _ = pipe.execute()
                return int(count)
            except Exception:
                self._drop_redis(client)
        now = time.time()
        cutoff = now - self.lockout_seconds
        with self._lock:
            dq = self._failures[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            dq.append(now)
            return len(dq)

    def clear(self, key: str) -> None:
        client = self._get_redis()
        if client is not None:
            try:
                client.delete(f"bf:{key}")
            except Exception:
                self._drop_redis(client)
        with self._lock:
            self._failures.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._redis_retry_after = 0.0
            if self._redis_client is not None:
                try:
                    self._redis_client.close()
                except Exception:
                    pass
                self._redis_client = None


rate_limiter = RateLimiter()
login_guard = LoginBruteForceGuard()
