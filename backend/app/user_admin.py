"""
Operator tooling logic: bootstrap the first admin and issue teacher/admin/student invites.

Used by `backend/scripts/manage_users.py` (CLI, run with direct database access, so it needs no
login). Secrets are never logged; invite codes are returned once and only a digest is stored.
"""

from datetime import datetime, timedelta
import hmac
from typing import Optional, Tuple

from sqlalchemy import func, inspect, text
from sqlalchemy.orm import Session

from app.audit import audit
from app.auth import INVITE_TTL_HOURS, generate_invite_code, hash_invite_code, hash_password
from app.models import User

ROLES = ("student", "teacher", "admin")
MIN_ADMIN_PASSWORD_LENGTH = 12


class UserAdminError(Exception):
    """Operator-facing error (safe to print)."""


def ensure_invite_columns(engine) -> None:
    """Idempotently add the invite columns on databases created before Phase 1."""
    insp = inspect(engine)
    if "users" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("users")}
    stmts = []
    if "invite_token_hash" not in cols:
        stmts.append("ALTER TABLE users ADD COLUMN invite_token_hash VARCHAR(128) NULL")
    if "invite_expires_at" not in cols:
        stmts.append("ALTER TABLE users ADD COLUMN invite_expires_at DATETIME NULL")
    if "token_version" not in cols:
        stmts.append("ALTER TABLE users ADD COLUMN token_version INT NOT NULL DEFAULT 0")
    for s in stmts:
        with engine.begin() as conn:
            conn.execute(text(s))


def _find(db: Session, email: str) -> Optional[User]:
    return db.query(User).filter(func.lower(User.email) == email.strip().lower()).first()


def _validate_email(email: str) -> str:
    email = (email or "").strip().lower()
    if "@" not in email or len(email) < 3 or len(email) > 150:
        raise UserAdminError("Invalid email address.")
    return email


def create_admin_with_password(db: Session, name: str, email: str, password: str) -> User:
    """Bootstrap an admin directly (no invite). Refuses to touch an existing account."""
    email = _validate_email(email)
    if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        raise UserAdminError(f"Admin password must be at least {MIN_ADMIN_PASSWORD_LENGTH} characters.")
    if _find(db, email):
        raise UserAdminError(
            "An account with this email already exists. Use 'invite' for passwordless accounts, "
            "or 'promote' to change a role."
        )
    user = User(name=(name or "Administrator").strip(), email=email, role="admin", password_hash=hash_password(password))
    db.add(user)
    db.flush()
    audit(
        "admin_account_created",
        actor_id=user.id,
        actor_role="admin",
        target_id=user.id,
        db=db,
        email=user.email,
        method="operator_cli",
    )
    db.commit()
    db.refresh(user)
    return user


def bootstrap_first_admin(
    db: Session,
    name: str,
    email: str,
    password: str,
    *,
    expected_token: Optional[str] = None,
    provided_token: Optional[str] = None,
) -> User:
    """
    One-time initial production administrator creation.
    - Permanently refuses to run once ANY administrator exists in the database.
    - If `expected_token` is configured (e.g. FIRST_ADMIN_BOOTSTRAP_TOKEN), requires a constant-time match.
    - Records the creation in the persistent audit log.
    """
    existing_admins = db.query(User).filter(User.role == "admin").count()
    if existing_admins > 0:
        raise UserAdminError(
            "First-admin bootstrap is permanently disabled because an administrator account already exists."
        )
    if expected_token:
        if not provided_token or not hmac.compare_digest(provided_token.strip().encode(), expected_token.strip().encode()):
            raise UserAdminError("Invalid or missing one-time bootstrap token.")
    email = _validate_email(email)
    if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        raise UserAdminError(f"Admin password must be at least {MIN_ADMIN_PASSWORD_LENGTH} characters.")
    if _find(db, email):
        raise UserAdminError("An account with this email already exists.")
    user = User(name=(name or "Administrator").strip(), email=email, role="admin", password_hash=hash_password(password))
    db.add(user)
    db.flush()
    audit(
        "first_admin_bootstrapped",
        actor_id=user.id,
        actor_role="admin",
        target_id=user.id,
        db=db,
        email=user.email,
        token_verified=bool(expected_token),
    )
    db.commit()
    db.refresh(user)
    return user


def issue_invite(
    db: Session, email: str, role: str = "teacher", name: Optional[str] = None
) -> Tuple[User, str, bool]:
    """
    Create a passwordless account with a one-time invite, or re-issue the invite for an existing
    passwordless account (its role is never changed). Accounts that already have a password are
    refused. Returns (user, plaintext_code, created).
    """
    email = _validate_email(email)
    if role not in ROLES:
        raise UserAdminError(f"Role must be one of: {', '.join(ROLES)}.")
    user = _find(db, email)
    created = False
    if user is None:
        if not name or len(name.strip()) < 2:
            raise UserAdminError("--name (at least 2 characters) is required when creating a new account.")
        user = User(name=name.strip(), email=email, role=role)
        db.add(user)
        created = True
    elif user.password_hash:
        raise UserAdminError("This account is already activated; it cannot be re-invited.")
    elif user.role != role:
        raise UserAdminError(
            f"Existing account has role '{user.role}', not '{role}'. Use 'promote' to change the role first."
        )
    code = generate_invite_code()
    user.invite_token_hash = hash_invite_code(code)
    user.invite_expires_at = datetime.utcnow() + timedelta(hours=INVITE_TTL_HOURS)
    db.commit()
    db.refresh(user)
    return user, code, created


def promote(db: Session, email: str, role: str) -> User:
    """Explicit operator-only role change (the API offers none)."""
    if role not in ROLES:
        raise UserAdminError(f"Role must be one of: {', '.join(ROLES)}.")
    user = _find(db, _validate_email(email))
    if not user:
        raise UserAdminError("No account with that email.")
    user.role = role
    user.token_version = int(user.token_version or 0) + 1  # old tokens carry the old role: revoke them
    db.commit()
    db.refresh(user)
    return user


def issue_reset_code(db: Session, email: str) -> Tuple[User, str]:
    """Operator recovery (e.g. the only admin forgot the password): one-time reset code for an activated account."""
    user = _find(db, _validate_email(email))
    if not user:
        raise UserAdminError("No account with that email.")
    if not user.password_hash:
        raise UserAdminError("Account is not activated yet; use 'invite' instead.")
    code = generate_invite_code()
    user.invite_token_hash = hash_invite_code(code)
    user.invite_expires_at = datetime.utcnow() + timedelta(hours=INVITE_TTL_HOURS)
    db.commit()
    db.refresh(user)
    return user, code


def list_staff_and_pending(db: Session):
    """Rows of (email, role, status) for staff accounts and any pending invites."""
    rows = []
    for u in db.query(User).order_by(User.id.asc()).all():
        if u.role in ("teacher", "admin") or (not u.password_hash):
            if u.password_hash:
                status = "active"
            elif u.invite_token_hash and u.invite_expires_at and u.invite_expires_at > datetime.utcnow():
                status = f"invited (expires {u.invite_expires_at:%Y-%m-%d %H:%M} UTC)"
            elif u.invite_token_hash:
                status = "invite expired"
            else:
                status = "no password, no invite"
            rows.append((u.email, u.role, status))
    return rows
