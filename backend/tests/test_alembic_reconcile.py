from __future__ import annotations

from sqlalchemy import create_engine, text

from app.db.alembic_reconcile import reconcile_unknown_alembic_revision

KNOWN_REVISIONS = (
    "f7f911314296",
    "a2c4e8f19b03",
    "b4d7e2a18c09",
    "c5e8f1a29d10",
    "d6f9a2b30e11",
    "e7a1b3c5d9f0",
    "f9c2d4e6a1b2",
    "a1b2c3d4e5f6",
)


def _create_core_tables(conn, *, with_user_auth: bool = False, with_evidence_routing: bool = False) -> None:
    conn.execute(text("CREATE TABLE companies (id TEXT PRIMARY KEY)"))
    conn.execute(text("CREATE TABLE leads (id TEXT PRIMARY KEY)"))
    conn.execute(text("CREATE TABLE research_jobs (id TEXT PRIMARY KEY)"))
    if with_user_auth:
        conn.execute(text("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT, password_hash TEXT)"))
    else:
        conn.execute(text("CREATE TABLE users (id TEXT PRIMARY KEY)"))

    if with_evidence_routing:
        conn.execute(
            text(
                "CREATE TABLE evidence ("
                "id TEXT PRIMARY KEY, source_role TEXT, target_entity TEXT, "
                "source_entity TEXT, provider TEXT, routing_version INTEGER, eligible_for_research BOOLEAN)"
            )
        )
    else:
        conn.execute(text("CREATE TABLE evidence (id TEXT PRIMARY KEY)"))


def test_reconcile_noop_when_alembic_version_missing_or_known():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        assert reconcile_unknown_alembic_revision(conn, KNOWN_REVISIONS) is None

        _create_core_tables(conn, with_user_auth=True)
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('d6f9a2b30e11')"))

        assert reconcile_unknown_alembic_revision(conn, KNOWN_REVISIONS) is None
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        assert rows == [("d6f9a2b30e11",)]


def test_reconcile_unknown_revision_to_d6f9_when_evidence_routing_not_applied():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        _create_core_tables(conn, with_user_auth=True, with_evidence_routing=False)
        conn.execute(text("CREATE TABLE claims (id TEXT PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE claim_evidence (id TEXT PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('e7a013c41f22')"))

        reconciled = reconcile_unknown_alembic_revision(conn, KNOWN_REVISIONS)
        assert reconciled == "d6f9a2b30e11"
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        assert rows == [("d6f9a2b30e11",)]


def test_reconcile_unknown_revision_to_e7a1_when_evidence_routing_present():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        _create_core_tables(conn, with_user_auth=True, with_evidence_routing=True)
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('e7a013c41f22')"))

        reconciled = reconcile_unknown_alembic_revision(conn, KNOWN_REVISIONS)
        assert reconciled == "e7a1b3c5d9f0"
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        assert rows == [("e7a1b3c5d9f0",)]


def test_reconcile_leaves_unrelated_database_untouched():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE unrelated_app_table (id TEXT PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('e7a013c41f22')"))

        reconciled = reconcile_unknown_alembic_revision(conn, KNOWN_REVISIONS)
        assert reconciled is None
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        assert rows == [("e7a013c41f22",)]


def test_alembic_env_online_reconciles_before_running_migrations(monkeypatch):
    import importlib.util
    from contextlib import nullcontext
    from pathlib import Path

    from alembic import context as alembic_ctx
    from alembic.config import Config

    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as conn:
        _create_core_tables(conn, with_user_auth=True, with_evidence_routing=False)
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('e7a013c41f22')"))

    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))

    monkeypatch.setenv("TEST_DIRECT_DATABASE_URL", "postgresql+psycopg://u:p@ep-test.aws.neon.tech/ve?sslmode=require")
    from app.core.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr(alembic_ctx, "config", cfg, raising=False)
    monkeypatch.setattr(alembic_ctx, "is_offline_mode", lambda: False, raising=False)
    monkeypatch.setattr("sqlalchemy.engine_from_config", lambda *_a, **_kw: engine)

    seen_versions: list[str] = []

    def _capture_run_migrations():
        with engine.connect() as check_conn:
            seen_versions.extend(
                r[0] for r in check_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            )

    monkeypatch.setattr(alembic_ctx, "configure", lambda **_kw: None, raising=False)
    monkeypatch.setattr(alembic_ctx, "begin_transaction", lambda: nullcontext(), raising=False)
    monkeypatch.setattr(alembic_ctx, "run_migrations", _capture_run_migrations, raising=False)

    env_path = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("test_alembic_env_online", env_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert seen_versions == ["d6f9a2b30e11"]
    get_settings.cache_clear()
