from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import generate_token, hash_token
from app.db.models import AccessToken, User

logger = get_logger(__name__)


def ensure_bootstrap_admin(db: Session) -> str | None:
    """
    If BOOTSTRAP_ADMIN_TOKEN is configured in environment and not yet stored,
    ensure an admin user and hashed PAT exist in the database.
    """
    settings = get_settings()
    admin = db.scalar(select(User).where(User.email == "admin@virtualemployee.local"))
    if admin is None:
        admin = User(
            email="admin@virtualemployee.local",
            full_name="VE System Admin",
            role="admin",
            is_active=True,
        )
        db.add(admin)
        db.flush()

    raw = settings.bootstrap_admin_token.strip()
    if raw:
        thash = hash_token(raw)
        existing = db.scalar(select(AccessToken).where(AccessToken.token_hash == thash))
        if existing is None:
            db.add(
                AccessToken(
                    user_id=admin.id,
                    name="bootstrap-admin",
                    token_hash=thash,
                    scopes=["read", "write", "admin", "mcp:read", "mcp:write"],
                )
            )
            db.flush()
            logger.info("Registered bootstrap admin token from environment.")
        return raw
    return None


def create_cli_user_token(db: Session, *, email: str, full_name: str, role: str) -> str:
    """Utility to provision a user and PAT via CLI without hardcoding credentials."""
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, full_name=full_name, role=role, is_active=True)
        db.add(user)
        db.flush()
    raw, thash = generate_token()
    db.add(
        AccessToken(
            user_id=user.id,
            name="cli-provisioned",
            token_hash=thash,
            scopes=["read", "write"],
        )
    )
    db.commit()
    return raw
