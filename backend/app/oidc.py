"""
Keycloak / OpenID Connect single sign-on for Code Clan.

Flow (Authorization Code + PKCE, back-channel token exchange):
  1. GET /auth/sso/login     -> redirect to Keycloak (state, nonce, PKCE challenge kept in a signed cookie)
  2. GET /auth/sso/callback  -> verify state, exchange code, verify the ID token (RS256 via JWKS),
                                find/create the local user, set the normal Code Clan session cookies.
  3. GET /auth/sso/logout    -> clear Code Clan cookies and end the Keycloak session.

Code Clan keeps issuing its own session cookie after login, so every existing protected endpoint
keeps working unchanged. Keycloak is the source of truth for identity and role.

Uses only the standard library plus `cryptography` (already a dependency).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ISSUER = os.getenv("KEYCLOAK_ISSUER", "").strip().rstrip("/")
CLIENT_ID = os.getenv("OIDC_CLIENT_ID", "codeclan").strip()
CLIENT_SECRET = os.getenv("OIDC_CLIENT_SECRET", "").strip()
# Public URL of the Code Clan site (no trailing slash). The API is served under {PUBLIC_APP_URL}/api.
PUBLIC_APP_URL = os.getenv("PUBLIC_APP_URL", "http://localhost:5173").strip().rstrip("/")
REDIRECT_URI = os.getenv("OIDC_REDIRECT_URI", "").strip() or f"{PUBLIC_APP_URL}/api/auth/sso/callback"
SCOPES = os.getenv("OIDC_SCOPES", "openid profile email")
REQUIRE_VERIFIED_EMAIL = os.getenv("OIDC_REQUIRE_VERIFIED_EMAIL", "true").strip().lower() not in ("false", "0", "no")
# Break-glass: set LOCAL_AUTH_ENABLED=true to keep email/password login alongside SSO.
_LOCAL_AUTH_FLAG = os.getenv("LOCAL_AUTH_ENABLED", "").strip().lower()

STATE_COOKIE = "codeclan_sso"
STATE_TTL_SECONDS = 600
ROLE_PRIORITY = ("admin", "teacher", "student")  # highest privilege first
_HTTP_TIMEOUT = 10


class SsoError(Exception):
    """Raised for any SSO failure; the message is safe to show to the user."""


def sso_enabled() -> bool:
    return bool(ISSUER)


def local_auth_enabled() -> bool:
    """Local email/password auth is off when SSO is configured, unless explicitly re-enabled."""
    if not sso_enabled():
        return True
    return _LOCAL_AUTH_FLAG in ("true", "1", "yes")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _http_json(url: str, data: Optional[dict] = None) -> dict:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:  # nosec - URL comes from trusted config
            return json.loads(resp.read().decode())
    except Exception as exc:  # noqa: BLE001
        raise SsoError("Could not reach the identity provider.") from exc


_cache_lock = threading.Lock()
_discovery: Optional[dict] = None
_jwks: dict = {"keys": [], "fetched": 0.0}


def _get_discovery() -> dict:
    global _discovery
    with _cache_lock:
        if _discovery is None:
            _discovery = _http_json(f"{ISSUER}/.well-known/openid-configuration")
        return _discovery


def _get_key(kid: Optional[str]) -> rsa.RSAPublicKey:
    def find():
        for k in _jwks["keys"]:
            if k.get("kty") == "RSA" and (kid is None or k.get("kid") == kid) and k.get("use", "sig") == "sig":
                n = int.from_bytes(_b64d(k["n"]), "big")
                e = int.from_bytes(_b64d(k["e"]), "big")
                return rsa.RSAPublicNumbers(e, n).public_key()
        return None

    with _cache_lock:
        key = find()
        # Refresh at most once a minute (handles key rotation without hammering Keycloak).
        if key is None and time.time() - _jwks["fetched"] > 60:
            doc = _http_json(_get_discovery_unlocked()["jwks_uri"])
            _jwks["keys"] = doc.get("keys", [])
            _jwks["fetched"] = time.time()
            key = find()
    if key is None:
        raise SsoError("Identity provider signing key not found.")
    return key


def _get_discovery_unlocked() -> dict:
    # Called while _cache_lock is already held by _get_key.
    global _discovery
    if _discovery is None:
        _discovery = _http_json(f"{ISSUER}/.well-known/openid-configuration")
    return _discovery


def verify_id_token(token: str, nonce: str) -> dict:
    """Verify signature (RS256), issuer, audience, expiry and nonce. Returns the claims."""
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(_b64d(head_b64))
        claims = json.loads(_b64d(body_b64))
    except (ValueError, json.JSONDecodeError) as exc:
        raise SsoError("Invalid ID token.") from exc
    if header.get("alg") != "RS256":
        raise SsoError("Unsupported token algorithm.")
    key = _get_key(header.get("kid"))
    try:
        key.verify(_b64d(sig_b64), f"{head_b64}.{body_b64}".encode(), padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:  # noqa: BLE001
        raise SsoError("ID token signature check failed.") from exc
    now = time.time()
    aud = claims.get("aud")
    aud_ok = CLIENT_ID in aud if isinstance(aud, list) else aud == CLIENT_ID
    if claims.get("iss") != ISSUER:
        raise SsoError("ID token issuer mismatch.")
    if not aud_ok:
        raise SsoError("ID token audience mismatch.")
    if float(claims.get("exp", 0)) < now - 30:
        raise SsoError("ID token expired.")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SsoError("ID token nonce mismatch.")
    return claims


# ---------------------------------------------------------------------------
# signed, short-lived state cookie (state + nonce + PKCE verifier)
# ---------------------------------------------------------------------------

def _sign(payload: dict, secret: str) -> str:
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def _unsign(value: str, secret: str) -> Optional[dict]:
    try:
        body, sig = value.split(".")
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64d(sig), expected):
            return None
        payload = json.loads(_b64d(body))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def build_login_redirect(secret: str) -> tuple[str, str]:
    """Returns (authorization_url, signed_state_cookie_value)."""
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _b64e(hashlib.sha256(verifier.encode()).digest())
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "scope": SCOPES,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    url = f"{_get_discovery()['authorization_endpoint']}?{urllib.parse.urlencode(params)}"
    cookie = _sign(
        {"state": state, "nonce": nonce, "verifier": verifier, "exp": time.time() + STATE_TTL_SECONDS},
        secret,
    )
    return url, cookie


def complete_login(code: str, state: str, state_cookie: Optional[str], secret: str) -> dict:
    """Validates the callback and returns the verified ID-token claims."""
    saved = _unsign(state_cookie or "", secret) if state_cookie else None
    if not saved or not hmac.compare_digest(str(saved.get("state", "")), state or ""):
        raise SsoError("Login session expired or invalid. Please try again.")
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
        "code_verifier": saved["verifier"],
    }
    if CLIENT_SECRET:
        form["client_secret"] = CLIENT_SECRET
    tokens = _http_json(_get_discovery()["token_endpoint"], form)
    id_token = tokens.get("id_token")
    if not id_token:
        raise SsoError("Identity provider returned no ID token.")
    claims = verify_id_token(id_token, saved["nonce"])
    # Roles may live only in the access token; merge them in (signature-verified without nonce).
    access = tokens.get("access_token")
    if access and "realm_access" not in claims:
        try:
            _h, body_b64, _s = access.split(".")
            acc_claims = json.loads(_b64d(body_b64))
            for k in ("realm_access", "resource_access"):
                if k in acc_claims:
                    claims[k] = acc_claims[k]
        except (ValueError, json.JSONDecodeError):
            pass
    return claims


def end_session_url(post_logout_redirect: str) -> Optional[str]:
    try:
        endpoint = _get_discovery().get("end_session_endpoint")
    except SsoError:
        return None
    if not endpoint:
        return None
    q = urllib.parse.urlencode({"client_id": CLIENT_ID, "post_logout_redirect_uri": post_logout_redirect})
    return f"{endpoint}?{q}"


# ---------------------------------------------------------------------------
# claim mapping
# ---------------------------------------------------------------------------

def extract_identity(claims: dict) -> dict:
    email = str(claims.get("email") or "").strip().lower()
    if not email:
        raise SsoError("Your account has no email address. Contact an administrator.")
    if REQUIRE_VERIFIED_EMAIL and claims.get("email_verified") is not True:
        raise SsoError("Your email address is not verified. Verify it in the login portal and try again.")
    name = (claims.get("name") or " ".join(filter(None, [claims.get("given_name"), claims.get("family_name")]))
            or claims.get("preferred_username") or email.split("@")[0]).strip()
    roles = set(claims.get("realm_access", {}).get("roles", []))
    roles |= set(claims.get("resource_access", {}).get(CLIENT_ID, {}).get("roles", []))
    roles = {str(r).lower() for r in roles}
    role = next((r for r in ROLE_PRIORITY if r in roles), "student")
    return {"email": email, "name": name[:100], "role": role, "sub": claims.get("sub")}
