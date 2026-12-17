from __future__ import annotations

import os
import urllib.parse
from pathlib import Path
from typing import Generator

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient


_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def _database_identity(url: str) -> tuple[str, str]:
    """Host and database name. Neon's pooled and direct hosts differ only by "-pooler" and reach the same data."""
    parsed = urllib.parse.urlparse(url)
    endpoint, _, rest = (parsed.hostname or "").lower().partition(".")
    return f"{endpoint.removesuffix('-pooler')}.{rest}", urllib.parse.unquote(parsed.path).strip("/")


def known_primary_urls(env_file: Path = _ENV_FILE) -> list[str]:
    """The application's own databases. The app reads .env as well as the environment, so both count."""
    saved = dotenv_values(env_file) if env_file.is_file() else {}
    names = ("DATABASE_URL", "DIRECT_DATABASE_URL")
    urls = [(source.get(name) or "").strip() for source in (os.environ, saved) for name in names]
    return list(dict.fromkeys(url for url in urls if url))


def validate_isolated_neon_test_target(
    test_url: str,
    *,
    primary_url: str = "",
    app_env: str = "test",
) -> str:
    """
    Ensure integration tests run only against an explicitly isolated Neon test database/branch,
    never against SQLite, local Postgres, or the primary/production database.
    """
    from app.db.session import normalize_database_url

    if app_env == "production":
        raise RuntimeError("Refusing to run destructive test fixtures in production environment.")

    normalized_test = normalize_database_url(test_url)
    if primary_url.strip():
        if _database_identity(normalized_test) == _database_identity(normalize_database_url(primary_url)):
            raise RuntimeError(
                "Refusing destructive tests: the test database is the application's own database. "
                "Use a separate Neon test project or isolated Neon branch."
            )
    return normalized_test


_PRIMARY_DB_URLS = known_primary_urls()  # read before the lines below replace DATABASE_URL
_TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "").strip()
_TEST_DIRECT_DB_URL = os.environ.get("TEST_DIRECT_DATABASE_URL", "").strip()

os.environ["APP_ENV"] = "test"
os.environ["MAX_SEARCH_CALLS_PER_JOB"] = "20"
os.environ["MAX_PAGES_PER_JOB"] = "16"
os.environ["MAX_LLM_CALLS_PER_JOB"] = "12"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["LLM_PROVIDER"] = "disabled"
os.environ["GROQ_FREE_ALLOWANCE_CONFIRMED"] = "true"  # Offline provider tests explicitly mock network calls.
os.environ["TAVILY_MONTHLY_LIMIT"] = "0"
os.environ["FIRECRAWL_MONTHLY_LIMIT"] = "0"
os.environ["ENABLE_HISTORICAL_CHECKS"] = "false"  # .env may turn it on; tests that need it say so
os.environ["WEBHOOK_HMAC_SECRET"] = "test-hmac-secret-123456"

if _TEST_DB_URL:
    os.environ["DATABASE_URL"] = _TEST_DB_URL
    os.environ["DIRECT_DATABASE_URL"] = _TEST_DIRECT_DB_URL or _TEST_DB_URL
else:
    # Prevent reading primary/dev Neon DATABASE_URL from .env when running unconfigured test suites.
    os.environ["DATABASE_URL"] = ""
    os.environ["DIRECT_DATABASE_URL"] = ""

from app.core.config import get_settings
from app.core.security import generate_token, rate_limiter
from app.db.base import Base
from app.db import session as db_module  # not "db_session": the fixture below has that name
from app.db.models import AccessToken, User
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def setup_test_db() -> Generator[None, None, None]:
    if not _TEST_DB_URL:
        yield
        return

    # Tables are dropped through the direct address, so it needs the same check as the pooled one.
    for target in filter(None, (_TEST_DB_URL, _TEST_DIRECT_DB_URL)):
        for primary in _PRIMARY_DB_URLS or [""]:
            validate_isolated_neon_test_target(target, primary_url=primary, app_env=os.environ["APP_ENV"])
    safe_url = db_module.normalize_database_url(_TEST_DB_URL)
    get_settings.cache_clear()
    db_module.reconfigure_engine(safe_url)
    direct_eng = db_module.create_direct_engine(_TEST_DIRECT_DB_URL or safe_url)
    try:
        Base.metadata.drop_all(bind=direct_eng)
        Base.metadata.create_all(bind=direct_eng)
        yield
    finally:
        db_module.dispose_engine(close=True)
        Base.metadata.drop_all(bind=direct_eng)
        direct_eng.dispose()


def _require_neon_test_db() -> None:
    if not _TEST_DB_URL:
        pytest.skip(
            "TEST_DATABASE_URL is not configured; skipping Neon DB integration test. "
            "Configure an isolated Neon test branch/project in TEST_DATABASE_URL to execute."
        )


@pytest.fixture()
def db_session_fixture():
    _require_neon_test_db()
    with db_module.SessionLocal() as db:
        yield db


@pytest.fixture()
def db_session(db_session_fixture):
    yield db_session_fixture


@pytest.fixture()
def auth_tokens(db_session) -> dict[str, str]:
    rate_limiter.reset()
    tokens: dict[str, str] = {}
    for role in ("admin", "manager", "analyst", "viewer", "service"):
        email = f"{role}@test.local"
        user = db_session.query(User).filter(User.email == email).first()
        if user is None:
            user = User(email=email, full_name=f"Test {role.title()}", role=role, is_active=True)
            db_session.add(user)
            db_session.flush()
        raw, thash = generate_token()
        db_session.add(
            AccessToken(
                user_id=user.id,
                name=f"{role}-token",
                token_hash=thash,
                scopes=["read", "write", "mcp:read", "mcp:write", *(["admin"] if role == "admin" else [])],
            )
        )
        tokens[role] = raw
    db_session.commit()
    return tokens


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    _require_neon_test_db()
    with TestClient(app) as c:
        yield c
