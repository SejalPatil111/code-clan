"""Keycloak SSO endpoints (see app/oidc.py)."""

from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import oidc
from app.audit import audit
from app.auth import SECRET_KEY, _cookie_secure, clear_auth_cookies, create_access_token, set_auth_cookies
from app.database import get_db
from app.models import User
from app.rate_limit import client_ip

router = APIRouter(prefix="/auth/sso", tags=["Auth"])


def _app_redirect(error: str | None = None) -> RedirectResponse:
    url = oidc.PUBLIC_APP_URL + "/"
    if error:
        url += "?" + urllib.parse.urlencode({"sso_error": error})
    resp = RedirectResponse(url, status_code=302)
    resp.delete_cookie(oidc.STATE_COOKIE, path="/")
    return resp


@router.get("/config")
def sso_config():
    """Tells the frontend which login methods are available."""
    return {"sso_enabled": oidc.sso_enabled(), "local_auth_enabled": oidc.local_auth_enabled()}


@router.get("/login")
def sso_login():
    if not oidc.sso_enabled():
        return _app_redirect("Single sign-on is not configured.")
    try:
        url, state_cookie = oidc.build_login_redirect(SECRET_KEY)
    except oidc.SsoError as exc:
        return _app_redirect(str(exc))
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(
        oidc.STATE_COOKIE, state_cookie, max_age=oidc.STATE_TTL_SECONDS,
        httponly=True, secure=_cookie_secure(), samesite="lax", path="/",
    )
    return resp


@router.get("/callback")
def sso_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    db: Session = Depends(get_db),
):
    ip = client_ip(request)
    if error or not code:
        audit("sso_login_failed", ip=ip, outcome="denied", reason=error or "no_code")
        return _app_redirect("Sign-in was cancelled or failed.")
    try:
        claims = oidc.complete_login(code, state, request.cookies.get(oidc.STATE_COOKIE), SECRET_KEY)
        ident = oidc.extract_identity(claims)
    except oidc.SsoError as exc:
        audit("sso_login_failed", ip=ip, outcome="denied", reason=str(exc))
        return _app_redirect(str(exc))

    user = db.query(User).filter(func.lower(User.email) == ident["email"]).first()
    if user is None:
        user = User(name=ident["name"], email=ident["email"], role=ident["role"], password_hash=None)
        db.add(user)
    else:
        if user.is_active is False:
            audit("sso_login_denied_deactivated", ip=ip, target_id=user.id, outcome="denied")
            return _app_redirect("This account has been deactivated. Contact an administrator.")
        # Keycloak is the source of truth for the role.
        user.role = ident["role"]
        user.invite_token_hash = None  # pre-provisioned invite is satisfied by SSO login
        user.invite_expires_at = None
    db.commit()
    db.refresh(user)

    audit("sso_login_success", ip=ip, actor_id=user.id, actor_role=user.role)
    resp = _app_redirect()
    set_auth_cookies(resp, create_access_token(user))
    return resp


@router.get("/logout")
def sso_logout():
    """Clears Code Clan cookies and ends the Keycloak session (browser navigation)."""
    target = oidc.end_session_url(oidc.PUBLIC_APP_URL + "/") if oidc.sso_enabled() else None
    resp = RedirectResponse(target or (oidc.PUBLIC_APP_URL + "/"), status_code=302)
    clear_auth_cookies(resp)
    resp.delete_cookie(oidc.STATE_COOKIE, path="/")
    return resp
