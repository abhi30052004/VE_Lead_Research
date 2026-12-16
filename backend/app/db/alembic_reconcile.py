"""Reconcile stale or missing Alembic revision markers against the actual database schema."""
from __future__ import annotations

import logging
from collections.abc import Collection

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

logger = logging.getLogger("alembic.reconcile")

_CORE_SCHEMA_TABLES = frozenset({"companies", "leads", "research_jobs", "evidence", "users"})
_EVIDENCE_ROUTING_COLUMNS = frozenset(
    {"source_role", "target_entity", "source_entity", "provider", "routing_version", "eligible_for_research"}
)
_USER_AUTH_COLUMNS = frozenset({"username", "password_hash"})
_AUTH_SESSION_TABLES = frozenset({"auth_sessions", "auth_refresh_tokens"})
_USER_ISOLATION_TABLES = frozenset({"account_tokens"})
_CLAIMS_TABLES = frozenset({"claims", "claim_evidence"})
_ENTITY_PLAN_TABLES = frozenset({"entity_candidates", "research_plans"})


def detect_schema_revision(conn: Connection) -> str | None:
    """Infer the latest applied migration revision from existing tables, columns, and indexes."""
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    if not _CORE_SCHEMA_TABLES.issubset(tables):
        return None

    if _USER_ISOLATION_TABLES.issubset(tables) and _AUTH_SESSION_TABLES.issubset(tables):
        return "a1b2c3d4e5f6"

    if _AUTH_SESSION_TABLES.issubset(tables):
        return "f9c2d4e6a1b2"

    evidence_cols = {col["name"] for col in inspector.get_columns("evidence")}
    if _EVIDENCE_ROUTING_COLUMNS.issubset(evidence_cols):
        return "e7a1b3c5d9f0"

    user_cols = {col["name"] for col in inspector.get_columns("users")}
    if _USER_AUTH_COLUMNS.issubset(user_cols):
        return "d6f9a2b30e11"

    if _CLAIMS_TABLES.issubset(tables):
        return "c5e8f1a29d10"

    if _ENTITY_PLAN_TABLES.issubset(tables):
        return "b4d7e2a18c09"

    company_indexes = {idx["name"] for idx in inspector.get_indexes("companies")}
    if "ix_companies_updated_at" in company_indexes:
        return "a2c4e8f19b03"

    return "f7f911314296"


def reconcile_unknown_alembic_revision(conn: Connection, known_revisions: Collection[str]) -> str | None:
    """Replace unknown revision IDs in alembic_version with the revision matching the live schema."""
    inspector = inspect(conn)
    if not inspector.has_table("alembic_version"):
        return None

    rows = [row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()]
    if not rows:
        return None

    known = set(known_revisions)
    unknown = [rev for rev in rows if rev not in known]
    if not unknown:
        return None

    detected = detect_schema_revision(conn)
    if detected is None:
        logger.warning(
            "Unknown Alembic revision(s) %s found, but core tables are absent; leaving alembic_version untouched.",
            unknown,
        )
        return None

    if detected not in known:
        return None

    conn.execute(text("DELETE FROM alembic_version"))
    conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:rev)"), {"rev": detected})
    logger.warning(
        "Reconciled unknown Alembic revision(s) %s to '%s' based on existing database schema.",
        unknown,
        detected,
    )
    return detected
