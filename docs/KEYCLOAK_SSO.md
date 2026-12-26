# Keycloak SSO

Code Clan can delegate login to Keycloak (OpenID Connect, Authorization Code + PKCE).
When `KEYCLOAK_ISSUER` is set, local email/password login, sign-up and reset-code endpoints are
disabled (set `LOCAL_AUTH_ENABLED=true` as break-glass to re-enable them). Leave it empty to keep
the old behaviour.

After SSO login Code Clan still issues its own `codeclan_session` / `codeclan_csrf` cookies, so
every existing endpoint is unchanged.

## 1. Keycloak setup (Admin console)

1. **Realm**: create `codeclan` (or reuse one). Issuer = `https://<LOGIN_ORIGIN>/realms/codeclan`.
2. **Realm roles**: create `student`, `teacher`, `admin`. Users with no role become `student`;
   the highest role wins (`admin` > `teacher` > `student`). Role is re-synced on every login.
3. **Client** (`Clients -> Create`):
   - Client ID `codeclan`, protocol OpenID Connect
   - Client authentication **On** (confidential) with *Standard flow* only, or Off for a public client
   - Valid redirect URIs: `https://<APP_DOMAIN>/api/auth/sso/callback`
   - Valid post logout redirect URIs: `https://<APP_DOMAIN>/`
   - Web origins: `https://<APP_DOMAIN>`
   - If confidential, copy the secret from the *Credentials* tab.
4. Users must have a **verified email** (or set `OIDC_REQUIRE_VERIFIED_EMAIL=false`, not recommended
   if self-registration is on in Keycloak).

## 2. Coolify environment variables (backend)

| Variable | Example |
|---|---|
| `KEYCLOAK_ISSUER` | `https://login.example.edu/realms/codeclan` |
| `OIDC_CLIENT_ID` | `codeclan` |
| `OIDC_CLIENT_SECRET` | *(from Keycloak, empty for public client)* |
| `PUBLIC_APP_URL` | `https://codeclan.example.edu` |
| `LOCAL_AUTH_ENABLED` | *(empty; `true` = break-glass)* |

The backend must reach `KEYCLOAK_ISSUER` over HTTPS (discovery, JWKS, token endpoint).

## 3. Behaviour notes

- Users are matched to existing Code Clan accounts **by email**; new users are created automatically.
  Pre-provisioned invited accounts are activated by their first SSO login.
- Deactivated Code Clan accounts are still blocked.
- Logout goes through `/api/auth/sso/logout`, which also ends the Keycloak session.
- Password change / reset-code features in Code Clan no longer apply to SSO users; manage passwords in Keycloak.
