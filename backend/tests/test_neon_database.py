from __future__ import annotations

from configparser import ConfigParser
from contextlib import nullcontext
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool, QueuePool

from app.core.config import Settings, get_settings
from app.core.logging import mask_secrets
from app.db import session as db_session


def test_neon_settings_require_pooled_and_direct_and_reject_local_or_sqlite():
    pooled = "postgresql+psycopg://user:SuperSecret123@ep-demo-pooler.us-east-2.aws.neon.tech/ve?sslmode=require"
    direct = "postgresql+psycopg://user:SuperSecret123@ep-demo.us-east-2.aws.neon.tech/ve?sslmode=require"

    s = Settings(_env_file=None, app_env="development", database_url=pooled, direct_database_url=direct)
    assert s.is_neon_pooled_url(s.database_url) is True
    assert s.is_neon_pooled_url(s.direct_database_url) is False
    assert "SuperSecret123" in s.sensitive_values()

    # Missing DATABASE_URL or DIRECT_DATABASE_URL outside test mode fails explicitly
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="development", database_url="", direct_database_url=direct)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="development", database_url=pooled, direct_database_url="")

    # SQLite and local Postgres hosts rejected even in test mode
    for bad_url in (
        "sqlite:///./local.db",
        "sqlite:///:memory:",
        "postgresql+psycopg://postgres:pw@localhost:5432/ve",
        "postgresql+psycopg://postgres:pw@127.0.0.1:5432/ve",
        "postgresql+psycopg://postgres:pw@postgres:5432/ve",
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, app_env="test", database_url=bad_url)


def test_neon_engine_pooling_ssl_direct_and_fork_safety(monkeypatch):
    pooled = "postgres://user:secret99@ep-demo-pooler.us-east-2.aws.neon.tech/ve"
    direct = "postgresql://user:secret99@ep-demo.us-east-2.aws.neon.tech/ve?sslmode=verify-full"

    assert db_session.normalize_database_url(pooled).startswith("postgresql+psycopg://")
    with pytest.raises(RuntimeError):
        db_session.normalize_database_url("")
    with pytest.raises(RuntimeError):
        db_session.normalize_database_url("sqlite:///./bad.db")
    with pytest.raises(RuntimeError):
        db_session.normalize_database_url("postgresql+psycopg://postgres:pw@localhost:5432/ve")

    cargs_pooled = db_session.build_connect_args(pooled, connect_timeout=10)
    assert cargs_pooled["sslmode"] == "require"
    assert cargs_pooled["connect_timeout"] == 10

    cargs_direct = db_session.build_connect_args(direct, connect_timeout=12)
    assert cargs_direct["sslmode"] == "verify-full"

    monkeypatch.setenv("DATABASE_URL", pooled)
    monkeypatch.setenv("DIRECT_DATABASE_URL", direct)
    get_settings.cache_clear()

    pooled_eng = db_session._create_engine(direct=False)
    direct_eng = db_session.create_direct_engine()
    try:
        assert isinstance(pooled_eng.pool, QueuePool)
        assert pooled_eng.pool.size() == get_settings().db_pool_size
        assert pooled_eng.pool._pre_ping is True
        assert isinstance(direct_eng.pool, NullPool)
    finally:
        pooled_eng.dispose()
        direct_eng.dispose()

    # Celery worker_process_init disposes inherited pool without closing parent sockets
    disposed_args: list[bool] = []
    monkeypatch.setattr(
        "app.workers.celery_app.dispose_engine",
        lambda *, close=True: disposed_args.append(close),
    )
    from app.workers.celery_app import _dispose_inherited_db_pool

    _dispose_inherited_db_pool()
    assert disposed_args == [False]

    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DIRECT_DATABASE_URL", "")
    get_settings.cache_clear()


def test_neon_cold_start_retry_and_readiness_diagnostics(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr("app.db.session.time.sleep", lambda _s: None)

    def flaky_op() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise OperationalError("SELECT 1", {}, Exception("connection closed during Neon compute starting"))
        return "ok"

    val, attempts = db_session.run_with_db_retry(flaky_op, max_attempts=3, backoff_seconds=0.01)
    assert val == "ok"
    assert attempts == 3

    # Permanent auth error is NOT retried
    auth_calls = {"n": 0}

    def auth_fail() -> str:
        auth_calls["n"] += 1
        raise OperationalError("SELECT 1", {}, Exception("FATAL: password authentication failed for user"))

    with pytest.raises(OperationalError):
        db_session.run_with_db_retry(auth_fail, max_attempts=3, backoff_seconds=0.01)
    assert auth_calls["n"] == 1

    # Readiness diagnostics never expose credentials when Neon is unreachable
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://neon_user:MyTopSecretPwd99@ep-demo-pooler.aws.neon.tech/ve?sslmode=require")
    monkeypatch.setenv("DIRECT_DATABASE_URL", "postgresql+psycopg://neon_user:MyTopSecretPwd99@ep-demo.aws.neon.tech/ve?sslmode=require")
    get_settings.cache_clear()
    monkeypatch.setattr(
        db_session,
        "run_with_db_retry",
        lambda _fn, **_kw: (_ for _ in ()).throw(
            OperationalError("SELECT 1", {}, Exception("failed for postgresql+psycopg://neon_user:MyTopSecretPwd99@ep-demo-pooler.aws.neon.tech/ve"))
        ),
    )
    diag = db_session.check_database_readiness()
    assert diag["ok"] is False
    assert diag["pool_mode"] == "neon_pooler"
    assert diag["direct_configured"] is True
    assert diag["ssl_enabled"] is True
    assert "MyTopSecretPwd99" not in str(diag)
    assert "neon_user" not in str(diag)

    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("DIRECT_DATABASE_URL", "")
    get_settings.cache_clear()


def test_alembic_uses_direct_url_and_isolated_test_guard(monkeypatch):
    from tests.conftest import validate_isolated_neon_test_target

    pooled = "postgresql+psycopg://u:p@ep-app-pooler.aws.neon.tech/ve?sslmode=require"
    direct = "postgresql+psycopg://u:p@ep-app.aws.neon.tech/ve?sslmode=require"
    isolated = "postgresql+psycopg://u:p@ep-test-branch.aws.neon.tech/ve_test?sslmode=require"

    # Reject same host/db or production environment
    with pytest.raises(RuntimeError):
        validate_isolated_neon_test_target(pooled, primary_url=pooled, app_env="test")
    with pytest.raises(RuntimeError):
        validate_isolated_neon_test_target(isolated, primary_url=pooled, app_env="production")
    assert validate_isolated_neon_test_target(isolated, primary_url=pooled, app_env="test").startswith("postgresql+psycopg://")

    # Verify alembic env.py uses DIRECT_DATABASE_URL (test_direct_database_url in test mode)
    monkeypatch.setenv("DATABASE_URL", pooled)
    monkeypatch.setenv("TEST_DATABASE_URL", pooled)
    monkeypatch.setenv("TEST_DIRECT_DATABASE_URL", direct)
    get_settings.cache_clear()

    from alembic.config import Config
    from alembic import context as alembic_ctx

    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    monkeypatch.setattr(alembic_ctx, "config", cfg, raising=False)
    monkeypatch.setattr(alembic_ctx, "is_offline_mode", lambda: True, raising=False)
    # Import get_url logic by executing env.py helper safely
    import importlib.util

    env_path = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("test_alembic_env", env_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(alembic_ctx, "configure", lambda **_kw: None, raising=False)
    monkeypatch.setattr(alembic_ctx, "begin_transaction", lambda: nullcontext(), raising=False)
    monkeypatch.setattr(alembic_ctx, "run_migrations", lambda: None, raising=False)
    spec.loader.exec_module(mod)
    assert mod.get_url() == direct

    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("TEST_DATABASE_URL", "")
    monkeypatch.setenv("TEST_DIRECT_DATABASE_URL", "")
    get_settings.cache_clear()
