from __future__ import annotations

import os
from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient

os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = "sqlite:///./pytest_init.db"
os.environ["CELERY_TASK_ALWAYS_EAGER"] = "true"
os.environ["LLM_PROVIDER"] = "disabled"
os.environ["TAVILY_MONTHLY_LIMIT"] = "0"
os.environ["FIRECRAWL_MONTHLY_LIMIT"] = "0"
os.environ["WEBHOOK_HMAC_SECRET"] = "test-hmac-secret-123456"

from app.core.config import get_settings
from app.core.security import generate_token, rate_limiter
from app.db.base import Base
from app.db.models import AccessToken, User
from app.db.session import reconfigure_engine
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def setup_test_db(tmp_path_factory: pytest.TempPathFactory) -> Generator[None, None, None]:
    db_file = tmp_path_factory.mktemp("db") / "test_ve.db"
    url = f"sqlite:///{db_file.as_posix()}"
    os.environ["DATABASE_URL"] = url
    get_settings.cache_clear()
    reconfigure_engine(url)
    from app.db import session as db_session

    Base.metadata.create_all(bind=db_session.engine)
    yield
    db_session.engine.dispose()


@pytest.fixture()
def db_session():
    from app.db import session as db_session

    with db_session.SessionLocal() as db:
        yield db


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
                scopes=["read", "write", "mcp:read", "mcp:write"],
            )
        )
        tokens[role] = raw
    db_session.commit()
    return tokens


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as c:
        yield c
