"""
Authentication helpers for Code Clan.

Uses only the Python standard library:
- Passwords are hashed with PBKDF2-HMAC-SHA256 + per-user random salt.
- Access tokens are compact HMAC-SHA256 signed tokens (JWT-like):
  base64url(payload_json) + "." + base64url(signature)

Set SECRET_KEY in backend/.env for production use.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

from app.secrets_config import is_production, load_secret_key

# No hardcoded fallback: production requires a strong SECRET_KEY (see app/secrets_config.py).
SECRET_KEY = load_secret_key()
TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", str(60 * 60 * 8)))  # 8h default
PBKDF2_ITERATIONS = 200_000
AUTH_COOKIE_NAME = "codeclan_session"
CSRF_COOKIE_NAME = "codeclan_csrf"
CSRF_HEADER_NAME = "x-csrf-token"
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

_bearer = HTTPBearer(auto_error=False)


def _cookie_secure() -> bool:
    override = os.getenv("COOKIE_SECURE", "").strip().lower()
    if override in ("true", "1", "yes"):
        return True
    if override in ("false", "0", "no"):
        return False
    return is_production()


def set_auth_cookies(response: Response, token: str) -> str:
    """Set HttpOnly session cookie + SameSite=Lax + double-submit CSRF token cookie."""
    secure = _cookie_secure()
    csrf_token = secrets.token_urlsafe(32)
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SECONDS,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=TOKEN_TTL_SECONDS,
        httponly=False,  # JS reads this and echoes it in X-CSRF-Token
        secure=secure,
        samesite="lax",
        path="/",
    )
    return csrf_token


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")


# =========================================================
# PASSWORD HASHING
# =========================================================

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


_DUMMY_HASH: Optional[str] = None


def dummy_password_hash() -> str:
    """A valid PBKDF2 hash of a random value, used to equalise timing for unknown accounts."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash:
        return False
    try:
        _algo, iterations, salt, hex_digest = stored_hash.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
        return hmac.compare_digest(digest.hex(), hex_digest)
    except (ValueError, TypeError):
        return False


# =========================================================
# TOKENS
# =========================================================

def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def create_access_token(user: User) -> str:
    now = int(time.time())
    payload = {
        "sub": user.id,
        "role": user.role,
        "tv": int(getattr(user, "token_version", 0) or 0),  # bumped on password change / revoke-all
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64encode(sig)}"


def decode_access_token(token: str) -> Optional[dict]:
    try:
        body, sig = token.split(".")
        expected = hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64decode(sig), expected):
            return None
        payload = json.loads(_b64decode(body))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


# =========================================================
# FASTAPI DEPENDENCIES
# =========================================================

def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated. Please log in.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    raw_token: Optional[str] = None
    used_cookie = False
    if credentials and credentials.credentials:
        raw_token = credentials.credentials
    else:
        cookie_tok = request.cookies.get(AUTH_COOKIE_NAME)
        if cookie_tok:
            raw_token = cookie_tok
            used_cookie = True

    if not raw_token:
        raise unauthorized

    # Cookie-authenticated state-changing requests must pass double-submit CSRF verification.
    if used_cookie and request.method.upper() in _UNSAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME, "")
        csrf_header = request.headers.get(CSRF_HEADER_NAME, "")
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token missing or invalid.",
            )

    payload = decode_access_token(raw_token)
    if not payload:
        raise unauthorized
    user = db.query(User).filter(User.id == payload.get("sub")).first()
    if not user:
        raise unauthorized
    # Session revocation: tokens issued before the last password change / revoke-all are dead.
    # (Tokens minted before this feature carry no "tv" claim and count as version 0.)
    if int(payload.get("tv", 0)) != int(user.token_version or 0):
        raise unauthorized
    # Deactivated accounts are cut off immediately, even if a token is still within its lifetime.
    if getattr(user, "is_active", True) is False:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account has been deactivated. Contact an administrator.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_roles(*roles: str):
    """Dependency factory restricting an endpoint to the given roles."""

    def _checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action requires one of the roles: {', '.join(roles)}.",
            )
        return user

    return _checker


require_teacher = require_roles("teacher", "admin")
require_admin = require_roles("admin")


# =========================================================
# ACCOUNT INVITATIONS (activation of pre-provisioned accounts)
# =========================================================

INVITE_TTL_HOURS = int(os.getenv("INVITE_TTL_HOURS", "72"))


def generate_invite_code() -> str:
    return secrets.token_urlsafe(24)


def hash_invite_code(code: str) -> str:
    """High-entropy random code, so a plain SHA-256 digest is sufficient for storage."""
    return hashlib.sha256(code.encode()).hexdigest()


def verify_invite_code(code: Optional[str], stored_hash: Optional[str]) -> bool:
    if not code or not stored_hash:
        return False
    return hmac.compare_digest(hash_invite_code(code.strip()), stored_hash)
