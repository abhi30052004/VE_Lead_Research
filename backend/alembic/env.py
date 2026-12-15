from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.db.base import Base
import app.db.models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    """Always use the direct Neon connection (DIRECT_DATABASE_URL) for Alembic migrations."""
    from app.db.session import normalize_database_url

    settings = get_settings()
    if settings.app_env == "test":
        raw = (
            config.get_main_option("sqlalchemy.url")
            or settings.test_direct_database_url
            or settings.direct_database_url
            or settings.test_database_url
        )
    else:
        raw = config.get_main_option("sqlalchemy.url") or settings.direct_database_url
    return normalize_database_url(raw)


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=False,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    from alembic.script import ScriptDirectory
    from app.db.alembic_reconcile import reconcile_unknown_alembic_revision
    from app.db.session import build_connect_args

    settings = get_settings()
    configuration = config.get_section(config.config_ini_section) or {}
    url = get_url()
    configuration["sqlalchemy.url"] = url
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=build_connect_args(url, connect_timeout=settings.db_connect_timeout_seconds, application_name="ve-alembic"),
    )
    known_revisions = {rev.revision for rev in ScriptDirectory.from_config(config).walk_revisions()}
    with connectable.connect() as connection:
        reconcile_unknown_alembic_revision(connection, known_revisions)
        if connection.in_transaction():
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=False,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
