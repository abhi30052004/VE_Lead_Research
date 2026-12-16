from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import inspect, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import generate_token, hash_password, hash_token
from app.db.models import AccessToken, AuditLog, AuthRefreshToken, AuthSession, User

logger = get_logger(__name__)


def revoke_session(db: Session, session_id, *, reason: str = "revoked") -> int:
    """Revoke a specific AuthSession and all of its refresh tokens."""
    now = datetime.now(timezone.utc)
    if not hasattr(db, "execute"):
        return 0
    res = db.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now, revocation_reason=reason[:120])
    )
    db.execute(
        update(AuthRefreshToken)
        .where(AuthRefreshToken.session_id == session_id, AuthRefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return int(getattr(res, "rowcount", 0) or 0)


def revoke_user_sessions(
    db: Session,
    user_id,
    *,
    keep_token_id=None,
    keep_session_id=None,
    include_bootstrap: bool = False,
    reason: str = "credentials_rotated",
) -> int:
    """Revoke active tokens and auth sessions for a user (used on credential rotation or password change)."""
    now = datetime.now(timezone.utc)
    if not hasattr(db, "execute"):
        return 0
    stmt = (
        update(AccessToken)
        .where(AccessToken.user_id == user_id, AccessToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if keep_token_id is not None:
        stmt = stmt.where(AccessToken.id != keep_token_id)
    if not include_bootstrap:
        stmt = stmt.where(AccessToken.name != "bootstrap-admin")
    result = db.execute(stmt)
    revoked_count = int(getattr(result, "rowcount", 0) or 0)

    try:
        bind = db.get_bind() if hasattr(db, "get_bind") else None
        has_sessions_table = bind is None or inspect(bind).has_table("auth_sessions")
    except Exception:
        has_sessions_table = True

    if has_sessions_table:
        sess_stmt = (
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now, revocation_reason=reason[:120])
        )
        if keep_session_id is not None:
            sess_stmt = sess_stmt.where(AuthSession.id != keep_session_id)
        sess_res = db.execute(sess_stmt)
        revoked_count += int(getattr(sess_res, "rowcount", 0) or 0)

        rt_subq = select(AuthSession.id).where(AuthSession.user_id == user_id)
        if keep_session_id is not None:
            rt_subq = rt_subq.where(AuthSession.id != keep_session_id)
        db.execute(
            update(AuthRefreshToken)
            .where(AuthRefreshToken.session_id.in_(rt_subq), AuthRefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    return revoked_count


def ensure_bootstrap_admin(db: Session) -> str | None:
    """
    Provision or rotate the administrator account from backend environment variables
    (ADMIN_USERNAME and ADMIN_PASSWORD_HASH) while preserving existing admin identity
    and associated data, and revoking active sessions when credentials change.
    Also registers BOOTSTRAP_ADMIN_TOKEN if configured.
    """
    settings = get_settings()
    admin_username = settings.admin_username.strip()
    admin_password_hash = settings.admin_password_hash.strip()
    bootstrap_token = settings.bootstrap_admin_token.strip()

    admin = db.scalar(select(User).where(User.role == "admin").order_by(User.created_at.asc()))
    if admin is None:
        admin = db.scalar(select(User).where(User.email == "admin@virtualemployee.local"))

    if admin_username and admin_password_hash:
        if admin is None:
            admin_email = admin_username if "@" in admin_username else "admin@virtualemployee.local"
            admin = User(
                username=admin_username,
                email=admin_email,
                full_name="VE System Admin",
                password_hash=admin_password_hash,
                role="admin",
                is_active=True,
                is_email_verified=True,
                email_verified_at=datetime.now(timezone.utc),
            )
            db.add(admin)
            db.flush()
            logger.info("Provisioned administrator account from environment configuration.")
        else:
            creds_changed = admin.username != admin_username or admin.password_hash != admin_password_hash
            if creds_changed or admin.role != "admin" or not admin.is_active or not admin.is_email_verified:
                admin.username = admin_username
                admin.password_hash = admin_password_hash
                admin.role = "admin"
                admin.is_active = True
                admin.is_email_verified = True
                if admin.email_verified_at is None:
                    admin.email_verified_at = datetime.now(timezone.utc)
                db.flush()
            if creds_changed:
                revoked = revoke_user_sessions(db, admin.id, include_bootstrap=False)
                db.add(
                    AuditLog(
                        user_id=admin.id,
                        actor="system-bootstrap",
                        action="ADMIN_CREDENTIALS_ROTATED",
                        target_type="user",
                        target_id=str(admin.id),
                        detail={"revoked_sessions": revoked},
                        request_id="bootstrap",
                    )
                )
                db.flush()
                logger.info("Rotated administrator credentials and revoked %d active session(s).", revoked)
    elif admin is None and bootstrap_token:
        admin = User(
            username=None,
            email="admin@virtualemployee.local",
            full_name="VE System Admin",
            password_hash=None,
            role="admin",
            is_active=True,
            is_email_verified=True,
            email_verified_at=datetime.now(timezone.utc),
        )
        db.add(admin)
        db.flush()

    if settings.app_env not in ("development", "test"):
        has_password = bool(admin and admin.password_hash)
        if not has_password and not bootstrap_token:
            logger.error(
                "No administrator password (ADMIN_USERNAME/ADMIN_PASSWORD_HASH) or BOOTSTRAP_ADMIN_TOKEN is configured; "
                "admin sign-in is unavailable."
            )

    if bootstrap_token and admin is not None:
        thash = hash_token(bootstrap_token)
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
        return bootstrap_token
    return None


def rotate_admin_credentials(db: Session, *, username: str | None = None, password: str) -> tuple[str, int]:
    """Rotate administrator credentials directly in the database and revoke active sessions."""
    if not password or len(password) < 12:
        raise ValueError("Administrator password must be at least 12 characters.")
    pw_hash = hash_password(password)
    admin = db.scalar(select(User).where(User.role == "admin").order_by(User.created_at.asc()))
    if admin is None:
        admin = db.scalar(select(User).where(User.email == "admin@virtualemployee.local"))

    target_username = (username or (admin.username if admin else "") or "").strip()
    if not target_username:
        raise ValueError("Administrator username is required.")

    if admin is None:
        admin = User(
            username=target_username,
            email=target_username if "@" in target_username else "admin@virtualemployee.local",
            full_name="VE System Admin",
            password_hash=pw_hash,
            role="admin",
            is_active=True,
        )
        db.add(admin)
        db.flush()
        revoked = 0
    else:
        admin.username = target_username
        admin.password_hash = pw_hash
        admin.role = "admin"
        admin.is_active = True
        db.flush()
        revoked = revoke_user_sessions(db, admin.id, include_bootstrap=False)

    db.add(
        AuditLog(
            user_id=admin.id,
            actor="cli-rotation",
            action="ADMIN_CREDENTIALS_ROTATED",
            target_type="user",
            target_id=str(admin.id),
            detail={"revoked_sessions": revoked},
            request_id="cli",
        )
    )
    db.commit()
    return pw_hash, revoked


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

    parser = argparse.ArgumentParser(description="VE Lead Research administrator & credential utilities")
    parser.add_argument("--hash-password", action="store_true", help="Generate an Argon2id password hash for ADMIN_PASSWORD_HASH")
    parser.add_argument("--rotate-admin", action="store_true", help="Rotate admin credentials in the database and revoke active sessions")
    parser.add_argument("--username", type=str, default=None, help="Admin username (for --rotate-admin)")
    parser.add_argument("--password", type=str, default=None, help="Optional password (prefer interactive prompt when omitted)")
    args = parser.parse_args()

    if args.hash_password:
        pw = args.password if args.password is not None else getpass.getpass("Enter password to hash: ")
        if not pw:
            raise SystemExit("Password cannot be empty.")
        print(hash_password(pw))
    elif args.rotate_admin:
        from app.db.session import session_scope

        pw = args.password if args.password is not None else getpass.getpass("Enter new admin password (min 12 chars): ")
        with session_scope() as db:
            pw_hash, revoked = rotate_admin_credentials(db, username=args.username, password=pw)
        print(f"Rotated admin credentials (revoked {revoked} active session(s)).")
        print(f"ADMIN_PASSWORD_HASH={pw_hash}")
    else:
        parser.print_help()
