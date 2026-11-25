"""
Central secret loading / validation for Code Clan.

Two independent secrets are used:
  * SECRET_KEY            - signs user access tokens (backend only).
  * GRADER_INTERNAL_TOKEN - authenticates Backend -> Grader RPC (backend + grader).

They must never be the same value, and neither has a hardcoded fallback.

Production (EXECUTION_ENV=production or APP_ENV=production):
  both secrets are mandatory, >= 32 characters, not a known placeholder, and distinct.
  Startup fails with a RuntimeError (the secret value is never printed).

Development:
  * If a secret is unset, a random per-process value is generated (warning is logged).
    Tokens then stop working after a restart - set the variables in .env to keep sessions.
  * For multi-process local setups (separate backend + grader) set GRADER_INTERNAL_TOKEN
    explicitly, or opt in to the documented, INSECURE shared dev values with
    ALLOW_INSECURE_DEV_SECRETS=true (ignored in production).
"""

import hmac
import logging
import os
import secrets as _secrets
from typing import Optional

logger = logging.getLogger("codeclan.secrets")

MIN_SECRET_LENGTH = 32

# Exact (case-insensitive) values that must never be accepted in production.
KNOWN_PLACEHOLDER_SECRETS = frozenset(
    {
        "code-clan-dev-secret-change-me",
        "change-me",
        "changeme",
        "change-me-to-a-long-random-string",
        "secret",
        "secret-key",
        "password",
        "default",
        "dev",
        "test",
        "your-secret-key",
        "dev-only-grader-token-not-for-production",
        "dev-only-secret-key-not-for-production",
    }
)
_PLACEHOLDER_FRAGMENTS = ("change-me", "changeme", "change_me", "placeholder", "your-secret", "your_secret", "example", "not-for-production")

# Documented INSECURE values used only when ALLOW_INSECURE_DEV_SECRETS=true outside production.
_INSECURE_DEV_SECRET_KEY = "dev-only-secret-key-not-for-production"
_INSECURE_DEV_GRADER_TOKEN = "dev-only-grader-token-not-for-production"


def is_production() -> bool:
    return (
        os.getenv("EXECUTION_ENV", "").strip().lower() == "production"
        or os.getenv("APP_ENV", "").strip().lower() == "production"
    )


def _allow_insecure_dev() -> bool:
    return (not is_production()) and os.getenv("ALLOW_INSECURE_DEV_SECRETS", "").strip().lower() == "true"


def secret_problem(value: Optional[str]) -> Optional[str]:
    """Return a human-readable reason the value is unacceptable in production, or None if OK."""
    if not value or not value.strip():
        return "is not set"
    v = value.strip()
    if v.lower() in KNOWN_PLACEHOLDER_SECRETS or any(f in v.lower() for f in _PLACEHOLDER_FRAGMENTS):
        return "is a known default/placeholder value"
    if len(v) < MIN_SECRET_LENGTH:
        return f"is shorter than {MIN_SECRET_LENGTH} characters"
    if len(set(v)) < 8:
        return "has too little entropy"
    return None


def _load(name: str, insecure_dev_value: str) -> str:
    value = os.getenv(name)
    if is_production():
        problem = secret_problem(value)
        if problem:
            raise RuntimeError(
                f"{name} {problem}. Production refuses to start without a strong random {name}. "
                f"Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )
        return value.strip()  # type: ignore[union-attr]

    if value and value.strip():
        return value.strip()
    if _allow_insecure_dev():
        logger.warning("%s not set: using INSECURE shared development value (ALLOW_INSECURE_DEV_SECRETS=true).", name)
        return insecure_dev_value
    logger.warning("%s not set: generated a random per-process development value.", name)
    return _secrets.token_urlsafe(48)


def load_secret_key() -> str:
    return _load("SECRET_KEY", _INSECURE_DEV_SECRET_KEY)


def load_grader_internal_token() -> str:
    return _load("GRADER_INTERNAL_TOKEN", _INSECURE_DEV_GRADER_TOKEN)


def assert_distinct_in_production(secret_key: str, internal_token: str) -> None:
    """Production-only: the user-signing secret must not be reused as the internal RPC token."""
    if is_production() and hmac.compare_digest(secret_key.encode(), internal_token.encode()):
        raise RuntimeError("SECRET_KEY and GRADER_INTERNAL_TOKEN must be different values in production.")


def tokens_match(presented: Optional[str], expected: str) -> bool:
    """Constant-time comparison for internal tokens."""
    return bool(presented) and hmac.compare_digest(presented.encode(), expected.encode())
