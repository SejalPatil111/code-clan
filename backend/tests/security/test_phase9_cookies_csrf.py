"""Phase 9: HttpOnly session cookies, SameSite=Lax, and double-submit CSRF protection."""
from fastapi.testclient import TestClient

import main
from app.auth import AUTH_COOKIE_NAME, CSRF_COOKIE_NAME

from .conftest import PASSWORD


def test_login_sets_httponly_cookie_and_enforces_csrf_on_mutations(world):
    # Use an isolated TestClient so cookies don't leak into the session-scoped test client.
    with TestClient(main.app) as c:
        r = c.post("/auth/login", json={"email": world["emails"]["alice"], "password": PASSWORD})
        assert r.status_code == 200, r.text
        set_cookies = r.headers.get_list("set-cookie")
        session_hdr = next(h for h in set_cookies if h.startswith(f"{AUTH_COOKIE_NAME}="))
        csrf_hdr = next(h for h in set_cookies if h.startswith(f"{CSRF_COOKIE_NAME}="))
        assert "HttpOnly" in session_hdr
        assert "SameSite=lax" in session_hdr or "samesite=lax" in session_hdr.lower()
        assert "HttpOnly" not in csrf_hdr

        # GET /auth/me works with the HttpOnly cookie alone (no Bearer header, no CSRF needed for GET)
        me = c.get("/auth/me")
        assert me.status_code == 200 and me.json()["email"] == world["emails"]["alice"]

        # POST without X-CSRF-Token header is rejected with 403
        no_csrf = c.post("/ai-mentor/conversations", json={"title": "Blocked"})
        assert no_csrf.status_code == 403 and "csrf" in no_csrf.json()["detail"].lower()

        # POST with wrong X-CSRF-Token header is rejected with 403
        bad_csrf = c.post("/ai-mentor/conversations", json={"title": "Blocked"}, headers={"X-CSRF-Token": "wrong"})
        assert bad_csrf.status_code == 403

        # POST with matching X-CSRF-Token succeeds
        csrf_val = c.cookies.get(CSRF_COOKIE_NAME)
        assert csrf_val
        ok = c.post("/ai-mentor/conversations", json={"title": "Allowed"}, headers={"X-CSRF-Token": csrf_val})
        assert ok.status_code == 201

        # Logout clears cookies so /auth/me returns 401
        out = c.post("/auth/logout")
        assert out.status_code == 200
        assert c.get("/auth/me").status_code == 401
