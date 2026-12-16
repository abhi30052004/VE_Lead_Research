from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlparse
from xml.sax.saxutils import escape, quoteattr

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

_password_hasher = PasswordHasher()
DUMMY_PASSWORD_HASH = _password_hasher.hash(secrets.token_urlsafe(24))
_EPHEMERAL_JWT_SECRET = secrets.token_urlsafe(48)
ALLOWED_JWT_ALGORITHMS = ("HS256",)


class JWTValidationError(Exception):
    """Raised when a JWT fails signature, algorithm, issuer, audience, or expiration checks."""

ROLE_LEVELS = {
    "viewer": 10,
    "user": 20,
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
    """Generate a random token and its SHA-256 hash."""
    raw = f"{prefix}{secrets.token_urlsafe(32)}"
    return raw, hash_token(raw)


def hash_token(raw_token: str) -> str:
    """Hash a token with SHA-256 for storage and constant-time comparison."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def get_jwt_signing_key() -> bytes:
    """Return the configured HMAC-SHA256 JWT signing key or a process-local random fallback."""
    configured = get_settings().jwt_secret_key.strip()
    secret = configured if configured else _EPHEMERAL_JWT_SECRET
    return secret.encode("utf-8")


def create_access_jwt(
    *,
    user_id: uuid.UUID | str,
    session_id: uuid.UUID | str,
    role: str,
    scopes: list[str],
    ttl_seconds: int | None = None,
    jti: str | None = None,
) -> tuple[str, str, int]:
    """Mint a signed HS256 JWT access token with strict iss/aud/exp/iat/jti/sid claims."""
    settings = get_settings()
    now = int(time.time())
    lifetime = ttl_seconds if ttl_seconds is not None else settings.access_token_ttl_minutes * 60
    exp = now + max(1, int(lifetime))
    token_jti = jti or uuid.uuid4().hex
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": token_jti,
        "role": role,
        "scopes": list(scopes),
        "token_use": "access",
        "iat": now,
        "exp": exp,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(get_jwt_signing_key(), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}", token_jti, exp


def decode_access_jwt(token: str) -> dict[str, Any]:
    """Validate an HS256 JWT access token (algorithm, signature, issuer, audience, expiration)."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or not all(parts):
        raise JWTValidationError("Malformed access token")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        provided_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise JWTValidationError("Invalid access token encoding") from exc

    if not isinstance(header, dict) or header.get("alg") not in ALLOWED_JWT_ALGORITHMS or header.get("typ") != "JWT":
        raise JWTValidationError("Unsupported JWT algorithm or type")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(get_jwt_signing_key(), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise JWTValidationError("Invalid access token signature")

    if not isinstance(payload, dict):
        raise JWTValidationError("Invalid JWT payload")

    settings = get_settings()
    if payload.get("iss") != settings.jwt_issuer:
        raise JWTValidationError("Invalid access token issuer")
    if payload.get("aud") != settings.jwt_audience:
        raise JWTValidationError("Invalid access token audience")
    if payload.get("token_use") != "access":
        raise JWTValidationError("Invalid token usage claim")

    now = int(time.time())
    exp = payload.get("exp")
    iat = payload.get("iat")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise JWTValidationError("Missing access token expiration")
    if not isinstance(iat, (int, float)) or isinstance(iat, bool):
        raise JWTValidationError("Missing access token issued-at claim")
    if now >= int(exp):
        raise JWTValidationError("Access token has expired")
    if not payload.get("sub") or not payload.get("sid") or not payload.get("jti"):
        raise JWTValidationError("Access token missing required subject or session claims")
    return payload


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


def validate_password_strength(password: str) -> list[str]:
    """Validate basic password bounds without enforcing rigid character-class restrictions."""
    issues: list[str] = []
    if not password:
        issues.append("a password")
    elif len(password) > 256:
        issues.append("at most 256 characters")
    return issues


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
