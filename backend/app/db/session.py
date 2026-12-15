from __future__ import annotations

import threading
import time
import urllib.parse
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any, TypeVar

from fastapi import Request
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, InterfaceError, InvalidatePoolError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.logging import get_logger, mask_secrets

logger = get_logger(__name__)
T = TypeVar("T")

_LOCAL_DB_HOSTS = {"", "localhost", "127.0.0.1", "::1", "postgres", "db", "0.0.0.0"}
_TRANSIENT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "connection",
    "closed",
    "reset",
    "eof",
    "compute",
    "starting",
    "temporarily unavailable",
    "could not translate host name",
    "getaddrinfo",
    "ssl",
    "broken pipe",
    "server closed",
    "admin shutdown",
    "too many clients",
)

# A connection used this recently is trusted; testing it again costs a full trip to the database.
_PING_AFTER_IDLE_SECONDS = 30.0

_engine_lock = threading.Lock()
_engine: Engine | None = None
_SessionFactory = sessionmaker(autoflush=False, autocommit=False, expire_on_commit=False)


class _LazySessionLocal:
    """Thread-safe lazy session factory bound to the active Neon engine on first use."""

    def __call__(self, **kwargs: Any) -> Session:
        eng = get_engine()
        return _SessionFactory(bind=eng, **kwargs)

    def configure(self, **kwargs: Any) -> None:
        _SessionFactory.configure(**kwargs)


SessionLocal = _LazySessionLocal()


def normalize_database_url(url: str) -> str:
    """Validate a Neon PostgreSQL connection string and normalize to psycopg v3 driver."""
    raw = (url or "").strip()
    if not raw:
        raise RuntimeError("Neon PostgreSQL URL is not configured. Never fall back to a local database.")
    lowered = raw.lower()
    if lowered.startswith("sqlite"):
        raise RuntimeError("SQLite is prohibited. Configure Neon PostgreSQL DATABASE_URL and DIRECT_DATABASE_URL.")
    if not lowered.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("Unsupported database scheme. Neon PostgreSQL (postgresql+psycopg://) is required.")

    host = (urllib.parse.urlparse(raw).hostname or "").lower()
    if host in _LOCAL_DB_HOSTS:
        raise RuntimeError(f"Local database host '{host or 'empty'}' is prohibited. Use Neon PostgreSQL.")

    if raw.startswith("postgres://"):
        return "postgresql+psycopg://" + raw[len("postgres://") :]
    if raw.startswith("postgresql://"):
        return "postgresql+psycopg://" + raw[len("postgresql://") :]
    return raw


def build_connect_args(url: str, *, connect_timeout: int, application_name: str = "ve-lead-research") -> dict[str, Any]:
    """Build Neon-safe psycopg connection arguments enforcing SSL and bounded connect timeout."""
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    sslmode = (qs.get("sslmode", [""])[0] or "").strip().lower()
    if sslmode not in ("require", "verify-ca", "verify-full"):
        sslmode = "require"
    return {
        "sslmode": sslmode,
        "connect_timeout": connect_timeout,
        "application_name": application_name,
    }


def _create_engine(database_url: str | None = None, *, direct: bool = False) -> Engine:
    settings = get_settings()
    raw_url = database_url if database_url is not None else (
        settings.direct_database_url if direct else settings.database_url
    )
    url = normalize_database_url(raw_url)
    connect_args = build_connect_args(url, connect_timeout=settings.db_connect_timeout_seconds)

    if direct:
        return create_engine(
            url,
            poolclass=NullPool,
            pool_pre_ping=True,
            connect_args=connect_args,
            future=True,
        )

    engine = create_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=settings.db_pool_recycle_seconds,
        connect_args=connect_args,
        future=True,
    )
    _ping_idle_connections(engine)
    return engine


def _ping_idle_connections(engine: Engine) -> None:
    """Like pool_pre_ping, but only for connections that sat unused long enough for Neon to have dropped them."""

    @event.listens_for(engine, "checkin")
    def _mark_idle(_dbapi_connection: Any, record: Any) -> None:
        record.info["idle_since"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def _ping_if_idle(dbapi_connection: Any, record: Any, _proxy: Any) -> None:
        idle_since = record.info.get("idle_since")
        if idle_since is None or time.monotonic() - idle_since < _PING_AFTER_IDLE_SECONDS:
            return
        try:
            engine.dialect.do_ping(dbapi_connection)
        except Exception as exc:
            raise InvalidatePoolError("Idle database connection was dropped; reconnecting") from exc


def create_direct_engine(database_url: str | None = None) -> Engine:
    """Create a NullPool Neon engine over DIRECT_DATABASE_URL for migrations and schema checks."""
    return _create_engine(database_url, direct=True)


def get_engine() -> Engine:
    """Return the lazily initialized pooled Neon engine for FastAPI and Celery workers."""
    global _engine
    if _engine is not None:
        return _engine
    with _engine_lock:
        if _engine is None:
            _engine = _create_engine(direct=False)
            _SessionFactory.configure(bind=_engine)
        return _engine


def dispose_engine(*, close: bool = True) -> None:
    """Dispose the pooled Neon engine (use close=False on Celery worker_process_init after fork)."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            try:
                _engine.dispose(close=close)
            finally:
                _engine = None


def reconfigure_engine(database_url: str) -> Engine:
    """Rebind the module-level pooled engine and sessionmaker (for isolated Neon test branches)."""
    global _engine
    with _engine_lock:
        if _engine is not None:
            _engine.dispose()
        _engine = _create_engine(database_url, direct=False)
        _SessionFactory.configure(bind=_engine)
        return _engine


def is_transient_db_error(exc: BaseException) -> bool:
    """Identify transient Neon cold-start / network / SSL reset exceptions safe to retry."""
    if not isinstance(exc, (OperationalError, InterfaceError, DBAPIError)):
        return False
    msg = str(exc).lower()
    if "password authentication failed" in msg or ("database" in msg and "does not exist" in msg):
        return False
    if isinstance(exc, (OperationalError, InterfaceError)):
        return any(marker in msg for marker in _TRANSIENT_ERROR_MARKERS) or getattr(exc, "connection_invalidated", False)
    return bool(getattr(exc, "connection_invalidated", False))


def run_with_db_retry(
    operation: Callable[[], T],
    *,
    max_attempts: int | None = None,
    backoff_seconds: float | None = None,
) -> tuple[T, int]:
    """Execute a short DB operation with bounded retries for Neon compute cold starts."""
    settings = get_settings()
    attempts = max(1, max_attempts if max_attempts is not None else settings.db_connect_max_retries)
    base_delay = backoff_seconds if backoff_seconds is not None else settings.db_connect_retry_backoff_seconds
    last_exc: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return operation(), attempt
        except Exception as exc:
            last_exc = exc
            if attempt >= attempts or not is_transient_db_error(exc):
                raise
            delay = min(5.0, base_delay * (2 ** (attempt - 1)))
            logger.warning(
                "Transient Neon DB error on attempt %d/%d (%s); retrying in %.2fs.",
                attempt,
                attempts,
                type(exc).__name__,
                delay,
            )
            dispose_engine(close=True)
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def check_database_readiness() -> dict[str, Any]:
    """Run a credential-free Neon readiness check with cold-start retries and pool diagnostics."""
    settings = get_settings()
    pooled_url = (settings.database_url or "").strip()
    direct_url = (settings.direct_database_url or "").strip()
    pooled_configured = bool(pooled_url)
    direct_configured = bool(direct_url)

    pool_mode = "unconfigured"
    ssl_enabled = False
    if pooled_configured:
        pool_mode = "neon_pooler" if settings.is_neon_pooled_url(pooled_url) else "direct"
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(pooled_url).query)
        ssl_val = (qs.get("sslmode", ["require"])[0] or "require").lower()
        ssl_enabled = ssl_val in ("require", "verify-ca", "verify-full")

    if not pooled_configured:
        return {
            "ok": False,
            "pooled_configured": False,
            "direct_configured": direct_configured,
            "pool_mode": pool_mode,
            "ssl_enabled": False,
            "latency_ms": None,
            "attempts": 0,
            "pool": None,
            "error": "DATABASE_URL is not configured",
        }

    t0 = time.perf_counter()
    try:
        def _probe() -> int | None:
            eng = get_engine()
            with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                return conn.execute(text("SELECT 1")).scalar()

        val, attempts = run_with_db_retry(_probe)
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        eng = get_engine()
        pool = eng.pool
        pool_stats = {
            "size": pool.size() if hasattr(pool, "size") else None,
            "checked_in": pool.checkedin() if hasattr(pool, "checkedin") else None,
            "checked_out": pool.checkedout() if hasattr(pool, "checkedout") else None,
            "overflow": pool.overflow() if hasattr(pool, "overflow") else None,
        }
        return {
            "ok": val == 1,
            "pooled_configured": True,
            "direct_configured": direct_configured,
            "pool_mode": pool_mode,
            "ssl_enabled": ssl_enabled,
            "latency_ms": latency_ms,
            "attempts": attempts,
            "pool": pool_stats,
            "error": None,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return {
            "ok": False,
            "pooled_configured": True,
            "direct_configured": direct_configured,
            "pool_mode": pool_mode,
            "ssl_enabled": ssl_enabled,
            "latency_ms": latency_ms,
            "attempts": settings.db_connect_max_retries,
            "pool": None,
            "error": mask_secrets(f"{type(exc).__name__}: {str(exc)[:180]}"),
        }


def _read_session() -> Session:
    """
    Session for GET requests. Autocommit saves the BEGIN and ROLLBACK trips to the database.

    Code that needs a real transaction (the quota ledger) opens one on info["transactional_bind"].
    """
    engine = get_engine()
    return _SessionFactory(
        bind=engine.execution_options(isolation_level="AUTOCOMMIT"), info={"transactional_bind": engine}
    )


def get_db(request: Request) -> Generator[Session, None, None]:
    db = _read_session() if request.method in ("GET", "HEAD") else SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
