from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import DEV_DEMO_PASSWORD_HASH, get_settings
from app.core.logging import get_logger
from app.core.security import generate_token, hash_token
from app.db.models import AccessToken, User

logger = get_logger(__name__)


def ensure_bootstrap_admin(db: Session) -> str | None:
    """
    Ensure the seeded admin user exists. A password is set only when one is configured via
    DEMO_ADMIN_PASSWORD_HASH (or the local demo default in development/test); otherwise the
    account has no password and is reachable only through BOOTSTRAP_ADMIN_TOKEN. If BOOTSTRAP_ADMIN_TOKEN is configured in environment and not yet stored,
    ensure its hashed PAT exists in the database.
    """
    settings = get_settings()
    configured_hash = settings.demo_admin_password_hash.strip()
    if configured_hash == DEV_DEMO_PASSWORD_HASH and not settings.demo_mode:
        configured_hash = ""
    admin_username = (settings.demo_admin_username or "admin").strip() or "admin"
    admin = db.scalar(select(User).where(User.email == "admin@virtualemployee.local"))
    if admin is None:
        admin = User(
            username=admin_username,
            email="admin@virtualemployee.local",
            full_name="VE System Admin",
            password_hash=configured_hash or None,
            role="admin",
            is_active=True,
        )
        db.add(admin)
        db.flush()
    else:
        changed = False
        if not admin.username:
            admin.username = admin_username
            changed = True
        if not admin.password_hash and configured_hash:
            admin.password_hash = configured_hash
            changed = True
        if admin.role != "admin":
            admin.role = "admin"
            changed = True
        if changed:
            db.flush()

    if settings.app_env not in ("development", "test"):
        if admin.password_hash == DEV_DEMO_PASSWORD_HASH:
            logger.critical(
                "SECURITY: the stored admin account still uses the public default password. "
                "Rotate it and revoke its access tokens immediately."
            )
        elif not admin.password_hash and not settings.bootstrap_admin_token.strip():
            logger.error("Admin account has no password and BOOTSTRAP_ADMIN_TOKEN is not set; admin sign-in is unavailable.")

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


if __name__ == "__main__":
    import argparse
    import getpass

    from app.core.security import hash_password

    parser = argparse.ArgumentParser(description="VE Lead Research bootstrap utilities")
    parser.add_argument("--hash-password", action="store_true", help="Generate an Argon2id password hash for DEMO_ADMIN_PASSWORD_HASH")
    parser.add_argument("--password", type=str, default=None, help="Optional password (prefer interactive prompt when omitted)")
    args = parser.parse_args()
    if args.hash_password:
        pw = args.password if args.password is not None else getpass.getpass("Enter password to hash: ")
        if not pw:
            raise SystemExit("Password cannot be empty.")
        print(hash_password(pw))
