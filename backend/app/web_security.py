"""CORS origin validation and security response headers."""

import ipaddress
import os
from typing import List
from urllib.parse import urlparse

from app.secrets_config import is_production

DEFAULT_DEV_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


def _is_private_lan_host(hostname: str) -> bool:
    """Return True for RFC1918/link-local/loopback IPv4/IPv6 or .local/.lan internal hostnames."""
    if not hostname:
        return False
    h = hostname.strip().lower().strip("[]")
    if h in _LOCAL_HOSTS or h.endswith(".local") or h.endswith(".lan") or h.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False


def allow_private_lan_http() -> bool:
    return os.getenv("ALLOW_PRIVATE_LAN_HTTP", "false").strip().lower() in ("1", "true", "yes")


def load_cors_origins() -> List[str]:
    """
    Development: CORS_ORIGINS or the Vite defaults.
    Production: CORS_ORIGINS is mandatory; no wildcard; every origin must be https:// (plain http is
    tolerated only for localhost, or for private RFC1918/.lan hosts when ALLOW_PRIVATE_LAN_HTTP=true
    is explicitly opted in for an air-gapped/college LAN without TLS).
    """
    raw = os.getenv("CORS_ORIGINS", "").strip()
    if not raw:
        if is_production():
            raise RuntimeError("CORS_ORIGINS must be set explicitly in production (comma-separated https origins).")
        raw = DEFAULT_DEV_ORIGINS
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    lan_http_ok = allow_private_lan_http()
    if is_production():
        for o in origins:
            parsed = urlparse(o)
            if o == "*" or "*" in o:
                raise RuntimeError("CORS_ORIGINS must not contain wildcards in production.")
            if parsed.scheme != "https":
                is_local_http = parsed.scheme == "http" and parsed.hostname in _LOCAL_HOSTS
                is_lan_http = lan_http_ok and parsed.scheme == "http" and _is_private_lan_host(parsed.hostname or "")
                if not (is_local_http or is_lan_http):
                    raise RuntimeError("CORS_ORIGINS entries must use https:// in production.")
            if parsed.path not in ("", "/") or not parsed.hostname:
                raise RuntimeError("CORS_ORIGINS entries must be bare origins (scheme://host[:port]).")
    return origins


CORS_ALLOW_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_ALLOW_HEADERS = ["Authorization", "Content-Type", "Accept", "X-CSRF-Token"]

# Interactive API docs load assets from a CDN, so they are exempt from the strict API CSP.
_DOC_PATHS = ("/docs", "/redoc", "/openapi.json")


def api_docs_enabled() -> bool:
    if is_production():
        return os.getenv("ENABLE_API_DOCS", "").strip().lower() == "true"
    return True


def security_headers_for(path: str, scheme_is_https: bool) -> dict:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if not path.startswith(_DOC_PATHS):
        headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        headers["Cache-Control"] = "no-store"
    # Emit HSTS only over HTTPS (or behind an HTTPS-terminating proxy when not in plain-HTTP LAN mode).
    if is_production() and (
        scheme_is_https
        or (os.getenv("TRUST_PROXY_HEADERS", "").lower() == "true" and not allow_private_lan_http())
    ):
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers
